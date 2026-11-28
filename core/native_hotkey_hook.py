#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windows 原生全局热键钩子（WH_KEYBOARD_LL 低级键盘钩子 + WH_MOUSE_LL 双击监听）
职责：
1. 把设置面板里录制的按键弦（Ctrl/Alt/Shift + 1~3 键）注册为真正的系统级全局热键：
   - 仅当按下的组合与已注册按键弦【前缀匹配】时才吞键，绝不干扰正常打字与系统快捷键
   - 完整命中 -> 触发回调（在安装线程即 Qt 主线程内同步执行，可直接操作界面）
2. 模块一（单次原地浸染）激活期间的全屏双击监听：屏幕任意位置双击 -> 销毁浸染层并归档（冲突场景 2）
3. LLKHF_INJECTED 注入事件自动忽略，防自触发死循环
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_LBUTTONDBLCLK = 0x0203
LLKHF_INJECTED = 0x10

VK_MODIFIERS = {0x10: "Shift", 0xA0: "Shift", 0xA1: "Shift", 0x11: "Ctrl", 0xA2: "Ctrl", 0xA3: "Ctrl", 0x12: "Alt", 0xA4: "Alt", 0xA5: "Alt"}

DOUBLE_TAP_WINDOW_SEC = 0.45


class DoubleCtrlDetector:
    """双击 Ctrl 纯状态机（零 ctypes/Qt 依赖，单测直接驱动）：
    Ctrl 快速按下并松开（按住时长与间隔均在窗口内），期间无任何其他按键事件，
    再按一次 Ctrl 即命中。任何其他键（含修饰键）的按下/松开都会打断序列；
    长按 Ctrl 不算「单击」，按住不放的自动重复 keydown 不刷新计时。"""

    def __init__(self, window_sec: float = DOUBLE_TAP_WINDOW_SEC) -> None:
        self.window_sec = float(window_sec)
        self.state = 0  # 0=空闲 1=首次按下待松开 2=首次松开待二次按下
        self._ts = 0.0

    def reset(self) -> None:
        self.state = 0
        self._ts = 0.0

    @property
    def pending(self) -> bool:
        return self.state != 0

    def on_event(self, vk: int, is_down: bool, now: float) -> bool:
        """喂入一个 LL 键盘事件（VK 码 + 方向 + 单调时钟秒），返回是否命中双击 Ctrl"""
        if VK_MODIFIERS.get(vk) == "Ctrl":
            if is_down:
                if self.state == 2 and now - self._ts <= self.window_sec:
                    # 命中双击；命中这次按下物理上仍按住，作为下一序列的起点（连击可连续触发）
                    self.state = 1
                    self._ts = now
                    return True
                if self.state != 1:  # state=1 时的重复 keydown 是按住不放，不刷新计时
                    self.state = 1
                    self._ts = now
            elif self.state == 1:
                if now - self._ts <= self.window_sec:
                    self.state = 2
                    self._ts = now
                else:
                    self.reset()  # 首次按住时长超窗不算「单击」
            return False
        if self.state:
            self.reset()  # 双击序列之间出现任何其他按键即打断
        return False


class KBDLLHOOKSTRUCT(ctypes.Structure):
    """ctypes.wintypes 在部分 Python 版本缺失该结构体，手工定义（winuser.h）"""

    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


HOOKPROC = (
    ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.POINTER(KBDLLHOOKSTRUCT)
    )
    if hasattr(ctypes, "WINFUNCTYPE")
    else None
)
MOUSEPROC = (
    ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.POINTER(MSLLHOOKSTRUCT)
    )
    if hasattr(ctypes, "WINFUNCTYPE")
    else None
)

_USER32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
if _USER32 is not None:
    _USER32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
    _USER32.CallNextHookEx.restype = ctypes.c_ssize_t


def _call_next(n_code, w_param, l_param) -> int:
    """把真实 lParam 地址透传给钩子链（绝不允许传 0 断链）"""
    lp = ctypes.cast(l_param, ctypes.c_void_p).value or 0
    return _USER32.CallNextHookEx(None, n_code, w_param, lp)


# ---------- 前缀键回放（审计 C3）：被我们吞掉、但最终没命中任何键弦的按键，
# 必须原样补发回前台窗口，否则用户会「按了 Ctrl+K 什么都没发生」。 ----------

