#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safe triple-space detection and narrowly-scoped Win32 edit-control access."""

import ctypes
import ctypes.wintypes as wt
import os
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

VK_SPACE = 0x20
VK_PROCESSKEY = 0xE5
VK_MODIFIERS = (0x10, 0xA0, 0xA1, 0x11, 0xA2, 0xA3, 0x12, 0xA4, 0xA5, 0x5B, 0x5C)
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
LLKHF_INJECTED = 0x10
ES_PASSWORD = 0x0020
ES_MULTILINE = 0x0004
ES_READONLY = 0x0800
WS_DISABLED = 0x08000000
EM_GETSEL = 0x00B0
EM_SETSEL = 0x00B1
EM_REPLACESEL = 0x00C2
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
SMTO_ABORTIFHUNG = 0x0002
MAX_ASSISTANT_SOURCE_CHARS = 1000


def _utf16_units(text: str) -> int:
    try:
        return len(text.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        return MAX_ASSISTANT_SOURCE_CHARS + 4


_USER32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
_IMM32 = ctypes.windll.imm32 if hasattr(ctypes, "windll") else None


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


_HOOKPROC = (
    ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t,
        ctypes.POINTER(_KBDLLHOOKSTRUCT),
    )
    if hasattr(ctypes, "WINFUNCTYPE")
    else None
)

if _USER32 is not None:
    _USER32.GetForegroundWindow.restype = wt.HWND
    _USER32.CallNextHookEx.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t
    ]
    _USER32.CallNextHookEx.restype = ctypes.c_ssize_t
    _USER32.SendMessageTimeoutW.argtypes = [
        wt.HWND,
        wt.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
        wt.UINT,
        wt.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _USER32.SendMessageTimeoutW.restype = wt.BOOL
    # Do not set this shared DLL function's argtypes: the existing chord hook
    # uses a distinct, signature-compatible ctypes callback type.
    _USER32.SetWindowsHookExW.restype = ctypes.c_void_p
    _USER32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    _USER32.UnhookWindowsHookEx.restype = wt.BOOL

if _IMM32 is not None:
    _IMM32.ImmGetContext.argtypes = [wt.HWND]
    _IMM32.ImmGetContext.restype = ctypes.c_void_p
    _IMM32.ImmGetOpenStatus.argtypes = [ctypes.c_void_p]
    _IMM32.ImmGetOpenStatus.restype = wt.BOOL
    _IMM32.ImmGetConversionStatus.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)
    ]
    _IMM32.ImmGetConversionStatus.restype = wt.BOOL
    _IMM32.ImmGetCompositionStringW.argtypes = [
        ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD
    ]
    _IMM32.ImmGetCompositionStringW.restype = ctypes.c_long
    _IMM32.ImmGetCandidateListW.argtypes = [
        ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD
    ]
    _IMM32.ImmGetCandidateListW.restype = wt.DWORD
    _IMM32.ImmReleaseContext.argtypes = [wt.HWND, ctypes.c_void_p]
    _IMM32.ImmReleaseContext.restype = wt.BOOL


class TripleSpaceDetector:
    """Pure state machine: only three distinct, unmodified space presses within 400ms."""

    def __init__(self, interval_seconds: float = 0.4) -> None:
        self.interval_seconds = interval_seconds
        self._presses = []

    def reset(self) -> None:
        self._presses.clear()

    def press(
        self,
        now: float,
        *,
        modified: bool = False,
        ime_active: bool = False,
        process_key: bool = False,
        injected: bool = False,
    ) -> bool:
        if modified or ime_active or process_key or injected:
            self.reset()
            return False
        if self._presses and (
            now < self._presses[-1]
            or now - self._presses[0] > self.interval_seconds + 1e-9
        ):
            self.reset()
        self._presses.append(now)
        if len(self._presses) < 3:
            return False
        self.reset()
        return True


