#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ctrl + * + * + * (1~3 键自由按键弦) 录制与触发状态机引擎
支持：
1. 单键、双键弦、三键弦（如 Ctrl+Q、Ctrl+K+W、Ctrl+A+S+D），最大弦长 MAX_CHORD_KEYS = 3
2. 系统级危险热键黑名单拦截（禁止单独覆盖 Ctrl+C / V / X / Z / A / S）
3. DirectToWall（直接上翻译墙）与 ReservedSlot1 ~ ReservedSlot5 五大预留槽位动态改绑与持久化
"""
import time
from typing import Callable, Dict, List, Optional, Tuple
from .env_config import AppConfig

PROTECTED_SINGLE_CTRL_KEYS = {"C", "V", "X", "Z", "A", "S"}
MAX_CHORD_KEYS = 3
CHORD_WINDOW_SEC = 0.45


class ChordHotkeyEngine:
    """支持 Ctrl/Alt/Shift + 1~3 个普通键的自由按键弦引擎"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.callbacks: Dict[str, Callable[[str, str], None]] = {}
        self._active_modifier: Optional[str] = None
        self._chord_buffer: List[str] = []
        self._last_key_ts: float = 0.0

    def register_callback(self, action_id: str, callback: Callable[[str, str], None]) -> None:
        self.callbacks[action_id] = callback

    @staticmethod
    def normalize_key(key_str: str) -> str:
        clean = key_str.strip().upper()
        if clean.startswith("KEY_"):
            clean = clean[4:]
        return clean

    @classmethod
    def format_chord(cls, modifier: str, keys: List[str]) -> str:
        norm_keys = [cls.normalize_key(k) for k in keys if k.strip()]
        return f"{modifier} + " + " + ".join(norm_keys)

    def validate_and_bind(
        self,
        action_id: str,
        modifier: str,
        keys: List[str],
        desc: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """校验并保存 1~3 键组合快捷键，拦截系统保留热键与同槽位冲突"""
        mod = modifier.strip().capitalize()
        if mod not in ("Ctrl", "Alt", "Shift"):
            return False, f"修饰键无效（仅支持 Ctrl / Alt / Shift，当前为 {modifier}）"

        clean_keys = [self.normalize_key(k) for k in keys if k and k.strip()]
        # 双击 Ctrl 特例：修饰键 Ctrl 单独成键（出厂默认 DoubleCtrlTranslate 的存储形态为 ["Ctrl"]）
        is_double_ctrl = mod == "Ctrl" and clean_keys == ["CTRL"]
        if is_double_ctrl:
            clean_keys = ["Ctrl"]
        if not (1 <= len(clean_keys) <= MAX_CHORD_KEYS):
            return False, f"按键弦长度必须为 1~{MAX_CHORD_KEYS} 个键（当前传入 {len(clean_keys)} 个键）"

        if not is_double_ctrl:
            for k in clean_keys:
                if not k.isalnum() and k not in ("~", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12"):
                    return False, f"非法键值 '{k}'，仅支持字母、数字或功能键"

        # 拦截单独覆盖系统 Ctrl+C/V/X/Z/A/S（双击 Ctrl 特例不受影响）
        if not is_double_ctrl and mod == "Ctrl" and len(clean_keys) == 1 and clean_keys[0] in PROTECTED_SINGLE_CTRL_KEYS:
            return (
                False,
                f"禁止单独绑定 Ctrl + {clean_keys[0]}（系统核心复制/粘贴/撤销保护），请增加第 2~3 个键组成按键弦（如 Ctrl + {clean_keys[0]} + 1）",
            )

        # 检查是否与其他动作槽位完全重名（两侧都按 normalize_key 归一后比较，
        # 避免存储形态 ["Ctrl"] 与归一形态 ["CTRL"] 之类的差异漏判冲突）
        new_norm = [self.normalize_key(k) for k in clean_keys]
        hotkeys = self.config.settings.get("hotkeys", {})
        for other_id, info in hotkeys.items():
            if other_id == action_id:
                continue
            other_norm = [self.normalize_key(x) for x in (info.get("keys") or [])]
            if info.get("modifier") == mod and other_norm == new_norm:
                return False, f"快捷键冲突：{self.format_chord(mod, clean_keys)} 已被动作 [{other_id}] 占用"

        old_desc = hotkeys.get(action_id, {}).get("desc", "自定义快捷键槽位")
        hotkeys[action_id] = {
            "modifier": mod,
            "keys": clean_keys,
            "desc": desc or old_desc,
        }
        self.config.settings["hotkeys"] = hotkeys
        self.config.save_settings()
        return True, f"成功绑定 [{action_id}] -> {self.format_chord(mod, clean_keys)}"

    def simulate_chord_press(self, modifier: str, keys: List[str]) -> Tuple[bool, str, Optional[str]]:
        """
        在客户端或自动化测试中触发 Ctrl + * + * + * 按键弦，
        返回 (是否命中, 触发日志, 命中的 action_id)
        """
        mod = modifier.strip().capitalize()
        clean_keys = [self.normalize_key(k) for k in keys if k and k.strip()]
        if not clean_keys or len(clean_keys) > MAX_CHORD_KEYS:
            return False, f"未命中：按键序列长度({len(clean_keys)})超出 1~{MAX_CHORD_KEYS} 范围", None

        hotkeys = self.config.settings.get("hotkeys", {})
        for action_id, info in hotkeys.items():
            if info.get("modifier") == mod and [self.normalize_key(x) for x in info.get("keys", [])] == clean_keys:
                chord_str = self.format_chord(mod, clean_keys)
                cb = self.callbacks.get(action_id)
                if cb:
                    cb(action_id, chord_str)
                return True, f"成功触发快捷键 [{action_id}] ({chord_str})", action_id

        return False, f"未找到绑定了 {self.format_chord(mod, clean_keys)} 的动作槽位", None
