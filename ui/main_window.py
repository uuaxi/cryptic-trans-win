from __future__ import annotations
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cryptic 翻译助手 V1.0 · 灵动胶囊翻译墙主窗 v3（静默极简重构）
布局（用户指令）：
- 顶栏一条：左上角 Cryptic 小标识 + 源⇄目标语言条（中⇄EN 原位）+ 展开小 logo（展开/收起左侧快捷选择）
  ……右侧全部操作点点：📌固定 / 球收纳到翻译器 / ⤢ 放大还原 / ✕ 关闭
- 左侧快捷选择栏：官方语言（国旗）+ 内置翻译模式（职场商务等）+ 自定义个性翻译；
  点击=选择，再点=取消（回落默认英语US）；右键=更换图片/启用停用/收起边栏；按住拖动=排序；
  顶部 ‹ 收起钮：左键展开收起，右键=隐藏/展开边栏、编辑边栏、进入设置
- 中部聊天卡片流：静默气泡（悬停 2s 浮现 📄➡️↩ 与 ❌）；空白处按住拖动整窗；右键全局菜单
- 底部输入条：多行自适应输入框（Enter 译并复制，Shift+Enter 换行，内容多自动增高可滚动）
- 墙容量：免费固定 30 条，付费 VIP 可选 50/100/200（超出淘汰最旧一条）
- 自定义背景图、双主题、丝滑动效（reduce_motion 可关）、全局唤起 Alt+W
无头兼容：无 PySide6 时保持 e2e 共用的纯逻辑路径。
"""
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRect, QSize, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPixmap
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QFileDialog,
        QFrame,
        QHBoxLayout,
        QLabel,
        QMenu,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )
    HAS_NATIVE_PYSIDE6 = True
except ImportError:
    HAS_NATIVE_PYSIDE6 = False

    class QMainWindow:  # type: ignore
        def __init__(self) -> None:
            self._title = ""

        def setWindowTitle(self, title: str) -> None:
            self._title = title

    class QComboBox:  # type: ignore
        pass

    class QPlainTextEdit:  # type: ignore
        pass

    class QWidget:  # type: ignore
        pass

    class QFrame:  # type: ignore
        pass

from core.env_config import (
    AppConfig,
    DEFAULT_PERSONA_ICON,
    FALLBACK_TARGET_LANG,
    OFFICIAL_LANGS,
    WALL_MAX_FREE,
    WALL_MAX_VIP_CHOICES,
    FREE_COMMERCIAL_CJK_FONTS,
)
from core.chord_hotkey_engine import ChordHotkeyEngine
from core.translator_engine import TranslatorEngine
from core.pricing_referral_engine import PricingReferralEngine
from core.overlay_logic import LANG_OPTIONS, PERSONA_ICONS, PERSONA_MODES

if HAS_NATIVE_PYSIDE6:
    from ui.icons import brand_pixmap, flag_pixmap, glyph_icon, glyph_pixmap, item_pixmap

# 场景人设 → 线性图标（不再依赖 emoji 字体，任何机器渲染一致）
PERSONA_GLYPHS: Dict[str, str] = {
    "职场商务": "briefcase",
    "学术论文": "cap",
    "跨境电商": "cart",
    "游戏黑话": "gamepad",
    "日常口语": "chat",
    "代码技术": "code",
}
LANG_FLAGS: Dict[str, str] = {
    "en": "GB", "en-GB": "GB", "en-US": "US", "zh": "CN", "zh-CN": "CN",
    "ja": "JP", "ms": "MY", "ko": "KR", "ru": "RU",
}

if HAS_NATIVE_PYSIDE6:
    from ui.motion import ANIM_FADE_MS, SmoothScrollArea, card_enter, fade_in, morph_window
    # 原子组件层（确认框 / 骨架屏 / 智能缺省页 / 顶部 Toast / 断网监听）
    from ui.atoms import (
        ConfirmDialog,
        EmptyKind,
        EmptyState,
        NetworkMonitor,
        SkeletonWall,
        ToastManager,
        confirm,
    )
    from ui.theme import get_theme, other_theme
    from ui import material as M
    from ui.wall_widgets import (
        WallBubbleCard,
        FloatingBallWidget,
        OfflineNoticeBubble,
        friendly_trigger,
        copy_to_clipboard,
    )
    try:
        from ui.frameless_win import DragAnywhereFilter, FramelessMixin

        HAS_FRAMELESS = True
    except Exception:
        FramelessMixin = None
        DragAnywhereFilter = None
        HAS_FRAMELESS = False


if HAS_NATIVE_PYSIDE6 and HAS_FRAMELESS:
    _MainWindowBases = (FramelessMixin, QMainWindow)  # ⚠ Mixin 必须在 QMainWindow 前面（MRO）
else:
    _MainWindowBases = (QMainWindow,)

COMPACT_WIDTH = 560        # 低于该宽度：隐藏品牌文字 / 状态行
RAIL_WIDTH = 640           # 低于该宽度：侧栏自动收成 46px 图标轨（把手仍在，可再展开）
OVERFLOW_WIDTH = 430       # 低于该宽度：顶栏右侧收进 ⋯ 菜单，杜绝按钮被裁
SIDEBAR_FULL = 132
SIDEBAR_RAIL = 46


def _viewport_palette(viewport, T: Dict[str, str]):
    """滚动视口兜底底色（残影防线）：用墙面渐变末端色作 Window 色，主题切换时同步"""
    from PySide6.QtGui import QPalette

    pal = viewport.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor(T.get("stream_grad_b", T.get("stream_bg", "#181527"))))
    return pal


class _RightClickCombo(QComboBox):
    """语言下拉：左键打开列表；右键发信号（回退上一次选择）"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.right_clicked: Optional[callable] = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton and callable(self.right_clicked):
            self.right_clicked()
            event.accept()
            return
        super().mousePressEvent(event)


class _AutoGrowInput(QPlainTextEdit):
    """多行自适应输入框：1~5 行自动增高，超出内部滚动；Enter 译并复制，Shift+Enter 换行"""

    def __init__(self, on_send: callable, T: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_send = on_send
        self._T = T
        self._max_chars = 1000
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setPlaceholderText("输入即翻译…")
        self.textChanged.connect(self._autogrow)
        self._autogrow()

    def _autogrow(self) -> None:
        # 1000 字硬上限（超出静默截断，光标保持在尾部）
        text = self.toPlainText()
        if len(text) > self._max_chars:
            cursor = self.textCursor()
            keep = min(cursor.position(), self._max_chars)
            self.setPlainText(text[: self._max_chars])
            cursor.setPosition(keep)
            self.setTextCursor(cursor)
        try:
            lines = max(1, self.document().blockCount())
            line_h = int(self.fontMetrics().height() * 1.45)
            new_h = max(38, min(5, lines) * line_h + 14)
            self.setFixedHeight(new_h)
        except Exception:
            pass

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._on_send()
            event.accept()
            return
        super().keyPressEvent(event)

    def restyle(self, T: Dict[str, str]) -> None:
        self._T = T
        self.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.get('input_grad_a', T['card_bg'])};"
            f" color:{T['tgt']}; border:1px solid {T.get('hairline', T['input_border'])};"
            f" border-radius: 12px; padding:7px 12px; font-size:13px;"
            f" selection-background-color:{T['primary']}; selection-color:#FFF; }}"
            f"QPlainTextEdit:focus {{ border:1px solid {T['primary']}; }}"
            f"QScrollBar:vertical {{ background:transparent; width:8px; }}"
            f"QScrollBar::handle:vertical {{ background:{T['chip_border']}; border-radius: 4px; min-height:24px; }}"
            f"QScrollBar::handle:vertical:hover {{ background:{T['card_hover_border']}; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0px; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}"
        )


class _WallBackground(QWidget):
    """翻译墙壁面：主题底色 → 自定义图片（等比铺满裁切）→ 暗化蒙层。
    旧实现只是给容器贴一张不缩放的图，大图会被裁、小图会居中留白，所以看起来"没反应"。"""

    def __init__(self, T: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._T = T
        self._pm = QPixmap()
        self._scrim = 0.38
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

    def set_theme(self, T: Dict[str, str]) -> None:
        self._T = T
        self.update()

    def set_image(self, path: str) -> None:
        pm = QPixmap(path) if path else QPixmap()
        self._pm = pm if not pm.isNull() else QPixmap()
        self.update()

    def has_image(self) -> bool:
        return not self._pm.isNull()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # 无图态：极缓纵向渐变（Theme v3），比死板单色更有纵深感
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, QColor(self._T.get("stream_grad_a", self._T.get("stream_bg", "#181527"))))
        grad.setColorAt(1.0, QColor(self._T.get("stream_grad_b", self._T.get("stream_bg", "#181527"))))
        p.fillRect(self.rect(), grad)
        if not self._pm.isNull():
            w, h = self.width(), self.height()
            scaled = self._pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                     Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)
            p.fillRect(self.rect(), QColor(12, 9, 20, int(255 * self._scrim)))
        p.end()


