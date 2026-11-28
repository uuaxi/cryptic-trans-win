#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实硬件指纹采集（一机一码 · 与授权台 CPTC-XXXX-XXXX-XXXX 格式对齐）
采集源（Windows 注册表 + 卷序列号，零第三方依赖，失败逐级降级）：
  1. HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid        （重装系统才变）
  2. HKLM\\HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0     （CPU Identifier）
  3. HKLM\\HARDWARE\\DESCRIPTION\\System\\BIOS                    （主板厂商+型号）
  4. 系统盘卷序列号 GetVolumeInformationW                          （换系统盘才变）
输出：SHA256(组合)[:12] 大写 → CPTC-XXXX-XXXX-XXXX
稳定性铁律：首次生成后持久化到 app_settings.json 的 hwid 字段；
此后永远读持久化值，硬件查询接口漂移（权限/注册表变动）不会导致掉码。
"""
import hashlib
import platform
import uuid
from typing import Optional

LEGACY_PLACEHOLDER_HWIDS = {
    "HWID-MY-PENANG-8848ABCDEF",  # V1.0 早期占位默认值：检测到即迁移为真实指纹
}


def _read_reg(root: int, path: str, name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            v, _t = winreg.QueryValueEx(k, name)
            return str(v).strip()
    except Exception:
        return ""


def _volume_serial() -> str:
    try:
        import ctypes
        import string

        buf = ctypes.create_unicode_buffer(26)
        sn = ctypes.c_ulong(0)
        fsm = ctypes.create_unicode_buffer(26)
        cmax = ctypes.c_ulong(0)
        cflags = ctypes.c_ulong(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p("C:\\"), buf, 26, ctypes.byref(sn), ctypes.byref(cmax),
            ctypes.byref(cflags), fsm, 26,
        )
        if ok:
            return format(sn.value, "08X")
    except Exception:
        pass
    return ""


def _collect_fingerprint_material() -> str:
    parts: list[str] = []
    if platform.system() == "Windows":
        parts.append(_read_reg(0x80000002, r"SOFTWARE\Microsoft\Cryptography", "MachineGuid"))
        parts.append(_read_reg(0x80000002, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "Identifier"))
        parts.append(_read_reg(0x80000002, r"HARDWARE\DESCRIPTION\System\BIOS", "SystemManufacturer"))
        parts.append(_read_reg(0x80000002, r"HARDWARE\DESCRIPTION\System\BIOS", "SystemProductName"))
        parts.append(_volume_serial())
    parts = [p for p in parts if p]
    if not parts:
        # 跨平台/极简环境兜底：MAC + 机器名（仍满足"重装不掉"的基本盘）
        parts = [hex(uuid.getnode()), platform.node(), platform.machine()]
    return "|".join(parts)


def format_hwid(raw12: str) -> str:
    h = raw12.upper().zfill(12)
    return f"CPTC-{h[0:4]}-{h[4:8]}-{h[8:12]}"


def generate_hwid() -> str:
    digest = hashlib.sha256(_collect_fingerprint_material().encode("utf-8")).hexdigest()[:12]
    return format_hwid(digest)


def ensure_hwid(settings: dict, *, save_hook=None) -> str:
    """
    读持久化 hwid；为空 / 旧占位值时生成真实指纹并（可选经 save_hook）落盘。
    返回归一化大写机器码（state/users 的键统一用它）。
    """
    cur = str(settings.get("hwid", "") or "").strip().upper()
    if cur and cur not in LEGACY_PLACEHOLDER_HWIDS:
        return cur
    new_hwid = generate_hwid()
    settings["hwid"] = new_hwid
    if callable(save_hook):
        try:
            save_hook()
        except Exception:
            pass
    return new_hwid