class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("padding", ctypes.c_byte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


KEYEVENTF_KEYUP = 0x0002
_INPUT_KEYBOARD = 1

_NAME_TO_VK = {}
for _c in range(ord("A"), ord("Z") + 1):
    _NAME_TO_VK[chr(_c)] = _c
for _d in range(ord("0"), ord("9") + 1):
    _NAME_TO_VK[chr(_d)] = _d
for _i in range(1, 13):
    _NAME_TO_VK[f"F{_i}"] = 0x6F + _i
_NAME_TO_VK.update({
    ",": 0xBC, ".": 0xBE, ";": 0xBA, "/": 0xBF, "=": 0xBB, "-": 0xBD,
    "\\": 0xDC, "`": 0xC0, "[": 0xDB, "]": 0xDD,
    "PGUP": 0x21, "PGDN": 0x22, "CTRL": 0x11, "ALT": 0x12, "SHIFT": 0x10,
})
_MOD_VK = {"Ctrl": 0x11, "Alt": 0x12, "Shift": 0x10}


def _vk_for_name(name: str) -> int:
    return _NAME_TO_VK.get((name or "").strip().upper(), 0)


def _send_vk(vk: int, keyup: bool = False) -> None:
    """注入一次键盘事件。注入事件带 LLKHF_INJECTED，本钩子会自动忽略，不会递归。"""
    if not vk or _USER32 is None:
        return
    try:
        user32 = ctypes.windll.user32
        inp = _INPUT()
        inp.type = _INPUT_KEYBOARD
        inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if keyup else 0, time=0, dwExtraInfo=None)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    except Exception:
        pass


def _is_vk_down(vk: int) -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


class _ChordRegistry:
    """已注册按键弦表：{(modifier, (k1, k2...)): action_id} + 前缀索引"""

    def __init__(self) -> None:
        self._chords: Dict[Tuple[str, Tuple[str, ...]], str] = {}

    def set_chords(self, chord_items: List[Tuple[str, str, List[str]]]) -> None:
        """chord_items: [(action_id, modifier, keys), ...]"""
        table: Dict[Tuple[str, Tuple[str, ...]], str] = {}
        for action_id, modifier, keys in chord_items:
            mod = (modifier or "").strip().capitalize()
            clean = tuple(k.strip().upper() for k in keys if k and k.strip())
            if mod and clean:
                table[(mod, clean)] = action_id
        self._chords = table

    def match_prefix(self, modifier: str, keys: Tuple[str, ...]) -> List[str]:
        """返回所有以 (modifier, keys) 为前缀的 action_id 列表"""
        out = []
        for (mod, chord), action_id in self._chords.items():
            if mod == modifier and chord[: len(keys)] == keys:
                out.append(action_id)
        return out

    def match_full(self, modifier: str, keys: Tuple[str, ...]) -> Optional[str]:
        return self._chords.get((modifier, keys))


