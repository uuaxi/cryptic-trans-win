#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
逐屏 DPI 描述符采集（混合 DPI 多显示器换算的 Qt 侧胶水 · Round 18）
================================================================================
每屏描述符 = Qt 逻辑几何 + 该屏 DPR + Windows 权威物理矩形，形如：
    {"name": str, "logical": (x, y, w, h), "dpr": float, "physical": (x, y, w, h)}

物理矩形来源优先级：
1. Windows 上用 EnumDisplayMonitors + GetMonitorInfoW(MONITORINFOEXW) 枚举，
   按 QScreen.name() 匹配 szDevice（Qt 的 name 即显示器设备名，如 \\\\.\\DISPLAY1），
   rcMonitor 就是虚拟桌面绝对物理矩形，混合 DPI 下也是权威值；
2. 匹配失败 / 非 Windows / 枚举异常：回退「逻辑几何 × 该屏 DPR」
   （Qt 的逻辑坐标即物理坐标按本屏 DPR 缩放的结果，逆运算可复原）。

描述符结构对 core.screen_capture 的 multi 换算函数是纯数据契约，可无头单测。
"""
import sys
from typing import Any, Dict, List, Tuple

__all__ = ["collect_screen_descriptors", "fallback_descriptor_for_screen"]


def collect_screen_descriptors() -> List[Dict[str, object]]:
    """采集全部屏幕的逐屏描述符；无 QApplication / 无屏幕 / 无 PySide6 时返回空列表"""
    try:
        from PySide6.QtGui import QGuiApplication
    except Exception:
        return []
    app = QGuiApplication.instance()
    if app is None:
        return []
    screens = list(app.screens())
    if not screens:
        return []
    phys_map = _win32_monitor_physical_rects() if sys.platform == "win32" else {}
    out: List[Dict[str, object]] = []
    for sc in screens:
        out.append(_descriptor_for_screen(sc, phys_map))
    return out


def _descriptor_for_screen(screen: Any, phys_map: Dict[str, Tuple[int, int, int, int]]) -> Dict[str, object]:
    g = screen.geometry()
    dpr = float(screen.devicePixelRatio() or 1.0)
    name = str(screen.name() or "")
    logical = (int(g.x()), int(g.y()), int(g.width()), int(g.height()))
    physical = phys_map.get(name) or (
        int(round(logical[0] * dpr)),
        int(round(logical[1] * dpr)),
        int(round(logical[2] * dpr)),
        int(round(logical[3] * dpr)),
    )
    return {"name": name, "logical": logical, "dpr": dpr, "physical": physical}


def fallback_descriptor_for_screen(screen: Any) -> Dict[str, object]:
    """单屏回退：不查 Win32，直接按 逻辑×DPR 推导物理矩形"""
    return _descriptor_for_screen(screen, {})


def _win32_monitor_physical_rects() -> Dict[str, Tuple[int, int, int, int]]:
    """EnumDisplayMonitors → {设备名: 物理矩形 (x, y, w, h)}（虚拟桌面绝对物理坐标）"""
    result: Dict[str, Tuple[int, int, int, int]] = {}
    try:
        import ctypes
        from ctypes import wintypes

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class _MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", _RECT),
                ("rcWork", _RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        user32 = ctypes.windll.user32
        proto = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(_RECT), wintypes.LPARAM
        )

        def _proc(hmon, hdc, lprc, lparam):  # noqa: ANN001
            info = _MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                rc = info.rcMonitor
                result[str(info.szDevice)] = (
                    int(rc.left),
                    int(rc.top),
                    int(rc.right - rc.left),
                    int(rc.bottom - rc.top),
                )
            return True

        user32.EnumDisplayMonitors(None, None, proto(_proc), 0)
    except Exception:
        return {}
    return result
