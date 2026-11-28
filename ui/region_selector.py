#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全屏冻结框选器（模块一/二/三共用入口）
交互规范（用户需求书原文）：
- 触发瞬间当前屏幕画面冻结（整屏截图作为背景），全屏半透明遮罩 + 十字准星光标
- 拖拽框选目标区域；Esc 取消；松开鼠标回调选区
"""
from typing import Any, Callable, Optional

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from core import screen_capture
from ui.dpi_mapping import collect_screen_descriptors


def pil_to_pixmap(pil_image: Any) -> QPixmap:
    """PIL Image -> QPixmap（物理像素）"""
    from PIL import Image

    if pil_image.mode in ("RGBA", "LA") or "transparency" in pil_image.info:
        pil_image = pil_image.convert("RGBA")
        w, h = pil_image.size
        img = QImage(pil_image.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888)
        return QPixmap.fromImage(img.copy())

    if pil_image.mode != "RGB":
        pil_image = pil_image.convert("RGB")
    w, h = pil_image.size
    img = QImage(pil_image.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


class RegionSelector(QWidget):
    """
    全屏框选器：
    - mode: 'immersive'(模块一) / 'workbench'(模块二) / 'penetrating'(模块三)
    - on_selected(bbox_physical, selector) 选区完成回调（物理像素 bbox）
    - on_cancelled() 取消回调
    """

    def __init__(
        self,
        mode: str,
        on_selected: Callable[[Any, "RegionSelector"], None],
        on_cancelled: Callable[["RegionSelector"], None],
        hint_text: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.mode = mode
        self._on_selected = on_selected
        self._on_cancelled = on_cancelled
        self._hint = hint_text or {
            "immersive": "拖拽框选要浸染翻译的区域，Esc 取消",
            "workbench": "拖拽框选截图区域，Esc 取消",
            "penetrating": "拖拽框选要锁定实时翻译的区域，Esc 取消",
        }[mode]

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._virtual_geo = QApplication.primaryScreen().virtualGeometry()
        self._dpr = QApplication.primaryScreen().devicePixelRatio()
        # 混合 DPI 多显示器：逐屏描述符（逻辑几何 + 各屏 DPR + Windows 权威物理矩形），
        # 空列表时回退主屏单一 DPR 换算（与旧版一致）
        self._screens = collect_screen_descriptors()
        self.setGeometry(self._virtual_geo)

        self._bg_pixmap: Optional[QPixmap] = None
        try:
            shot = screen_capture.grab_full_virtual_screen()
            self._bg_pixmap = pil_to_pixmap(shot)
        except Exception:
            self._bg_pixmap = None

        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._has_selection = False
        self._finished = False

    # ===== 事件 =====
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        if self._bg_pixmap is not None:
            if self._screens:
                # 逐屏贴图：每屏用自己的 DPR 对齐物理背景图，混合 DPI 下不再整体拉伸错位
                # （单屏时 dest/src 恰为整体缩放，与旧行为一致）
                ox, oy = screen_capture.physical_virtual_origin()
                vg = self._virtual_geo
                for s in self._screens:
                    lx, ly, lw, lh = (int(v) for v in s["logical"])
                    px, py, pw, ph = (int(v) for v in s["physical"])
                    dest = QRect(lx - vg.x(), ly - vg.y(), lw, lh)
                    src = QRect(px - ox, py - oy, pw, ph)
                    painter.drawPixmap(dest, self._bg_pixmap, src)
            else:
                painter.drawPixmap(self.rect(), self._bg_pixmap)
        else:
            painter.fillRect(self.rect(), QColor(24, 28, 36))
        # 半透明暗化遮罩
        painter.fillRect(self.rect(), QColor(0, 0, 0, 70))
        if self._origin and self._current:
            sel = QRect(self._origin, self._current).normalized()
            # 选区内还原原始画面（挖亮）
            if self._bg_pixmap is not None:
                src = self._map_logical_to_pixmap(sel)
                painter.drawPixmap(sel, self._bg_pixmap, src)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            pen = QPen(QColor(0, 200, 255), 2)
            painter.setPen(pen)
            painter.drawRect(sel)
            painter.setPen(QPen(QColor(255, 255, 255)))
            painter.drawText(
                sel.right() - 180, sel.top() - 8 if sel.top() > 24 else sel.bottom() + 20,
                190, 20, Qt.AlignmentFlag.AlignRight,
                f"{sel.width()} × {sel.height()}  |  {self._hint}",
            )
        painter.end()

    def _map_logical_to_pixmap(self, logical_rect: QRect) -> QRect:
        """逻辑坐标 -> 背景大图像素坐标（逐屏换算到物理 bbox 后平移虚拟桌面原点）"""
        if self._bg_pixmap is None:
            return QRect(0, 0, 1, 1)
        bbox = None
        if self._screens:
            bbox = screen_capture.logical_rect_to_physical_bbox_multi(logical_rect, self._screens)
        if bbox is not None:
            ox, oy = screen_capture.physical_virtual_origin()
            x = int(bbox[0]) - ox
            y = int(bbox[1]) - oy
            w = int(bbox[2]) - int(bbox[0])
            h = int(bbox[3]) - int(bbox[1])
        else:
            dpr = self._dpr if self._dpr > 0 else 1.0
            x = int(round((logical_rect.x() - self._virtual_geo.x()) * dpr))
            y = int(round((logical_rect.y() - self._virtual_geo.y()) * dpr))
            w = int(round(logical_rect.width() * dpr))
            h = int(round(logical_rect.height() * dpr))
        # 夹取到背景图范围内，防止混合 DPI 下越界
        pm_w, pm_h = self._bg_pixmap.width(), self._bg_pixmap.height()
        x = max(0, min(x, pm_w - 1))
        y = max(0, min(y, pm_h - 1))
        w = max(1, min(w, pm_w - x))
        h = max(1, min(h, pm_h - y))
        return QRect(x, y, w, h)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._finish_cancel()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.globalPosition().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._origin is not None:
            self._current = event.globalPosition().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        sel = QRect(self._origin, event.globalPosition().toPoint()).normalized()
        if sel.width() < 4 or sel.height() < 4:
            self._finish_cancel()
            return
        self._has_selection = True
        bbox = None
        if self._screens:
            bbox = screen_capture.logical_rect_to_physical_bbox_multi(sel, self._screens)
        if bbox is None:
            bbox = screen_capture.logical_rect_to_physical_bbox(sel, self._virtual_geo, self._dpr)
        self._close_window()
        self._on_selected(bbox, self)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._finish_cancel()

    # ===== 收尾 =====
    def _finish_cancel(self) -> None:
        if self._finished:
            return
        self._close_window()
        self._on_cancelled(self)

    def closeEvent(self, event) -> None:  # noqa: N802
        # 被 Alt+F4/窗口管理关闭时也必须释放 SelectionSessionGuard，
        # 否则之后所有截图快捷键都会报“已有框选会话进行中”。
        if not self._finished:
            self._finished = True
            try:
                self._on_cancelled(self)
            except Exception:
                pass
        super().closeEvent(event)

    def _close_window(self) -> None:
        self._finished = True
        self.hide()
        self.deleteLater()

    def selection_confirmed(self) -> bool:
        return self._has_selection and not self._finished