class WindowsChordHook:
    """
    低级键盘钩子封装。用法（Qt 主线程内）：
        hook = WindowsChordHook(on_chord=lambda action_id, chord_str: ...)
        hook.update_chords([(action_id, modifier, keys), ...])
        hook.install()
        ...
        hook.uninstall()
    """

    def __init__(self, on_chord: Callable[[str, str], None]) -> None:
        self._on_chord = on_chord
        self._registry = _ChordRegistry()
        self._hook_handle = None
        self._proc_ref = None  # 防 GC
        self._armed_modifier: Optional[str] = None
        self._buffer: List[str] = []
        self._buffer_ts: float = 0.0
        self._dc = DoubleCtrlDetector()
        self._lock = threading.Lock()
        self._suppressed: bool = False  # 键弦录制期间置 True：全部按键直通，不拦不吞
        self.last_event_note: str = ""
        self.install_error: str = ""

    def update_chords(self, chord_items: List[Tuple[str, str, List[str]]]) -> None:
        with self._lock:
            self._registry.set_chords(chord_items)

    def set_suppressed(self, active: bool) -> None:
        """录制模式：LL 钩子只监听不拦截，所有按键原样交给前台窗口（如键弦录制对话框）"""
        self._suppressed = bool(active)
        if self._suppressed:
            self.reset_buffer(replay=True)   # 进入录制：先把手头吞掉的键还给前台
            self._dc.reset()

    def install(self) -> bool:
        if not hasattr(ctypes, 'windll') or HOOKPROC is None:
            return False
        if self._hook_handle:
            return True

        def _proc(n_code, w_param, l_param):
            try:
                return self._handle_keyboard(n_code, w_param, l_param)
            except Exception:
                return _call_next(n_code, w_param, l_param)

        self._proc_ref = HOOKPROC(_proc)
        user32 = ctypes.windll.user32
        user32.SetWindowsHookExW.restype = ctypes.c_void_p  # HOOK 是 64 位句柄，默认 c_int 会截断
        # 低级钩子（WH_KEYBOARD_LL/WH_MOUSE_LL）的 hMod 传 None 即可：
        # 64 位进程里 GetModuleHandleW(None) 不设 restype 会被截断成非法句柄（GLE=126）
        self._hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc_ref, None, 0)
        if not self._hook_handle:
            self.install_error = f"SetWindowsHookExW(WH_KEYBOARD_LL) failed, GetLastError={ctypes.GetLastError()}"
        return bool(self._hook_handle)

    def uninstall(self) -> None:
        if self._hook_handle:
            user32 = ctypes.windll.user32
            user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            user32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook_handle))
            self._hook_handle = None
            self._proc_ref = None
        self.reset_buffer(replay=False)   # 卸载钩子时静默丢弃，绝不往用户前台打字
        self._dc.reset()

    def reset_buffer(self, replay: bool = False) -> None:
        """清空当前按键弦缓冲。

        replay=True：把已经被吞掉的前缀键补发回前台（审计 C3——旧版吞了就没了，
        用户按 Ctrl+K 再松开，K 永远消失）。
        """
        if replay and self._buffer:
            self._replay_keys(self._buffer, self._armed_modifier)
        self._armed_modifier = None
        self._buffer = []
        self._buffer_ts = 0.0

    def _replay_keys(self, keys: List[str], modifier: Optional[str]) -> None:
        """按原顺序回放被吞的键；若修饰键已松开则临时补上再放开。"""
        if not keys or _USER32 is None:
            return
        mod_vk = _MOD_VK.get((modifier or "").strip().capitalize(), 0)
        need_mod = bool(mod_vk) and not _is_vk_down(mod_vk)
        try:
            if need_mod:
                _send_vk(mod_vk, keyup=False)
            for name in keys:
                vk = _vk_for_name(name)
                if not vk:
                    continue
                _send_vk(vk, keyup=False)
                _send_vk(vk, keyup=True)
        finally:
            if need_mod:
                _send_vk(mod_vk, keyup=True)

    def _handle_keyboard(self, n_code, w_param, l_param) -> int:
        if n_code != 0:
            return _call_next(n_code, w_param, l_param)
        if self._suppressed:
            return _call_next(n_code, w_param, l_param)
        info = l_param.contents
        if info.flags & LLKHF_INJECTED:
            return _call_next(n_code, w_param, l_param)

        vk = int(info.vkCode)
        is_down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = w_param in (WM_KEYUP, WM_SYSKEYUP)
        if is_down or is_up:
            # 双击 Ctrl 检测先于其他逻辑：Ctrl 按下->松开->再按下即命中（不吞键，
            # 保留 Ctrl 修饰语义；未命中时状态机自动被其他按键打断，零干扰）
            if self._dc.on_event(vk, is_down, time.monotonic()):
                self._fire_double_ctrl()

        if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
            mod = VK_MODIFIERS.get(vk)
            if mod:
                if self._armed_modifier != mod:
                    self.reset_buffer(replay=True)   # 换修饰键：先把旧弦已吞的键补发
                    self._armed_modifier = mod
                return _call_next(n_code, w_param, l_param)

            with self._lock:
                return self._on_plain_key(vk, n_code, w_param, l_param)

        if w_param in (WM_KEYUP, WM_SYSKEYUP):
            if VK_MODIFIERS.get(vk) == self._armed_modifier:
                self.reset_buffer(replay=True)       # 松开修饰键但弦没走完：补发前缀键
            return _call_next(n_code, w_param, l_param)

        return _call_next(n_code, w_param, l_param)

    def _fire_double_ctrl(self) -> None:
        """双击 Ctrl 命中：按设置表查 (Ctrl, CTRL) 槽位并触发回调（chord_str 与设置界面显示一致）"""
        action_id = self._registry.match_full("Ctrl", ("CTRL",))
        if not action_id:
            return
        self.last_event_note = f"chord fired: {action_id} (Ctrl + Ctrl 双击)"
        try:
            self._on_chord(action_id, "Ctrl + Ctrl")
        except Exception:
            pass

    @staticmethod
    def _vk_to_name(vk: int) -> str:
        if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:  # 0-9 A-Z
            return chr(vk)
        if 0x70 <= vk <= 0x7B:  # F1-F12
            return f"F{vk - 0x6F}"
        if vk == 0xBC:
            return ","
        if vk == 0xBE:
            return "."
        if vk == 0xBA:
            return ";"
        if vk == 0xBF:
            return "/"
        if vk == 0xBB:
            return "="
        if vk == 0xBD:
            return "-"
        if vk == 0xDC:
            return "\\"
        if vk == 0xC0:
            return "`"
        if vk == 0xDB:
            return "["
        if vk == 0xDD:
            return "]"
        if vk in (0x21, 0x22):
            return {0x21: "PGUP", 0x22: "PGDN"}[vk]
        return ""

    def _on_plain_key(self, vk: int, n_code: int, w_param: int, l_param) -> int:
        # 没有任何修饰键按下 = 普通打字：必须显式走钩子链（审计 C3，旧版 return 0 会吞键）
        if not self._armed_modifier:
            return _call_next(n_code, w_param, l_param)
        key = self._vk_to_name(vk)
        if not key:
            return _call_next(n_code, w_param, l_param)

        now = time.monotonic()
        if now - self._buffer_ts > 0.45 and self._buffer:
            self.reset_buffer(replay=True)   # 弦超时：补发之前吞掉的键
        self._buffer_ts = now

        candidate = tuple(self._buffer + [key])
        full_hit = self._registry.match_full(self._armed_modifier, candidate)
        if full_hit:
            chord_str = f"{self._armed_modifier} + " + " + ".join(candidate)
            self._buffer = []
            self.last_event_note = f"chord fired: {full_hit} ({chord_str})"
            try:
                self._on_chord(full_hit, chord_str)
            except Exception:
                pass
            return 1  # 吞掉完整命中组合的最后一个键

        if self._registry.match_prefix(self._armed_modifier, candidate):
            self._buffer.append(key)
            self.last_event_note = f"chord prefix: {self._armed_modifier}+{'+'.join(candidate)}"
            return 1  # 前缀匹配，吞键继续等待后续键

        # 既不完整命中也不是任何已注册弦的前缀 -> 回放被吞的前缀键，当前键放行
        self.reset_buffer(replay=True)
        return _call_next(n_code, w_param, l_param)