def is_safe_edit_class_and_style(class_name: str, style: int) -> bool:
    """Reject password/read-only/multiline/custom controls before reading their contents."""
    return (
        class_name.casefold() == "edit"
        and not (style & (ES_PASSWORD | ES_MULTILINE | ES_READONLY | WS_DISABLED))
    )


def is_safe_single_line_edit(class_name: str, style: int, text: str) -> bool:
    """Allow only bounded, standard editable Win32 Edit controls; reject secrets/custom fields."""
    return (
        is_safe_edit_class_and_style(class_name, style)
        and 0 < _utf16_units(text) <= MAX_ASSISTANT_SOURCE_CHARS + 3
    )


@dataclass(frozen=True)
class PendingEdit:
    hwnd: int
    process_id: int
    original_text: str
    source_text: str
    leading_whitespace: str
    trailing_whitespace: str

    def replacement(self, translated_text: str) -> Optional[str]:
        translated = str(translated_text or "")
        if (
            not translated.strip()
            or "\r" in translated
            or "\n" in translated
            or _utf16_units(translated) > MAX_ASSISTANT_SOURCE_CHARS
        ):
            return None
        replacement = f"{self.leading_whitespace}{translated}{self.trailing_whitespace}"
        return (
            replacement
            if _utf16_units(replacement) <= MAX_ASSISTANT_SOURCE_CHARS
            else None
        )


def _send_message(hwnd: int, message: int, wparam: int = 0, lparam: int = 0, timeout_ms: int = 150) -> Tuple[bool, int]:
    if _USER32 is None:
        return False, 0
    result = ctypes.c_size_t()
    try:
        ok = _USER32.SendMessageTimeoutW(
            wt.HWND(hwnd),
            message,
            ctypes.c_size_t(wparam),
            ctypes.c_ssize_t(lparam),
            SMTO_ABORTIFHUNG,
            timeout_ms,
            ctypes.byref(result),
        )
        return bool(ok), int(result.value)
    except Exception:
        return False, 0


def _read_edit_text(hwnd: int) -> Optional[str]:
    ok, length = _send_message(hwnd, WM_GETTEXTLENGTH)
    if not ok or length < 0 or length > MAX_ASSISTANT_SOURCE_CHARS + 3:
        return None
    buffer = ctypes.create_unicode_buffer(length + 1)
    ok, _ = _send_message(
        hwnd,
        WM_GETTEXT,
        length + 1,
        ctypes.cast(buffer, ctypes.c_void_p).value or 0,
    )
    return buffer.value if ok else None


def _get_window_identity_and_style(hwnd: int) -> Optional[Tuple[str, int, int]]:
    if _USER32 is None:
        return None
    try:
        if not _USER32.IsWindow(wt.HWND(hwnd)) or not _USER32.IsWindowEnabled(wt.HWND(hwnd)):
            return None
        class_name = ctypes.create_unicode_buffer(128)
        if not _USER32.GetClassNameW(wt.HWND(hwnd), class_name, len(class_name)):
            return None
        style_getter = getattr(_USER32, "GetWindowLongPtrW", _USER32.GetWindowLongW)
        style_getter.restype = ctypes.c_ssize_t
        style = int(style_getter(wt.HWND(hwnd), -16)) & 0xFFFFFFFF
        process_id = wt.DWORD()
        _USER32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(process_id))
        return class_name.value, style, int(process_id.value)
    except Exception:
        return None


def focused_window_for(foreground_hwnd: int) -> Optional[int]:
    """Read the foreground thread's focused child using GetGUIThreadInfo."""
    if _USER32 is None or not foreground_hwnd:
        return None

    class _GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("flags", wt.DWORD),
            ("hwndActive", wt.HWND),
            ("hwndFocus", wt.HWND),
            ("hwndCapture", wt.HWND),
            ("hwndMenuOwner", wt.HWND),
            ("hwndMoveSize", wt.HWND),
            ("hwndCaret", wt.HWND),
            ("rcCaret", wt.RECT),
        ]

    try:
        thread_id = int(_USER32.GetWindowThreadProcessId(wt.HWND(foreground_hwnd), None))
        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        if thread_id and _USER32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndFocus:
            return int(info.hwndFocus)
    except Exception:
        pass
    return None


