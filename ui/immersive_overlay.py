#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
模块一：单次原地浸染翻译悬浮层（即用即走 + 归档至翻译墙）
交互规范（用户需求书原文）：
- 松开鼠标后不弹任何独立软件窗口，译文直接渲染在屏幕绝对坐标的原位置
- 浸染层激活期间拦截鼠标事件；阅读完毕在屏幕任意位置双击 或 按 Esc 销毁
- 销毁的同一毫秒把本次翻译的原图 + 译文静默推入翻译墙归档
"""
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ui.region_selector import pil_to_pixmap


class ImmersiveOverlay(QWidget):
    """
    原地浸染层：
    - rendered_image: 已完成"抹原文+绘译文"的选区 PIL 图
    - on_dismiss(overlay): 销毁回调（控制器负责归档翻译墙）
    双击 / Esc 均触发销毁；鼠标事件全部被本层拦截。
    """

    def __init__(
        self,
        rendered_image: Any,
        logical_rect,
        on_dismiss: Callable[["ImmersiveOverlay"], None],
        info_note: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_dismiss = on_dismiss
        self._info_note = info_note
        self._dismissed = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(logical_rect)
        self._pixmap: QPixmap = pil_to_pixmap(rendered_image)

        # 可见的关闭抓手：旧版只靠双击/Esc，焦点一丢用户就以为“卡死关不掉”
        self._hint = QFrame(self)
        self._hint.setStyleSheet(
            "QFrame { background:rgba(20,24,36,215); border:1px solid rgba(255,255,255,55);"
            " border-radius: 8px; }"
            "QLabel { color:#F2F5FF; background:transparent; border:none; font-size:11px; }"
            "QPushButton { color:#FFB4C8; background:transparent; border:none;"
            " font-size:14px; font-weight:700; padding:0 4px; }"
            "QPushButton:hover { color:#FFFFFF; background:#E23E6B; border-radius: 8px; }"
        )
        hl = QHBoxLayout(self._hint)
        hl.setContentsMargins(8, 4, 4, 4)
        hl.setSpacing(8)
        tip = QLabel(self._info_note or "双击任意位置 / Esc 关闭，并自动归档翻译墙")
        btn = QPushButton("✕")
        # 触控热区 44x44（视觉仍 24x22，规范「点击热区放大」）
        btn.setFixedSize(24, 22)
        btn.setMinimumSize(44, 44)
        btn.setToolTip("关闭浸染层并归档（也可双击 / Esc）")
        btn.clicked.connect(self.dismiss)
        hl.addWidget(tip)
        hl.addWidget(btn)
        self._hint.adjustSize()
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self._hint.hide)
        self._info_until_ms = 3200

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)
        painter.end()

    def _place_hint(self) -> None:
        if not hasattr(self, "_hint"):
            return
        self._hint.adjustSize()
        w = min(max(180, self._hint.sizeHint().width()), max(120, self.width() - 12))
        self._hint.setFixedWidth(w)
        x = max(0, self.width() - w - 6)
        y = max(0, self.height() - self._hint.sizeHint().height() - 6)
        self._hint.move(x, y)
        self._hint.raise_()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._place_hint()
        self._hint.show()
        self._hint_timer.start(self._info_until_ms)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_hint()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.dismiss()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 单击也吞掉（拦截鼠标事件，防止穿透到底层应用误操作）
        event.accept()

    def dismiss(self) -> None:
        if self._dismissed:
            return
        self._dismissed = True
        self.hide()
        self.deleteLater()
        try:
            self._on_dismiss(self)
        except Exception:
            pass

    @property
    def dismissed(self) -> bool:
        return self._dismissed