class WindowsDoubleClickHook:
    """模块一激活期间的全屏左键双击监听（WH_MOUSE_LL）"""

    def __init__(self, on_double_click: Callable[[], None]) -> None:
        self._on_double_click = on_double_click
        self._hook_handle = None
        self._proc_ref = None
        self._enabled = False
        self.install_error: str = ""

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def install(self) -> bool:
        if not hasattr(ctypes, 'windll') or MOUSEPROC is None or self._hook_handle:
            return bool(self._hook_handle)

        def _proc(n_code, w_param, l_param):
            try:
                if n_code == 0 and w_param == WM_LBUTTONDBLCLK and self._enabled:
                    if not (l_param.contents.flags & LLKHF_INJECTED):
                        try:
                            self._on_double_click()
                        except Exception:
                            pass
                return _call_next(n_code, w_param, l_param)
            except Exception:
                return _call_next(n_code, w_param, l_param)

        self._proc_ref = MOUSEPROC(_proc)
        user32 = ctypes.windll.user32
        user32.SetWindowsHookExW.restype = ctypes.c_void_p  # HOOK 是 64 位句柄，默认 c_int 会截断
        self._hook_handle = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc_ref, None, 0)
        if not self._hook_handle:
            self.install_error = f"SetWindowsHookExW(WH_MOUSE_LL) failed, GetLastError={ctypes.GetLastError()}"
        return bool(self._hook_handle)

    def uninstall(self) -> None:
        if self._hook_handle:
            user32 = ctypes.windll.user32
            user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            user32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook_handle))
            self._hook_handle = None
            self._proc_ref = None