def capture_and_remove_trigger_spaces(foreground_hwnd: int) -> Optional[PendingEdit]:
    """Capture and remove only the just-typed trailing triplet from a supported Edit field."""
    if _USER32 is None or not foreground_hwnd:
        return None
    try:
        if int(_USER32.GetForegroundWindow() or 0) != int(foreground_hwnd):
            return None
    except Exception:
        return None

    hwnd = focused_window_for(foreground_hwnd)
    if not hwnd:
        return None
    identity = _get_window_identity_and_style(hwnd)
    if identity is None:
        return None
    class_name, style, process_id = identity
    if not is_safe_edit_class_and_style(class_name, style):
        return None
    text = _read_edit_text(hwnd)
    if text is None or not is_safe_single_line_edit(class_name, style, text):
        return None

    ok, packed_selection = _send_message(hwnd, EM_GETSEL)
    if not ok:
        return None
    selection_start = packed_selection & 0xFFFF
    selection_end = (packed_selection >> 16) & 0xFFFF
    text_units = _utf16_units(text)
    if selection_start != selection_end or selection_end != text_units:
        return None
    if not text.endswith("   ") or text.endswith("    "):
        return None

    original = text[:-3]
    source = original.strip()
    if not source or len(source) > MAX_ASSISTANT_SOURCE_CHARS:
        return None
    leading = original[: len(original) - len(original.lstrip())]
    trailing = original[len(original.rstrip()):]

    ok, _ = _send_message(
        hwnd, EM_SETSEL, _utf16_units(original), text_units
    )
    if not ok:
        return None
    empty = ctypes.create_unicode_buffer("")
    ok, _ = _send_message(
        hwnd,
        EM_REPLACESEL,
        1,
        ctypes.cast(empty, ctypes.c_void_p).value or 0,
    )
    if not ok or _read_edit_text(hwnd) != original:
        return None
    return PendingEdit(
        hwnd=int(hwnd),
        process_id=process_id,
        original_text=original,
        source_text=source,
        leading_whitespace=leading,
        trailing_whitespace=trailing,
    )


def replace_if_unchanged(pending: PendingEdit, translated_text: str) -> bool:
    """Replace only the captured field if it still has the exact captured text and app is foreground."""
    if _USER32 is None:
        return False
    replacement = pending.replacement(translated_text)
    if replacement is None:
        return False
    identity = _get_window_identity_and_style(pending.hwnd)
    if identity is None:
        return False
    class_name, style, process_id = identity
    if process_id != pending.process_id or not is_safe_single_line_edit(
        class_name, style, pending.original_text
    ):
        return False
    try:
        foreground = int(_USER32.GetForegroundWindow() or 0)
        foreground_pid = wt.DWORD()
        if not foreground:
            return False
        _USER32.GetWindowThreadProcessId(wt.HWND(foreground), ctypes.byref(foreground_pid))
        if int(foreground_pid.value) not in (os.getpid(), int(pending.process_id)):
            return False
    except Exception:
        return False
    if _read_edit_text(pending.hwnd) != pending.original_text:
        return False

    ok, _ = _send_message(
        pending.hwnd, EM_SETSEL, 0, _utf16_units(pending.original_text)
    )
    if not ok:
        return False
    replacement_buffer = ctypes.create_unicode_buffer(replacement)
    ok, _ = _send_message(
        pending.hwnd,
        EM_REPLACESEL,
        1,
        ctypes.cast(replacement_buffer, ctypes.c_void_p).value or 0,
        timeout_ms=500,
    )
    return bool(ok and _read_edit_text(pending.hwnd) == replacement)


