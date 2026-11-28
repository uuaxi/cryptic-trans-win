#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选区上方的轻量状态提示（纯展示，不接收鼠标，不写入翻译墙）。

用途：
- OCR/翻译需要 1~4 秒，旧版在等待期间屏幕上什么都没有，用户会以为“按了没反应”；
- OCR 识别不到文字时，旧版只写主窗状态栏（主窗可能被收起），用户同样看不到原因。

本组件只在选区中心浮出一个深色小胶囊，可自动消失；绝不拦截鼠标，也不参与截图排除逻辑。
"""
from typing import Optional

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget


class OverlayHint(QWidget):
    def __init__(
        self,
        rect: QRect,
        text: str,
        auto_close_ms: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._text = str(text or "")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close)
        self.place(rect)
        if auto_close_ms > 0:
            self._timer.start(int(auto_close_ms))

    def place(self, rect: QRect) -> None:
        width = 360
        height = 46
        try:
            screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
            avail = screen.availableGeometry()
        except Exception:
            avail = QRect(0, 0, 1920, 1080)
        width = max(220, min(width, max(160, rect.width() - 16), avail.width() - 24))
        x = rect.center().x() - width // 2
        y = rect.center().y() - height // 2
        x = min(max(avail.left() + 8, x), max(avail.left() + 8, avail.right() - width - 8))
        y = min(max(avail.top() + 8, y), max(avail.top() + 8, avail.bottom() - height - 8))
        self.setGeometry(x, y, width, height)

    def set_text(self, text: str) -> None:
        self._text = str(text or "")
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 提示条也不能被区域截图拍进去（避免被 OCR 成乱码）
        try:
            import ctypes

            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
        except Exception:
            pass

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 24, 36, 224))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 11, 11)
        painter.setPen(QColor(242, 245, 255))
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        painter.setFont(font)
        painter.drawText(self.rect().adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignCenter, self._text)
        painter.end()
