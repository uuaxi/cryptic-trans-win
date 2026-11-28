#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
客户端卡密（CPTC 商业授权码）本地非对称验签与激活（V1.2.4 商业加固版）
安全架构：
1. 采用 Ed25519 非对称公钥密码体系：
   - 发卡端（商户端）持有 Ed25519 私钥独家签署卡密
   - 客户端仅内嵌 Ed25519 公钥（只读验签），彻底杜绝离线伪造攻击
2. 签名载荷：f"CPTC|{machine_code}|{expiry}"
3. 卡密格式：CPTC-YYYYMMDD-<128位HEX或86位BASE64URL签名>
4. 激活时保存原始签名卡密；会员权益每次按 Ed25519 公钥验证。

V1.2.4 安全修复（对应审计 C1 / C8）：
- C1：信任池剔除「由公开可知种子推导出的公钥」（例如 32 字节全零种子对应的
 3b6a27bc…da29）。任何人用该公开种子即可离线签出任意 HWID 的终身卡密，属信任根泄漏。
  现在加载信任池时逐个做「公开种子回归检测」，命中即剔除并记录告警；同时把已知的
  泄漏公钥写进硬黑名单，双保险。
- C8：防重放 ID 不再对「签名原文」做哈希（同一签名换 HEX / BASE64URL / 大小写 = 新 ID，
  可无限重复核销）。改为对「解码后的 64 字节签名 + hwid + 到期日」做哈希，编码形式全部归一；
  同时保留旧版 ID 校验，老卡重复提交依旧拦截（幂等迁移）。
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import time
from typing import Iterable, List, Optional, Tuple

try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False

LIFETIME_EXPIRY = "99991231"

# 官方只读非对称公钥池（固定信任根；保留旧版有效卡密公钥兼容）
ED25519_PUBLIC_KEY_HEX = "941498abf847bf4a889ee53dc4ff3c7b82ef57426741123080fdaf5220d2fc6b"
# Dedicated production entitlement/card signing public key. Private key is never shipped in client sources.
ED25519_PRODUCTION_PUBLIC_KEY_HEX = "9898f97dbfaa2638d1ac431af0c70bcba6fe226a7d9b9adc2b269af3568dc4bc"
# New offline-card key is independent from the cloud entitlement-signing key.
ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX = "0e7d9909d1d2c79961275055bb80abf93502cc71d27457f8647b5539aa559d50"

# ⚠️ 已泄漏公钥硬黑名单：该值等于「32 字节全零种子」的 Ed25519 公钥，属公开常量，
# 任何人都能离线伪造卡密。永久禁止进入信任池（V1.2.4 / 审计 C1）。
REVOKED_PUBLIC_KEY_HEX = frozenset({
    "3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29",  # 全零种子
    "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c",  # 全 0x01 种子
    "03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8",  # 0..31 序列种子
    "76a1592044a6e4f511265bca73a604d90b0529d1df602be30a19a9257660d1f5",  # 全 0xFF 种子
})

# 公开可知的种子（32 字节）→ 用于回归检测：任何公钥若等于这些种子的导出公钥，
# 说明其私钥公开可得，绝不可作为信任根。
_PUBLIC_SEEDS: Tuple[bytes, ...] = (
    bytes(32),                                   # 全零
    bytes([1]) * 32,                             # 全 1
    bytes(range(32)),                            # 0..31
    bytes([0xFF]) * 32,                          # 全 0xFF
    hashlib.sha256(b"cryptic").digest(),          # 常见「示例种子」套路
    hashlib.sha256(b"test").digest(),
    hashlib.sha256(b"seed").digest(),
    hashlib.sha256(b"demo").digest(),
)


def _derive_public_hex(seed: bytes) -> str:
    """由 32 字节种子导出公钥 HEX（仅用于检测公开种子，绝不用于签名）"""
    if not HAS_CRYPTOGRAPHY:
        return ""
    try:
        return ed25519.Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw().hex()
    except Exception:
        return ""


_COMPROMISED_PUBKEYS: Optional[frozenset] = None


def compromised_public_keys() -> frozenset:
    """公开种子可推导出的全部公钥（懒计算 + 缓存）"""
    global _COMPROMISED_PUBKEYS
    if _COMPROMISED_PUBKEYS is None:
        keys = {k for k in (_derive_public_hex(s) for s in _PUBLIC_SEEDS) if k}
        _COMPROMISED_PUBKEYS = frozenset(keys | set(REVOKED_PUBLIC_KEY_HEX))
    return _COMPROMISED_PUBKEYS


