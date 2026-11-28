#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
键弦录制（Round 18 · 设置中心快捷键页「修改」能力）
================================================================================
- ChordCapture：纯按键捕获状态机（零 Qt 依赖，可无头单元测试）。
  录制规则与 core.chord_hotkey_engine 完全同源：修饰键 Ctrl/Alt/Shift 三选一 +
  1~3 个字母/数字/F1~F12/` 键；特例「双击 Ctrl」（先按下并松开 Ctrl，再按 Ctrl）。
- ChordRecorderDialog：无边框录制对话框（实时预览 + Esc 取消 + Enter 确认）。
  录制期间由主窗回调挂起原生热键（RegisterHotKey 真注销 + LL 钩子直通），
  否则与既有键弦相同的按键会被系统钩子吞掉，对话框永远收不到。
- 对话框只负责采集：校验（保护键/冲突/持久化）全部交给注入的
  on_confirm 回调（主窗 → ChordHotkeyEngine.validate_and_bind），窗口自身不做业务。
================================================================================
对外 API：
    cap = ChordCapture()
    cap.arm_modifier("Ctrl"); cap.add_key("K")     # -> ("Ctrl", ["K"])
    cap.set_double_ctrl()                          # -> ("Ctrl", ["Ctrl"])
    dlg = ChordRecorderDialog(theme_dict, action_label, current_modifier, current_keys)
    if dlg.exec() == QDialog.DialogCode.Accepted:
        modifier, keys = dlg.result_chord()
"""
from typing import Any, List, Optional, Tuple

from core.chord_hotkey_engine import MAX_CHORD_KEYS

try:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFontMetrics, QKeySequence, QPainter, QPainterPath
    from PySide6.QtWidgets import (
        QDialog,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False

# 与 core.chord_hotkey_engine.validate_and_bind 同源的合法键值规则
_ALLOWED_SINGLE_KEYS = ("~",)
_FKEY_MAX = 12

KEY_MODIFIER_NAMES = {
    "Ctrl": "Ctrl",
    "Alt": "Alt",
    "Shift": "Shift",
}


def is_valid_chord_key(key: str) -> bool:
    """与引擎一致的键值合法性判断：单字符字母/数字、F1~F12、` """
    k = (key or "").strip().upper()
    if not k:
        return False
    if len(k) == 1 and k.isalnum():
        return True
    if k in _ALLOWED_SINGLE_KEYS:
        return True
    if len(k) in (2, 3) and k[0] == "F" and k[1:].isdigit():
        return 1 <= int(k[1:]) <= _FKEY_MAX
    return False


class ChordCapture:
    """录制状态机：修饰键三选一 + 1~3 个普通键；支持双击 Ctrl 特例（零 Qt 依赖）"""

    MODIFIERS = ("Ctrl", "Alt", "Shift")
    MAX_KEYS = MAX_CHORD_KEYS

    def __init__(self) -> None:
        self.modifier: Optional[str] = None
        self.keys: List[str] = []
        self.double_ctrl: bool = False

    def reset(self) -> None:
        self.modifier = None
        self.keys = []
        self.double_ctrl = False

    def arm_modifier(self, modifier: str) -> None:
        """按下/切换修饰键：清空已录普通键（一个键弦只允许一个修饰键）"""
        mod = (modifier or "").strip().capitalize()
        if mod not in self.MODIFIERS:
            return
        if mod != self.modifier or self.double_ctrl:
            self.modifier = mod
            self.keys = []
            self.double_ctrl = False

    def add_key(self, key: str) -> Tuple[bool, str]:
        """录入一个普通键；返回 (是否成功, 提示)"""
        k = (key or "").strip().upper()
        if not k:
            return False, "无法识别该按键，请换一个键"
        if self.double_ctrl:
            return False, "双击 Ctrl 键弦不能再追加按键，请先点「重录」"
        if not self.modifier:
            return False, "请先按住 Ctrl / Alt / Shift 修饰键"
        if len(self.keys) >= self.MAX_KEYS:
            return False, f"最多录制 {self.MAX_KEYS} 个键，请点「确定」保存或「重录」"
        if not is_valid_chord_key(k):
            return False, f"不支持按键 {k}（仅支持字母/数字/F1~F12/`）"
        if k in self.keys:
            return False, f"按键 {k} 已录入，请换一个键"
        self.keys.append(k)
        return True, "ok"

    def set_double_ctrl(self) -> None:
        """录入双击 Ctrl 特例（修饰键 Ctrl + 单键 Ctrl）"""
        self.modifier = "Ctrl"
        self.keys = ["Ctrl"]
        self.double_ctrl = True

    def is_complete(self) -> bool:
        """是否已录出完整键弦（修饰键 + 至少 1 个普通键）"""
        return bool(self.modifier) and len(self.keys) >= 1

    def chord(self) -> Optional[Tuple[str, List[str]]]:
        if not self.is_complete():
            return None
        return self.modifier, list(self.keys)


if HAS_PYSIDE6:

    class ChordRecorderDialog(QDialog):
        """无边框键弦录制对话框：只采集，不校验不持久化（回调外发）"""

        _MOD_KEY = {
            Qt.Key.Key_Control: "Ctrl",
            Qt.Key.Key_Alt: "Alt",
            Qt.Key.Key_Shift: "Shift",
        }

        def __init__(
            self,
            theme: dict,
            action_label: str,
            current_modifier: str = "",
            current_keys: Optional[List[str]] = None,
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._theme = dict(theme or {})
            self._action_label = str(action_label or "")
            self._prefill_modifier = str(current_modifier or "")
            self._prefill_keys = [str(k).strip() for k in (current_keys or []) if str(k).strip()]
            self._cap = ChordCapture()
            # 预填当前键弦（便于在原键弦基础上追加/微调；点「重录」清空）
            cur_mod = (self._prefill_modifier or "").strip().capitalize()
            if cur_mod in ChordCapture.MODIFIERS:
                cur_keys = [str(k).strip() for k in (self._prefill_keys or []) if str(k).strip()]
                if cur_keys == ["Ctrl"] and cur_mod == "Ctrl":
                    self._cap.set_double_ctrl()
                elif cur_keys:
                    self._cap.arm_modifier(cur_mod)
                    for k in cur_keys[: ChordCapture.MAX_KEYS]:
                        self._cap.add_key(k)
            self._ctrl_seen_released = False
            self._status_msg = ""
            self._status_ok = True
            self._drag_pos = None

            self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
            self.setModal(True)
            self.setFixedSize(440, 260)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._build_ui()

        # ---------- UI ----------
        def _c(self, key: str, fallback_key: str = "panel_bg") -> str:
            value = str(self._theme.get(key, "") or "")
            if not value:
                value = str(self._theme.get(fallback_key, "") or "")
            return value or "#20232B"

        def _build_ui(self) -> None:
            lay = QVBoxLayout(self)
            lay.setContentsMargins(20, 16, 20, 16)
            lay.setSpacing(8)

            title = QLabel(f"🎹 录制新键弦 — {self._action_label}")
            title.setObjectName("recTitle")
            lay.addWidget(title)

            self._lbl_current = QLabel("")
            self._lbl_current.setObjectName("recCurrent")
            lay.addWidget(self._lbl_current)

            self._lbl_preview = QLabel("—")
            self._lbl_preview.setObjectName("recPreview")
            self._lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(self._lbl_preview, 1)

            hint = QLabel(
                "按住 Ctrl / Alt / Shift，再按 1~3 个字母 / 数字 / F1~F12 键\n"
                "双击 Ctrl：先按一下 Ctrl 并松开，再按一下 Ctrl\nEsc 取消 · Enter 确定"
            )
            hint.setObjectName("recHint")
            hint.setWordWrap(True)
            lay.addWidget(hint)

            self._lbl_status = QLabel("")
            self._lbl_status.setObjectName("recStatus")
            self._lbl_status.setWordWrap(True)
            self._lbl_status.setVisible(False)
            lay.addWidget(self._lbl_status)

            btn_row = QHBoxLayout()
            btn_reset = QPushButton("重录")
            btn_reset.setObjectName("ghostBtn")
            btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_reset.clicked.connect(self._on_reset)
            btn_row.addWidget(btn_reset)
            btn_row.addStretch(1)
            btn_cancel = QPushButton("取消")
            btn_cancel.setObjectName("ghostBtn")
            btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_cancel.clicked.connect(self.reject)
            btn_row.addWidget(btn_cancel)
            self._btn_ok = QPushButton("确定")
            self._btn_ok.setObjectName("primaryBtn")
            self._btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
            self._btn_ok.setEnabled(self._cap.is_complete())
            self._btn_ok.clicked.connect(self._confirm)
            btn_row.addWidget(self._btn_ok)
            lay.addLayout(btn_row)

            self._sync_preview()
            self.setStyleSheet(self._build_qss())

        def _build_qss(self) -> str:
            C = self._c
            return f"""
                QDialog {{ background: {C("window_bg")}; border-radius: 8px; }}
                QLabel#recTitle {{ color: {C("title_text", "tgt")}; font-size: 15px; font-weight: 700; }}
                QLabel#recCurrent {{ color: {C("meta", "status_text")}; font-size: 12px; }}
                QLabel#recPreview {{
                    color: {C("primary", "back")}; font-size: 28px; font-weight: 800;
                    background: {C("card_bg", "panel_bg")};
                    border: 1px solid {C("card_border", "panel_border")};
                    border-radius: 8px;
                }}
                QLabel#recHint {{ color: {C("status_text", "meta")}; font-size: 12px; }}
                QLabel#recStatus {{
                    color: {C("err_text", "err_text")}; font-size: 12px; font-weight: 600;
                    background: {C("err_bg", "panel_bg")}; border-radius: 8px; padding: 8px 12px;
                }}
                QPushButton {{ border-radius: 12px; padding: 8px 16px; font-weight: 600; }}
            """

        # ---------- 捕获 ----------
        def keyPressEvent(self, event) -> None:  # noqa: N802
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.reject()
                event.accept()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._confirm()
                event.accept()
                return
            if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                self._on_reset()
                event.accept()
                return
            mod_name = self._MOD_KEY.get(key)
            if mod_name:
                # 双击 Ctrl 特例：Ctrl 已按下并松开（期间未录其他键）时再按下 Ctrl
                if (
                    key == Qt.Key.Key_Control
                    and self._cap.modifier == "Ctrl"
                    and not self._cap.keys
                    and not self._cap.double_ctrl
                    and self._ctrl_seen_released
                ):
                    self._cap.set_double_ctrl()
                    self._ctrl_seen_released = False
                    self._set_status(True, "已录制双击 Ctrl，Enter 确定")
                else:
                    self._cap.arm_modifier(mod_name)
                    self._ctrl_seen_released = False
                self._sync_preview()
                event.accept()
                return
            key_name = QKeySequence(int(key)).toString().strip().upper()
            if key_name:
                ok, msg = self._cap.add_key(key_name)
                self._set_status(ok, msg if not ok else "")
                self._ctrl_seen_released = False
                self._sync_preview()
            event.accept()

        def keyReleaseEvent(self, event) -> None:  # noqa: N802
            if event.key() == Qt.Key.Key_Control and self._cap.modifier == "Ctrl" and not self._cap.keys:
                self._ctrl_seen_released = True
            event.accept()

        # ---------- 状态 ----------
        def _on_reset(self) -> None:
            self._cap.reset()
            self._ctrl_seen_released = False
            self._set_status(True, "")
            self._sync_preview()

        def _sync_preview(self) -> None:
            cur_mod = (self._current_modifier or "").strip()
            cur_keys = " + ".join(self._current_keys or [])
            self._lbl_current.setText(f"当前键弦：{cur_mod + ' + ' + cur_keys if cur_mod else cur_keys or '未设置'}")
            chord = self._cap.chord()
            if chord:
                modifier, keys = chord
                self._lbl_preview.setText(f"{modifier} + " + " + ".join(keys))
            elif self._cap.modifier:
                self._lbl_preview.setText(f"{self._cap.modifier} + ?")
            else:
                self._lbl_preview.setText("—")
            self._btn_ok.setEnabled(self._cap.is_complete())

        def _set_status(self, ok: bool, msg: str) -> None:
            self._status_ok = bool(ok)
            self._status_msg = str(msg or "")
            self._lbl_status.setVisible(bool(self._status_msg))

        def paintEvent(self, event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            path = QPainterPath()
            path.addRoundedRect(
                QRectF(0.5, 0.5, float(self.width()) - 1.0, float(self.height()) - 1.0), 10.0, 10.0
            )
            painter.fillPath(path, QColor(self._c("window_bg")))
            painter.setPen(QColor(self._c("panel_border")))
            painter.drawPath(path)

        # ---------- 结果 ----------
        def _confirm(self) -> None:
            if self._cap.is_complete():
                self.accept()

        @property
        def _current_modifier(self) -> str:
            return getattr(self, "_prefill_modifier", "") or ""

        @property
        def _current_keys(self) -> List[str]:
            return list(getattr(self, "_prefill_keys", []) or [])

        def result_chord(self) -> Optional[Tuple[str, List[str]]]:
            return self._cap.chord()