class RegisterHotKeyService:
    """
    单修饰键 + 单主键的全局热键（RegisterHotKey + WM_HOTKEY 原生消息）：
    零逐键回调、消息驱动，稳定性远高于逐键钩子；所有主功能热键（Alt+Q/S/A/Z、Ctrl+Q）优先走本服务。
    与 Qt 事件循环集成：用 QAbstractNativeEventFilter 监听 WM_HOTKEY。
    """

    WM_HOTKEY = 0x0312
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000

    def __init__(self) -> None:
        self._items = {}  # hotkey_id -> (action_id, chord_str)
        self._next_id = 0xB00B
        self._filter_installed = False
        self._filter_ref = None
        self.on_hotkey = None
        self.registered = {}  # action_id -> chord_str
        self.failed = {}  # action_id -> 原因

    @classmethod
    def _modifier_bits(cls, modifier: str) -> int:
        mod = (modifier or "").strip().capitalize()
        return {"Ctrl": cls.MOD_CONTROL, "Alt": cls.MOD_ALT, "Shift": cls.MOD_SHIFT}.get(mod, 0)

    @staticmethod
    def _vk_from_key(key: str) -> int:
        k = (key or "").strip().upper()
        if len(k) == 1 and k.isalnum():
            return ord(k)
        if len(k) in (2, 3) and k[0] == "F" and k[1:].isdigit():
            return 0x6F + int(k[1:])  # F1=0x70
        return 0

    def install(self) -> bool:
        """安装 WM_HOTKEY 原生事件过滤器（Qt 主线程调用）"""
        if self._filter_installed:
            return True
        try:
            from PySide6.QtCore import QAbstractNativeEventFilter
        except Exception:
            self.failed["_filter"] = "QAbstractNativeEventFilter 不可用（非原生 GUI 环境）"
            return False

        service = self

        class _HotkeyFilter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, event_type, message):  # noqa: N802
                try:
                    if event_type == b"windows_generic_MSG":
                        msg = wt.MSG.from_address(int(message))
                        if msg.message == service.WM_HOTKEY:
                            hk_id = int(msg.wParam)
                            item = service._items.get(hk_id)
                            if item and service.on_hotkey:
                                service.on_hotkey(item[0], item[1])
                except Exception:
                    pass
                return False, 0

        self._filter_ref = _HotkeyFilter()
        try:
            from PySide6.QtCore import QCoreApplication

            QCoreApplication.instance().installNativeEventFilter(self._filter_ref)
            self._filter_installed = True
            return True
        except Exception as exc:
            self.failed["_filter"] = f"安装原生事件过滤器失败: {exc}"
            return False

    def register_chord(self, action_id: str, modifier: str, keys) -> bool:
        """仅注册 单修饰键+单主键；多键弦返回 False（由低级钩子接管）"""
        if not self._filter_installed:
            self.failed[action_id] = "事件过滤器未安装"
            return False
        if len(keys) != 1:
            return False
        mod_bits = self._modifier_bits(modifier)
        vk = self._vk_from_key(keys[0])
        if not mod_bits or not vk:
            self.failed[action_id] = f"非单修饰键+单主键组合 ({modifier}+{keys})"
            return False
        hk_id = self._next_id
        self._next_id += 1
        ok = _USER32.RegisterHotKey(None, hk_id, mod_bits | self.MOD_NOREPEAT, vk)
        if not ok:
            self.failed[action_id] = f"RegisterHotKey({modifier}+{keys[0]}) 失败（可能被其他程序占用），GLE={ctypes.GetLastError()}"
            return False
        chord_str = f"{(modifier or '').strip().capitalize()} + {keys[0].strip().upper()}"
        self._items[hk_id] = (action_id, chord_str)
        self.registered[action_id] = chord_str
        return True

    def unregister_hotkeys(self) -> None:
        """仅注销已注册热键（保留 WM_HOTKEY 事件过滤器）：
        供键弦录制期间临时挂起后重注册，以及改绑后清除旧键弦残留占用。
        与 unregister_all 的区别：不卸载原生事件过滤器，注销后可直接重新 register_chord。"""
        for hk_id in list(self._items.keys()):
            try:
                _USER32.UnregisterHotKey(None, hk_id)
            except Exception:
                pass
        self._items.clear()
        self.registered.clear()
        self.failed.clear()

    def unregister_all(self) -> None:
        for hk_id in list(self._items.keys()):
            _USER32.UnregisterHotKey(None, hk_id)
        self._items.clear()
        self.registered.clear()
        if self._filter_installed and self._filter_ref is not None:
            try:
                from PySide6.QtCore import QCoreApplication

                QCoreApplication.instance().removeNativeEventFilter(self._filter_ref)
            except Exception:
                pass
            self._filter_installed = False
            self._filter_ref = None
