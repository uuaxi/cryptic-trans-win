#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ValidatedLineEdit —— 智能表单输入框（原子母版）。

《软件通用要求 · 智能表单校验》：
    禁止在点击"提交"后才报错。必须在输入框失焦的瞬间进行校验，
    并通过红色的微弱"摇头"弹性动画提示错误。
《软件通用要求 · 输入容错与格式化》：
    手机号（3-4-4）、银行卡（4-4-4-4）、身份证输入框，
    必须在输入时自动插入空格进行可视化分段；提交时自动清洗还原为纯字符串。

实现要点：
- onBlur 即验（focusOutEvent），失焦且非空才校验，避免空转打扰
- 错误时：QSS [invalid=true] 红框 + motion.shake_widget 位移关键帧
- 分段格式化：在 textChanged 中按 mask 重排，光标位置按"已输入数字数"精确回填，
  绝不让光标乱跳（这是最容易做错、也最影响手感的点）
- clean() 返回纯数字串，供提交层使用
"""
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLineEdit, QWidget

from .. import tokens as TK
from ..motion import shake_invalid


# --------------------------------------------------------------------------- #
# 格式化器
# --------------------------------------------------------------------------- #
class Formatters:
    """号码可视化分段器。全部返回 (格式化文本, 纯字符)。"""

    @staticmethod
    def digits_only(text: str) -> str:
        return re.sub(r"\D", "", text or "")

    @staticmethod
    def _group(digits: str, groups: List[int], sep: str = " ") -> str:
        out: List[str] = []
        idx = 0
        for size in groups:
            if idx >= len(digits):
                break
            out.append(digits[idx:idx + size])
            idx += size
        if idx < len(digits):
            out.append(digits[idx:])
        return sep.join([p for p in out if p])

    @classmethod
    def phone_cn(cls, text: str) -> str:
        """手机号 3-4-4：138 0013 8000（最多 11 位）。"""
        return cls._group(cls.digits_only(text)[:11], [3, 4, 4])

    @classmethod
    def bank_card(cls, text: str) -> str:
        """银行卡 4-4-4-4（可扩展至 19 位）。"""
        return cls._group(cls.digits_only(text)[:19], [4, 4, 4, 4, 3])

    @classmethod
    def id_card_cn(cls, text: str) -> str:
        """身份证 6-8-4：110101 19900101 1234（末位可为 X）。"""
        raw = (text or "").strip().upper()
        body = re.sub(r"[^0-9X]", "", raw)
        digits = body.replace("X", "")
        head = cls._group(digits[:14], [6, 8])
        tail = digits[14:18]
        parts = [p for p in (head, tail) if p]
        if body.endswith("X") and len(digits) >= 17:
            parts[-1] = (parts[-1] + "X") if parts else "X"
        return " ".join(parts)

    @staticmethod
    def none(text: str) -> str:
        return text or ""


# --------------------------------------------------------------------------- #
# 字段规格
# --------------------------------------------------------------------------- #
@dataclass
class FieldSpec:
    """一个字段的完整契约：标签、占位、格式化、校验、错误文案。"""

    name: str = "field"
    placeholder: str = ""
    formatter: Callable[[str], str] = field(default=Formatters.none)
    # validator 返回 None 表示通过，返回字符串表示错误原因
    validator: Optional[Callable[[str], Optional[str]]] = None
    max_raw_len: Optional[int] = None
    required: bool = False
    required_message: str = "此项不能为空"

    def validate(self, raw: str) -> Optional[str]:
        value = raw or ""
        if self.required and not value.strip():
            return self.required_message
        if not value.strip():
            return None          # 非必填且空 → 通过（不打扰）
        if self.max_raw_len is not None and len(value) > self.max_raw_len:
            return f"最多 {self.max_raw_len} 个字符"
        if self.validator is not None:
            try:
                return self.validator(value)
            except Exception:
                return "校验异常，请重试"
        return None


# 预置校验器
def phone_validator(raw: str) -> Optional[str]:
    d = Formatters.digits_only(raw)
    if len(d) != 11:
        return "请输入 11 位手机号"
    if not d.startswith("1"):
        return "手机号应以 1 开头"
    return None


def bank_validator(raw: str) -> Optional[str]:
    d = Formatters.digits_only(raw)
    if len(d) < 15 or len(d) > 19:
        return "银行卡号应为 15–19 位"
    return None


def id_card_validator(raw: str) -> Optional[str]:
    body = re.sub(r"[^0-9Xx]", "", raw or "").upper()
    if len(body) != 18:
        return "身份证号应为 18 位"
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    checks = "10X98765432"
    try:
        total = sum(int(body[i]) * weights[i] for i in range(17))
        if checks[total % 11] != body[17]:
            return "身份证号校验位不正确"
    except Exception:
        return "身份证号格式有误"
    return None


# --------------------------------------------------------------------------- #
# 主控件
# --------------------------------------------------------------------------- #
class ValidatedLineEdit(QLineEdit):
    """失焦即验 + 红框摇头 + 自动分段的输入框。"""

    validation_changed = Signal(bool, str)   # (是否通过, 错误原因)

    def __init__(
        self,
        spec: Optional[FieldSpec] = None,
        theme: Optional[Dict[str, str]] = None,
        parent: Optional[QWidget] = None,
        shake_config=None,
    ) -> None:
        super().__init__(parent)
        self.spec = spec or FieldSpec()
        self.T: Dict[str, str] = dict(theme or {})
        self._shake_config = shake_config
        self._error: Optional[str] = None
        self._formatting = False            # 防重入
        self._touched = False               # 是否已离开过一次（首次进入不校验）

        if self.spec.placeholder:
            self.setPlaceholderText(self.spec.placeholder)
        self.setMinimumHeight(TK.TOUCH_MIN)   # 44px 触控热区
        self.setClearButtonEnabled(False)
        self._apply_style()

        self.textChanged.connect(self._on_text_changed)
        self.editingFinished.connect(self._on_editing_finished)

    # ---------------- 样式 ----------------
    def _apply_style(self) -> None:
        T = self.T
        r = TK.RADIUS["sm"]
        fs = TK.TYPE_SCALE["footnote"]
        self.setStyleSheet(
            f"QLineEdit {{"
            f" background:{T.get('bg_surface_1', '#FFFFFF')};"
            f" color:{T.get('text_primary', '#1D1D1F')};"
            f" border:1px solid {T.get('input_border', 'rgba(0,0,0,0.10)')};"
            f" border-radius:{r}px;"
            f" padding:{TK.snap(8)}px {TK.snap(12)}px;"
            f" font-size:{fs}px;"
            f" selection-background-color:{T.get('accent_primary', '#007AFF')};"
            f" selection-color:#FFFFFF; }}"
            f"QLineEdit:focus {{ border:1px solid {T.get('accent_primary', '#007AFF')}; }}"
            f"QLineEdit[invalid=\"true\"] {{"
            f" border:1px solid {T.get('semantic_danger', '#FF3B30')}; }}"
        )

    def set_theme(self, theme: Dict[str, str]) -> None:
        self.T = dict(theme or {})
        self._apply_style()

    # ---------------- 格式化 ----------------
    def _on_text_changed(self, text: str) -> None:
        if self._formatting:
            return
        fmt = self.spec.formatter
        if fmt is Formatters.none:
            # 无格式化：清掉旧错误（正在修正就应即时消错）
            if self._error:
                self._clear_error()
            return

        # 记录"光标左侧已有多少有效字符"，格式化后按此回填
        cursor = self.cursorPosition()
        left = self.text()[:cursor] if cursor > 0 else ""
        left_valid = len(re.sub(r"[^0-9Xx]", "", left))

        formatted = fmt(text)
        if formatted == text:
            if self._error:
                self._clear_error()
            return

        self._formatting = True
        try:
            self.setText(formatted)
            # 按有效字符数重算光标：找到第 left_valid+1 个有效字符的位置
            new_pos = self._pos_for_valid_count(formatted, left_valid)
            self.setCursorPosition(new_pos)
        finally:
            self._formatting = False

        if self._error:
            self._clear_error()

    @staticmethod
    def _pos_for_valid_count(text: str, want: int) -> int:
        """返回"第 want 个有效字符之后"的索引（跳过空格等分隔符）。"""
        if want <= 0:
            return 0
        seen = 0
        for i, ch in enumerate(text):
            if ch.strip() and ch not in " -":
                seen += 1
                if seen >= want:
                    return i + 1
        return len(text)

    # ---------------- 校验 ----------------
    def _on_editing_finished(self) -> None:
        self._touched = True
        self.validate_now(shake=True)

    def validate_now(self, shake: bool = True) -> bool:
        """立即校验；返回是否通过。shake=True 时失败播放摇头。"""
        err = self.spec.validate(self.text())
        if err:
            self._set_error(err, shake=shake)
            return False
        self._clear_error()
        return True

    def _set_error(self, message: str, shake: bool = True) -> None:
        self._error = message
        self.setToolTip(message)
        self.setProperty("invalid", "true")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        if shake:
            shake_invalid(self, config=self._shake_config)
        try:
            self.validation_changed.emit(False, message)
        except Exception:
            pass

    def _clear_error(self) -> None:
        if not self._error:
            self.setProperty("invalid", "false")
            return
        self._error = None
        self.setToolTip("")
        self.setProperty("invalid", "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        try:
            self.validation_changed.emit(True, "")
        except Exception:
            pass

    # ---------------- 对外取值 ----------------
    def clean(self) -> str:
        """提交用：按绑定的 formatter 清洗字符串；通用文本（Formatters.none）仅 strip，绝不误删字母或符号。"""
        raw = self.text() or ""
        if self.spec.formatter is Formatters.none:
            return raw.strip()
        if self.spec.formatter is Formatters.id_card_cn and "X" in raw.upper():
            return re.sub(r"[^0-9X]", "", raw.upper())
        d = Formatters.digits_only(raw)
        return d if d else raw.strip()

    @property
    def error(self) -> Optional[str]:
        return self._error

    # ---------------- 键盘：Enter 视为完成（触发校验但不吞事件） ----------------
    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._touched = True
            ok = self.validate_now(shake=True)
            if not ok:
                event.accept()
                return
        super().keyPressEvent(event)