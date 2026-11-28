#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EmptyState —— 高定智能缺省页（原子母版）。

《软件通用要求 · 智能缺省页 / 空状态亲和力》：
    严禁只丢下一句"暂无数据"！必须配以精致的线性插画、
    清晰的原因解释以及一个明确的"刷新/重试"按钮。

实现要点：
- 插画：QPainter 手绘纤细线性 SVG 风格（stroke 1.75，圆头圆角），零外部资源
- 纹理：低饱和（对比度 <= 3:1，绝不喧宾夺主）
- 三要素齐备：插画 + 原因 + CTA（缺一不可）
- 四种语义场景：empty / no_result / offline / error
"""
from enum import Enum
from typing import Callable, Dict, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import tokens as TK
from ..motion import press_scale, release_scale


class EmptyKind(str, Enum):
    EMPTY = "empty"          # 从未创建
    NO_RESULT = "no_result"  # 筛选/搜索无果
    OFFLINE = "offline"      # 网络断开
    ERROR = "error"          # 接口报错


# 每种场景的默认文案（克制到极致，一句话说清原因 + 一句话给出下一步）
_DEFAULTS: Dict[str, Dict[str, str]] = {
    EmptyKind.EMPTY: {
        "title": "还没有内容",
        "desc": "输入文字后按 Enter 即可开始。",
        "cta": "开始输入",
    },
    EmptyKind.NO_RESULT: {
        "title": "没有匹配结果",
        "desc": "换个关键词，或清除筛选条件。",
        "cta": "清除筛选",
    },
    EmptyKind.OFFLINE: {
        "title": "网络已断开",
        "desc": "检查连接后重试，本地内容仍可查看。",
        "cta": "重新连接",
    },
    EmptyKind.ERROR: {
        "title": "加载失败",
        "desc": "服务暂时不可用，请稍后重试。",
        "cta": "刷新重试",
    },
}


class _Illustration(QWidget):
    """纤细线性插画：按场景绘制不同图形，统一 stroke 1.75 / 圆头圆角。"""

    SIZE = 96
    STROKE = 1.75

    def __init__(self, kind: EmptyKind, theme: Optional[Dict[str, str]],
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._kind = kind
        self.T = theme or {}
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        T = self.T
        # 低饱和度：深色模式稍亮一档，浅色模式用 tertiary 灰
        col = QColor(T.get("text_tertiary", "#B0B0B5"))
        accent = QColor(T.get("accent_primary", "#007AFF"))

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(col)
        pen.setWidthF(self.STROKE)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        s = float(self.SIZE)
        c = s / 2.0

        if self._kind == EmptyKind.EMPTY:
            # 一张空卡片 + 内部两条短横线
            card = QRectF(c - 26, c - 20, 52, 40)
            path = QPainterPath()
            path.addRoundedRect(card, 8, 8)
            p.drawPath(path)
            p.drawLine(QPointF(c - 16, c - 6), QPointF(c + 4, c - 6))
            p.drawLine(QPointF(c - 16, c + 2), QPointF(c + 10, c + 2))
            p.drawLine(QPointF(c - 16, c + 10), QPointF(c - 2, c + 10))

        elif self._kind == EmptyKind.NO_RESULT:
            # 放大镜 + 内部无内容
            p.drawEllipse(QPointF(c - 4, c - 4), 18.0, 18.0)
            p.drawLine(QPointF(c + 9, c + 9), QPointF(c + 22, c + 22))
            p.drawLine(QPointF(c - 12, c - 4), QPointF(c + 4, c - 4))

        elif self._kind == EmptyKind.OFFLINE:
            # 断开的云 + 一道斜杠
            path = QPainterPath()
            path.moveTo(c - 24, c + 8)
            path.cubicTo(c - 30, c + 8, c - 30, c - 4, c - 20, c - 4)
            path.cubicTo(c - 20, c - 16, c - 2, c - 18, c + 2, c - 8)
            path.cubicTo(c + 14, c - 10, c + 22, c - 2, c + 18, c + 8)
            p.drawPath(path)
            pen2 = QPen(QColor(T.get("semantic_danger", "#FF3B30")))
            pen2.setWidthF(self.STROKE)
            pen2.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen2)
            p.drawLine(QPointF(c - 14, c + 18), QPointF(c + 14, c - 18))

        else:  # ERROR
            # 惊叹三角
            path = QPainterPath()
            path.moveTo(c, c - 22)
            path.lineTo(c + 24, c + 18)
            path.lineTo(c - 24, c + 18)
            path.closeSubpath()
            p.drawPath(path)
            pen2 = QPen(QColor(T.get("semantic_warning", "#FF9500")))
            pen2.setWidthF(self.STROKE)
            pen2.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen2)
            p.drawLine(QPointF(c, c - 8), QPointF(c, c + 4))
            p.drawPoint(QPointF(c, c + 12))

        p.end()


class EmptyState(QWidget):
    """缺省页母版：插画 + 标题 + 原因 + 单一 CTA。"""

    def __init__(
        self,
        theme: Optional[Dict[str, str]] = None,
        kind: EmptyKind = EmptyKind.EMPTY,
        title: str = "",
        desc: str = "",
        cta_text: str = "",
        on_action: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.T = theme or {}
        self._kind = kind
        self._on_action = on_action
        defaults = _DEFAULTS.get(kind, _DEFAULTS[EmptyKind.EMPTY])

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        v = QVBoxLayout(self)
        v.setContentsMargins(
            TK.SPACE["6"], TK.SPACE["8"], TK.SPACE["6"], TK.SPACE["8"]
        )
        v.setSpacing(TK.SPACE["4"])       # 16px

        v.addStretch(1)

        # 1) 插画（居中）
        ill = _Illustration(kind, self.T, self)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(ill, 0, Qt.AlignmentFlag.AlignCenter)
        row.addStretch(1)
        v.addLayout(row)

        # 2) 标题：17px semibold（有字重）
        self.title_label = QLabel(title or defaults["title"], self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"color:{self.T.get('text_primary', '#1D1D1F')};"
            f" font-size:{TK.TYPE_SCALE['headline']}px;"
            f" font-weight:{TK.FONT_WEIGHT['semibold']};"
            f" background:transparent; border:none;"
        )
        v.addWidget(self.title_label)

        # 3) 原因说明：13px regular，AA 安全灰
        self.desc_label = QLabel(desc or defaults["desc"], self)
        self.desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc_label.setWordWrap(True)
        self.desc_label.setStyleSheet(
            f"color:{self.T.get('text_placeholder', '#6E6E73')};"
            f" font-size:{TK.TYPE_SCALE['footnote']}px;"
            f" background:transparent; border:none;"
        )
        v.addWidget(self.desc_label)

        v.addSpacing(TK.SPACE["2"])       # 8px

        # 4) 唯一 CTA（此屏唯一强调色，符合"单一焦点"）
        self.cta_button = QPushButton(cta_text or defaults["cta"], self)
        self.cta_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cta_button.setMinimumHeight(TK.TOUCH_MIN)
        self.cta_button.setMinimumWidth(TK.snap(120))
        r = TK.RADIUS["sm"]
        fill = self.T.get("accent_primary_fill", "#0066CC")
        hover = self.T.get("primary_hover", "#0A84FF")
        self.cta_button.setStyleSheet(
            f"QPushButton {{ background:{fill}; color:#FFFFFF; border:none;"
            f" border-radius:{r}px; font-size:{TK.TYPE_SCALE['footnote']}px;"
            f" font-weight:600; padding:{TK.snap(8)}px {TK.snap(20)}px; }}"
            f"QPushButton:hover {{ background:{hover}; }}"
            f"QPushButton:focus {{ outline:none; }}"
        )
        self.cta_button.clicked.connect(self._fire)
        self.cta_button.pressed.connect(lambda: press_scale(self.cta_button))
        self.cta_button.released.connect(lambda: release_scale(self.cta_button))

        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.addStretch(1)
        brow.addWidget(self.cta_button, 0, Qt.AlignmentFlag.AlignCenter)
        brow.addStretch(1)
        v.addLayout(brow)

        v.addStretch(1)

    def _fire(self) -> None:
        cb = self._on_action
        if callable(cb):
            try:
                cb()
                return
            except Exception:
                pass

    def set_action(self, cb: Callable[[], None]) -> None:
        self._on_action = cb