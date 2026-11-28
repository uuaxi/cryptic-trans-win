#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cryptic 翻译助手 V1.2.2 · 商户端离线发卡与密钥轮换工具（严禁随客户端分发 private.key）
用法：
  1. 生成全新商业密钥对（轮换泄露旧密钥）：
     python issue_card.py --gen-keypair
  2. 为指定客户机器码签发授权卡密（支持 30d/90d/180d/365d/lifetime 或指定 YYYYMMDD）：
     python issue_card.py --private-key-pem C:\\Secure\\Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem --hwid CPTC-1234-5678-90AB --days 365
     python issue_card.py --private-key-pem C:\\Secure\\Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem --hwid CPTC-1234-5678-90AB --lifetime --format b64
"""
import argparse
import base64
import datetime
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption, load_pem_private_key
import os

HERE = Path(__file__).resolve().parent
PRIV_FILE = HERE / "private.key"
PUB_FILE = HERE / "public.key"
# This allow-list must stay synchronized with core/license_client.py.
CLIENT_ACCEPTED_PUBLIC_KEYS = {
    "941498abf847bf4a889ee53dc4ff3c7b82ef57426741123080fdaf5220d2fc6b",
    "3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29",
    "9898f97dbfaa2638d1ac431af0c70bcba6fe226a7d9b9adc2b269af3568dc4bc",
    "0e7d9909d1d2c79961275055bb80abf93502cc71d27457f8647b5539aa559d50",
}


def generate_keypair() -> tuple[str, str]:
    priv = ed25519.Ed25519PrivateKey.generate()
    priv_hex = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()).hex()
    pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    PRIV_FILE.write_text(priv_hex + "\n", encoding="utf-8")
    try:
        os.chmod(PRIV_FILE, 0o600)
    except OSError:
        pass
    PUB_FILE.write_text(pub_hex + "\n", encoding="utf-8")
    print(f"[✔] 已生成新 Ed25519 密钥对：")
    print(f"    私钥文件（绝密，严禁发给客户）: {PRIV_FILE}")
    print(f"    公钥 HEX（填入 core/license_client.py 的 ED25519_PUBLIC_KEY_HEX）:\n    {pub_hex}")
    return priv_hex, pub_hex


def sign_card(priv_hex: str, hwid: str, expiry: str, fmt: str = "hex") -> str:
    mc = hwid.strip().upper()
    exp = expiry.strip()
    priv = ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv_hex.strip()))
    payload = f"CPTC|{mc}|{exp}".encode("utf-8")
    sig = priv.sign(payload)
    if fmt == "b64":
        sig_str = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    else:
        sig_str = sig.hex().upper()
    return f"CPTC-{exp}-{sig_str}"


def main() -> None:
    ap = argparse.ArgumentParser(description="Cryptic 商户发卡与密钥轮换工具")
    ap.add_argument("--gen-keypair", action="store_true", help="生成全新 Ed25519 公私钥对")
    ap.add_argument("--hwid", type=str, default="", help="客户机器码 (如 CPTC-XXXX-XXXX-XXXX)")
    ap.add_argument("--days", type=int, default=30, help="开通天数 (默认 30)")
    ap.add_argument("--lifetime", action="store_true", help="签发终身买断卡 (99991231)")
    ap.add_argument("--format", choices=["hex", "b64"], default="hex", help="签名编码格式 (hex 或 b64)")
    ap.add_argument("--private-key-pem", type=Path, default=None, help="管理员 Ed25519 PKCS#8 PEM 私钥（必填；须与客户端固定公钥对应）")
    args = ap.parse_args()

    if args.gen_keypair:
        generate_keypair()
        return

    if not args.hwid:
        ap.error("请通过 --hwid 传入客户机器码，或使用 --gen-keypair 生成新密钥对")
    if not args.private_key_pem:
        ap.error("商业发行必须显式指定 --private-key-pem；禁止自动生成不匹配客户端的发卡密钥")
    if not args.private_key_pem.is_file():
        ap.error("指定的 PEM 私钥文件不存在")
    if not args.hwid.strip() or len(args.hwid.strip()) > 64:
        ap.error("HWID 格式非法")
    try:
        key_obj = load_pem_private_key(args.private_key_pem.read_bytes(), password=None)
    except Exception as exc:
        ap.error(f"无法读取 PEM 私钥：{type(exc).__name__}")
    if not isinstance(key_obj, ed25519.Ed25519PrivateKey):
        ap.error("指定的 PEM 文件不是 Ed25519 私钥")
    priv_hex = key_obj.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()).hex()
    pub_hex = key_obj.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    if pub_hex not in CLIENT_ACCEPTED_PUBLIC_KEYS:
        ap.error("该私钥对应的公钥未被当前客户端信任；请先完成客户端公钥轮换并发布新版本")
    if not args.lifetime and not (1 <= args.days <= 36500):
        ap.error("卡密有效天数必须在 1 至 36500 天之间")
    if not __import__("re").fullmatch(r"[A-Z0-9-]{8,64}", args.hwid.strip().upper()):
        ap.error("HWID 格式非法")
    print(f"使用管理员 PEM 密钥；对应公钥 HEX：{pub_hex}")
    if args.lifetime:
        expiry = "99991231"
    else:
        expiry = (datetime.date.today() + datetime.timedelta(days=max(1, args.days))).strftime("%Y%m%d")

    card = sign_card(priv_hex, args.hwid, expiry, fmt=args.format)
    print(f"机器码 (HWID) : {args.hwid.strip().upper()}")
    print(f"到期日 (EXP)  : {expiry}")
    print(f"签发卡密      : {card}")


if __name__ == "__main__":
    main()
