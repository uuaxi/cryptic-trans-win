#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Skeleton —— 流光骨架屏（1:1 对齐真实卡片结构）。

《软件通用要求 · 加载体验分级》：
    耗时 > 1 秒 或首屏拉取，严禁白屏或干瘪的"加载中..."文字！
    必须渲染与真实卡片结构 1:1 对齐的流光骨架屏，数据返回后平滑过渡。

实现要点：
- 纯 QPainter 绘制（不建子控件），200 张卡也不掉帧
- 每张骨架的相位随机偏移，避免整屏同步闪烁（廉价感的来源）
- QTimer 仅在有可见骨架时运行，隐藏即停（省电，笔记本友好）
- 底色/高光色来自主题令牌，深色模式自动切换
"""
import random
from typing import Dict, List, Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from .. import tokens as TK

_SHADOW_CACHE: Dict[str, Dict[str, QColor]] = {}


def _colors(theme: Optional[Dict[str, str]]) -> Dict[str, QColor]:
    """按主题取骨架三段色：底、暗、亮。"""
    T = theme or {}
    key = "dark" if T.get("is_dark") else "light"
    if key in _SHADOW_CACHE:
        return _SHADOW_CACHE[key]
    if key == "dark":
        base = QColor(44, 44, 46)       # #2C2C2E
        dim = QColor(38, 38, 40)
        hi = QColor(58, 58, 60)         # 提亮一档做流光
    else:
        base = QColor(236, 236, 238)    # #ECECEE
        dim = QColor(232, 232, 234)
        hi = QColor(247, 247, 248)      # #F7F7F8
    _SHADOW_CACHE[key] = {"base": base, "dim": dim, "hi": hi}
    return _SHADOW_CACHE[key]


class SkeletonBlock(QWidget):
    """单个骨架块（一行文字 / 一个头像 / 一个按钮）。"""

    def __init__(
        self,
        theme: Optional[Dict[str, str]] = None,
        height: int = 12,
        radius: int = TK.RADIUS["sm"],
        width_ratio: float = 1.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.T = theme or {}
        self._h = TK.snap(height)
        self._r = TK.radius(str(radius))
        self._ratio = max(0.05, min(1.0, width_ratio))
        self._phase = random.random()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self._h)

    def paintEvent(self, event) -> None:  # noqa: N802
        c = _colors(self.T)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width() * self._ratio
        if w <= 1:
            p.end()
            return
        rect = QRectF(0, 0, w, self.height())
        path = QPainterPath()
        path.addRoundedRect(rect, self._r, self._r)

        grad = QLinearGradient(0, 0, w, 0)
        span = 0.42
        start = self._phase * (1.0 + span) - span
        spots = (
            (max(0.0, start), c["dim"]),
            (max(0.0, min(1.0, start + span * 0.5)), c["hi"]),
            (min(1.0, max(0.0, start + span)), c["base"]),
            (1.0, c["base"]),
        )
        for pos, col in spots:
            grad.setColorAt(min(1.0, max(0.0, pos)), col)
        p.fillPath(path, grad)
        p.end()


class SkeletonCard(QWidget):
    """一张骨架卡片：与真实翻译气泡 1:1 对齐（标题行 + 2~3 行正文 + 底部标签）。"""

    def __init__(
        self,
        theme: Optional[Dict[str, str]] = None,
        lines: int = 3,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.T = theme or {}
        self._lines = max(1, int(lines))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        pad = TK.SPACE["4"]           # 16px
        v = QVBoxLayout(self)
        v.setContentsMargins(pad, pad, pad, pad)
        v.setSpacing(TK.SPACE["2"])   # 8px

        # 头部：语言标签（短）+ 时间（更短）
        head = QWidget(self)
        head_l = QVBoxLayout(head)
        head_l.setContentsMargins(0, 0, 0, 0)
        head_l.setSpacing(TK.SPACE["2"])
        from PySide6.QtWidgets import QHBoxLayout

        hrow = QHBoxLayout()
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.setSpacing(TK.SPACE["2"])
        hrow.addWidget(SkeletonBlock(self.T, height=12, width_ratio=0.18), 0)
        hrow.addStretch(1)
        hrow.addWidget(SkeletonBlock(self.T, height=12, width_ratio=0.12), 0)
        head_l.addLayout(hrow)
        v.addWidget(head)

        v.addSpacing(TK.SPACE["1"])

        # 正文：首行 100%，末行 62%（模拟自然换行）
        ratios: List[float] = [1.0] * (self._lines - 1) + [0.62]
        for ratio in ratios:
            v.addWidget(SkeletonBlock(self.T, height=14, width_ratio=ratio))

        v.addSpacing(TK.SPACE["2"])

        # 底部：两个动作占位
        brow = QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(TK.SPACE["2"])
        brow.addWidget(SkeletonBlock(self.T, height=20, width_ratio=0.14))
        brow.addWidget(SkeletonBlock(self.T, height=20, width_ratio=0.14))
        brow.addStretch(1)
        v.addLayout(brow)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class SkeletonWall(QWidget):
    """骨架屏容器：若干张骨架卡 + 统一流速动画。"""

    def __init__(
        self,
        theme: Optional[Dict[str, str]] = None,
        count: int = 3,
        lines: int = 3,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.T = theme or {}
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(TK.SECTION_GAP)      # 32px 模块呼吸留白

        self.cards: List[SkeletonCard] = []
        for _ in range(max(1, int(count))):
            card = SkeletonCard(self.T, lines=lines, parent=self)
            self.cards.append(card)
            v.addWidget(card)
        v.addStretch(1)

        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)        # ~60fps
        self._timer.timeout.connect(self._tick)

    # ---------------- 动画驱动 ----------------
    def _tick(self) -> None:
        self._phase = (self._phase + 0.018) % 1.0
        for card in self.cards:
            for blk in card.findChildren(SkeletonBlock):
                # 每块错开 0.06，形成整卡斜向流光
                blk._phase = (self._phase + 0.06 * self.cards.index(card)) % 1.0
                blk.update()

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    # ---------------- 可见性联动（省电） ----------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        """卡片底板：纯色 + 0.5px 微光内边框，保持与真实卡片同材质。"""
        T = self.T
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = TK.RADIUS["md"]
        for card in self.cards:
            geo = card.geometry()
            rect = QRectF(0, geo.y(), self.width(), geo.height())
            if rect.width() <= 1:
                continue
            path = QPainterPath()
            path.addRoundedRect(rect, r, r)
            bg = QColor(28, 28, 30) if T.get("is_dark") else QColor(255, 255, 255)
            p.fillPath(path, bg)
            border = QColor(255, 255, 255, 20) if T.get("is_dark") else QColor(0, 0, 0, 15)
            p.setPen(border)
            p.drawPath(path)
        p.end()