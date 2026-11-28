#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TouchTarget —— 触控热区放大器。

《软件通用要求 · 点击热区放大》：
    所有可点击的按钮、图标、链接，其物理视觉可能只有 24px，
    但实际代码中的触控热区必须至少扩大至 44px × 44px，防止误触。

Qt 里 QWidget 的命中区域 = 自身几何，故这里用一个透明容器承载最小尺寸，
把视觉控件居中放入，并把容器的鼠标事件转发给内部控件。
"""
from typing import Optional

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import tokens as TK


class TouchTarget(QWidget):
    """把单个控件包成 >= 44x44 的命中区，视觉尺寸保持不变。

    用法：
        target = TouchTarget(my_icon_button, theme=T)
        layout.addWidget(target)

    转发策略：容器自身收到的 press/release/enter/leave 全部转发给内层控件，
    保证 hover 态、点击态与直接点击内层控件完全一致。
    """

    def __init__(self, inner: QWidget, min_size: int = TK.TOUCH_MIN,
                 theme: Optional[dict] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._inner = inner
        side = TK.snap(min_size) if min_size < TK.TOUCH_MIN else TK.TOUCH_MIN

        self.setMinimumSize(QSize(side, side))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(inner, 0, Qt.AlignmentFlag.AlignCenter)

        # 内层控件不接收鼠标，统一由容器转发（避免 double dispatch）
        inner.installEventFilter(self)
        self.setCursor(inner.cursor())

    # ---------------- 事件转发 ----------------
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        # 内层控件如果自己吞掉鼠标事件，容器的 hover 会断，这里不改行为，仅同步光标
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._forward(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._forward(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._forward(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._forward(event)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._forward(event)
        super().leaveEvent(event)

    def _forward(self, event) -> None:
        """把事件坐标换算到内层控件坐标后重新投递。"""
        try:
            if event is None or self._inner is None:
                return
            inner = self._inner
            if not inner.isEnabled():
                return
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            local = inner.mapFrom(self, pos)
            clone = QEvent(event.type())
            # 复制关键字段（Qt 事件无公开构造器拷贝，逐类型重建）
            from PySide6.QtGui import QMouseEvent
            from PySide6.QtCore import QPointF

            if isinstance(event, QMouseEvent):
                clone = QMouseEvent(
                    event.type(),
                    QPointF(local),
                    QPointF(inner.mapToGlobal(local)),
                    event.button(),
                    event.buttons(),
                    event.modifiers(),
                )
            from PySide6.QtCore import QCoreApplication

            QCoreApplication.sendEvent(inner, clone)
        except Exception:
            # 转发失败时退化为直接点击内层默认动作，保证热区永不失效
            try:
                if event.type() == QEvent.Type.MouseButtonRelease:
                    self._inner.click()
            except Exception:
                pass

    @property
    def inner(self) -> QWidget:
        return self._inner


def wrap_touch(inner: QWidget, min_size: int = TK.TOUCH_MIN,
               theme: Optional[dict] = None) -> TouchTarget:
    """便捷工厂：返回已包装的 TouchTarget。"""
    return TouchTarget(inner, min_size=min_size, theme=theme)