def _ime_has_active_composition(foreground_hwnd: int) -> bool:
    """Conservatively suppress detection during IME composition or candidate-list selection."""
    if _IMM32 is None or not foreground_hwnd:
        return False
    focus_hwnd = focused_window_for(foreground_hwnd)
    if not focus_hwnd:
        return True
    try:
        context = _IMM32.ImmGetContext(wt.HWND(focus_hwnd))
        if not context:
            return False
        try:
            if not _IMM32.ImmGetOpenStatus(context):
                return False
            conversion = wt.DWORD()
            sentence = wt.DWORD()
            if not _IMM32.ImmGetConversionStatus(
                context, ctypes.byref(conversion), ctypes.byref(sentence)
            ):
                return True
            # IME_CMODE_NATIVE: suppress the shortcut throughout native-language input,
            # not just while a candidate UI happens to be visible.
            if conversion.value & 0x0001:
                return True
            composition = _IMM32.ImmGetCompositionStringW(context, 0x0008, None, 0)
            reading = _IMM32.ImmGetCompositionStringW(context, 0x0001, None, 0)
            candidates = _IMM32.ImmGetCandidateListW(context, 0, None, 0)
            # Active composition/candidate UI also suppresses the shortcut in direct-input mode.
            return composition > 0 or reading > 0 or candidates > 0 or min(
                composition, reading, candidates
            ) < 0
        finally:
            _IMM32.ImmReleaseContext(wt.HWND(focus_hwnd), context)
    except Exception:
        return True


class WindowsTripleSpaceHook:
    """Passive global observer: it always forwards keyboard events and never swallows typing."""

    def __init__(self, on_trigger: Callable[[int], None]) -> None:
        self._on_trigger = on_trigger
        self._hook = None
        self._proc = None
        self._space_down = False
        self.detector = TripleSpaceDetector()
        self.install_error = ""

    def install(self) -> bool:
        if _USER32 is None or _HOOKPROC is None:
            self.install_error = "Windows keyboard hooks are unavailable"
            return False
        if self._hook:
            return True

        def callback(code, wparam, lparam):
            try:
                self._observe(code, wparam, lparam)
            except Exception:
                pass
            next_lparam = ctypes.cast(lparam, ctypes.c_void_p).value or 0
            return _USER32.CallNextHookEx(None, code, wparam, next_lparam)

        self._proc = _HOOKPROC(callback)
        try:
            _USER32.SetWindowsHookExW.restype = ctypes.c_void_p
            self._hook = _USER32.SetWindowsHookExW(13, self._proc, None, 0)
            if not self._hook:
                self.install_error = (
                    f"SetWindowsHookExW(WH_KEYBOARD_LL) failed, "
                    f"GetLastError={ctypes.GetLastError()}"
                )
        except Exception as exc:
            self.install_error = str(exc)
        return bool(self._hook)

    def _observe(self, code, wparam, lparam) -> None:
        if code != 0:
            return
        info = lparam.contents
        vk = int(info.vkCode)
        is_down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = wparam in (WM_KEYUP, WM_SYSKEYUP)
        if vk == VK_SPACE and is_up:
            self._space_down = False
            return
        if not is_down:
            return
        if info.flags & LLKHF_INJECTED:
            self.detector.reset()
            self._space_down = False
            return
        if vk == VK_PROCESSKEY:
            self.detector.press(time.monotonic(), process_key=True)
            self._space_down = False
            return
        if vk != VK_SPACE:
            self.detector.reset()
            return
        if self._space_down:  # Ignore key auto-repeat; it is one physical press.
            return
        self._space_down = True
        modified = False
        for modifier in VK_MODIFIERS:
            if _USER32.GetAsyncKeyState(modifier) & 0x8000:
                modified = True
                break
        now = time.monotonic()
        if modified:
            self.detector.press(now, modified=True)
            return
        foreground = int(_USER32.GetForegroundWindow() or 0)
        if self.detector.press(now, ime_active=_ime_has_active_composition(foreground)):
            if foreground:
                self._on_trigger(foreground)

    def uninstall(self) -> None:
        if self._hook and _USER32 is not None:
            try:
                _USER32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
                _USER32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook))
            except Exception:
                pass
        self._hook = None
        self._proc = None
        self._space_down = False
        self.detector.reset()
