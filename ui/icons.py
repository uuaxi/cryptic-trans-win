#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一矢量图标层（零外部依赖，纯 QPainter 绘制）。

设计纪律：
- 24×24 视觉网格，线宽 1.9，圆头圆角，2×超采样后下采样（任何 DPI 都清晰）。
- 全部单色描边，颜色由调用方传入 → 双主题自动适配，不再依赖 emoji 字体。
- 语言项用简化圆形国旗徽标；功能项用线性图标；品牌用 assets 里的位图。
"""
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF)

ASSETS = Path(__file__).resolve().parent.parent / "assets"


# --------------------------------------------------------------------------- #
# 品牌
# --------------------------------------------------------------------------- #
def brand_pixmap(size: int = 22, dpr: float = 2.0) -> QPixmap:
    """应用图标：项目区仓库 09_LOGO与品牌视觉库 → Windows11_Cute/C_Cryptic（深蓝+玫红 C/沙漏）。
    任务栏、窗口、托盘统一用它，16px 仍然可辨。"""
    px = max(8, int(round(size * dpr)))
    for cand in (f"appicon_{px}.png", f"appicon_{size}.png", "appicon_256.png"):
        p = ASSETS / cand
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                pm = pm.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                return pm
    ico = ASSETS / "cryptic.ico"
    if ico.exists():
        pm = QIcon(str(ico)).pixmap(px, px)
        pm.setDevicePixelRatio(dpr)
        return pm
    return QPixmap(px, px)


def avatar_pixmap(size: int = 40, dpr: float = 2.0) -> QPixmap:
    """主 Logo 头像（圆形裁剪，已带细白环）：悬浮球 / 空态 / 引导位使用。"""
    px = max(8, int(round(size * dpr)))
    for cand in (f"avatar_{px}.png", f"avatar_{size}.png", "avatar_256.png"):
        p = ASSETS / cand
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                pm = pm.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                return pm
    return brand_pixmap(size, dpr)


# --------------------------------------------------------------------------- #
# 线性图标
# --------------------------------------------------------------------------- #
def _line(p: QPainter, x1, y1, x2, y2) -> None:
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _poly(p: QPainter, pts) -> None:
    p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))


def _draw_glyph(p: QPainter, name: str) -> None:
    """在 24×24 坐标系内绘制（画笔已设好）。"""
    if name == "menu":
        for y in (7.0, 12.0, 17.0):
            _line(p, 4.5, y, 19.5, y)
    elif name == "swap":
        _line(p, 4.5, 9.0, 15.5, 9.0)
        _poly(p, [(12.5, 6.2), (15.8, 9.0), (12.5, 11.8)])
        _line(p, 19.5, 15.0, 8.5, 15.0)
        _poly(p, [(11.5, 12.2), (8.2, 15.0), (11.5, 17.8)])
    elif name == "pin":
        path = QPainterPath()
        path.moveTo(9.2, 4.6)
        path.lineTo(14.8, 4.6)
        path.lineTo(14.8, 10.2)
        path.lineTo(17.0, 13.2)
        path.lineTo(7.0, 13.2)
        path.lineTo(9.2, 10.2)
        path.closeSubpath()
        p.drawPath(path)
        _line(p, 12.0, 13.3, 12.0, 19.6)
    elif name == "ball":
        p.drawEllipse(QRectF(4.6, 4.6, 14.8, 14.8))
        p.save()
        p.setBrush(p.pen().color())
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(9.4, 9.4, 5.2, 5.2))
        p.restore()
    elif name == "expand":
        _poly(p, [(9.0, 4.8), (4.8, 4.8), (4.8, 9.0)])
        _poly(p, [(15.0, 19.2), (19.2, 19.2), (19.2, 15.0)])
        _line(p, 4.9, 4.9, 10.2, 10.2)
        _line(p, 19.1, 19.1, 13.8, 13.8)
    elif name == "close":
        _line(p, 6.4, 6.4, 17.6, 17.6)
        _line(p, 17.6, 6.4, 6.4, 17.6)
    elif name == "chevron_left":
        _poly(p, [(14.2, 5.8), (8.4, 12.0), (14.2, 18.2)])
    elif name == "chevron_right":
        _poly(p, [(9.8, 5.8), (15.6, 12.0), (9.8, 18.2)])
    elif name == "more":
        p.save()
        p.setBrush(p.pen().color())
        p.setPen(Qt.PenStyle.NoPen)
        for x in (6.0, 12.0, 18.0):
            p.drawEllipse(QRectF(x - 1.35, 10.65, 2.7, 2.7))
        p.restore()
    elif name == "briefcase":
        p.drawRoundedRect(QRectF(3.6, 7.6, 16.8, 12.0), 2.4, 2.4)
        _poly(p, [(9.0, 7.4), (9.0, 5.6), (15.0, 5.6), (15.0, 7.4)])
        _line(p, 3.8, 12.6, 20.2, 12.6)
    elif name == "cap":
        p.drawPolygon(QPolygonF([QPointF(2.8, 9.4), QPointF(12.0, 5.4),
                                 QPointF(21.2, 9.4), QPointF(12.0, 13.4)]))
        _poly(p, [(6.4, 11.4), (6.4, 16.2)])
        _poly(p, [(17.6, 11.4), (17.6, 16.2)])
        _line(p, 12.6, 17.6, 17.4, 17.6)
    elif name == "cart":
        _poly(p, [(3.2, 5.2), (5.6, 5.2), (7.6, 15.2), (18.2, 15.2)])
        _poly(p, [(6.2, 8.4), (20.0, 8.4), (18.2, 15.2)])
        p.save()
        p.setBrush(p.pen().color())
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(8.0, 17.0, 3.0, 3.0))
        p.drawEllipse(QRectF(15.6, 17.0, 3.0, 3.0))
        p.restore()
    elif name == "gamepad":
        p.drawRoundedRect(QRectF(2.8, 7.4, 18.4, 9.6), 4.4, 4.4)
        _line(p, 7.4, 10.4, 7.4, 13.6)
        _line(p, 5.8, 12.0, 9.0, 12.0)
        p.save()
        p.setBrush(p.pen().color())
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(14.4, 10.0, 2.4, 2.4))
        p.drawEllipse(QRectF(17.0, 12.6, 2.4, 2.4))
        p.restore()
    elif name == "chat":
        path = QPainterPath()
        path.addRoundedRect(QRectF(4.0, 5.0, 16.0, 11.6), 3.4, 3.4)
        p.drawPath(path)
        _poly(p, [(8.6, 16.6), (8.6, 20.2), (12.4, 16.6)])
    elif name == "code":
        _poly(p, [(8.6, 7.6), (4.2, 12.0), (8.6, 16.4)])
        _poly(p, [(15.4, 7.6), (19.8, 12.0), (15.4, 16.4)])
        _line(p, 13.4, 6.2, 10.6, 17.8)
    elif name == "globe":
        p.drawEllipse(QRectF(3.6, 3.6, 16.8, 16.8))
        _line(p, 3.8, 12.0, 20.2, 12.0)
        p.save()
        path = QPainterPath()
        path.moveTo(12.0, 3.8)
        path.cubicTo(7.4, 8.2, 7.4, 15.8, 12.0, 20.2)
        path.cubicTo(16.6, 15.8, 16.6, 8.2, 12.0, 3.8)
        p.drawPath(path)
        p.restore()
    elif name == "settings":
        for i, y in enumerate((8.0, 12.0, 16.0)):
            _line(p, 4.0, y, 20.0, y)
            cx = (9.0, 15.0, 7.0)[i]
            p.save()
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(cx - 2.3, y - 2.3, 4.6, 4.6))
            p.restore()
    elif name == "check":
        _poly(p, [(5.2, 12.6), (9.8, 17.2), (18.8, 6.8)])
    elif name == "hourglass":
        # 纯标记版（悬浮球/托盘用）：上下梁 + 双三角，无外框
        _line(p, 5.4, 4.6, 18.6, 4.6)
        _line(p, 5.4, 19.4, 18.6, 19.4)
        p.drawPolygon(QPolygonF([QPointF(6.6, 5.4), QPointF(17.4, 5.4), QPointF(12.0, 11.4)]))
        p.drawPolygon(QPolygonF([QPointF(6.6, 18.6), QPointF(17.4, 18.6), QPointF(12.0, 12.6)]))
    elif name == "copy":
        p.drawRoundedRect(QRectF(8.0, 8.0, 11.5, 11.5), 2.0, 2.0)
        _poly(p, [(15.5, 8.0), (15.5, 5.0), (5.0, 5.0), (5.0, 15.5), (8.0, 15.5)])
    elif name == "trash":
        _line(p, 4.5, 7.0, 19.5, 7.0)
        _poly(p, [(9.5, 7.0), (9.5, 4.8), (14.5, 4.8), (14.5, 7.0)])
        p.drawRoundedRect(QRectF(6.5, 7.0, 11.0, 12.5), 1.8, 1.8)
        _line(p, 10.2, 10.2, 10.2, 16.2)
        _line(p, 13.8, 10.2, 13.8, 16.2)
    elif name == "broom":
        _line(p, 18.5, 5.5, 11.5, 12.5)
        p.drawPolygon(QPolygonF([QPointF(10.0, 11.0), QPointF(13.0, 14.0), QPointF(8.5, 19.2), QPointF(4.8, 15.5)]))
    elif name == "eye_off":
        path = QPainterPath()
        path.moveTo(3.5, 12.0)
        path.cubicTo(7.0, 6.8, 17.0, 6.8, 20.5, 12.0)
        path.cubicTo(17.0, 17.2, 7.0, 17.2, 3.5, 12.0)
        p.drawPath(path)
        p.drawEllipse(QRectF(9.8, 9.8, 4.4, 4.4))
        _line(p, 4.5, 19.5, 19.5, 4.5)
    elif name == "image":
        p.drawRoundedRect(QRectF(4.0, 5.0, 16.0, 14.0), 2.4, 2.4)
        p.drawEllipse(QRectF(7.2, 7.8, 3.0, 3.0))
        _poly(p, [(4.5, 17.2), (10.2, 12.2), (14.0, 15.5), (16.8, 13.2), (19.5, 16.8)])
    elif name == "refresh":
        p.drawArc(QRectF(5.0, 5.0, 14.0, 14.0), 30 * 16, 300 * 16)
        _poly(p, [(15.2, 4.6), (18.8, 5.8), (17.2, 9.2)])


def glyph_pixmap(name: str, size: int = 18, color: str = "#FFFFFF", dpr: float = 2.0) -> QPixmap:
    px = max(8, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(px / 24.0, px / 24.0)
        pen = QPen(QColor(color))
        pen.setWidthF(1.9)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        _draw_glyph(p, name)
    finally:
        p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def glyph_icon(name: str, size: int = 18, color: str = "#FFFFFF", dpr: float = 2.0) -> QIcon:
    return QIcon(glyph_pixmap(name, size, color, dpr))


# --------------------------------------------------------------------------- #
# 语言圆形徽标（简化国旗，20px 可辨）
# --------------------------------------------------------------------------- #
def _rounded_clip(p: QPainter, rect: QRectF, radius: float) -> None:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.setClipPath(path)


def _star(p: QPainter, cx: float, cy: float, r: float, color: QColor) -> None:
    import math
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.42
        pts.append(QPointF(cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(QPolygonF(pts))


def flag_pixmap(code: str, size: int = 20, dpr: float = 2.0) -> QPixmap:
    px = max(8, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(px / 20.0, px / 20.0)
        code = (code or "").upper()
        rect = QRectF(1.0, 1.0, 18.0, 18.0)
        _rounded_clip(p, rect, 9.0)  # 圆形裁切

        if code == "US":
            p.fillRect(rect, QColor("#FFFFFF"))
            for i in range(7):
                p.fillRect(QRectF(1.0, 1.0 + i * (18.0 / 7), 18.0, 18.0 / 14), QColor("#D7263D"))
            p.fillRect(QRectF(1.0, 1.0, 9.6, 8.6), QColor("#2A3F7E"))
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
            for r in range(2):
                for c in range(3):
                    p.drawEllipse(QRectF(2.4 + c * 2.6, 2.6 + r * 2.4, 1.3, 1.3))
        elif code == "GB":
            p.fillRect(rect, QColor("#1F2E63"))
            pen = QPen(QColor("#FFFFFF"), 4.0)
            p.setPen(pen)
            p.drawLine(QPointF(1, 1), QPointF(19, 19))
            p.drawLine(QPointF(19, 1), QPointF(1, 19))
            pen.setColor(QColor("#C8102E"))
            pen.setWidthF(1.8)
            p.setPen(pen)
            p.drawLine(QPointF(1, 1), QPointF(19, 19))
            p.drawLine(QPointF(19, 1), QPointF(1, 19))
            p.setPen(QPen(QColor("#FFFFFF"), 5.4))
            p.drawLine(QPointF(10, 1), QPointF(10, 19))
            p.drawLine(QPointF(1, 10), QPointF(19, 10))
            p.setPen(QPen(QColor("#C8102E"), 3.0))
            p.drawLine(QPointF(10, 1), QPointF(10, 19))
            p.drawLine(QPointF(1, 10), QPointF(19, 10))
        elif code == "CN":
            p.fillRect(rect, QColor("#C8102E"))
            _star(p, 7.0, 7.0, 4.6, QColor("#F5C542"))
            for (x, y) in ((12.4, 4.0), (13.6, 7.0), (12.9, 10.0), (10.6, 12.4)):
                _star(p, x, y, 1.5, QColor("#F5C542"))
        elif code == "JP":
            p.fillRect(rect, QColor("#FFFFFF"))
            p.setBrush(QColor("#BC002D"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(5.2, 5.2, 9.6, 9.6))
        elif code == "MY":
            p.fillRect(rect, QColor("#FFFFFF"))
            for i in range(7):
                p.fillRect(QRectF(1.0, 1.0 + i * (18.0 / 7), 18.0, 18.0 / 14), QColor("#CC0001"))
            p.fillRect(QRectF(1.0, 1.0, 9.8, 9.2), QColor("#010066"))
            p.setBrush(QColor("#FFCC00"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(2.6, 2.6, 5.2, 5.2))
            p.setBrush(QColor("#010066"))
            p.drawEllipse(QRectF(3.6, 2.9, 4.6, 4.6))
            _star(p, 7.4, 5.2, 2.0, QColor("#FFCC00"))
        elif code == "KR":
            p.fillRect(rect, QColor("#FFFFFF"))
            p.setBrush(QColor("#CD2E3A"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPie(QRectF(5.0, 5.0, 10.0, 10.0), 0, 180 * 16)
            p.setBrush(QColor("#0047A0"))
            p.drawPie(QRectF(5.0, 5.0, 10.0, 10.0), 180 * 16, 180 * 16)
        elif code == "RU":
            p.fillRect(QRectF(1.0, 1.0, 18.0, 6.0), QColor("#FFFFFF"))
            p.fillRect(QRectF(1.0, 7.0, 18.0, 6.0), QColor("#0039A6"))
            p.fillRect(QRectF(1.0, 13.0, 18.0, 6.0), QColor("#D52B1E"))
        else:
            p.fillRect(rect, QColor("#4A4560"))
            p.setPen(QPen(QColor("#FFFFFF"), 1.6))
            p.drawEllipse(QRectF(5.0, 5.0, 10.0, 10.0))
            p.drawLine(QPointF(5, 10), QPointF(15, 10))
        p.setClipping(False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        p.drawEllipse(QRectF(0.5, 0.5, 19.0, 19.0))
    finally:
        p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def item_pixmap(spec: Optional[str], size: int = 20, color: str = "#FFFFFF", dpr: float = 2.0) -> QPixmap:
    """侧栏项图标统一入口：glyph:xxx / flag:US / 图片路径 / 其它文字回退为空。"""
    s = (spec or "").strip()
    if s.startswith("glyph:"):
        return glyph_pixmap(s.split(":", 1)[1], size, color, dpr)
    if s.startswith("flag:"):
        return flag_pixmap(s.split(":", 1)[1], size, dpr=dpr)
    if s and not s.startswith(("📁",)) and Path(s).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".ico"):
        pm = QPixmap(s)
        if not pm.isNull():
            pm = pm.scaled(size * 2, size * 2, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            return pm
    return QPixmap()
