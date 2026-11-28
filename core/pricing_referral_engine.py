#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cryptic V1.1 商业化梯度收费 (15U / 30U / 50U / 80U / 150U) 与邀请码裂变核销引擎
核心规则：
1. 五档定价：
   - 月卡 (30天)  = 15 USDT (容差 ±1.0U，实收 >= 14.0U 自动过账)
   - 季卡 (90天)  = 30 USDT (容差 ±1.0U，实收 >= 29.0U 自动过账)
   - 半年卡(180天) = 50 USDT (容差 ±1.0U，实收 >= 49.0U 自动过账)
   - 年卡 (365天) = 80 USDT (容差 ±1.0U，实收 >= 79.0U 自动过账)
   - 终身单机买断       = 150 USDT (容差 ±1.0U，实收 >= 149.0U 自动过账)
2. 邀请码铁律：
   - 只有【已充值 VIP 用户 (is_paid_vip == 1)】的邀请码才有效！未充值免费号生成的邀请码直接拦截。
   - 新客填写有效付费 VIP 邀请码：填写人立即 +2 天 (48小时，每台机器码终身限领 1 次)，邀请人 +3 天。
   - 受邀新客首次完成真实充值后，原付费邀请人再额外奖励 +15 天！
3. 30天内补差价无损升档：月卡用户补 15U 升季卡、补 35U 升半年卡、补 65U 升年卡。
"""
import hashlib
import re
import time
from typing import Any, Dict, Optional, Tuple
from .env_config import AppConfig, StateUpdate, is_user_vip_active
from .entitlements import verify_entitlement_token

PRICING_TIERS: Dict[str, Dict[str, Any]] = {
    "month_30d": {
        "name": "月卡 (30天)",
        "price_usdt": 15.0,
        "min_accept_usdt": 14.0,
        "days": 30,
        "cny_display": "¥108",
        "myr_display": "RM 68",
        "daily_quota": 3500,
    },
    "quarter_90d": {
        "name": "季卡 (90天·主力爆款)",
        "price_usdt": 30.0,
        "min_accept_usdt": 29.0,
        "days": 90,
        "cny_display": "¥218",
        "myr_display": "RM 135",
        "daily_quota": 4000,
    },
    "half_year_180d": {
        "name": "半年卡 (180天·工作室首选)",
        "price_usdt": 50.0,
        "min_accept_usdt": 49.0,
        "days": 180,
        "cny_display": "¥358",
        "myr_display": "RM 225",
        "daily_quota": 5000,
    },
    "year_365d": {
        "name": "年卡 (365天·旗舰)",
        "price_usdt": 80.0,
        "min_accept_usdt": 79.0,
        "days": 365,
        "cny_display": "¥568",
        "myr_display": "RM 358",
        "daily_quota": 6000,
    },
    "lifetime_100y": {
        "name": "终身买断 (单机)",
        "price_usdt": 150.0,
        "min_accept_usdt": 149.0,
        "days": 36500,
        "is_lifetime": True,
        "validity": "单机终身",
    },
}

INVITEE_BONUS_DAYS = 2
INVITER_INSTANT_BONUS_DAYS = 3
INVITER_RECHARGE_BONUS_DAYS = 15


class PricingReferralEngine:
    """15U/30U/50U/80U 链上核销与付费会员专属邀请码 (+2天) 引擎"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @staticmethod
    def generate_invite_code(hwid: str) -> str:
        digest = hashlib.sha256(hwid.strip().upper().encode("utf-8")).hexdigest()[:6].upper()
        return f"INV-{digest}"

    def ensure_user(self, hwid: str) -> Dict[str, Any]:
        clean_hwid = (hwid or "").strip().upper()
        if not clean_hwid:
            raise ValueError("机器码 (HWID) 不能为空")
        inv_code = self.generate_invite_code(clean_hwid)
        now_ts = time.time()

        def _mutate(state: Dict[str, Any]) -> StateUpdate:
            users = state.setdefault("users", {})
            dirty = False
            if clean_hwid not in users:
                users[clean_hwid] = {
                    "hwid": clean_hwid,
                    "invite_code": inv_code,
                    "is_paid_vip": 0,
                    "total_paid_usdt": 0.0,
                    "vip_expire_at": now_ts,
                    "is_lifetime": False,
                    "invited_by_code": "",
                    "created_at": now_ts,
                }
                dirty = True
            u = users[clean_hwid]
            # 不再信任本地 HMAC/明文 is_paid_vip 字段；仅信任 Ed25519 服务端凭证或商户签名卡密。
            active_vip, paid_active = is_user_vip_active(u, clean_hwid, now_ts)
            if not active_vip and (int(u.get("is_paid_vip", 0) or 0) or bool(u.get("is_lifetime"))):
                u["is_paid_vip"] = 0
                u["is_lifetime"] = False
                u["vip_expire_at"] = min(float(u.get("vip_expire_at", now_ts) or now_ts), now_ts)
                dirty = True
            if active_vip and u.get("entitlement_token"):
                try:
                    claims = verify_entitlement_token(str(u["entitlement_token"]), clean_hwid, now_ts)
                    u["is_paid_vip"] = 1 if claims.get("is_paid_vip") is True else 0
                    u["is_lifetime"] = claims.get("is_lifetime") is True
                    u["vip_expire_at"] = float(claims.get("expires_at", 0) or 0)
                    u["total_paid_usdt"] = float(claims.get("total_paid_usdt", u.get("total_paid_usdt", 0)) or 0)
                    u["invite_code"] = str(claims.get("invite_code") or u.get("invite_code") or inv_code)
                    dirty = True
                except Exception:
                    active_vip, paid_active = False, False
            rem_days = max(0.0, (float(u.get("vip_expire_at", now_ts)) - now_ts) / 86400.0) if active_vip else 0.0
            is_lifetime = bool(paid_active and (bool(u.get("is_lifetime")) or rem_days > 3000))
            info = {
                "hwid": u.get("hwid", clean_hwid),
                "invite_code": u.get("invite_code", inv_code),
                "is_paid_vip": paid_active,
                "is_vip_active": active_vip,
                "is_trial_vip": bool(active_vip and not paid_active),
                "is_lifetime": is_lifetime,
                "total_paid_usdt": float(u.get("total_paid_usdt", 0.0) or 0.0),
                "vip_expire_at": float(u.get("vip_expire_at", now_ts) or now_ts),
                "remaining_days": round(rem_days, 2),
                "invited_by_code": str(u.get("invited_by_code", "") or ""),
            }
            return StateUpdate(info, dirty)

        result = self.config.update_state(_mutate)
        return result or {
            "hwid": clean_hwid, "invite_code": inv_code, "is_paid_vip": False,
            "is_vip_active": False, "is_trial_vip": False, "is_lifetime": False,
            "total_paid_usdt": 0.0, "vip_expire_at": now_ts, "remaining_days": 0.0,
            "invited_by_code": "",
        }

    @staticmethod
    def match_tier_by_amount(amount_usdt: float) -> Tuple[str, Dict[str, Any]]:
        """按 ±1.0 USDT 提币手续费容差匹配套餐档位"""
        for code in ("lifetime_100y", "year_365d", "half_year_180d", "quarter_90d", "month_30d"):
            tier = PRICING_TIERS[code]
            if amount_usdt >= tier["min_accept_usdt"]:
                return code, tier
        raise ValueError(
            f"实收金额 {amount_usdt} USDT 低于最低月卡容差门槛 (14.0 USDT；订阅档 15U / 30U / 50U / 80U；终身单机买断 150U)"
        )

    def redeem_trc20_order(self, hwid: str, txid: str, amount_usdt: float) -> Tuple[bool, str, Dict[str, Any]]:
        """禁止在客户端本地签发链上支付权益；必须由 Cloudflare 后端验链并签发权益凭证。"""
        return (
            False,
            "安全策略已升级：客户端不再依据本地 TXID/金额直接开通会员。请配置并连接 Cryptic 云端订单服务；服务端核验通过后会自动同步权益。",
            {},
        )

    def apply_server_entitlement(self, hwid: str, token: str) -> Tuple[bool, str, Dict[str, Any]]:
        """验证并持久化服务端签名权益凭证。"""
        clean_hwid = (hwid or "").strip().upper()
        try:
            claims = verify_entitlement_token(token, clean_hwid)
        except Exception as exc:
            return False, f"服务端权益凭证无效：{type(exc).__name__}: {exc}", {}

        def _mutate(state: Dict[str, Any]) -> StateUpdate:
            users = state.setdefault("users", {})
            user = users.setdefault(clean_hwid, {
                "hwid": clean_hwid, "invite_code": self.generate_invite_code(clean_hwid),
                "is_paid_vip": 0, "total_paid_usdt": 0.0, "vip_expire_at": 0.0,
                "is_lifetime": False, "invited_by_code": "", "created_at": time.time(),
            })
            user["entitlement_token"] = token
            user["is_paid_vip"] = 1 if claims.get("is_paid_vip") is True else 0
            user["is_lifetime"] = claims.get("is_lifetime") is True
            user["vip_expire_at"] = float(claims.get("expires_at", 0) or 0)
            user["total_paid_usdt"] = float(claims.get("total_paid_usdt", 0) or 0)
            user["invite_code"] = str(claims.get("invite_code") or user.get("invite_code") or self.generate_invite_code(clean_hwid))
            user["invited_by_code"] = str(claims.get("invited_by_code") or user.get("invited_by_code") or "")
            return StateUpdate(True, True)

        try:
            self.config.update_state(_mutate)
        except Exception as exc:
            return False, f"本地权益写入失败：{type(exc).__name__}: {exc}", {}
        return True, "云端会员权益已安全同步", self.ensure_user(clean_hwid)

    def apply_referral_code(self, invitee_hwid: str, inviter_code: str) -> Tuple[bool, str, Dict[str, Any]]:
        """邀请码奖励必须由共享后端事务完成，客户端本地邀请码不再发放权益。"""
        info = self.ensure_user((invitee_hwid or "").strip().upper())
        return False, "邀请码需要通过 Cryptic 云端会员服务验证；当前未连接服务端，未发放任何奖励。", info
