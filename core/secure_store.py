#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small secret store: Windows DPAPI; restrictive-permission fallback for development.

V1.2.4 稳定性修复（审计 C5）：
1. 读取失败（DPAPI 解密失败 / 文件损坏 / JSON 非法）不再让程序崩在启动路径上：
   把损坏文件隔离成 ``secrets.bin.corrupt-<时间戳>``，本次返回默认值，并记录一条
   ``corruption_events``（UI 可据此提示「凭据库已重建，请重新填写 API Key」）。
2. 写入时若旧库读不出来，先隔离旧文件再重建，绝不 ``raise`` 把商业功能永久锁死。
3. 所有写盘沿用「临时文件 + fsync + 原子替换」，并保留最近一份 ``.bak``，
   万一新库写坏还能回滚。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Dict, List, Optional


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data: bytes):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _dpapi_protect(data: bytes) -> bytes:
    in_blob, keep = _blob(data)
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "Cryptic", None, None, None, 0x1, ctypes.byref(out_blob)):
        raise OSError("Windows DPAPI 加密失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    in_blob, keep = _blob(data)
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)):
        raise OSError("Windows DPAPI 解密失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class SecretStore:
    _lock = threading.RLock()

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "secrets.bin"
        self.backup_path = self.data_dir / "secrets.bin.bak"
        # 损坏/重建事件（供界面提示，不阻断启动）
        self.corruption_events: List[str] = []
        self.last_error: str = ""
        self._cache: Optional[Dict[str, str]] = None

    # ---------- 内部 ----------
    def _note_corruption(self, reason: str, isolate: bool = True) -> Optional[Path]:
        """把读不出来的凭据库隔离掉（绝不原地覆盖，便于人工找回）"""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target: Optional[Path] = None
        if isolate and self.path.exists():
            try:
                target = self.path.with_name(f"secrets.bin.corrupt-{stamp}")
                os.replace(self.path, target)
            except OSError:
                target = None
        msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')} 凭据库不可用（{reason}）"
        if target is not None:
            msg += f"，已隔离为 {target.name} 并重建"
        self.corruption_events.append(msg)
        self.last_error = reason
        return target

    def _read_payload(self, path: Path) -> Dict[str, str]:
        """读取并解密一个凭据文件；任何异常都抛给调用方决定是否隔离。"""
        raw = path.read_bytes()
        if sys.platform == "win32":
            raw = _dpapi_unprotect(raw)
        else:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("凭据库结构非法（非 JSON 对象）")
        return {str(k): v for k, v in data.items() if isinstance(v, str)}

    def _write_payload(self, data: Dict[str, str]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if sys.platform == "win32":
            payload = _dpapi_protect(payload)
        # 保留上一份可用副本
        if self.path.exists():
            backup_tmp = ""
            try:
                backup_fd, backup_tmp = tempfile.mkstemp(
                    prefix=".secrets-backup-", suffix=".tmp", dir=str(self.data_dir)
                )
                with os.fdopen(backup_fd, "wb") as backup_file:
                    backup_file.write(self.path.read_bytes())
                    backup_file.flush()
                    os.fsync(backup_file.fileno())
                os.replace(backup_tmp, self.backup_path)
                backup_tmp = ""
                if sys.platform != "win32":
                    os.chmod(self.backup_path, 0o600)
            except OSError:
                pass
            finally:
                if backup_tmp:
                    try:
                        os.unlink(backup_tmp)
                    except FileNotFoundError:
                        pass
        fd, tmp = tempfile.mkstemp(prefix=".secrets-", suffix=".tmp", dir=str(self.data_dir))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            if sys.platform != "win32":
                os.chmod(self.path, 0o600)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def _load_all(self, *, isolate_on_error: bool) -> Dict[str, str]:
        """读取整库（进程内缓存）：主库坏了先试 .bak，再决定隔离重建。"""
        if self._cache is not None:
            return self._cache
        if not self.path.exists():
            self._cache = {}
            return self._cache
        try:
            self._cache = self._read_payload(self.path)
            return self._cache
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
        # 主库坏：先尝试备份
        if self.backup_path.exists():
            try:
                data = self._read_payload(self.backup_path)
                self._note_corruption(f"{reason}（已从备份恢复）", isolate=True)
                try:
                    self._write_payload(data)
                except Exception:
                    pass
                self._cache = data
                return data
            except Exception:
                pass
        self._note_corruption(reason, isolate=isolate_on_error)
        self._cache = {}
        return self._cache

    # ---------- 对外 ----------
    @property
    def healthy(self) -> bool:
        return not self.corruption_events

    def get(self, key: str, default: str = "") -> str:
        with self._lock:
            data = self._load_all(isolate_on_error=True)
            value = data.get(key, default)
            return value if isinstance(value, str) else default

    def set(self, key: str, value: str) -> None:
        with self._lock:
            data = dict(self._load_all(isolate_on_error=True))
            data[key] = value
            self._write_payload(data)
            self._cache = data

    def delete(self, key: str) -> None:
        with self._lock:
            data = dict(self._load_all(isolate_on_error=True))
            data.pop(key, None)
            self._write_payload(data)
            self._cache = data

    def delete_many(self, keys: List[str]) -> None:
        """Remove multiple entries with one atomic write when any value exists."""
        with self._lock:
            data = dict(self._load_all(isolate_on_error=True))
            changed = False
            for key in keys:
                if key in data:
                    data.pop(key)
                    changed = True
            if changed:
                self._write_payload(data)
                self._cache = data

    def get_many(self, keys: List[str]) -> Dict[str, str]:
        with self._lock:
            data = self._load_all(isolate_on_error=True)
            return {k: data.get(k, "") for k in keys}

    def reset(self) -> None:
        """手动重建凭据库（保留一份隔离副本）"""
        with self._lock:
            self._note_corruption("用户在设置中手动重置", isolate=True)
            self._write_payload({})
            self._cache = {}