TRUST_POOL_WARNINGS: List[str] = []


def _candidate_pubkeys() -> List[str]:
    """构建信任池：去重 → 剔除硬黑名单 → 剔除公开种子可推导公钥（信任根自检）。

    不信任任何环境变量作为新信任锚：能改环境的人同样能自签卡密。
    """
    TRUST_POOL_WARNINGS.clear()
    bad = compromised_public_keys()
    keys: List[str] = []
    for k in (
        ED25519_PUBLIC_KEY_HEX,
        ED25519_PRODUCTION_PUBLIC_KEY_HEX,
        ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX,
    ):
        clean = (k or "").strip().lower()
        if not clean or clean in keys:
            continue
        if clean in bad:
            TRUST_POOL_WARNINGS.append(f"已拒绝公开种子可推导的授权公钥：{clean[:16]}…（信任根已失效，请更换发卡密钥）")
            continue
        keys.append(clean)
    return keys


def trust_pool_self_check() -> Tuple[bool, str]:
    """启动自检：返回 (是否健康, 说明)。健康 = 至少一个可信根且无泄漏公钥进入信任池。"""
    keys = _candidate_pubkeys()
    if not keys:
        return False, "授权信任池为空：所有公钥均被判定为公开种子可推导，已拒绝加载"
    if TRUST_POOL_WARNINGS:
        return False, TRUST_POOL_WARNINGS[0]
    return True, f"授权信任池自检通过（{len(keys)} 个可信根）"


def _decode_signature(sig_raw: str) -> Optional[bytes]:
    """把卡密里的签名段解码成 64 字节：HEX（大小写不敏感）/ BASE64URL / BASE64 全兼容。"""
    raw = (sig_raw or "").strip()
    if not raw:
        return None
    if len(raw) == 128:
        try:
            out = bytes.fromhex(raw)
            return out if len(out) == 64 else None
        except ValueError:
            return None
    if 80 <= len(raw) <= 92:
        padded = raw + "=" * ((4 - len(raw) % 4) % 4)
        for decoder in (base64.urlsafe_b64decode, base64.b64decode):
            try:
                out = decoder(padded.encode("ascii"))
                if len(out) == 64:
                    return out
            except Exception:
                continue
    return None


def _parse_license_key(license_key: str) -> Tuple[Optional[str], Optional[bytes]]:
    """解析卡密为 (到期日, 签名原始字节)；格式非法返回 (None, None)。"""
    raw_key = (license_key or "").strip()
    parts = raw_key.split("-", 2)
    if len(parts) != 3 or parts[0].strip().upper() != "CPTC":
        return None, None
    expiry = parts[1].strip()
    if len(expiry) != 8 or not expiry.isdigit():
        return None, None
    return expiry, _decode_signature(parts[2])


def verify_license_key(license_key: str, machine_code: str) -> Tuple[bool, str, str]:
    """
    校验商业授权码：
    返回: (ok, 消息, 到期日YYYYMMDD)
    """
    raw_key = (license_key or "").strip()
    mc = (machine_code or "").strip().upper()
    parts = raw_key.split("-", 2)
    if len(parts) != 3 or parts[0].strip().upper() != "CPTC":
        return False, "激活码格式错误（标准格式：CPTC-YYYYMMDD-签名）", ""
    expiry = parts[1].strip()
    sig_raw = parts[2].strip()
    if len(expiry) != 8 or not expiry.isdigit():
        return False, "激活码到期日格式错误（应为8位数字日期）", ""

    payload = f"CPTC|{mc}|{expiry}".encode("utf-8")
    verified = False

    if HAS_CRYPTOGRAPHY:
        sig_bytes = _decode_signature(sig_raw)
        if sig_bytes is not None:
            for pub_hex in _candidate_pubkeys():
                try:
                    pub_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
                    pub_key.verify(sig_bytes, payload)
                    verified = True
                    break
                except Exception:
                    continue

    if not verified:
        return False, "激活码签名无效或与本机机器码不匹配", ""

    if expiry != LIFETIME_EXPIRY:
        try:
            exp_date = datetime.datetime.strptime(expiry, "%Y%m%d").date()
        except ValueError:
            return False, "激活码到期日非法", ""
        if datetime.date.today() > exp_date:
            return False, f"该激活码已于 {exp_date.isoformat()} 到期", ""

    return True, "验证通过", expiry


def _expiry_to_days(expiry: str) -> int:
    if expiry == LIFETIME_EXPIRY:
        return 36500  # 终身按 100 年入库
    exp_date = datetime.datetime.strptime(expiry, "%Y%m%d").date()
    return max(1, (exp_date - datetime.date.today()).days)


