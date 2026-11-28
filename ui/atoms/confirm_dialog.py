#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ConfirmDialog —— 破坏性操作二次确认框（原子母版）。

《软件通用要求 · 破坏性操作二次确认》：
    凡涉及"删除、注销、清空"等不可逆行为，禁止一键执行。
    必须弹出居中高亮提示框（Dialog），确认按钮强制使用警示红 #FF3B30。
《软件通用要求 · 文案极致精简》：
    标题直接写「删除此文件？」，绝不写「您确定要删除这个高价值的文件吗？」
《MASTER DIRECTIVE · 快捷键闭环》：
    Modal/Dialog 必须支持 Esc 关闭 + 点击毛玻璃遮罩层关闭。

实现要点：
- 无边框 + 半透明窗口：外层画「遮罩 + 多层弥散阴影 + 纯白卡片 + 0.5px 微光内边框」
- 卡片圆角 24px（tokens.RADIUS.lg）
- 关闭路径三条：Esc / 点遮罩 / 点取消。全部返回 False，安全默认。
- 确认键不被默认聚焦（防误触回车直接删数据），默认焦点在「取消」。
"""
from typing import Dict, Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import tokens as TK
from ..motion import press_scale, release_scale

SHADOW_MARGIN = 24      # 卡片四周留给弥散阴影的画布边距
CARD_WIDTH = 360        # 卡片宽度（栅格 4 的倍数）


class ConfirmDialog(QDialog):
    """通用确认弹窗。danger=True 时确认键为警示红。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        theme: Optional[Dict[str, str]] = None,
        title: str = "确认操作？",
        message: str = "",
        confirm_text: str = "确认",
        cancel_text: str = "取消",
        danger: bool = True,
    ) -> None:
        super().__init__(parent)
        self.T: Dict[str, str] = dict(theme or {})
        self._danger = bool(danger)
        self._result_confirmed = False
        self._card: Optional[QWidget] = None
        self._radius = TK.RADIUS["lg"]

        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setWindowTitle(title)

        self._build(title, message, confirm_text, cancel_text)
        self._fit_geometry(parent)

    # ------------------------------------------------------------------ #
    # UI 构建
    # ------------------------------------------------------------------ #
    def _build(self, title: str, message: str, confirm_text: str, cancel_text: str) -> None:
        T = self.T
        outer = QVBoxLayout(self)
        m = TK.snap(SHADOW_MARGIN)
        outer.setContentsMargins(m, m, m, m)
        outer.setSpacing(0)

        card = QWidget(self)
        card.setObjectName("confirmCard")
        self._card = card
        outer.addWidget(card)

        v = QVBoxLayout(card)
        pad = TK.SPACE["6"]                       # 24px 卡片内边距
        v.setContentsMargins(pad, pad, pad, pad)
        v.setSpacing(TK.SPACE["3"])               # 12px

        # 标题：17px Bold（形成字重反差）
        self._title = QLabel(title, card)
        self._title.setWordWrap(True)
        self._title.setStyleSheet(
            f"color:{T.get('text_primary', '#1D1D1F')};"
            f" font-size:{TK.TYPE_SCALE['headline']}px;"
            f" font-weight:{TK.FONT_WEIGHT['bold']};"
            f" background:transparent; border:none;"
        )
        v.addWidget(self._title)

        # 说明：13px Regular，行高 1.45 由 QLabel 的富文本 span 控制
        self._message = QLabel(message, card)
        self._message.setWordWrap(True)
        self._message.setTextFormat(Qt.TextFormat.RichText)
        self._message.setText(
            f"<span style='line-height:{TK.LINE_HEIGHT_BODY}'>"
            f"{self._escape(message)}</span>"
        )
        self._message.setStyleSheet(
            f"color:{T.get('text_placeholder', '#6E6E73')};"
            f" font-size:{TK.TYPE_SCALE['footnote']}px;"
            f" background:transparent; border:none;"
        )
        if not message:
            self._message.hide()
        v.addWidget(self._message)

        v.addSpacing(TK.SPACE["4"])               # 16px 呼吸

        # 按钮行：次要操作在左（弱化），主操作在右
        row = QHBoxLayout()
        row.setSpacing(TK.SPACE["2"])             # 8px
        row.addStretch(1)

        self.btn_cancel = QPushButton(cancel_text, card)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setMinimumHeight(TK.TOUCH_MIN)
        self.btn_cancel.setStyleSheet(self._ghost_qss())
        self.btn_cancel.clicked.connect(self.reject)
        row.addWidget(self.btn_cancel)

        self.btn_confirm = QPushButton(confirm_text, card)
        self.btn_confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm.setMinimumHeight(TK.TOUCH_MIN)
        self.btn_confirm.setStyleSheet(self._action_qss())
        self.btn_confirm.clicked.connect(self._on_confirm)
        row.addWidget(self.btn_confirm)

        v.addLayout(row)

        # 按压微缩反馈（scale 0.97）
        for btn in (self.btn_cancel, self.btn_confirm):
            btn.pressed.connect(lambda b=btn: press_scale(b, config=None))
            btn.released.connect(lambda b=btn: release_scale(b, config=None))

        # 默认焦点在「取消」——破坏性操作绝不被回车误触
        QTimer.singleShot(0, self.btn_cancel.setFocus)

    def _escape(self, text: str) -> str:
        return (
            (text or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    def _ghost_qss(self) -> str:
        T = self.T
        is_dark = bool(T.get("is_dark"))
        bg = "rgba(118,118,128,0.24)" if is_dark else "rgba(118,118,128,0.12)"
        hover = "rgba(118,118,128,0.34)" if is_dark else "rgba(118,118,128,0.18)"
        r = TK.RADIUS["sm"]
        return (
            f"QPushButton {{ background:{bg};"
            f" color:{T.get('text_primary', '#1D1D1F')};"
            f" border:none; border-radius:{r}px;"
            f" font-size:{TK.TYPE_SCALE['footnote']}px;"
            f" padding:{TK.snap(8)}px {TK.snap(16)}px; min-width:64px; }}"
            f"QPushButton:hover {{ background:{hover}; }}"
            f"QPushButton:focus {{ outline:none;"
            f" border:1px solid {T.get('accent_primary', '#007AFF')}; }}"
        )

    def _action_qss(self) -> str:
        T = self.T
        fill = (
            T.get("semantic_danger", "#FF3B30")
            if self._danger
            else T.get("accent_primary_fill", "#0066CC")
        )
        hover = "#E0342B" if self._danger else T.get("primary_hover", "#0A84FF")
        r = TK.RADIUS["sm"]
        return (
            f"QPushButton {{ background:{fill}; color:#FFFFFF;"
            f" border:none; border-radius:{r}px;"
            f" font-size:{TK.TYPE_SCALE['footnote']}px; font-weight:600;"
            f" padding:{TK.snap(8)}px {TK.snap(16)}px; min-width:64px; }}"
            f"QPushButton:hover {{ background:{hover}; }}"
            f"QPushButton:disabled {{ background:{T.get('chip_border', '#B0B0B5')}; }}"
        )

    # ------------------------------------------------------------------ #
    # 绘制：遮罩 + 弥散阴影 + 纯白卡片 + 微光内边框
    # ------------------------------------------------------------------ #
    def _card_rect(self) -> QRectF:
        m = TK.snap(SHADOW_MARGIN)
        return QRectF(self.rect()).adjusted(m, m, -m, -m)

    def paintEvent(self, event) -> None:  # noqa: N802
        T = self.T
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1) 毛玻璃遮罩层（半透明，点它关闭）
        scrim = QColor(0, 0, 0, 46)          # ~18% 黑
        p.fillRect(self.rect(), scrim)

        card = self._card_rect()
        r = float(self._radius)

        # 2) 多层超低透明弥散阴影（浅色模式）；深色模式用提亮替代
        if not T.get("is_dark"):
            layers = ((TK.snap(16), 6), (TK.snap(8), 12), (TK.snap(4), 18))
            for grow, alpha in layers:
                g = card.adjusted(-grow, -grow, grow, grow)
                path = QPainterPath()
                path.addRoundedRect(g, r + grow, r + grow)
                p.fillPath(path, QColor(0, 0, 0, alpha))

        # 3) 卡片主体（半透明白 = 玻璃底；深色为 #2C2C2E）
        base = QColor(255, 255, 255, 242) if not T.get("is_dark") else QColor(44, 44, 46, 250)
        path = QPainterPath()
        path.addRoundedRect(card, r, r)
        p.fillPath(path, base)

        # 4) 0.5px 微光内边框（模拟玻璃受光面）
        glow = QColor(0, 0, 0, 15) if not T.get("is_dark") else QColor(255, 255, 255, 20)
        pen = QPen(glow)
        pen.setWidthF(1.0)
        p.setPen(pen)
        inner = card.adjusted(0.5, 0.5, -0.5, -0.5)
        p.drawRoundedRect(inner, r, r)

        # 5) 顶缘高光（1px 更亮的一条）
        p.setPen(Qt.PenStyle.NoPen)
        p.end()

    # ------------------------------------------------------------------ #
    # 交互：Esc / 点遮罩 / 回车
    # ------------------------------------------------------------------ #
    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.reject()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # 破坏性操作禁止回车确认，回车等价「取消」
            if self._danger:
                self.reject()
            else:
                self.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 点在卡片外 = 点遮罩 → 关闭
        try:
            if not self._card_rect().contains(QRectF(event.position(), QRectF().size())):
                self.reject()
                return
        except Exception:
            pass
        super().mousePressEvent(event)

    def _on_confirm(self) -> None:
        self._result_confirmed = True
        self.accept()

    def accept(self) -> None:  # noqa: N802
        self._result_confirmed = True
        super().accept()

    # ------------------------------------------------------------------ #
    # 几何：居中于父窗口
    # ------------------------------------------------------------------ #
    def _fit_geometry(self, parent: Optional[QWidget]) -> None:
        m = TK.snap(SHADOW_MARGIN) * 2
        hint = self.sizeHint()
        w = max(TK.snap(CARD_WIDTH) + m, hint.width())
        h = max(TK.snap(180) + m, hint.height())
        self.resize(w, h)
        if parent is not None:
            try:
                geo = parent.geometry()
                self.move(
                    geo.x() + (geo.width() - w) // 2,
                    geo.y() + (geo.height() - h) // 2,
                )
            except Exception:
                pass


# ---------------------------------------------------------------------- #
# 便捷函数
# ---------------------------------------------------------------------- #
def confirm(
    parent: Optional[QWidget] = None,
    theme: Optional[Dict[str, str]] = None,
    title: str = "确认操作？",
    message: str = "",
    confirm_text: str = "确认",
    danger: bool = True,
) -> bool:
    """弹出确认框，返回用户是否确认。默认危险样式。"""
    dlg = ConfirmDialog(
        parent=parent,
        theme=theme,
        title=title,
        message=message,
        confirm_text=confirm_text,
        danger=danger,
    )
    dlg.exec()
    return bool(dlg._result_confirmed)


def alert(
    parent: Optional[QWidget] = None,
    theme: Optional[Dict[str, str]] = None,
    title: str = "提示",
    message: str = "",
    confirm_text: str = "好",
) -> None:
    """单按钮提示框（非破坏性，蓝色确认）。"""
    dlg = ConfirmDialog(
        parent=parent,
        theme=theme,
        title=title,
        message=message,
        confirm_text=confirm_text,
        cancel_text="关闭",
        danger=False,
    )
    dlg.exec()