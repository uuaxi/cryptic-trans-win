#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
物理像素级屏幕截取与多显示器坐标换算中心
设计要点：
1. 所有选区/截取/重绘统一使用 Windows 虚拟桌面的【物理像素】坐标系（GetSystemMetrics SM_XVIRTUALSCREEN 起），
   避免 Qt 逻辑坐标在高 DPI 缩放屏上与 Pillow ImageGrab 物理像素错位。
2. ImageGrab.grab(all_screens=True) 与本模块的 virtual origin/size 严格同源，保证所见即所得。
"""
import ctypes
import sys
import threading
import time
from pathlib import Path
from typing import Optional, Tuple

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_IS_WINDOWS = sys.platform == "win32"


def is_windows() -> bool:
    return _IS_WINDOWS


def physical_virtual_origin() -> Tuple[int, int]:
    """虚拟桌面左上角的物理像素坐标（主屏在左侧时通常为 (0,0)，负值表示左侧副屏）"""
    if not _IS_WINDOWS:
        return 0, 0
    user32 = ctypes.windll.user32
    return int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN)), int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))


def physical_virtual_size() -> Tuple[int, int]:
    """虚拟桌面整体物理像素宽高"""
    if not _IS_WINDOWS:
        return 1920, 1080
    user32 = ctypes.windll.user32
    return int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)), int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def grab_full_virtual_screen():
    """截取整个虚拟桌面（PIL Image，物理像素）"""
    from PIL import ImageGrab

    if _IS_WINDOWS:
        x, y = physical_virtual_origin()
        w, h = physical_virtual_size()
        return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    return ImageGrab.grab()


def grab_region_physical(bbox_physical: Tuple[int, int, int, int]):
    """按物理像素 bbox=(x0,y0,x1,y1) 截取屏幕区域（PIL Image）。

    bbox 使用 Windows 虚拟桌面绝对物理坐标（与 logical_rect_to_physical_bbox 输出一致，
    已含虚拟桌面原点）。Pillow 在 all_screens=True 时会自行减去虚拟桌面 offset，
    这里【绝不能再加一次 origin】，否则副屏（负坐标）会截到黑图/错位。
    """
    from PIL import ImageGrab

    x0, y0, x1, y1 = [int(v) for v in bbox_physical]
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"截取区域宽高必须为正，当前 bbox={bbox_physical}")
    if _IS_WINDOWS:
        return ImageGrab.grab(bbox=(x0, y0, x1, y1), all_screens=True)
    return ImageGrab.grab(bbox=(x0, y0, x1, y1))


def logical_rect_to_physical_bbox(
    rect,
    virtual_geo_logical,
    device_pixel_ratio: float,
) -> Tuple[int, int, int, int]:
    """
    把 Qt 逻辑坐标选区矩形转换为物理像素 bbox（Qt virtualGeometry 对齐 GetSystemMetrics 虚拟桌面）。
    rect / virtual_geo_logical 均为带 x(), y(), width(), height() 的 Qt QRect 或同形对象。
    """
    dpr = float(device_pixel_ratio or 1.0)
    ox, oy = physical_virtual_origin()
    px0 = ox + (rect.x() - virtual_geo_logical.x()) * dpr
    py0 = oy + (rect.y() - virtual_geo_logical.y()) * dpr
    px1 = px0 + rect.width() * dpr
    py1 = py0 + rect.height() * dpr
    return int(round(px0)), int(round(py0)), int(round(px1)), int(round(py1))


def physical_bbox_to_logical_rect(
    bbox_physical: Tuple[int, int, int, int],
    virtual_geo_logical,
    device_pixel_ratio: float,
):
    """
    物理像素 bbox -> Qt 逻辑坐标 QRect（供悬浮窗定位；依赖 PySide6 QtCore.QRect，
    仅在原生 GUI 环境调用，headless 测试不得触达本函数）。
    """
    from PySide6.QtCore import QRect

    dpr = float(device_pixel_ratio or 1.0)
    ox, oy = physical_virtual_origin()
    x0, y0, x1, y1 = bbox_physical
    lx = virtual_geo_logical.x() + (x0 - ox) / dpr
    ly = virtual_geo_logical.y() + (y0 - oy) / dpr
    return QRect(int(round(lx)), int(round(ly)), max(1, int(round((x1 - x0) / dpr))), max(1, int(round((y1 - y0) / dpr))))


# ============================ 逐屏换算（混合 DPI 多显示器 · Round 18） ============================
# 屏幕描述符（纯数据、零 Qt 依赖，便于无头单元测试）：
#   {"name": str,
#    "logical":  (x, y, w, h),   # Qt 逻辑坐标（QScreen.geometry）
#    "dpr":      float,          # 该屏 devicePixelRatio
#    "physical": (x, y, w, h)}   # Windows 虚拟桌面绝对物理矩形（EnumDisplayMonitors 权威值）
# 混合 DPI 下虚拟桌面不存在统一 DPR：Windows 按物理像素拼屏，Qt 按逻辑坐标拼屏，
# 逐屏换算后取并集才是唯一正确解；单屏时与旧版单 DPR 函数结果一致。


def _rect_xywh(rect) -> Tuple[int, int, int, int]:
    """兼容 QRect-like 对象与 (x, y, w, h) 元组的取值器"""
    if isinstance(rect, (tuple, list)) and len(rect) == 4:
        x, y, w, h = rect
        return int(x), int(y), int(w), int(h)
    return int(rect.x()), int(rect.y()), int(rect.width()), int(rect.height())


def _nearest_screen(logical_center: Tuple[float, float], screens: list):
    """距离矩形中心最近的逻辑屏（兜底用）"""
    cx, cy = logical_center
    best, best_d = None, None
    for s in screens:
        lx, ly, lw, lh = (float(v) for v in s["logical"])
        dx = max(lx - cx, 0.0, cx - (lx + lw))
        dy = max(ly - cy, 0.0, cy - (ly + lh))
        d = dx * dx + dy * dy
        if best_d is None or d < best_d:
            best, best_d = s, d
    return best


def logical_rect_to_physical_bbox_multi(rect, screens) -> Optional[Tuple[int, int, int, int]]:
    """逻辑矩形 -> 物理 bbox（逐屏分段换算后取并集）。

    - rect：QRect-like 或 (x, y, w, h)；screens：逐屏描述符列表（见文件头）。
    - 跨屏选区按各屏 DPR 分别换算再取并集，混合 DPI 下不再被单一 DPR 拉伸错位。
    - 完全落在所有屏之外时按最近屏的 DPR/物理原点兜底换算。
    - screens 为空时返回 None（调用方回退单 DPR 函数）。
    """
    x, y, w, h = _rect_xywh(rect)
    if w <= 0 or h <= 0:
        raise ValueError(f"选区宽高必须为正，当前 rect={rect}")
    screens = list(screens or ())
    if not screens:
        return None
    rx1, ry1 = x + w, y + h
    min_x = min_y = max_x = max_y = None
    hit_any = False
    for s in screens:
        lx, ly, lw, lh = (int(v) for v in s["logical"])
        dpr = float(s.get("dpr") or 1.0)
        px, py = int(s["physical"][0]), int(s["physical"][1])
        ix0, iy0, ix1, iy1 = max(x, lx), max(y, ly), min(rx1, lx + lw), min(ry1, ly + lh)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        hit_any = True
        for gx, gy in (
            (px + (ix0 - lx) * dpr, py + (iy0 - ly) * dpr),
            (px + (ix1 - lx) * dpr, py + (iy1 - ly) * dpr),
        ):
            min_x = gx if min_x is None else min(min_x, gx)
            max_x = gx if max_x is None else max(max_x, gx)
            min_y = gy if min_y is None else min(min_y, gy)
            max_y = gy if max_y is None else max(max_y, gy)
    if not hit_any:
        s = _nearest_screen((x + w / 2.0, y + h / 2.0), screens)
        lx, ly = int(s["logical"][0]), int(s["logical"][1])
        dpr = float(s.get("dpr") or 1.0)
        px, py = int(s["physical"][0]), int(s["physical"][1])
        min_x = px + (x - lx) * dpr
        min_y = py + (y - ly) * dpr
        max_x = min_x + w * dpr
        max_y = min_y + h * dpr
    return int(round(min_x)), int(round(min_y)), int(round(max_x)), int(round(max_y))


def physical_bbox_to_logical_rect_multi(
    bbox_physical: Tuple[int, int, int, int],
    screens,
) -> Optional[Tuple[int, int, int, int]]:
    """物理 bbox -> 逻辑 (x, y, w, h)（取与 bbox 物理重叠面积最大的屏反算）。

    悬浮层通常落在单一屏内；跨屏 bbox 以重叠占比更大的屏为准（中心距离作平手依据），
    整体用同一 DPR 反算，不做逐屏分裂（反算结果用于定位一个连续窗口，分裂无意义）。
    screens 为空时返回 None（调用方回退单 DPR 函数）。
    """
    x0, y0, x1, y1 = (float(v) for v in bbox_physical)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"物理 bbox 宽高必须为正，当前 bbox={bbox_physical}")
    screens = list(screens or ())
    if not screens:
        return None
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    best, best_key = None, None
    for s in screens:
        px, py, pw, ph = (float(v) for v in s["physical"])
        ox = max(0.0, min(x1, px + pw) - max(x0, px))
        oy = max(0.0, min(y1, py + ph) - max(y0, py))
        area = ox * oy
        dx = max(px - cx, 0.0, cx - (px + pw))
        dy = max(py - cy, 0.0, cy - (py + ph))
        key = (area, -(dx * dx + dy * dy))
        if best_key is None or key > best_key:
            best, best_key = s, key
    lx, ly = float(best["logical"][0]), float(best["logical"][1])
    dpr = float(best.get("dpr") or 1.0)
    px, py = float(best["physical"][0]), float(best["physical"][1])
    gx = lx + (x0 - px) / dpr
    gy = ly + (y0 - py) / dpr
    gw = (x1 - x0) / dpr
    gh = (y1 - y0) / dpr
    return int(round(gx)), int(round(gy)), max(1, int(round(gw))), max(1, int(round(gh)))
