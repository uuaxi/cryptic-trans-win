#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
灵动胶囊翻译墙 · 墙体组件 v3（静默极简交互版）
- WallBubbleCard：聊天流卡片（无 meta 行/无引擎名/无触发徽章）：
  · 原文/译文/回翻均可拖选 + Ctrl+C，双击某行 = 整行复制
  · 右下角浅色时间标记「04:52 职场商务」
  · 悬停停留 2s 才浮现：右下角 📄(原文) ➡️(译文) ↩(回翻) 三个一字大小快捷复制标记
    （与最后一行文字重叠、半透明，不悬停绝不出现——翻墙浏览零打扰），
    右上角同步浮现 ❌（点击即从翻译墙删除该气泡）
  · 右键菜单：全部复制 / 删除气泡 / 清空气泡 / 收起翻译墙 / 关闭 / 固定 / 进入设置
  · 浸染上墙双图：卡片宽时左右各一图，不够宽时上下各一图
- OfflineNoticeBubble：断网显式红气泡（精简文案）
- FloatingBallWidget：桌面悬浮头像小球
全部颜色取自 ui/theme.py 主题令牌。
"""
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

WALL_MAX_CARDS = 200  # 绝对防卡死上限（实际容量按 env_config.wall_capacity() 动态裁剪）

TRIGGER_BADGES = [
    ("ImmersiveOverlay", "🎯 模块一 Alt+Q 原地浸染 · 自动上墙归档"),
    ("PenetratingOverlay", "📌 模块三 Alt+Z 穿透 · 手动钉入翻译墙"),
    ("ScreenshotWorkbench", "📷 模块二 Alt+S/A 工作台"),
    ("ReservedSlot1", "📥 预留槽位#1 截图静默上墙"),
    ("DirectToWall", "⚡ 按键弦直接上墙 (零弹窗)"),
    ("DoubleCtrl", "⌨️ 双击Ctrl 替换上屏"),
    ("UI_Button", "⌨️ 输入翻译"),
    ("ManualInput", "⌨️ 输入翻译"),
    ("RapidClickTest", "🧪 防抖压测"),
    ("OfflineTest", "🧪 断网压测"),
]


def friendly_trigger(trigger_source: str) -> str:
    for key, badge in TRIGGER_BADGES:
        if key in (trigger_source or ""):
            return badge
    return f"🧾 {str(trigger_source or '手动')[:24]}"


def fmt_wall_time(ts: float, with_seconds: bool = False) -> str:
    import time

    style = "%H:%M:%S" if with_seconds else "%H:%M"
    return time.strftime(style, time.localtime(float(ts or 0)))


def copy_to_clipboard(text: str) -> None:
    if text:
        try:
            QApplication.clipboard().setText(text)
        except Exception:
            pass


class OfflineNoticeBubble(QFrame):
    """断网显式红气泡（规范书：断网显式展示，绝不静默降级、绝不污染剪贴板）"""

    def __init__(self, T: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(
            f"background: {T.get('err_bg', '#FEF2F2')};"
            f" border:1px solid {T.get('err_border', '#FCA5A5')}; border-radius: 12px; padding:8px 12px;"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        icon = QLabel("🔌")
        msg = QLabel("断网离线模式已开启")
        msg.setWordWrap(True)
        msg.setStyleSheet(
            f"color:{T.get('err_text', '#B91C1C')}; font-size:12px; font-weight:600; border:none; background:transparent;"
        )
        row.addWidget(icon)
        row.addWidget(msg, 1)


class CopyableLabel(QLabel):
    """可拖选文本行：双击 = 整行复制进剪贴板（不弹任何提示，静默成功）；
    右键委托给所属气泡卡片，统一使用翻译墙完整菜单"""

    def __init__(self, text: str, copy_text: str, T: Dict[str, str], style_key: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._copy_text = copy_text
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        color = T.get(style_key, "#475569")
        self.setStyleSheet(f"color:{color}; border:none; background:transparent;")

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        copy_to_clipboard(self._copy_text)
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        p = self.parentWidget()
        while p is not None and getattr(p, "objectName", lambda: "")() != "wallBubble":
            p = p.parentWidget()
        if p is not None:
            p.contextMenuEvent(event)
        else:
            super().contextMenuEvent(event)


class _MarkButton(QPushButton):
    """一字大小的快捷标记按钮：无边框透明底，悬停时加深"""

    def __init__(self, symbol: str, tooltip: str, T: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(symbol, parent)
        # 视觉 20x20，命中热区强制 44x44（规范「点击热区放大」，防误触）
        self.setFixedSize(20, 20)
        self.setMinimumSize(44, 44)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        base = T.get("meta", "#64748B")
        hover = T.get("copy_hover_text", "#0369A1")
        self.setStyleSheet(
            f"QPushButton {{ background:rgba(127,127,127,0.12); color:{base}; border:none;"
            f" border-radius: 8px; font-size:11px; padding:0px; }}"
            f"QPushButton:hover {{ background:rgba(127,127,127,0.30); color:{hover}; }}"
        )


class WallBubbleCard(QFrame):
    """
    翻译墙静默聊天卡片：
    - 平时只有文字与浅色时间标记，零按钮零徽章
    - 鼠标进入并停留 2 秒 → 右下角浮现 📄 ➡️ ↩（与最后一行文字重叠），右上角浮现 ❌
    - 鼠标离开立即全部消失；滚动浏览时不会被打扰
    - 双击任意文本行 = 整行复制；拖选后 Ctrl/Cmd+C 原生复制
    - 右键 = 完整菜单（全部复制/删除气泡/清空气泡/收起翻译墙/关闭/固定/进入设置）
    """

    def __init__(
        self,
        item: dict,
        persona_label: str = "",
        T: Optional[Dict[str, str]] = None,
        wide: bool = False,
        callbacks: Optional[Dict[str, Callable]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._T = T or {}
        self._callbacks = callbacks or {}
        self._wide = bool(wide)
        self.setObjectName("wallBubble")
        self._style_normal = self._build_style()
        self.setStyleSheet(self._style_normal)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        # 纵向 Minimum：sizeHint 即高度下限，布局永不压缩卡片（Maximum 会被压扁导致
        # 文本溢出卡外、与相邻卡"重叠"——进场动画触发 sizeHint 短暂失真时必现）
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._hover_timer: Optional[QTimer] = None
        self._marks_visible = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        src_text = str(item.get("source_text", "") or "")
        tgt_text = str(item.get("translated_text", "") or "")
        back_text = str(item.get("back_translation", "") or "")

        # —— 浸染/截图上墙双图（宽卡：左右各一图；窄卡：上下各一图）——
        orig_path = str(item.get("image_original", "") or "")
        rend_path = str(item.get("image_rendered", "") or "")
        img_paths = [p for p in (orig_path, rend_path) if p]
        if img_paths:
            box = QFrame()
            box.setObjectName("wallImgBox")
            box.setStyleSheet(
                f"background: {self._T.get('img_bg', '#EFF6FF')};"
                f" border:1px solid {self._T.get('img_border', '#BFDBFE')}; border-radius: 8px;"
            )
            if self._wide and len(img_paths) == 2:
                img_lay: QHBoxLayout | QVBoxLayout = QHBoxLayout(box)
            else:
                img_lay = QVBoxLayout(box)
            img_lay.setContentsMargins(8, 8, 8, 8)
            img_lay.setSpacing(8)
            thumb_width = 190 if self._wide else 240
            for idx, p in enumerate(img_paths):
                try:
                    pix = QPixmap(p)
                    if not pix.isNull():
                        cap_label = QLabel("🖼 原图" if idx == 0 else "✨ 译文")
                        cap_label.setStyleSheet(
                            f"color:{self._T.get('img_text', '#1E3A8A')}; font-size:11px; border:none; background:transparent;"
                        )
                        cell = QVBoxLayout()
                        cell.setSpacing(4)
                        thumb = QLabel()
                        thumb.setPixmap(pix.scaledToWidth(thumb_width, Qt.TransformationMode.SmoothTransformation))
                        cell.addWidget(thumb)
                        cell.addWidget(cap_label)
                        holder = QWidget()
                        holder.setLayout(cell)
                        holder.setStyleSheet("border:none; background:transparent;")
                        img_lay.addWidget(holder)
                except Exception:
                    continue
            if src_text:
                cap = QLabel(src_text[:80] + ("…" if len(src_text) > 80 else ""))
                cap.setWordWrap(True)
                cap.setStyleSheet(
                    f"color:{self._T.get('img_text', '#1E3A8A')}; font-size:12px; font-weight:600; border:none; background:transparent;"
                )
                img_lay.addWidget(cap, 1)
            layout.addWidget(box)

        # —— 原文 / 主译文 / 回翻（全部可拖选 + 双击整行复制）——
        # 未翻译判定（V1.2.4）：离线兜底会把原文原样当译文返回，旧版于是把同一句话
        # 连排三遍（原文 / 译文 / ↳原文），既冗余又让人以为「翻译坏了」。现在只在真正
        # 有译文时显示原文一行，未翻译则只留一行并显式标注，绝不伪装成已翻译。
        engine_name = str(item.get("engine_name", "") or "")
        same_text = bool(src_text.strip()) and src_text.strip() == tgt_text.strip()
        untranslated = same_text or "未翻译" in tgt_text or "Local-Offline-Identity" in engine_name

        self._text_widgets: list[QWidget] = []
        if untranslated and src_text:
            warn = QLabel("⚠️ 离线兜底 · 未翻译（以下为原文）")
            warn.setWordWrap(True)
            warn.setStyleSheet(
                f"color:{self._T.get('semantic_warning', '#FF9F0A')}; font-size:12px;"
                f" font-weight:600; border:none; background:transparent;"
            )
            layout.addWidget(warn)

        if src_text and not img_paths and not untranslated:
            src = CopyableLabel(src_text, src_text, self._T, "src")
            src.setStyleSheet(src.styleSheet() + "font-size:13px;")
            layout.addWidget(src)
            self._text_widgets.append(src)

        display_tgt = tgt_text or " "
        if untranslated and src_text:
            display_tgt = src_text          # 只显示一份原文，不再重复
        tgt = CopyableLabel(display_tgt, tgt_text, self._T, "tgt")
        tgt.setStyleSheet(tgt.styleSheet() + "font-size:15px; font-weight:700;")
        layout.addWidget(tgt)
        self._text_widgets.append(tgt)

        # 回翻与原文/译文相同 = 信息量为零，不显示（旧版会再排第三遍）
        back_redundant = back_text.strip() in {src_text.strip(), tgt_text.strip(), ""}
        if back_text and not back_redundant:
            back = CopyableLabel(f"↳ {back_text}", back_text, self._T, "back")
            back.setStyleSheet(
                back.styleSheet() + "font-size:12px;"
                f" border-top:1px dashed {self._T.get('card_border', '#E2E8F0')}; padding-top:5px;"
            )
            layout.addWidget(back)
            self._text_widgets.append(back)

        # —— 右下角浅色时间标记（04:52 职场商务）——
        time_mark = QLabel(f"{fmt_wall_time(item.get('created_at', 0))} {persona_label}".strip())
        time_mark.setStyleSheet(
            f"color:{self._T.get('meta', '#64748B')}; font-size:11px; border:none; background:transparent;"
        )
        time_row = QHBoxLayout()
        time_row.setContentsMargins(0, 4, 0, 0)
        time_row.addStretch(1)
        time_row.addWidget(time_mark)
        layout.addLayout(time_row)

        # —— 悬停快捷标记（默认隐藏）：右上 ❌ + 右下 📄 ➡️ ↩ ——
        self.btn_delete = _MarkButton("❌", "删除这条气泡", self._T, self)
        self.btn_delete.clicked.connect(self._delete_me)
        self.btn_delete.hide()
        self.btn_copy_src = _MarkButton("📄", "复制原文", self._T, self)
        self.btn_copy_src.clicked.connect(lambda: copy_to_clipboard(src_text))
        self.btn_copy_tgt = _MarkButton("➡️", "复制译文", self._T, self)
        self.btn_copy_tgt.clicked.connect(lambda: copy_to_clipboard(tgt_text))
        self.btn_copy_back = _MarkButton("↩", "复制回翻", self._T, self)
        self.btn_copy_back.clicked.connect(lambda: copy_to_clipboard(back_text))
        for b in (self.btn_copy_src, self.btn_copy_tgt, self.btn_copy_back):
            b.hide()
            if not back_text and b is self.btn_copy_back:
                b.setEnabled(False)
                b.setToolTip("本条无回翻")
                b.show()
                b.hide()

    # ============================ 材质（Theme v3） ============================
    def _build_style(self) -> str:
        T = self._T
        grad_a = T.get("card_grad_a", T.get("card_bg", "#FFFFFF"))
        grad_b = T.get("card_grad_b", T.get("card_bg", "#FFFFFF"))
        return (
            f"#wallBubble {{ background: {grad_a};"
            f" border:1px solid {T.get('hairline', T.get('card_border', '#E2E8F0'))};"
            f" border-top-color:{T.get('top_glow', 'rgba(255,255,255,0.06)')};"
            f" border-radius: 16px; }}"
            f"#wallBubble:hover {{ border:1px solid {T.get('card_hover_border', '#93C5FD')}; }}"
        )

    def restyle(self, T: Dict[str, str]) -> None:
        """主题切换时主窗逐卡调用：重建渐变材质（无需重建整卡）"""
        self._T = T
        self._style_normal = self._build_style()
        self.setStyleSheet(self._style_normal)
        # 图片盒跟随新主题
        for child in self.findChildren(QFrame):
            if child.objectName() == "wallImgBox":
                child.setStyleSheet(
                    f"background: {T.get('img_bg', '#EFF6FF')};"
                    f" border:1px solid {T.get('img_border', '#BFDBFE')}; border-radius: 8px;"
                )

    # ============================ 悬停 2s 浮现逻辑 ============================
    def enterEvent(self, event) -> None:  # noqa: N802
        if self._hover_timer is not None:
            self._hover_timer.stop()
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._show_marks_if_still_hovered)
        self._hover_timer.start(2000)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_timer is not None:
            self._hover_timer.stop()
        self._hide_marks()
        super().leaveEvent(event)

    def _show_marks_if_still_hovered(self) -> None:
        if self.underMouse():
            self._show_marks()

    def _show_marks(self) -> None:
        if self._marks_visible:
            return
        self._marks_visible = True
        # ❌ 右上角（快捷复制的上方）
        self.btn_delete.move(self.width() - 24, 4)
        self.btn_delete.show()
        self.btn_delete.raise_()
        # 📄 ➡️ ↩ 右下角，与最后一行文字重叠（半透明小标记）
        anchor_y = self.height() - 16
        for w in reversed(self._text_widgets):
            if w.isVisible():
                anchor_y = min(self.height() - 16, w.mapTo(self, w.rect().bottomLeft()).y() - 4)
                break
        x = self.width() - 8 - 3 * 22
        for b in (self.btn_copy_src, self.btn_copy_tgt, self.btn_copy_back):
            b.move(x, anchor_y)
            b.show()
            b.raise_()
            x += 22

    def _hide_marks(self) -> None:
        self._marks_visible = False
        for b in (self.btn_delete, self.btn_copy_src, self.btn_copy_tgt, self.btn_copy_back):
            b.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self._marks_visible:
            self._show_marks()
        super().resizeEvent(event)

    # ============================ 动作 ============================
    def _delete_me(self) -> None:
        cb = self._callbacks.get("on_delete")
        if callable(cb):
            cb(int(self._item.get("id", 0)))

    def all_text(self) -> str:
        src_text = str(self._item.get("source_text", "") or "")
        tgt_text = str(self._item.get("translated_text", "") or "")
        back_text = str(self._item.get("back_translation", "") or "")
        parts = [p for p in (src_text, tgt_text, back_text) if p]
        return "\n".join(parts)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self._T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_qss(self._T))
        menu.addAction(glyph_icon("copy", 16, fg), "全部复制", lambda: copy_to_clipboard(self.all_text()))
        menu.addAction(glyph_icon("trash", 16, fg), "删除气泡", self._delete_me)
        self._append_global_actions(menu)
        menu.exec(event.globalPos())

    def _append_global_actions(self, menu: QMenu) -> None:
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self._T.get("is_dark", True)) else "#1D1D1F"
        menu.addSeparator()
        menu.addAction(glyph_icon("broom", 16, fg), "清空气泡", lambda: self._fire("on_clear_wall"))
        menu.addAction(glyph_icon("ball", 16, fg), "收起翻译墙", lambda: self._fire("on_collapse"))
        menu.addAction(glyph_icon("close", 16, fg), "关闭", lambda: self._fire("on_close"))
        menu.addAction(glyph_icon("pin", 16, fg), "固定置顶", lambda: self._fire("on_pin_top"))
        menu.addAction(glyph_icon("settings", 16, fg), "进入设置", lambda: self._fire("on_settings"))

    def _fire(self, key: str) -> None:
        cb = self._callbacks.get(key)
        if callable(cb):
            cb()

    @staticmethod
    def _menu_qss(T: Optional[Dict[str, Any]] = None) -> str:
        t = T or {}
        is_dark = bool(t.get("is_dark", True))
        bg = "#1C1C1E" if is_dark else "#FFFFFF"
        fg = "#F5F5F7" if is_dark else "#1D1D1F"
        border = "rgba(255, 255, 255, 0.12)" if is_dark else "rgba(0, 0, 0, 0.10)"
        hover_bg = "rgba(10, 132, 255, 0.22)" if is_dark else "rgba(0, 122, 255, 0.10)"
        hover_fg = "#FFFFFF" if is_dark else "#007AFF"
        sep = "rgba(255, 255, 255, 0.08)" if is_dark else "rgba(0, 0, 0, 0.06)"
        return (
            f"QMenu {{ background: {bg}; color: {fg}; border: 1px solid {border}; border-radius: 12px; padding: 6px 4px; font-size: 13px; }}"
            f"QMenu::item {{ padding: 6px 24px 6px 10px; border-radius: 8px; margin: 2px 4px; }}"
            f"QMenu::item:selected {{ background: {hover_bg}; color: {hover_fg}; }}"
            f"QMenu::icon {{ padding-left: 8px; margin-right: 6px; }}"
            f"QMenu::separator {{ height: 1px; background: {sep}; margin: 4px 8px; }}"
        )


class FloatingBallWidget(QFrame):
    """
    桌面悬浮头像小球（56px 圆形，置顶，主题化配色）：
    单击 = 萌系互动气泡；双击 = 展开翻译墙主窗；右键 = 快捷菜单；支持拖拽。
    """

    def __init__(
        self,
        on_restore: Callable[[], None],
        on_hide_to_tray: Callable[[], None],
        on_quit: Callable[[], None],
        T: Optional[Dict[str, str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_restore = on_restore
        self._on_hide_to_tray = on_hide_to_tray
        self._on_quit = on_quit
        self._T = T or {}
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.setFixedSize(56, 56)
        self._apply_style()
        from ui.icons import avatar_pixmap

        lbl = QLabel(self)
        lbl.setPixmap(avatar_pixmap(52))
        lbl.setFixedSize(56, 56)
        lbl.move(0, 0)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("border:none; background:transparent;")
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._logo_lbl = lbl
        self._drag_start = None
        self._toast: Optional[QLabel] = None
        self._pressing = False
        self._moved = False

    def _apply_style(self) -> None:
        a = self._T.get("accent_a", "#0066CC")
        b = self._T.get("accent_b", "#0284C7")
        # 球面就是头像本身：不再叠渐变底与白边
        self.setStyleSheet("QFrame { background: transparent; border: none; }")

    def retheme(self, T: Dict[str, str]) -> None:
        self._T = T
        self._apply_style()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressing = True
            self._moved = False
            self._drag_start = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pressing and self._drag_start is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_start)
            self._moved = True

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._pressing and not self._moved:
            self._show_cute_bubble()
        self._pressing = False

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dismiss_toast()
            self._on_restore()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self._T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self._T))
        menu.addAction(glyph_icon("expand", 16, fg), "展开翻译墙", self._on_restore)
        menu.addAction(glyph_icon("eye_off", 16, fg), "隐藏到托盘", self._on_hide_to_tray)
        menu.addSeparator()
        menu.addAction(glyph_icon("close", 16, fg), "退出程序", self._on_quit)
        menu.exec(event.globalPos())

    def _show_cute_bubble(self) -> None:
        self._dismiss_toast()
        toast = QLabel("双击展开翻译墙 · 右键快捷菜单", None)
        toast.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.ToolTip | Qt.WindowType.WindowStaysOnTopHint
        )
        is_dark = bool(self._T.get("is_dark", True))
        bg = "rgba(28,28,30,0.96)" if is_dark else "rgba(255,255,255,0.96)"
        fg = "#F5F5F7" if is_dark else "#1D1D1F"
        border = "rgba(255,255,255,0.12)" if is_dark else "rgba(0,0,0,0.10)"
        toast.setStyleSheet(
            f"background:{bg}; color:{fg}; font-size:12px; font-weight:600;"
            f" border:1px solid {border}; border-radius: 8px; padding:7px 12px;"
        )
        toast.adjustSize()
        geo = self.geometry()
        toast.move(geo.left() - max(0, toast.width() - 40), geo.top() - toast.height() - 8)
        toast.show()
        self._toast = toast
        QTimer.singleShot(2200, self._dismiss_toast)

    def _dismiss_toast(self) -> None:
        if self._toast is not None:
            try:
                self._toast.close()
                self._toast.deleteLater()
            except Exception:
                pass
            self._toast = None
