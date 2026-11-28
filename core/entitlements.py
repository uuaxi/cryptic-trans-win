#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cryptic server-issued entitlement verification (Ed25519, public-key only)."""
from __future__ import annotations

import base64
import json
import time
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# Public key is safe to ship. Matching private key is held outside the client
# package and configured only as a Cloudflare Worker secret.
ENTITLEMENT_PUBLIC_KEY_HEX = "9898f97dbfaa2638d1ac431af0c70bcba6fe226a7d9b9adc2b269af3568dc4bc"


def _b64u_decode(value: str) -> bytes:
    value = value.strip()
    return base64.urlsafe_b64decode(value + "=" * ((4 - len(value) % 4) % 4))


def verify_entitlement_token(token: str, expected_hwid: str = "", now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Verify canonical base64url(payload).base64url(signature) token; raise ValueError on failure."""
    if not isinstance(token, str) or len(token) > 8192 or token.count(".") != 1:
        raise ValueError("权益凭证格式非法")
    payload_part, signature_part = token.split(".", 1)
    payload_bytes = _b64u_decode(payload_part)
    signature = _b64u_decode(signature_part)
    if len(signature) != 64:
        raise ValueError("权益凭证签名长度非法")
    public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(ENTITLEMENT_PUBLIC_KEY_HEX))
    public_key.verify(signature, payload_bytes)
    payload = json.loads(payload_bytes.decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("iss") != "cryptic-license-service" or payload.get("v") != 1:
        raise ValueError("权益凭证签发方或版本不受信任")
    actual_hwid = str(payload.get("hwid", "")).strip().upper()
    if not actual_hwid or (expected_hwid and actual_hwid != expected_hwid.strip().upper()):
        raise ValueError("权益凭证与本机机器码不匹配")
    now = time.time() if now_ts is None else float(now_ts)
    token_exp = float(payload.get("token_exp", 0) or 0)
    entitlement_exp = float(payload.get("expires_at", 0) or 0)
    lifetime = payload.get("is_lifetime") is True
    if token_exp <= now:
        raise ValueError("云端权益凭证已过期，需要联网刷新")
    if not lifetime and entitlement_exp <= now:
        raise ValueError("会员权益已到期")
    if int(payload.get("iat", 0) or 0) > now + 300:
        raise ValueError("权益凭证签发时间异常")
    return payload
