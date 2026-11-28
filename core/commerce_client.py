#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Authenticated client for Cryptic Cloudflare/D1 commerce API."""
from __future__ import annotations
import json
import secrets
import time
from typing import Any, Dict, Tuple
from urllib.parse import urlparse
import requests


class CommerceError(RuntimeError):
    pass


class CommerceClient:
    def __init__(self, config, pricing_engine=None):
        self.config = config
        self.pricing_engine = pricing_engine
        self.base_url = str(getattr(config, "worker_url", "") or "").strip().rstrip("/")
        self._last_refresh_attempt = 0.0

    def _require_url(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme != "https" or not parsed.netloc or "placeholder" in self.base_url.lower():
            raise CommerceError("云端会员服务未正确配置 HTTPS 地址；为保护支付安全，暂不能开通或核销会员")

    def _call(self, path: str, method: str = "POST", body: Dict[str, Any] | None = None, auth: bool = True) -> Dict[str, Any]:
        self._require_url()
        headers = {"Accept": "application/json"}
        if auth:
            token = self.config.secret_store.get("device_token", "")
            if not token:
                raise CommerceError("本设备尚未建立云端安全身份")
            headers["Authorization"] = f"Bearer {token}"
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(method, url, json=body, headers=headers, timeout=(3.0, 5.0))
        except requests.RequestException as exc:
            raise CommerceError(f"无法连接云端会员服务：{type(exc).__name__}") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise CommerceError("云端服务返回无效数据；操作未完成") from exc
        if not isinstance(data, dict):
            raise CommerceError("云端服务响应格式错误；操作未完成")
        if response.status_code < 200 or response.status_code >= 300 or data.get("ok") is not True:
            raise CommerceError(str(data.get("msg") or f"云端服务拒绝请求（HTTP {response.status_code}）"))
        return data

    def ensure_device(self) -> None:
        self._require_url()
        hwid = str(self.config.settings.get("hwid", "")).strip().upper()
        if not hwid:
            raise CommerceError("本机机器码尚未就绪")
        token = self.config.secret_store.get("device_token", "")
        if not token:
            token = secrets.token_urlsafe(48)
            self.config.secret_store.set("device_token", token)
        # Avoid a synchronous registration request on every UI status refresh.
        # The server authenticates every protected API call independently.
        try:
            registered_at = float(self.config.secret_store.get("device_registered_at", "0") or 0)
        except (TypeError, ValueError):
            registered_at = 0
        if time.time() - registered_at < 4 * 60 * 60:
            return
        # Idempotent registration: same device token can safely register again.
        self._call("/v1/device/register", auth=False, body={"hwid": hwid, "device_token": token})
        self.config.secret_store.set("device_registered_at", str(int(time.time())))

    def create_payment_intent(self, plan_code: str) -> Dict[str, Any]:
        self.ensure_device()
        # Reuse a still-valid order on repeated clicks/restarts instead of
        # cancelling a customer's already-issued payment instructions.
        raw_existing = self.config.secret_store.get("pending_payment_intent", "")
        if raw_existing:
            try:
                existing = json.loads(raw_existing)
                if (existing.get("plan_code") == plan_code
                        and float(existing.get("expires_at", 0)) > time.time() * 1000
                        and str(existing.get("wallet", "")).startswith("T")
                        and existing.get("intent_id") and existing.get("claim_token")):
                    return existing
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        result = self._call("/v1/payment-intents", body={"plan_code": plan_code})
        pending = {
            "intent_id": result["intent_id"],
            "claim_token": result["claim_token"],
            "plan_code": result["plan_code"],
            "amount_usdt": result["amount_usdt"],
            "wallet": result["wallet"],
            "expires_at": result["expires_at"],
        }
        self.config.secret_store.set("pending_payment_intent", json.dumps(pending, separators=(",", ":")))
        return pending

    def redeem_payment(self, txid: str) -> Tuple[bool, str, Dict[str, Any]]:
        self.ensure_device()
        raw = self.config.secret_store.get("pending_payment_intent", "")
        if not raw:
            return False, "请先点击“生成支付订单”，按系统给出的唯一金额付款，再提交 TXID。", {}
        try:
            pending = json.loads(raw)
        except Exception:
            return False, "本地支付订单凭据损坏，请重新生成支付订单。", {}
        try:
            result = self._call("/v1/payments/redeem", body={
                "intent_id": pending["intent_id"],
                "claim_token": pending["claim_token"],
                "txid": (txid or "").strip().lower(),
            })
            if self.pricing_engine is None:
                return False, "云端付款已确认，但本地会员引擎未连接；请重新打开程序同步权益。", {}
            ok, msg, info = self.pricing_engine.apply_server_entitlement(
                str(self.config.settings.get("hwid", "")).strip().upper(),
                str(result.get("entitlement_token", "")),
            )
            if not ok:
                return False, f"云端已确认支付，但权益凭证本机验签失败：{msg}。请联系技术支持，不要重复付款。", {}
            self.config.secret_store.set("pending_payment_intent", "")
            return True, f"支付核验成功，会员权益已开通。{msg}", info
        except CommerceError as exc:
            return False, str(exc), {}
        except Exception as exc:
            return False, f"支付核销发生未预期错误（{type(exc).__name__}）；状态未能确认，请勿重复付款，联网刷新会员状态或联系商家。", {}

    def apply_referral(self, invite_code: str) -> Tuple[bool, str, Dict[str, Any]]:
        try:
            self.ensure_device()
            result = self._call("/v1/referrals/apply", body={"invite_code": (invite_code or "").strip().upper()})
            if self.pricing_engine is None:
                return False, "云端已处理邀请，但本地会员引擎未连接。", {}
            ok, msg, info = self.pricing_engine.apply_server_entitlement(
                str(self.config.settings.get("hwid", "")).strip().upper(),
                str(result.get("entitlement_token", "")),
            )
            return ok, msg if ok else msg, info
        except CommerceError as exc:
            return False, str(exc), {}
        except Exception as exc:
            return False, f"邀请码处理发生未预期错误（{type(exc).__name__}）；请稍后重试。", {}

    def refresh_entitlement(self) -> None:
        """Refresh only an expired/near-expiry cloud token; never block UI for a healthy token."""
        if self.pricing_engine is None:
            return
        hwid = str(self.config.settings.get("hwid", "")).strip().upper()
        if not hwid:
            return
        # A valid signed token is authoritative until shortly before expiry. Revalidating it
        # on every window/status refresh caused needless synchronous HTTP calls and UI stalls.
        try:
            state = self.config.load_state()
            user = state.get("users", {}).get(hwid, {})
            cached_token = str(user.get("entitlement_token", "") or "")
            if cached_token:
                from .entitlements import verify_entitlement_token
                claims = verify_entitlement_token(cached_token, hwid)
                if float(claims.get("token_exp", 0) or 0) > time.time() + 10 * 60:
                    return
        except Exception:
            # Missing/invalid/expired cache proceeds to server refresh below.
            pass
        now = time.monotonic()
        if now - self._last_refresh_attempt < 60:
            return
        self._last_refresh_attempt = now
        try:
            self.ensure_device()
            result = self._call("/v1/me", method="GET")
            token = str(result.get("entitlement_token", "") or "")
            if token:
                self.pricing_engine.apply_server_entitlement(hwid, token)
        except Exception:
            # Existing short-lived signed token may remain valid offline; never create new rights offline.
            return