def card_identifiers(license_key: str, expiry: str, machine_code: str, sig_bytes: Optional[bytes]) -> List[str]:
    """同一张卡的所有历史/现行 ID（用于一码一次判定）。

    现行 ID 基于「解码后的签名 + 机器码 + 到期日」，因此 HEX / BASE64URL / 大小写
    三种写法得到同一个 ID（修复审计 C8 的编码重放）。
    同时返回 V1.2.3 及更早版本的两种旧 ID，保证历史核销记录仍然拦得住（幂等迁移）。
    """
    ids: List[str] = []
    mc = (machine_code or "").strip().upper()
    if sig_bytes:
        canonical = hashlib.sha256(b"CPTCv2|" + sig_bytes + b"|" + mc.encode("utf-8") + b"|" + expiry.encode("ascii")).hexdigest()[:32]
        ids.append(f"card:{canonical}")
    # 旧版 ID（仅用于兼容历史核销记录）
    raw_sig = (license_key or "").strip().split("-", 2)[-1].strip()
    legacy_norm = f"CPTC-{expiry}-{raw_sig}"
    ids.append(f"card:{hashlib.sha256(legacy_norm.encode('utf-8')).hexdigest()[:32]}")
    ids.append(f"card:{(license_key or '').strip().upper()}")
    # 旧 ID 的另两种编码变体，防止「换编码绕旧账本」在迁移窗口期漏网
    if sig_bytes:
        for variant in (sig_bytes.hex().upper(), sig_bytes.hex().lower(),
                        base64.urlsafe_b64encode(sig_bytes).decode("ascii").rstrip("=")):
            ids.append(f"card:{hashlib.sha256(f'CPTC-{expiry}-{variant}'.encode('utf-8')).hexdigest()[:32]}")
    seen: List[str] = []
    for i in ids:
        if i not in seen:
            seen.append(i)
    return seen


def activate_with_key(config, license_key: str) -> Tuple[bool, str]:
    """
    卡密激活全流程：验签 → 防重放 → 写入 users[mc]（含防篡改收据 vip_receipt）与 orders[key]。
    """
    from .env_config import StateUpdate

    mc = str(config.settings.get("hwid", "")).strip().upper()
    if not mc:
        return False, "本机机器码尚未生成，请重启程序后重试"
    ok, msg, expiry = verify_license_key(license_key, mc)
    if not ok:
        return False, msg

    expiry_parsed, sig_bytes = _parse_license_key(license_key)
    if expiry_parsed is None or sig_bytes is None:
        return False, "激活码签名格式无法解析"
    ids = card_identifiers(license_key, expiry, mc, sig_bytes)
    card_id = ids[0]

    days = _expiry_to_days(expiry)
    is_life = (expiry == LIFETIME_EXPIRY)

    def activate_in_state(state):
        orders = state.setdefault("orders", {})
        if any(identifier in orders for identifier in ids):
            return StateUpdate((False, "该激活码已在本机核销过（一码一次）"), False)

        users = state.setdefault("users", {})
        now = time.time()
        user = users.setdefault(mc, {
            "hwid": mc, "invite_code": "", "is_paid_vip": 0,
            "total_paid_usdt": 0.0, "vip_expire_at": now, "is_lifetime": False,
            "invited_by_code": "", "created_at": now,
        })
        if not user.get("invite_code"):
            user["invite_code"] = "INV-" + hashlib.sha256(mc.encode("utf-8")).hexdigest()[:6].upper()
        user["is_paid_vip"] = 1
        user["is_lifetime"] = bool(user.get("is_lifetime", False) or is_life)
        current_expiry = float(user.get("vip_expire_at", now) or now)
        # 终身卡不再叠加天数（避免「终身 + 终身」把时间戳推到溢出区间）
        user["vip_expire_at"] = (
            current_expiry if is_life and user["is_lifetime"]
            else max(now, current_expiry) + days * 86400.0
        )
        user["license_key"] = f"CPTC-{expiry}-{sig_bytes.hex().upper()}"
        orders[card_id] = {
            "txid": card_id, "hwid": mc, "plan_code": f"card_{expiry}",
            "amount_usdt": 0.0, "days_granted": days, "created_at": now,
        }
        return StateUpdate(
            (True, f"激活成功：已开通至 {'终身有效' if is_life else expiry}（+{days} 天），VIP 容量与权益已生效"),
            True,
        )

    return config.update_state(activate_in_state)