class _SideChip(QFrame):
    """侧栏快捷选择项：图标 + 短名；点击选择/取消；按住拖动排序；右键菜单由主窗提供"""

    def __init__(self, kind: str, item_id: str, icon: str, name: str, T: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.item_id = item_id
        self._T = T
        self.setObjectName("quickChip")
        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._name = name
        self._icon_spec = icon
        self._checked = False
        self._compact = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(8)
        self._lay = lay
        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(20, 20)
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_lbl.setStyleSheet("border:none; background:transparent;")
        self.name_lbl = QLabel(name)
        self.name_lbl.setStyleSheet("font-size:12px; font-weight:600; border:none; background:transparent;")
        lay.addWidget(self.icon_lbl)
        lay.addWidget(self.name_lbl, 1)
        self._render_icon(False)
        self._press_pos: Optional[QPoint] = None
        self._drag_started = False
        self.right_menu: Optional[callable] = None
        self._apply_checked(False)

    def _render_icon(self, checked: bool) -> None:
        color = "#FFFFFF" if checked else self._T.get("btn_text", "#D8D3EC")
        pm = item_pixmap(self._icon_spec, 20, color)
        if pm.isNull() or pm.width() <= 1:
            self.icon_lbl.setPixmap(QPixmap())
            self.icon_lbl.setText(self._icon_spec if len(str(self._icon_spec)) <= 2 else "")
            self.icon_lbl.setStyleSheet("font-size:14px; border:none; background:transparent;")
        else:
            self.icon_lbl.setText("")
            self.icon_lbl.setPixmap(pm)

    def set_icon(self, icon: str) -> None:
        self._icon_spec = icon
        self._render_icon(self._checked)

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self.name_lbl.setVisible(not compact)
        self._lay.setContentsMargins(0 if compact else 8, 4, 0 if compact else 8, 4)
        # 图标轨里图标必须居中：隐藏文字后把伸给文字的那一份给回图标
        self._lay.setStretch(0, 1 if compact else 0)
        self._lay.setStretch(1, 0 if compact else 1)
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def _apply_checked(self, checked: bool) -> None:
        T = self._T
        if checked:
            active_col = T.get("accent_primary", "#0A84FF")
            self.setStyleSheet(
                f"#quickChip {{ background: {active_col};"
                f" border:1px solid {active_col};"
                f" border-top-color:{T.get('top_glow', 'rgba(255,255,255,0.08)')};"
                f" border-radius: 8px; }} #quickChip QLabel {{ color:#FFFFFF; }}"
            )
        else:
            self.setStyleSheet(
                f"#quickChip {{ background: {T.get('btn_grad_a', T.get('btn_bg', '#FFFFFF'))};"
                f" border:1px solid {T.get('hairline', T.get('chip_border', '#CBD5E1'))};"
                f" border-radius: 8px; }}"
                f"#quickChip:hover {{ border:1px solid {T.get('btn_hover_border', '#93C5FD')};"
                f" background: {T.get('btn_grad_hover_a', T.get('btn_hover_bg', '#F1F5F9'))}; }}"
                f"#quickChip QLabel {{ color:{T.get('btn_text', '#334155')}; }}"
            )

    def set_checked(self, checked: bool) -> None:
        self._checked = bool(checked)
        self._apply_checked(bool(checked))
        self._render_icon(bool(checked))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._drag_started = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if not self._drag_started and (event.globalPosition().toPoint() - self._press_pos).manhattanLength() > 8:
                self._drag_started = True
            if self._drag_started:
                win = self.window()
                reorder = getattr(win, "on_chip_drag_reorder", None)
                if callable(reorder):
                    reorder(self, event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        was_drag = self._drag_started
        self._press_pos = None
        self._drag_started = False
        if not was_drag and event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            toggle = getattr(win, "on_chip_clicked", None)
            if callable(toggle):
                toggle(self)
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        win = self.window()
        fn = getattr(win, "_schedule_chip_tip", None)
        if callable(fn):
            fn(self)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        win = self.window()
        fn = getattr(win, "_hide_chip_tip", None)
        if callable(fn):
            fn()
        super().leaveEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if callable(self.right_menu):
            self.right_menu(self, event.globalPos())


class CrypticMainWindow(*_MainWindowBases):
    """Cryptic 灵动胶囊翻译墙主窗 v3（静默极简 + 快捷选择体系 + 双主题 + 丝滑动效）"""

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        install_global_hooks: bool = True,
        use_system_clipboard: bool = True,
    ) -> None:
        super().__init__()
        self._install_global_hooks = install_global_hooks
        self._use_system_clipboard = use_system_clipboard
        self.config = AppConfig(data_dir=data_dir)
        self.translator = TranslatorEngine(self.config)
        self.hotkey_engine = ChordHotkeyEngine(self.config)
        self.pricing_engine = PricingReferralEngine(self.config)
        from core.commerce_client import CommerceClient
        self.commerce_client = CommerceClient(self.config, self.pricing_engine)

        self.selected_text_buffer: str = ""
        self.clipboard_text_buffer: str = ""
        self.status_messages: List[str] = []
        self.is_window_hidden_by_boss_key: bool = False
        self.is_pinned_top: bool = False
        self._drag_pos = None
        self._rail_now: bool = False
        self._rail_user_open: bool = False
        self._glyph_buttons: list = []
        self._size_locked: bool = False
        self._active_quick: Optional[Dict[str, str]] = self._resolve_active_quick()
        self._prev_src: str = str(self.config.settings.get("source_lang", "auto"))
        self._prev_tgt: str = str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG))

        self._register_all_hotkey_actions()
        if HAS_NATIVE_PYSIDE6:
            self._init_pyside6_ui()

    # ============================ 公共逻辑（无头/图形共用） ============================
    def _log_status(self, msg: str) -> None:
        self.status_messages.append(msg)
        if len(self.status_messages) > 200:
            self.status_messages = self.status_messages[-200:]
        if HAS_NATIVE_PYSIDE6 and hasattr(self, "lbl_status"):
            self.lbl_status.setText(msg)
            self.lbl_status.setToolTip(msg)

    def _resolve_active_quick(self) -> Optional[Dict[str, str]]:
        """从 settings 推导当前激活的快捷选择（官方语言/自定义/内置模式）"""
        qs = self.config.settings.get("quick_select", {}) or {}
        target = str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG))
        for c in qs.get("customs", []) or []:
            if c.get("enabled", True) and str(c.get("lang", "")) == target:
                return {"kind": "custom", "id": str(c.get("id", ""))}
        for code, on in (qs.get("official", {}) or {}).items():
            if on and code == target:
                return {"kind": "official", "id": code}
        return None

    def _register_all_hotkey_actions(self) -> None:
        self.hotkey_engine.register_callback("DirectToWall", self._on_hotkey_direct_to_wall)
        self.hotkey_engine.register_callback("DoubleCtrlTranslate", self._on_hotkey_double_ctrl)
        self.hotkey_engine.register_callback("ReservedSlot1", self._on_hotkey_slot1_ocr_to_wall)
        self.hotkey_engine.register_callback("ReservedSlot2", self._on_hotkey_slot2_copy_latest)
        self.hotkey_engine.register_callback("ReservedSlot3", self._on_hotkey_slot3_boss_key)
        self.hotkey_engine.register_callback("ReservedSlot4", self._on_hotkey_slot4_switch_mode)
        self.hotkey_engine.register_callback("ReservedSlot5", self._on_hotkey_slot5_clear_wall)
        self.hotkey_engine.register_callback("ScreenshotInPlace", self._on_hotkey_module1_immersive)
        self.hotkey_engine.register_callback("ScreenshotWorkbench", self._on_hotkey_module2_workbench)
        self.hotkey_engine.register_callback("ScreenshotWorkbenchAlias", self._on_hotkey_module2_workbench)
        self.hotkey_engine.register_callback("FullScreenClickThrough", self._on_hotkey_module3_penetrating)
        self.hotkey_engine.register_callback("WakeWall", self._on_hotkey_wake_wall)

    # ===== 全局唤起：后台一键把翻译墙拉到桌面，焦点直达输入框；再按隐藏 =====
    def _on_hotkey_wake_wall(self, action_id: str, chord_str: str) -> None:
        if not HAS_NATIVE_PYSIDE6:
            self._log_status(f"[{chord_str}] 唤起翻译墙需要原生 GUI 环境")
            return
        if self.isVisible() and self.isActiveWindow():
            self.hide()
            self._log_status(f"[{chord_str}] 翻译墙已隐藏")
        else:
            self._restore_from_tray()
            try:
                self.txt_input.setFocus()
            except Exception:
                pass

    # ===== 三大截图模块热键入口 =====
    def _on_hotkey_module1_immersive(self, action_id: str, chord_str: str) -> None:
        if getattr(self, "overlay_ctl", None) is not None:
            self.overlay_ctl.start_immersive()
        else:
            self._log_status(f"[{chord_str}] 模块一（原地浸染）需要原生 GUI 环境")

    def _on_hotkey_module2_workbench(self, action_id: str, chord_str: str) -> None:
        if getattr(self, "overlay_ctl", None) is not None:
            self.overlay_ctl.start_workbench()
        else:
            self._log_status(f"[{chord_str}] 模块二（截图工作台）需要原生 GUI 环境")

    def _on_hotkey_module3_penetrating(self, action_id: str, chord_str: str) -> None:
        if getattr(self, "overlay_ctl", None) is not None:
            self.overlay_ctl.toggle_penetrating()
        else:
            self._log_status(f"[{chord_str}] 模块三（实时穿透）需要原生 GUI 环境")

    def _on_hotkey_direct_to_wall(self, action_id: str, chord_str: str) -> None:
        raw = self.selected_text_buffer.strip() or self.clipboard_text_buffer.strip()
        if not raw and HAS_NATIVE_PYSIDE6 and self._use_system_clipboard:
            try:
                raw = (QApplication.clipboard().text() or "").strip()
            except Exception:
                raw = ""
        if not raw:
            self._log_status(f"[{chord_str}] 未选中文本且剪贴板为空")
            return
        self.translator.translate(
            raw_text=raw,
            target_lang=self.config.settings.get("target_lang", FALLBACK_TARGET_LANG),
            trigger_source=f"DirectToWall({chord_str})",
        )
        self.refresh_wall_list(animate_last=True)

    def _on_hotkey_double_ctrl(self, action_id: str, chord_str: str) -> None:
        raw = self.selected_text_buffer.strip() or self.clipboard_text_buffer.strip()
        if not raw and HAS_NATIVE_PYSIDE6 and self._use_system_clipboard:
            try:
                raw = (QApplication.clipboard().text() or "").strip()
            except Exception:
                raw = ""
        if not raw:
            self._log_status(f"[{chord_str}] 未选中文本且剪贴板为空")
            return
        res = self.translator.translate(
            raw_text=raw,
            target_lang=self.config.settings.get("target_lang", FALLBACK_TARGET_LANG),
            trigger_source=f"DoubleCtrl({chord_str})",
        )
        if res.get("ok"):
            self.clipboard_text_buffer = res["translated_text"]
            try:
                if HAS_NATIVE_PYSIDE6 and self._use_system_clipboard:
                    QApplication.clipboard().setText(res["translated_text"])
            except Exception:
                pass
        self.refresh_wall_list(animate_last=True)

    def _on_hotkey_slot1_ocr_to_wall(self, action_id: str, chord_str: str) -> None:
        if getattr(self, "overlay_ctl", None) is not None:
            self.overlay_ctl.slot1_ocr_to_wall()
            return
        raw = self.selected_text_buffer.strip()
        if not raw:
            self._log_status(f"[{chord_str}] 无头环境无可用文本，跳过")
            return
        self.translator.translate(
            raw_text=raw, target_lang="zh-CN", trigger_source=f"ReservedSlot1_OCR({chord_str})"
        )
        self.refresh_wall_list()

    def _on_hotkey_slot2_copy_latest(self, action_id: str, chord_str: str) -> None:
        items = self.config.list_wall_items(limit=1)
        if items:
            self.clipboard_text_buffer = items[0]["translated_text"]
            if HAS_NATIVE_PYSIDE6 and self._use_system_clipboard:
                try:
                    QApplication.clipboard().setText(self.clipboard_text_buffer)
                except Exception:
                    pass
        else:
            self._log_status(f"[{chord_str}] 翻译墙暂无记录")

    def _on_hotkey_slot3_boss_key(self, action_id: str, chord_str: str) -> None:
        if getattr(self, "overlay_ctl", None) is not None:
            self.overlay_ctl.boss_key_toggle()
            return
        self.is_window_hidden_by_boss_key = not self.is_window_hidden_by_boss_key
        if HAS_NATIVE_PYSIDE6 and getattr(self, "overlay_ctl", None) is None:
            self.hide() if self.is_window_hidden_by_boss_key else self.show()

    def _on_hotkey_slot4_switch_mode(self, action_id: str, chord_str: str) -> None:
        cur = self.config.settings.get("domain_mode", PERSONA_MODES[0])
        nxt = PERSONA_MODES[(PERSONA_MODES.index(cur) + 1) % len(PERSONA_MODES)] if cur in PERSONA_MODES else PERSONA_MODES[0]
        self._set_persona(nxt)

    def _on_hotkey_slot5_clear_wall(self, action_id: str, chord_str: str) -> None:
        """清空热键同样必须走二次确认，禁止快捷键绕过确认直接抹数据。"""
        self._log_status(f"[{chord_str}] 请求清空翻译墙")
        self._clear_wall()

    # ============================ 业务动作（GUI/e2e 共用） ============================
    def action_manual_translate(self, text: str, target_lang: str = FALLBACK_TARGET_LANG) -> Dict[str, Any]:
        res = self.translator.translate(raw_text=text, target_lang=target_lang, trigger_source="UI_Button")
        if not res["ok"]:
            self._log_status(res.get("note", "输入被拦截"))
        self.refresh_wall_list()
        return res

    def action_set_offline_mode(self, enabled: bool) -> str:
        self.config.settings["offline_mode"] = bool(enabled)
        self.config.save_settings()
        msg = "已开启【断网离线容灾模式】" if enabled else "已恢复【云端+本地双轨联机模式】"
        self._log_status(msg)
        self.refresh_wall_list()
        return msg

    # ============================ 快捷选择数据视图 ============================
    def _quick_items(self) -> List[Dict[str, str]]:
        """按持久化顺序产出侧栏项：[{kind,id,icon,name}]"""
        qs = self.config.settings.get("quick_select", {}) or {}
        overrides = qs.get("icon_overrides", {}) or {}
        items: List[Dict[str, str]] = []
        for code in (qs.get("official", {}) or {}):
            if qs["official"].get(code):
                meta = OFFICIAL_LANGS.get(code, {})
                items.append({
                    "kind": "official", "id": code,
                    "icon": overrides.get(f"official:{code}") or f"flag:{LANG_FLAGS.get(code, '')}",
                    "name": meta.get("label", code),
                })
        for mode in PERSONA_MODES:
            if (qs.get("builtin", {}) or {}).get(mode, True):
                items.append({
                    "kind": "builtin", "id": mode,
                    "icon": overrides.get(f"builtin:{mode}") or f"glyph:{PERSONA_GLYPHS.get(mode, 'chat')}",
                    "name": mode,
                })
        for c in (qs.get("customs", []) or []):
            if c.get("enabled", True):
                items.append({
                    "kind": "custom", "id": str(c.get("id", "")),
                    "icon": overrides.get(f"custom:{c.get('id','')}") or str(c.get("icon", "") or DEFAULT_PERSONA_ICON),
                    "name": str(c.get("name", "自定义"))[:4],
                })
        order = qs.get("order", []) or []
        key_of = lambda it: (order.index(f"{it['kind']}:{it['id']}") if f"{it['kind']}:{it['id']}" in order else len(order))
        items.sort(key=key_of)
        return items

    def _chip_is_active(self, kind: str, item_id: str) -> bool:
        a = self._active_quick
        if a is None:
            return False
        return a.get("kind") == kind and a.get("id") == item_id

    # ============================ v3 静默极简主窗（原生 GUI） ============================
    def _init_pyside6_ui(self) -> None:
        from ui.overlay_controller import OverlayController

        self.overlay_ctl = OverlayController(
            self,
            self.config,
            self.translator,
            self._log_status,
            install_global_hooks=self._install_global_hooks,
        )

        self.T = get_theme(str(self.config.settings.get("ui_theme", "dark")))

        # 全局顶部胶囊 Toast（非阻断）+ 断网自动监听。
        # 《软件通用要求 · 网络降级优雅提示》：严禁弹窗阻断操作，
        # 必须在屏幕顶部滑出不占操作空间的胶囊 Toast。
        self._toast = ToastManager.instance().bind(self, self.T)
        self._net_monitor = None
        try:
            self._net_monitor = NetworkMonitor(theme=self.T, interval_ms=5000, parent=self)
            self._net_monitor.state_changed.connect(self._on_network_changed)
            self._net_monitor.start()
        except Exception:
            self._net_monitor = None
        # 首屏骨架屏：等布局建好后立即铺骨架，600ms 后平滑切真实数据
        QTimer.singleShot(0, self._show_initial_skeleton)
        self.setWindowTitle("⏳ Cryptic 翻译墙")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.resize(980, 680)
        self.setMinimumSize(320, 460)
        self.setFont(QFont(self.config.font_family, 10))

        if HAS_FRAMELESS:
            try:
                self.winId()
                self.enable_dwm_round_corners()
            except Exception:
                pass

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # --- 顶栏：左上 Cryptic 小标识 + 语言条 + 展开小logo ……右侧操作点点 ---
        self.topbar = QFrame()
        self.topbar.setFixedHeight(46)
        tl = QHBoxLayout(self.topbar)
        tl.setContentsMargins(8, 8, 8, 8)
        tl.setSpacing(8)

        # 只做字标：图标在 16~24px 永远糊，且与产品气质无关
        self.lbl_brand = QLabel('<span style="color:#FF4D8D; font-weight:800;">C</span>ryptic')
        self.lbl_brand.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_brand.setObjectName("brand")
        tl.addWidget(self.lbl_brand)

        self.btn_toggle_quick = self._icon_btn("☰", "展开 / 收起左侧快捷翻译选择", 26, glyph="menu")
        self.btn_toggle_quick.clicked.connect(self._toggle_quick_bar)
        tl.addWidget(self.btn_toggle_quick)

        self.combo_src_lang = _RightClickCombo()
        self.combo_tgt_lang = _RightClickCombo()
        self.combo_src_lang.right_clicked = lambda: self._rollback_lang("src")
        self.combo_tgt_lang.right_clicked = lambda: self._rollback_lang("tgt")
        self._rebuild_lang_combos()
        self.combo_src_lang.currentTextChanged.connect(self._on_lang_changed)
        self.combo_tgt_lang.currentTextChanged.connect(self._on_lang_changed)

        self.btn_swap = self._icon_btn("", "反转源语言与目标语言（右键=恢复默认 auto→英语US）", 26, glyph="swap")
        self.btn_swap.clicked.connect(self._swap_wall_languages)
        self.btn_swap.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.btn_swap.customContextMenuRequested.connect(lambda _p: self._reset_langs_default())

        tl.addWidget(self.combo_src_lang)
        tl.addWidget(self.btn_swap)
        tl.addWidget(self.combo_tgt_lang)
        tl.addStretch(1)

        self.btn_invite_badge = QPushButton("💎 邀请码")
        self.btn_invite_badge.setObjectName("topbarInviteBadge")
        self.btn_invite_badge.setToolTip("点击一键复制专属邀请码（好友填码立享 +2 天福利）")
        self.btn_invite_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        # 与右侧图标按钮同一视觉高度（旧版 19px，夹在 26px 图标中间明显矮一截）
        self.btn_invite_badge.setFixedHeight(26)
        self.btn_invite_badge.clicked.connect(self._copy_my_invite_code)
        tl.addWidget(self.btn_invite_badge)

        # 右侧操作点点：固定 / 收纳到翻译器 / 放大还原 / 关闭
        self.btn_pin = self._icon_btn("", "固定翻译墙（窗口置顶开/关）", 26, glyph="pin")
        self.btn_pin.setCheckable(True)
        self.btn_pin.clicked.connect(self._toggle_pin_top)
        self.btn_ball = self._icon_btn("", "收纳到翻译器（悬浮球）", 26, glyph="ball")
        self.btn_ball.clicked.connect(self._collapse_to_ball)
        self.btn_expand = self._icon_btn("", "放大翻译器（最大化 / 还原）", 26, glyph="expand")
        self.btn_expand.clicked.connect(self._toggle_maximize)
        self.btn_close = self._icon_btn("", "关闭翻译（隐藏到托盘，Alt+W 可唤回）", 26, glyph="close")
        self.btn_close.clicked.connect(self._hide_to_tray)
        self.btn_more = self._icon_btn("", "更多（置顶 / 最大化 / 设置）", 26, glyph="more")
        self.btn_more.setVisible(False)
        self.btn_more.clicked.connect(self._topbar_more_menu)
        for b in (self.btn_pin, self.btn_ball, self.btn_expand, self.btn_close, self.btn_more):
            tl.addWidget(b)

        outer.addWidget(self.topbar)

        # --- 主体：左侧快捷选择栏 + 聊天流 ---
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("quickBar")
        self.sidebar.setFixedWidth(SIDEBAR_RAIL)
        sb = QVBoxLayout(self.sidebar)
        sb.setContentsMargins(8, 8, 8, 8)
        sb.setSpacing(4)
        # 轨里不再放收起按钮：开合统一由顶栏 ☰ 负责
        self.btn_collapse = self._icon_btn("", "收起 / 展开边栏（右键更多）", 26, glyph="chevron_left")
        self.btn_collapse.clicked.connect(self._toggle_quick_bar)
        self.btn_collapse.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.btn_collapse.customContextMenuRequested.connect(self._sidebar_btn_menu)
        self.btn_collapse.setVisible(False)
        self.quick_chips: List[_SideChip] = []
        self.quick_scroll = SmoothScrollArea(config=self.config)
        self.quick_scroll.setWidgetResizable(True)
        self.quick_scroll.setFrameShape(QFrame.Shape.NoFrame)
        quick_holder = QWidget()
        self.quick_holder = quick_holder
        self.quick_layout = QVBoxLayout(quick_holder)
        self.quick_layout.setContentsMargins(0, 4, 0, 4)
        self.quick_layout.setSpacing(4)
        self.quick_layout.addStretch(1)
        self.quick_scroll.setWidget(quick_holder)
        sb.addWidget(self.quick_scroll, 1)
        body.addWidget(self.sidebar)
        self._sidebar_collapsed = False
        self._stick_to_bottom = True
        self._rebuild_quick_chips()

        self.scroll_wall = SmoothScrollArea(config=self.config)
        # 手动管理墙面高度：QVBoxLayout 的 sizeHint 会用卡片“默认宽度下的猜测高度”
        # （QLabel 自动换行时 sizeHint 远大于真实高度），widgetResizable=True 会把墙面
        # 撑高近一倍，滚到底时最新卡片反而被顶到视口上方——用户看到的就是“发了看不到”。
        self.scroll_wall.setWidgetResizable(False)
        self.scroll_wall.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_wall.setFrameShape(QFrame.Shape.NoFrame)
        stream_holder = _WallBackground(self.T)
        # 残影防线 1：墙面 paintEvent 全区域覆盖渐变，满足不透明契约，滚动搬移不再残留旧帧
        stream_holder.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.stream_holder = stream_holder
        self.wall_stream_layout = QVBoxLayout(stream_holder)
        self.wall_stream_layout.setContentsMargins(16, 8, 16, 8)
        self.wall_stream_layout.setSpacing(8)
        self.wall_stream_layout.addStretch(1)
        self.scroll_wall.setWidget(stream_holder)
        try:
            self.scroll_wall.verticalScrollBar().valueChanged.connect(self._on_wall_scroll)
        except Exception:
            pass
        # 残影防线 2：视口自填底色兜底——即使墙面重绘滞后，也不会透出上一位图残留
        try:
            self.scroll_wall.viewport().setAutoFillBackground(True)
            self.scroll_wall.viewport().setPalette(_viewport_palette(self.scroll_wall.viewport(), self.T))
        except Exception:
            pass
        body.addWidget(self.scroll_wall, 1)
        outer.addLayout(body, 1)

        if HAS_FRAMELESS:
            try:
                DragAnywhereFilter.install(self.scroll_wall.viewport(), self)
            except Exception:
                pass

        # 空白处右键菜单（气泡右键由卡片自己处理）
        self.scroll_wall.viewport().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.scroll_wall.viewport().customContextMenuRequested.connect(self._wall_blank_menu)

        # --- 输入条（多行自适应） ---
        composer = QFrame()
        composer.setObjectName("composer")
        cl = QHBoxLayout(composer)
        cl.setContentsMargins(12, 8, 12, 8)
        cl.setSpacing(8)
        self.txt_input = _AutoGrowInput(self._submit_wall_input, self.T)
        cl.addWidget(self.txt_input, 1)
        self.btn_send = QPushButton("发送")
        self.btn_send.setFixedSize(60, 38)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setAccessibleName("发送并复制译文")
        self.btn_send.setToolTip("发送并复制译文（回车同效）")
        self.btn_send.clicked.connect(self._submit_wall_input)
        cl.addWidget(self.btn_send, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addWidget(composer)
        self._composer = composer

        # --- 状态行（仅容量与静默提示） ---
        status = QFrame()
        sl = QHBoxLayout(status)
        sl.setContentsMargins(12, 4, 12, 4)
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("statusLbl")
        sl.addWidget(self.lbl_status)
        sl.addStretch(1)
        self.lbl_capacity = QLabel("")
        self.lbl_capacity.setObjectName("statusLbl")
        sl.addWidget(self.lbl_capacity)
        outer.addWidget(status)
        self._status_row = status

        self._style_all()
        self._apply_custom_bg()

        # 托盘
        self.tray = QSystemTrayIcon(self._tray_icon(), self)
        tmenu = QMenu(self)
        tmenu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        tmenu.addAction(glyph_icon("chat", 16, fg), "显示翻译墙", self._restore_from_tray)
        tmenu.addAction(glyph_icon("ball", 16, fg), "收纳到悬浮球", self._collapse_to_ball)
        tmenu.addAction(glyph_icon("settings", 16, fg), "设置中心", self._open_settings)
        tmenu.addSeparator()
        tmenu.addAction(glyph_icon("close", 16, fg), "退出程序", self._quit_app)
        self.tray.setContextMenu(tmenu)
        self.tray.setToolTip("⏳ Cryptic 翻译墙")
        self.tray.activated.connect(lambda r: self._restore_from_tray() if r == QSystemTrayIcon.ActivationReason.Trigger else None)

        # 悬浮球
        self.ball = FloatingBallWidget(self._expand_from_ball, self._hide_to_tray, self._quit_app, T=self.T)

        self._settings_win = None

        if HAS_FRAMELESS:
            try:
                self.register_caption_widget(self.topbar)
                for b in self.topbar.findChildren(QPushButton):
                    self.register_interactive_widget(b)
                self.register_interactive_widget(self.combo_src_lang)
                self.register_interactive_widget(self.combo_tgt_lang)
            except Exception:
                pass

        if self._use_system_clipboard:
            try:
                QApplication.clipboard().dataChanged.connect(self._sync_clipboard_buffer)
            except Exception:
                pass
        if self._install_global_hooks:
            from ui.triple_space_assistant import TripleSpaceAssistant

            self.triple_space_assistant = TripleSpaceAssistant(
                self.config, self.translator, self._log_status, self
            )
        self.refresh_wall_list()

    # ---------------- 组件工厂 ----------------
    def _icon_btn(self, symbol: str, tip: str, size: int = 30, glyph: str = "") -> QPushButton:
        b = QPushButton("" if glyph else symbol)
        b.setFixedSize(size, size)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setProperty("iconButton", True)   # 供尺寸一致性自检识别
        b.setToolTip(tip)
        if glyph:
            b.setProperty("glyphName", glyph)
            b.setIconSize(QSize(size - 8, size - 8))
            if not hasattr(self, "_glyph_buttons"):
                self._glyph_buttons = []
            self._glyph_buttons.append((b, glyph, size - 8))
        return b

    def _refresh_glyph_icons(self) -> None:
        """按当前主题给所有矢量按钮上色（选中态用白）"""
        if not HAS_NATIVE_PYSIDE6:
            return
        base = self.T.get("btn_text", "#D8D3EC")
        for b, name, px in getattr(self, "_glyph_buttons", []):
            try:
                b.setIcon(QIcon(glyph_pixmap(name, px, "#FFFFFF" if b.isChecked() else base)))
            except Exception:
                pass

    def _tray_icon(self) -> QIcon:
        pm = brand_pixmap(64, dpr=1.0)
        if pm.isNull():
            pm = QPixmap(32, 32)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor(self.T["accent_a"]))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(2, 2, 28, 28, 8, 8)
            p.end()
        return QIcon(pm)

    # ---------------- 主题化样式（全部令牌驱动） ----------------
    def _style_all(self) -> None:
        T = self.T
        self.centralWidget().setStyleSheet(f"background:{T['window_bg']};")
        self.topbar.setStyleSheet(M.panel_qss(T, "bottom"))
        brand = self.topbar.findChild(QLabel, "brand")
        if brand:
            brand.setStyleSheet(
                f"color:{T['title_text']}; font-size:14px; font-weight:700; letter-spacing:1.1px; border:none; background:transparent; padding-right:2px;"
            )
        self.sidebar.setStyleSheet(M.panel_qss(T, "right"))
        self.quick_scroll.setStyleSheet("background:transparent; border:none;")
        self.scroll_wall.setStyleSheet("background:transparent; border:none;")
        if hasattr(self.stream_holder, "set_theme"):
            self.stream_holder.set_theme(T)
        # 残影防线 2 随主题换色
        try:
            self.scroll_wall.viewport().setPalette(
                _viewport_palette(self.scroll_wall.viewport(), T)
            )
        except Exception:
            pass
        self._composer.setStyleSheet(M.panel_qss(T, "top"))
        self.txt_input.restyle(T)
        self.btn_send.setStyleSheet(M.primary_btn_qss(T))
        combo_qss = M.combo_qss(T)
        self._combo_base_qss = combo_qss
        for combo in (self.combo_src_lang, self.combo_tgt_lang):
            combo.setStyleSheet(combo_qss)
        ghost = M.ghost_btn_qss(T)
        for b in (self.btn_toggle_quick, self.btn_swap, self.btn_pin, self.btn_ball, self.btn_expand, self.btn_close, self.btn_collapse):
            b.setStyleSheet(ghost)
        if hasattr(self, "btn_invite_badge"):
            acc = T.get("accent_primary", "#0A84FF")
            bg = T.get("direct_btn_bg", "rgba(10,132,255,0.12)")
            b_border = T.get("direct_btn_border", "rgba(10,132,255,0.35)")
            self.btn_invite_badge.setStyleSheet(
                f"#topbarInviteBadge {{ color: {acc}; background: {bg}; border: 1px solid {b_border};"
                f" border-radius: 8px; padding: 2px 10px; font-size: 12px; font-weight: 700;"
                f" font-family: 'SF Mono', 'Consolas', monospace; }}"
                f"#topbarInviteBadge:hover {{ background: {T.get('direct_btn_hover', 'rgba(10,132,255,0.22)')}; }}"
            )
            self._refresh_invite_badge()
        for lbl in self.findChildren(QLabel):
            if lbl.objectName() == "statusLbl":
                lbl.setStyleSheet(f"color:{T['meta']}; font-size:11px; border:none; background:transparent;")
        for chip in self.quick_chips:
            chip.set_checked(self._chip_is_active(chip.kind, chip.item_id))
        self._refresh_glyph_icons()
        self._set_combo_compact(self.width() < COMPACT_WIDTH)

    def _set_combo_compact(self, compact: bool) -> None:
        """窄窗下拉不收字：改小内边距与最小宽，避免文字被裁成 'US'"""
        base = getattr(self, "_combo_base_qss", "")
        if not base:
            return
        qss = base.replace("min-width:86px;", "min-width:0px;").replace(
            "padding:4px 8px;", "padding:4px 6px;  ") if compact else base
        for combo in (self.combo_src_lang, self.combo_tgt_lang):
            combo.setStyleSheet(qss)

    def _apply_custom_bg(self) -> None:
        """自定义背景：交给 _WallBackground 等比铺满 + 暗化，卡片保持不透明"""
        path = str(self.config.settings.get("custom_bg", "") or "")
        ok = bool(path) and Path(path).exists()
        if hasattr(self.stream_holder, "set_image"):
            self.stream_holder.set_image(path if ok else "")
            self.stream_holder.set_theme(self.T)
        if hasattr(self, "lbl_capacity"):
            pass

    # ---------------- 快捷选择栏 ----------------
    def _rebuild_quick_chips(self) -> None:
        # 清空旧 chips（先移出布局并隐藏，防止 deleteLater 生效前的新旧重叠）
        stale = []
        while self.quick_layout.count() > 1:
            it = self.quick_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                stale.append(w)
        self.quick_chips = []
        qs = self.config.settings.get("quick_select", {}) or {}
        if not qs.get("enabled", True):
            self.sidebar.setVisible(False)
            for w in stale:
                w.deleteLater()
            return
        for item in self._quick_items():
            chip = _SideChip(item["kind"], item["id"], item["icon"], item["name"], self.T)
            chip.set_checked(self._chip_is_active(item["kind"], item["id"]))
            chip.right_menu = self._chip_menu
            self.quick_layout.insertWidget(self.quick_layout.count() - 1, chip)
            self.quick_chips.append(chip)
        for w in stale:
            w.deleteLater()
        self._apply_rail(True)
        self.sidebar.setVisible(not self._sidebar_collapsed)

    def _toggle_quick_bar(self) -> None:
        # 语义按用户口径：展开 = 46px 图标轨（只显图标）；收起 = 整条不显示。
        # 开关放在顶栏 ☰（在侧栏之外），不会再出现「收起后点不回来」。
        self._sidebar_collapsed = not self._sidebar_collapsed
        self.sidebar.setVisible(not self._sidebar_collapsed)
        if hasattr(self, "btn_toggle_quick"):
            self.btn_toggle_quick.setToolTip("收起侧栏" if not self._sidebar_collapsed else "展开侧栏")

    def _apply_rail(self, rail: bool = True) -> None:
        """轨态是唯一形态：46px、纯图标、悬停出名字。"""
        if not HAS_NATIVE_PYSIDE6 or not hasattr(self, "sidebar"):
            return
        self._rail_now = True
        self.sidebar.setFixedWidth(SIDEBAR_RAIL)
        for chip in getattr(self, "quick_chips", []):
            chip.set_compact(True)

    def _schedule_chip_tip(self, chip) -> None:
        self._tip_chip = chip
        if not hasattr(self, "_tip_timer"):
            self._tip_timer = QTimer(self)
            self._tip_timer.setSingleShot(True)
            self._tip_timer.timeout.connect(self._show_chip_tip)
        self._tip_timer.start(120)

    def _show_chip_tip(self) -> None:
        chip = getattr(self, "_tip_chip", None)
        if chip is None or not chip.isVisible():
            return
        if not hasattr(self, "_tip_lbl"):
            self._tip_lbl = QLabel(self)
            self._tip_lbl.setObjectName("chipTip")
            self._tip_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._tip_lbl.setStyleSheet(
            "background:#2A2542; color:#EDE9F8; border:1px solid #4A4560;"
            " border-radius: 8px; padding:4px 8px; font-size:12px;"
        )
        self._tip_lbl.setText(str(getattr(chip, "_name", "")))
        self._tip_lbl.adjustSize()
        pos = chip.mapTo(self, QPoint(chip.width() + 6, (chip.height() - self._tip_lbl.height()) // 2))
        self._tip_lbl.move(pos)
        self._tip_lbl.show()
        self._tip_lbl.raise_()

    def _hide_chip_tip(self) -> None:
        if hasattr(self, "_tip_timer"):
            self._tip_timer.stop()
        if hasattr(self, "_tip_lbl"):
            self._tip_lbl.hide()

    def _topbar_more_menu(self) -> None:
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        menu.addAction(glyph_icon("pin", 16, fg), "固定置顶", self._toggle_pin_top)
        menu.addAction(glyph_icon("ball", 16, fg), "收纳到悬浮球", self._collapse_to_ball)
        menu.addAction(glyph_icon("expand", 16, fg), "最大化 / 还原", self._toggle_maximize)
        menu.addSeparator()
        try:
            inv = self._get_user_status().get("invite_code", "")
            if inv:
                menu.addAction(glyph_icon("copy", 16, fg), f"复制专属邀请码 ({inv})", lambda: self._copy_invite_code(inv))
        except Exception:
            pass
        menu.addAction(glyph_icon("settings", 16, fg), "设置中心", self._open_settings)
        menu.exec(self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height() + 4)))

    def _copy_invite_code(self, code: str) -> None:
        try:
            QApplication.clipboard().setText(code)
            self._log_status(f"专属邀请码已复制：{code}（好友填码立享 +2 天福利）")
        except Exception:
            pass

    def _copy_my_invite_code(self) -> None:
        try:
            inv = self._get_user_status().get("invite_code", "")
            if not inv and hasattr(self.config, "settings"):
                hwid = self.config.settings.get("hwid", "")
                if hwid:
                    from core.pricing_referral_engine import PricingReferralEngine

                    inv = PricingReferralEngine.generate_invite_code(hwid)
            if inv:
                self._copy_invite_code(inv)
                if hasattr(self, "_toast") and self._toast is not None:
                    self._toast.success(f"专属邀请码已复制：{inv}")
            else:
                self._open_settings("pricing")
        except Exception:
            pass

    def _refresh_invite_badge(self) -> None:
        if not hasattr(self, "btn_invite_badge"):
            return
        try:
            inv = self._get_user_status().get("invite_code", "")
            if not inv and hasattr(self.config, "settings"):
                hwid = self.config.settings.get("hwid", "")
                if hwid:
                    from core.pricing_referral_engine import PricingReferralEngine

                    inv = PricingReferralEngine.generate_invite_code(hwid)
            if inv:
                self.btn_invite_badge.setText(f"💎 {inv}")
                self.btn_invite_badge.setToolTip(f"专属邀请码：{inv}\n点击一键复制（好友填码立享 +2 天福利）")
            else:
                self.btn_invite_badge.setText("💎 邀请码")
        except Exception:
            pass

    def _sidebar_btn_menu(self, _pos) -> None:
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        menu.addAction(glyph_icon("eye_off", 16, fg), "隐藏 / 展开边栏", self._toggle_quick_bar)
        menu.addAction(glyph_icon("settings", 16, fg), "编辑边栏", lambda: self._open_settings("quick"))
        menu.addAction(glyph_icon("settings", 16, fg), "进入设置", lambda: self._open_settings())
        menu.exec(self.btn_collapse.mapToGlobal(QPoint(0, self.btn_collapse.height())))

    def _chip_menu(self, chip: _SideChip, global_pos) -> None:
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        menu.addAction(glyph_icon("image", 16, fg), "更换图片", lambda: self._change_chip_icon(chip))
        if chip.kind == "custom":
            menu.addAction(glyph_icon("close", 16, fg), "停用（从边栏移除）", lambda: self._toggle_quick_enabled(chip, False))
        elif chip.kind == "official":
            on = bool((self.config.settings.get("quick_select", {}).get("official", {}) or {}).get(chip.item_id))
            menu.addAction(glyph_icon("close" if on else "expand", 16, fg), "停用（从边栏移除）" if on else "启用", lambda: self._toggle_quick_enabled(chip, not on))
        else:
            on = bool((self.config.settings.get("quick_select", {}).get("builtin", {}) or {}).get(chip.item_id, True))
            menu.addAction(glyph_icon("close" if on else "expand", 16, fg), "停用（从边栏移除）" if on else "启用", lambda: self._toggle_quick_enabled(chip, not on))
        menu.addSeparator()
        menu.addAction(glyph_icon("eye_off", 16, fg), "收起边栏", self._toggle_quick_bar)
        menu.exec(global_pos)

    def _change_chip_icon(self, chip: _SideChip) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择图标图片", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.ico)")
        if not path:
            return
        qs = self.config.settings.setdefault("quick_select", {})
        ov = qs.setdefault("icon_overrides", {})
        # 支持图片路径或 emoji 两种形态；本地图片转 16px 缩略 emoji 不可行，故存路径由 _SideChip 渲染
        ov[f"{chip.kind}:{chip.item_id}"] = path
        self.config.save_settings()
        self._refresh_chip_icons()
        self._log_status("图标已更新")

    def _refresh_chip_icons(self) -> None:
        """统一走 _SideChip.set_icon 渲染。

        旧实现在「无自定义图标」分支把 item["icon"]（如 "glyph:briefcase" / "flag:US"）
        直接当文字塞进 QLabel，侧栏会出现一长串被裁切的内部标识符；改图标后还会
        残留旧 pixmap。现在所有形态（矢量/国旗/本地图片/emoji）都由同一入口解析。
        """
        qs = self.config.settings.get("quick_select", {}) or {}
        overrides = qs.get("icon_overrides", {}) or {}
        defaults = {f"{it['kind']}:{it['id']}": it["icon"] for it in self._quick_items()}
        for chip in self.quick_chips:
            key = f"{chip.kind}:{chip.item_id}"
            icon = overrides.get(key) or defaults.get(key) or DEFAULT_PERSONA_ICON
            chip.set_icon(icon)

    def _toggle_quick_enabled(self, chip: _SideChip, enabled: bool) -> None:
        qs = self.config.settings.setdefault("quick_select", {})
        if chip.kind == "official":
            qs.setdefault("official", {})[chip.item_id] = enabled
        elif chip.kind == "builtin":
            qs.setdefault("builtin", {})[chip.item_id] = enabled
        else:
            for c in qs.setdefault("customs", []):
                if str(c.get("id")) == chip.item_id:
                    c["enabled"] = enabled
        # 停用当前激活项时取消激活
        if not enabled and self._chip_is_active(chip.kind, chip.item_id):
            self._active_quick = None
            self._set_target_lang(FALLBACK_TARGET_LANG, save=False)
        self._order_append(chip.kind, chip.item_id)
        self.config.save_settings()
        self._rebuild_quick_chips()
        self._rebuild_lang_combos()
        self._sync_active_ui()

    def _order_append(self, kind: str, item_id: str) -> None:
        qs = self.config.settings.setdefault("quick_select", {})
        order = qs.setdefault("order", [])
        key = f"{kind}:{item_id}"
        if key not in order:
            order.append(key)

    # ---- 点击 / 拖动 / 联动 ----
    def on_chip_clicked(self, chip: _SideChip) -> None:
        if self._chip_is_active(chip.kind, chip.item_id):
            # 再点已选项 = 取消，回落默认官方英语US
            self._active_quick = None
            self._set_target_lang(FALLBACK_TARGET_LANG)
            self._log_status("已取消选择，恢复默认官方翻译")
        elif chip.kind == "builtin":
            self._active_quick = {"kind": "builtin", "id": chip.item_id}
            self.config.settings["domain_mode"] = chip.item_id
            self.config.save_settings()
        else:
            self._active_quick = {"kind": chip.kind, "id": chip.item_id}
            lang = self._chip_lang(chip.kind, chip.item_id)
            if chip.kind == "custom":
                self.config.settings["domain_mode"] = chip._name
            self._set_target_lang(lang or FALLBACK_TARGET_LANG)
        self._sync_active_ui()

    def _chip_lang(self, kind: str, item_id: str) -> str:
        if kind == "official":
            return item_id
        if kind == "custom":
            for c in self.config.settings.get("quick_select", {}).get("customs", []):
                if str(c.get("id")) == item_id:
                    return str(c.get("lang", FALLBACK_TARGET_LANG))
        return ""

    def _set_target_lang(self, lang: str, save: bool = True) -> None:
        cur = str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG))
        if cur != lang:
            self._prev_tgt = cur
        self.config.settings["target_lang"] = lang
        if save:
            self.config.save_settings()
        if hasattr(self, "combo_tgt_lang"):
            self._select_combo_by_data(self.combo_tgt_lang, lang)

    def on_chip_drag_reorder(self, chip: _SideChip, global_pos) -> None:
        target = None
        for c in self.quick_chips:
            if c is chip:
                continue
            if c.frameGeometry().contains(c.mapFromGlobal(global_pos)):
                target = c
                break
        if target is None:
            return
        qs = self.config.settings.setdefault("quick_select", {})
        order = qs.setdefault("order", [])
        a_key, b_key = f"{chip.kind}:{chip.item_id}", f"{target.kind}:{target.item_id}"
        if a_key in order and b_key in order:
            ia, ib = order.index(a_key), order.index(b_key)
            order[ia], order[ib] = order[ib], order[ia]
        else:
            self._order_append(chip.kind, chip.item_id)
            self._order_append(target.kind, target.item_id)
        self.config.save_settings()
        self._rebuild_quick_chips()
        self._sync_active_ui()

    def _sync_active_ui(self) -> None:
        for chip in self.quick_chips:
            chip.set_checked(self._chip_is_active(chip.kind, chip.item_id))
        if hasattr(self, "combo_tgt_lang"):
            self._select_combo_by_data(self.combo_tgt_lang, str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG)))

    # ---------------- 语言条 ----------------
    def _rebuild_lang_combos(self) -> None:
        """基础官方语言 + 启用中的自定义个性翻译（英语US（打工好累）形态）"""
        for combo in (self.combo_src_lang, self.combo_tgt_lang):
            combo.blockSignals(True)
            combo.clear()
            for code, label in LANG_OPTIONS:
                combo.addItem(label, code)
            qs = self.config.settings.get("quick_select", {}) or {}
            for c in (qs.get("customs", []) or []):
                if c.get("enabled", True):
                    lang = str(c.get("lang", FALLBACK_TARGET_LANG))
                    base = OFFICIAL_LANGS.get(lang, {}).get("label") or lang
                    combo.addItem(f"{base}（{str(c.get('name', ''))[:4]}）", f"custom:{c.get('id', '')}")
            combo.blockSignals(False)
        self._select_combo_by_data(self.combo_src_lang, str(self.config.settings.get("source_lang", "auto")))
        self._select_combo_by_data(self.combo_tgt_lang, str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG)))

    @staticmethod
    def _select_combo_by_data(combo: QComboBox, data: str) -> None:
        idx = combo.findData(data)
        if idx < 0:
            for c in range(combo.count()):
                if str(combo.itemData(c) or "") == data:
                    idx = c
                    break
        if idx < 0:
            idx = 0 if data == "auto" else min(1, combo.count() - 1)
        combo.blockSignals(True)
        combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _on_lang_changed(self, _t: str) -> None:
        def code(c: QComboBox) -> str:
            d = str(c.currentData() or "")
            if d.startswith("custom:"):
                cid = d.split(":", 1)[1]
                return self._chip_lang("custom", cid) or FALLBACK_TARGET_LANG
            return d or "auto"

        src = code(self.combo_src_lang)
        tgt = code(self.combo_tgt_lang)
        if src != self.config.settings.get("source_lang"):
            self._prev_src = str(self.config.settings.get("source_lang", "auto"))
        if tgt != self.config.settings.get("target_lang"):
            self._prev_tgt = str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG))
        self.config.settings["source_lang"] = src
        self.config.settings["target_lang"] = tgt
        self._active_quick = self._resolve_active_quick()
        self.config.save_settings()
        self._sync_active_ui()

    def _rollback_lang(self, which: str) -> None:
        """右键语言框 = 回退上一次的选择（两个状态来回切换，而不是一直退）"""
        key = "source_lang" if which == "src" else "target_lang"
        fallback = "auto" if which == "src" else FALLBACK_TARGET_LANG
        cur = str(self.config.settings.get(key, fallback))
        prev = str(self._prev_src if which == "src" else self._prev_tgt)
        if prev == cur:
            return
        self.config.settings[key] = prev
        if which == "src":
            self._prev_src = cur
        else:
            self._prev_tgt = cur
        self.config.save_settings()
        self._active_quick = self._resolve_active_quick()
        self._rebuild_select_pos()
        self._sync_active_ui()
        self._log_status(f"{'源' if which == 'src' else '目标'}语言回退 -> {prev}")

    def _rebuild_select_pos(self) -> None:
        self._select_combo_by_data(self.combo_src_lang, str(self.config.settings.get("source_lang", "auto")))
        self._select_combo_by_data(self.combo_tgt_lang, str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG)))

    def _swap_wall_languages(self) -> None:
        a, b = self.combo_src_lang.currentIndex(), self.combo_tgt_lang.currentIndex()
        self._prev_src = str(self.config.settings.get("target_lang", FALLBACK_TARGET_LANG))
        self._prev_tgt = str(self.config.settings.get("source_lang", "auto"))
        self.combo_src_lang.blockSignals(True)
        self.combo_tgt_lang.blockSignals(True)
        self.combo_src_lang.setCurrentIndex(b)
        self.combo_tgt_lang.setCurrentIndex(a)
        self.combo_src_lang.blockSignals(False)
        self.combo_tgt_lang.blockSignals(False)
        self.config.settings["source_lang"] = str(self.combo_src_lang.currentData() or "auto")
        self.config.settings["target_lang"] = str(self.combo_tgt_lang.currentData() or FALLBACK_TARGET_LANG)
        self._active_quick = self._resolve_active_quick()
        self.config.save_settings()
        self._sync_active_ui()

    def _reset_langs_default(self) -> None:
        self.config.settings["source_lang"] = "auto"
        self.config.settings["target_lang"] = FALLBACK_TARGET_LANG
        self._prev_src, self._prev_tgt = "auto", FALLBACK_TARGET_LANG
        self.config.save_settings()
        self._active_quick = self._resolve_active_quick()
        self._rebuild_select_pos()
        self._sync_active_ui()
        self._log_status("语言已恢复默认：自动检测 → 美式英语")

    def _set_persona(self, mode: str) -> None:
        self.config.settings["domain_mode"] = mode
        self.config.save_settings()
        self._log_status(f"场景人设 -> 【{mode}】")

    # ---------------- 交互 ----------------
    def _toggle_theme(self) -> None:
        self._apply_theme(other_theme(str(self.config.settings.get("ui_theme", "dark"))))

    def _apply_theme(self, name: str) -> None:
        self.config.settings["ui_theme"] = name
        self.config.save_settings()
        self.T = get_theme(name)
        fade_in(self.centralWidget(), ms=ANIM_FADE_MS, config=self.config, done=self._force_wall_repaint)
        self._style_all()
        self.txt_input.restyle(self.T)
        self.refresh_wall_list()
        if hasattr(self, "ball"):
            self.ball.retheme(self.T)
        if hasattr(self, "tray"):
            try:
                self.tray.setIcon(self._tray_icon())
            except Exception:
                pass
        if self._settings_win is not None:
            try:
                self._settings_win.apply_theme(self.T)
            except Exception:
                pass

    def _force_wall_repaint(self) -> None:
        """主题淡切收尾：全量重绘墙面与视口，杜绝淡切动画期间旧帧像素残留"""
        try:
            self.stream_holder.update()
            self.scroll_wall.viewport().update()
            for i in range(self.wall_stream_layout.count()):
                w = self.wall_stream_layout.itemAt(i).widget()
                if w is not None:
                    w.update()
        except Exception:
            pass

    def _update_capacity_label(self) -> None:
        # 用户明确：右下角计数是废话，不显示（容量策略仍在内部生效）
        if hasattr(self, "lbl_capacity"):
            self.lbl_capacity.setVisible(False)

    def _submit_wall_input(self) -> None:
        text = self.txt_input.toPlainText().strip()
        if not text:
            return
        target = self.config.settings.get("target_lang", FALLBACK_TARGET_LANG)
        if target == "auto":
            target = "zh-CN"
        res = self.action_manual_translate(text, target)
        if res["ok"]:
            if self._use_system_clipboard:
                try:
                    QApplication.clipboard().setText(res["translated_text"])
                except Exception:
                    pass
            self.txt_input.clear()
            self.refresh_wall_list(animate_last=True)
            self._scroll_latest()

    def _on_wall_scroll(self, value: int) -> None:
        try:
            self._stick_to_bottom = value >= self.scroll_wall.verticalScrollBar().maximum() - 2
        except Exception:
            pass

    def _scroll_latest(self) -> None:
        try:
            bar = self.scroll_wall.verticalScrollBar()
            last_card = None
            for i in range(self.wall_stream_layout.count() - 1, -1, -1):
                w = self.wall_stream_layout.itemAt(i).widget()
                if isinstance(w, WallBubbleCard):
                    last_card = w
                    break
            if last_card is not None:
                self.scroll_wall.ensureWidgetVisible(last_card, 0, 8)
            else:
                bar.setValue(bar.maximum())
        except Exception:
            pass

    def wall_card_count(self) -> int:
        if not HAS_NATIVE_PYSIDE6 or not hasattr(self, "wall_stream_layout"):
            return 0
        return len([i for i in range(self.wall_stream_layout.count()) if isinstance(self.wall_stream_layout.itemAt(i).widget(), WallBubbleCard)])

    def _reassert_wall_sizing(self) -> None:
        """墙面高度自愈：按“当前视口宽度下的真实换行高度”重设内容容器。

        不能用 layout.sizeHint()/widget.adjustSize()：QLabel 开启自动换行后 sizeHint 是
        按默认窄宽度估算的，会把 10 条卡片算成 1600px（真实仅 820px），滚到底后最新
        卡片落在视口上方，表现为“发送两个字后看不到 / 墙上只有一片空白”。
        layout.heightForWidth() 才会按真实宽度逐卡计算换行高度。"""
        try:
            lay = self.wall_stream_layout
            lay.invalidate()
            lay.activate()
            vp = self.scroll_wall.viewport()
            width = max(1, vp.width())
            if width < 80:
                return  # 窗口尚未完成首次布局，等 60ms 的下一轮再量
            # 贴底意图：重设高度会让滚动条最大值变大，原本贴在底部的视口如果不重新
            # 贴底，最新卡片就被挤到视口下方（表现为"刚翻译完却看不到最后一条"）。
            stick = False
            try:
                bar = self.scroll_wall.verticalScrollBar()
                stick = bar.value() >= bar.maximum() - 2
            except Exception:
                pass
            height = int(lay.heightForWidth(width))
            if height <= 0:
                height = int(lay.sizeHint().height())
            height = max(vp.height(), height)
            holder = self.stream_holder
            if holder.width() != width or holder.height() != height:
                holder.resize(width, height)
            holder.update()
            vp.update()
            if stick:
                QTimer.singleShot(0, self._stick_wall_to_bottom)
        except Exception:
            pass

    def _stick_wall_to_bottom(self) -> None:
        """高度自愈后的贴底兜底：范围更新完成再滚到最新一条（不打断用户手动上滑）。"""
        try:
            last_card = None
            for i in range(self.wall_stream_layout.count() - 1, -1, -1):
                w = self.wall_stream_layout.itemAt(i).widget()
                if isinstance(w, WallBubbleCard):
                    last_card = w
                    break
            if last_card is not None:
                self.scroll_wall.ensureWidgetVisible(last_card, 0, 8)
            else:
                bar = self.scroll_wall.verticalScrollBar()
                bar.setValue(bar.maximum())
        except Exception:
            pass

    def refresh_wall_list(self, animate_last: bool = False) -> None:
        if not (HAS_NATIVE_PYSIDE6 and hasattr(self, "wall_stream_layout")):
            return
        # 重建纪律：旧卡先移出布局并立即隐藏（deleteLater 要到下一轮事件循环才生效，
        # 不先 hide 的话旧卡会与新卡真实重叠数帧——切主题时肉眼可见的"撞卡/谍影"）
        stale = []
        while self.wall_stream_layout.count() > 1:
            it = self.wall_stream_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                stale.append(w)
        persona = self.config.settings.get("domain_mode", "")
        if bool(self.config.settings.get("offline_mode", False)):
            self.wall_stream_layout.insertWidget(0, OfflineNoticeBubble(self.T))
        cap = self.config.wall_capacity()
        # Storage returns newest-first for efficient lookup; render chat history oldest-first.
        items = list(reversed(self.config.list_wall_items(limit=cap)))
        wide = self.scroll_wall.viewport().width() >= 460
        callbacks = {
            "on_delete": self._delete_wall_item,
            "on_clear_wall": self._clear_wall,
            "on_collapse": self._collapse_to_ball,
            "on_close": self._hide_to_tray,
            "on_pin_top": self._toggle_pin_top,
            "on_settings": self._open_settings,
        }
        for item in items:
            self.wall_stream_layout.insertWidget(
                self.wall_stream_layout.count() - 1,
                WallBubbleCard(item, persona_label=str(persona), T=self.T, wide=wide, callbacks=callbacks),
            )
        if not items:
            # 只要墙是空的就必须渲染高定缺省页（插画+原因+CTA）。
            # 旧实现用 hint_seen 把空态限制成"仅首次露面一次"，删空/清空后
            # 用户面对的是一片空白 —— 属规范明令禁止的"只丢一句暂无数据"。
            self.wall_stream_layout.insertWidget(0, self._empty_hint())
            if not bool(self.config.settings.get("hint_seen", False)):
                self.config.settings["hint_seen"] = True
                try:
                    self.config.save_settings()
                except Exception:
                    pass
        for w in stale:
            w.deleteLater()
        self._update_capacity_label()
        # 高度自愈：0ms 修早期竞态 + 60ms 修滚动条出现导致的视口宽度变化 + 320ms 修进场动画
        QTimer.singleShot(0, self._reassert_wall_sizing)
        QTimer.singleShot(60, self._reassert_wall_sizing)
        QTimer.singleShot(320, self._reassert_wall_sizing)
        if animate_last:
            for i in range(self.wall_stream_layout.count() - 2, -1, -1):
                w = self.wall_stream_layout.itemAt(i).widget()
                if isinstance(w, WallBubbleCard):
                    card_enter(w, config=self.config)
                    break
            # 新消息必须完整滚入视口：等高度/滚动条稳定后再滚两次，避免只看到半张卡
            QTimer.singleShot(0, self._scroll_latest)
            QTimer.singleShot(80, self._scroll_latest)
            QTimer.singleShot(380, self._scroll_latest)

    def _empty_hint(self) -> QWidget:
        """高定智能缺省页（插画 + 原因 + 明确 CTA）。

        《软件通用要求 · 智能缺省页》：严禁只丢下一句"暂无数据"。
        旧实现是一行 12px 灰字、无图标、无 CTA（代码注释自认"没有图标"），
        属审计驳回项。现改为 EmptyState 原子母版：纤细线性插画 + 原因说明 +
        唯一强调色 CTA「开始输入」，点击后自动聚焦输入框。
        """
        box = EmptyState(
            theme=self.T,
            kind=EmptyKind.EMPTY,
            title="还没有翻译记录",
            desc="输入任意内容按 Enter，即可上墙并自动翻译。",
            cta_text="开始输入",
            on_action=self._focus_input,
        )
        box.setMinimumHeight(max(240, self.scroll_wall.viewport().height() - 16))
        return box

    def _focus_input(self) -> None:
        """缺省页 CTA 的真实闭环：把焦点送到主输入框（不死按钮）。"""
        for attr in ("input_box", "edit_box", "txt_input", "txt", "input_edit", "line_input"):
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, "setFocus"):
                try:
                    w.setFocus()
                    return
                except Exception:
                    continue
        try:
            self.activateWindow()
        except Exception:
            pass

    # ---------------- 气泡动作 ----------------
    def _on_network_changed(self, online: bool) -> None:
        """断网/恢复回调：只更新状态栏与轻提示，绝不弹窗阻断用户操作。"""
        if online:
            self._log_status("网络连接已恢复")
        else:
            self._log_status("网络连接已断开，正在尝试重连…")

    def _show_initial_skeleton(self) -> None:
        """首屏骨架屏：杜绝白屏与"加载中…"干瘪文案。

        《软件通用要求 · 加载体验分级》：首屏拉取必须渲染与真实卡片
        1:1 对齐的流光骨架屏，数据返回后平滑过渡。
        """
        if not hasattr(self, "wall_stream_layout"):
            return
        try:
            self._skeleton = SkeletonWall(theme=self.T, count=3, lines=3)
            self.wall_stream_layout.insertWidget(0, self._skeleton)
            QTimer.singleShot(650, self._finish_skeleton)
        except Exception:
            self._skeleton = None

    def _finish_skeleton(self) -> None:
        """骨架 → 真实内容平滑切换（先撤骨架再刷新，避免同帧双渲染闪烁）。"""
        sk = getattr(self, "_skeleton", None)
        self._skeleton = None
        if sk is not None:
            try:
                self.wall_stream_layout.removeWidget(sk)
                sk.stop()
                sk.hide()
                sk.deleteLater()
            except Exception:
                pass
        try:
            self.refresh_wall_list()
        except Exception:
            pass

    def _delete_wall_item(self, wall_id: int) -> None:
        """删除单条 —— 不可逆，先二次确认（警示红 #FF3B30，Esc/点遮罩可取消）。"""
        ok = confirm(
            parent=self,
            theme=self.T,
            title="删除此记录？",
            message="删除后无法恢复。",
            confirm_text="删除",
            danger=True,
        )
        if not ok:
            self._log_status("已取消删除")
            return
        self.config.delete_wall_item(int(wall_id))
        self.refresh_wall_list()
        if self._toast is not None:
            self._toast.success("已删除")

    def _clear_wall(self) -> None:
        """清空翻译墙 —— 不可逆破坏性操作，必须先二次确认。

        《软件通用要求 · 破坏性操作二次确认》：禁止一键执行，必须弹居中 Dialog，
        确认按钮使用警示红 #FF3B30。旧实现直接 clear_wall_items() 且全仓无 QMessageBox，
        属审计 P0 阻断项，此处接入 ConfirmDialog 原子组件。
        """
        items = self.config.list_wall_items(limit=200)
        count = len(items) if items else 0
        if count == 0:
            self._log_status("翻译墙已是空的")
            return
        ok = confirm(
            parent=self,
            theme=self.T,
            title="清空翻译墙？",
            message=f"{count} 条记录将被永久删除，无法恢复。",
            confirm_text="清空",
            danger=True,
        )
        if not ok:
            self._log_status("已取消清空")
            return
        removed = self.config.clear_wall_items()
        self._log_status(f"已清空翻译墙 ({removed} 条)")
        self.refresh_wall_list()

    def _toggle_pin_top(self) -> None:
        self.is_pinned_top = not self.is_pinned_top
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.is_pinned_top)
        self.btn_pin.setChecked(self.is_pinned_top)
        if not self.isVisible():
            self.show()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        self._log_status("翻译墙已固定置顶" if self.is_pinned_top else "翻译墙已取消固定")

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # ---------------- 右键菜单 ----------------
    def _pick_wall_bg(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择翻译墙背景图", "",
                                              "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        self.config.settings["custom_bg"] = path
        try:
            self.config.save_settings()
        except Exception:
            pass
        self._apply_custom_bg()

    def _clear_wall_bg(self) -> None:
        self.config.settings["custom_bg"] = ""
        try:
            self.config.save_settings()
        except Exception:
            pass
        self._apply_custom_bg()

    def _wall_blank_menu(self, pos) -> None:
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        menu.addAction(glyph_icon("image", 16, fg), "更换背景图…", self._pick_wall_bg)
        menu.addAction(glyph_icon("refresh", 16, fg), "恢复默认背景", self._clear_wall_bg)
        menu.addSeparator()
        menu.addAction(glyph_icon("broom", 16, fg), "清空气泡", self._clear_wall)
        menu.addAction(glyph_icon("ball", 16, fg), "收起翻译墙", self._collapse_to_ball)
        menu.addAction(glyph_icon("close", 16, fg), "关闭", self._hide_to_tray)
        menu.addAction(glyph_icon("pin", 16, fg), "固定", self._toggle_pin_top)
        menu.addAction(glyph_icon("settings", 16, fg), "进入设置", self._open_settings)
        menu.exec(self.scroll_wall.viewport().mapToGlobal(pos))

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        # 非墙流区域（顶栏/侧栏/输入条空白）同样给全局菜单
        from ui.icons import glyph_icon

        fg = "#F5F5F7" if bool(self.T.get("is_dark", True)) else "#1D1D1F"
        menu = QMenu(self)
        menu.setStyleSheet(WallBubbleCard._menu_qss(self.T))
        menu.addAction(glyph_icon("broom", 16, fg), "清空气泡", self._clear_wall)
        menu.addAction(glyph_icon("ball", 16, fg), "收起翻译墙", self._collapse_to_ball)
        menu.addAction(glyph_icon("close", 16, fg), "关闭", self._hide_to_tray)
        menu.addAction(glyph_icon("pin", 16, fg), "固定", self._toggle_pin_top)
        menu.addAction(glyph_icon("settings", 16, fg), "进入设置", self._open_settings)
        menu.exec(event.globalPos())

    # ---------------- 交通灯行为 ----------------
    def _hide_to_tray(self) -> None:
        self.hide()
        if hasattr(self, "tray"):
            self.tray.show()
            self.tray.showMessage("⏳ Cryptic 翻译墙", "已隐藏到托盘（Alt+W 或托盘可唤起）", QSystemTrayIcon.MessageIcon.Information, 1800)

    def _restore_from_tray(self) -> None:
        if hasattr(self, "ball") and self.ball.isVisible():
            self.ball.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _collapse_to_ball(self) -> None:
        if not hasattr(self, "ball"):
            self.hide()
            return
        self._pre_morph_geometry = self.geometry()
        pos = QPoint(max(40, self.geometry().right() - 150), max(40, self.geometry().top() + 70))
        morph_window(self, QRect(pos, QSize(56, 56)), config=self.config, on_done=lambda: (self.hide(), self.ball.move(pos), self.ball.show()))

    def _expand_from_ball(self) -> None:
        ball_geo = self.ball.geometry() if self.ball.isVisible() else QRect(self.x(), self.y(), 56, 56)
        self.ball.hide()
        full = getattr(self, "_pre_morph_geometry", None) or QRect(self.x(), self.y(), 980, 680)
        self.setGeometry(QRect(ball_geo.topLeft(), QSize(56, 56)))
        self.showNormal()
        self.raise_()
        self.activateWindow()
        morph_window(self, full, config=self.config)

    def _open_settings(self, category: str = "") -> None:
        """独立设置窗口（ui/settings_window.py）；category 可直达某页"""
        try:
            from ui.settings_window import SettingsWindow

            if self._settings_win is None:
                self._settings_win = SettingsWindow(
                    theme=self.T,
                    on_set_theme=self._apply_theme,
                    on_set_reduce_motion=self._set_reduce_motion,
                    on_open_dir=self._open_shot_dir,
                    on_change_dir=self._change_shot_dir,
                    on_module=lambda mid: getattr(
                        self.overlay_ctl,
                        {"immersive": "start_immersive", "workbench": "start_workbench", "penetrating": "toggle_penetrating"}[mid],
                    )(),
                    reduce_motion=bool(self.config.settings.get("reduce_motion", False)),
                    screenshot_dir=str(self.overlay_ctl.screenshot_policy.resolve_dir()),
                    hotkeys=self.config.settings.get("hotkeys", {}),
                    hwid=self.config.settings.get("hwid", ""),
                    invite_code=self.pricing_engine.ensure_user(self.config.settings["hwid"])["invite_code"],
                    on_quick_changed=self._on_quick_settings_changed,
                    on_bg_changed=self._on_bg_changed,
                    on_redeem_txid=self._do_redeem_txid,
                    on_create_payment_intent=self._do_create_payment_intent,
                    on_activate_key=self._do_activate_key,
                    on_apply_invite=self._do_apply_invite,
                    on_refresh_status=self._get_user_status,
                    on_rebind_hotkey=self._do_rebind_hotkey,
                    on_hotkey_recording=self._set_hotkey_recording,
                    is_paid_vip=self._cached_vip(),
                    config=self.config,
                    parent=self,
                )
            else:
                self._settings_win.refresh_identity()
            self._settings_win.show()
            self._settings_win.raise_()
            self._settings_win.activateWindow()
            if category:
                try:
                    self._settings_win.show_category(category)
                except Exception:
                    pass
        except Exception as exc:
            self._log_status(f"设置窗口暂不可用：{type(exc).__name__}: {exc}")

    def _do_rebind_hotkey(self, action_id: str, modifier: str, keys: List[str]) -> Tuple[bool, str]:
        """设置中心改绑回调：引擎校验+持久化后，原生热键免重启重注册（Round 18 键弦录制）"""
        ok, msg = self.hotkey_engine.validate_and_bind(action_id, modifier, keys)
        if not ok:
            return False, msg
        try:
            self.overlay_ctl.refresh_native_chords()
        except Exception as exc:
            self._log_status(f"键弦已保存，但原生热键重注册失败：{type(exc).__name__}: {exc}")
            return True, f"{msg}（原生重注册失败，重启后生效）"
        self._log_status(msg)
        return True, f"{msg}，已免重启生效"

    def _set_hotkey_recording(self, active: bool) -> None:
        """录制期挂起原生热键：RegisterHotKey 真注销（OS 会吞键，仅忽略事件不够）+ LL 钩子直通；
        结束录制后由 refresh_native_chords 按最新配置重注册。"""
        ctl = getattr(self, "overlay_ctl", None)
        if ctl is None:
            return
        try:
            ctl.suppress_native_hotkeys(bool(active))
            if not active:
                ctl.refresh_native_chords()
        except Exception as exc:
            self._log_status(f"录制模式热键挂起/恢复异常：{type(exc).__name__}: {exc}")

    def _do_create_payment_intent(self, tier_code: str) -> Tuple[bool, str, str]:
        try:
            pending = self.commerce_client.create_payment_intent(tier_code)
            amount = pending.get("amount_usdt", "")
            wallet = pending.get("wallet", "")
            expires = time.strftime("%H:%M:%S", time.localtime(float(pending.get("expires_at", 0)) / 1000.0))
            if not wallet or not str(wallet).startswith("T"):
                return False, "云端未配置有效 TRON 收款地址；请联系商家，切勿转账。", ""
            return True, (
                f"支付订单已创建（有效至 {expires}）。请只通过 TRON/TRC20 网络向 {wallet} "
                f"精确转账 {amount} USDT。金额含订单唯一尾数，请勿四舍五入或转其他网络。付款确认后再提交 TXID。"
            ), str(wallet)
        except Exception as exc:
            return False, f"创建支付订单失败：{type(exc).__name__}: {exc}。请勿在未生成订单时转账。", ""

    def _do_redeem_txid(self, txid: str, tier_code: str) -> Tuple[bool, str]:
        try:
            ok, msg, _user = self.commerce_client.redeem_payment(txid)
            if ok:
                self._log_status("云端链上支付核验成功，会员权益已签名同步")
            return ok, msg
        except Exception as exc:
            return False, f"付款核销未能确认（{type(exc).__name__}）。请先刷新会员状态，勿重复转账。"

    def _do_activate_key(self, key: str) -> Tuple[bool, str]:
        try:
            from core.license_client import activate_with_key
            ok, msg = activate_with_key(self.config, key)
            if ok:
                self._log_status("卡密激活成功！")
            return ok, msg
        except Exception as exc:
            return False, f"卡密激活失败（{type(exc).__name__}）；本地权益未能确认。"

    def _do_apply_invite(self, invite_code: str) -> Tuple[bool, str]:
        try:
            ok, msg, _info = self.commerce_client.apply_referral(invite_code)
            if ok:
                self._log_status("云端邀请码验证成功，体验权益已签名同步")
            return ok, msg
        except Exception as exc:
            return False, f"邀请码处理失败（{type(exc).__name__}），请稍后重试。"

    def _get_user_status(self) -> Dict[str, Any]:
        # Try to refresh a short-lived signed cloud entitlement; offline failure never creates rights.
        try:
            self.commerce_client.refresh_entitlement()
        except Exception:
            pass
        hwid = str(self.config.settings.get("hwid", "")).strip().upper()
        return self.pricing_engine.ensure_user(hwid)

    def _cached_vip(self) -> bool:
        try:
            return bool(self._get_user_status().get("is_vip_active", False))
        except Exception:
            return False

    def _on_quick_settings_changed(self) -> None:
        """设置页改动快捷选择后：重建侧栏与语言下拉并联动激活态"""
        self._active_quick = self._resolve_active_quick()
        self._rebuild_quick_chips()
        self._rebuild_lang_combos()
        self._sync_active_ui()

    def _on_bg_changed(self) -> None:
        self._apply_custom_bg()

    def _set_reduce_motion(self, enabled: bool) -> None:
        self.config.settings["reduce_motion"] = bool(enabled)
        self.config.save_settings()

    def _open_shot_dir(self) -> None:
        import subprocess

        p = self.overlay_ctl.screenshot_policy.resolve_dir()
        p.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(p)])

    def _change_shot_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择【截图记录】隔离文件夹", str(self.overlay_ctl.screenshot_policy.resolve_dir()))
        if chosen:
            self.overlay_ctl.set_screenshot_dir(chosen)
            if self._settings_win is not None:
                try:
                    self._settings_win.set_screenshot_dir(chosen)
                except Exception:
                    pass

    def _quit_app(self) -> None:
        self.close()
        QApplication.quit()

    def _sync_clipboard_buffer(self) -> None:
        if not self._use_system_clipboard:
            return
        try:
            self.clipboard_text_buffer = QApplication.clipboard().text() or ""
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        assistant = getattr(self, "triple_space_assistant", None)
        if assistant is not None:
            assistant.shutdown()
        ctl = getattr(self, "overlay_ctl", None)
        if ctl is not None:
            ctl.shutdown()
        if hasattr(self, "tray"):
            try:
                self.tray.hide()
            except Exception:
                pass
        if self._settings_win is not None:
            try:
                self._settings_win.close()
            except Exception:
                pass
        super().closeEvent(event)

    # ---------------- 窗口自适应（小窗紧凑模式） ----------------
    def resizeEvent(self, event) -> None:  # noqa: N802
        # 响应式四档：完整栏(≥700) → 图标轨(430~700) → 极窄(430~)隐藏品牌文字并收起右侧按钮
        if HAS_NATIVE_PYSIDE6 and hasattr(self, "lbl_brand"):
            w = self.width()
            self.lbl_brand.setVisible(w >= 470)
            if hasattr(self, "_status_row"):
                self._status_row.setVisible(w >= COMPACT_WIDTH)
            if hasattr(self, "sidebar"):
                self._apply_rail(True)
                self.sidebar.setVisible(not self._sidebar_collapsed)
            self._set_combo_compact(w < COMPACT_WIDTH)
            narrow = w < OVERFLOW_WIDTH
            for b in (getattr(self, "btn_pin", None), getattr(self, "btn_ball", None), getattr(self, "btn_expand", None)):
                if b is not None:
                    b.setVisible(not narrow)
            if hasattr(self, "btn_more"):
                self.btn_more.setVisible(narrow)
            # 极窄窗：自动检测下拉与 ⇄ 让位，保证「目标语言」完整可读
            if hasattr(self, "combo_src_lang"):
                self.combo_src_lang.setVisible(not narrow)
            if hasattr(self, "btn_swap"):
                self.btn_swap.setVisible(not narrow)
            if hasattr(self, "combo_tgt_lang"):
                self.combo_tgt_lang.setMinimumWidth(80 if narrow else 96)
        # 宽度变化 → 换行高度变化 → 防抖触发卡片高度自愈（与刷新竞态同源）
        was_at_bottom = bool(getattr(self, "_stick_to_bottom", False))
        if not hasattr(self, "_resize_reassert_timer"):
            self._resize_reassert_timer = QTimer(self)
            self._resize_reassert_timer.setSingleShot(True)
            self._resize_reassert_timer.setInterval(120)
            self._resize_reassert_timer.timeout.connect(self._reassert_wall_sizing)
        self._resize_reassert_timer.start()
        # 用户原本就在看最新消息时，缩放窗口后不能被甩到旧消息；重排完成后再贴底
        if was_at_bottom:
            QTimer.singleShot(420, self._scroll_latest)
        super().resizeEvent(event)

    # ---------------- 全窗拖动（顶栏与侧栏空白区；聊天流空白由 DragAnywhereFilter 接管） ----------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if HAS_NATIVE_PYSIDE6 and event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            in_topbar = child is not None and (child is self.topbar or self.topbar.isAncestorOf(child))
            in_sidebar = child is not None and (child is self.sidebar or self.sidebar.isAncestorOf(child))
            interactive = isinstance(child, (QPushButton, QComboBox, _SideChip))
            if (in_topbar or in_sidebar) and not interactive:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if HAS_NATIVE_PYSIDE6 and self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)
