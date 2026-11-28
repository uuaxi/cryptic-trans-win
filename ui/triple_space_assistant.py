#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PySide6 preview flow for the safe, standard-edit-only triple-space assistant."""

import threading
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
)

from core.triple_space_assistant import (
    PendingEdit,
    WindowsTripleSpaceHook,
    capture_and_remove_trigger_spaces,
    replace_if_unchanged,
)


try:
    from core.env_config import FREE_COMMERCIAL_CJK_FONTS as _FONT_STACK
except Exception:  # 极端环境兜底：不因字体模块缺失而阻断预览窗
    _FONT_STACK = ["SF Pro Display", "SF Pro Text", "PingFang SC"]


def _ui_font_family() -> str:
    """取全局字体栈首选：英文/数字 SF Pro，中文苹方（规范「标准字体」条款）。

    旧实现直接写死 "Microsoft YaHei UI"，属规范明令禁止的混用，已移除。
    """
    try:
        for name in _FONT_STACK:
            if name:
                return str(name)
    except Exception:
        pass
    return "PingFang SC"


class _AssistantSignals(QObject):
    trigger = Signal(int)
    translation_ready = Signal(object)


class TranslationPreviewDialog(QDialog):
    def __init__(self, source_text: str) -> None:
        super().__init__(None)
        self.setWindowTitle("Cryptic · 翻译预览")
        self.setModal(True)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(470)
        self.resize(520, 390)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(8)

        title = QLabel("翻译预览")
        # 禁止写死 Microsoft YaHei UI：改用全局字体栈首选（SF Pro → PingFang SC），
        # 字号对齐字阶 17px + Bold，形成与正文的强字重反差（规范「标准字体」+「字重对比」）。
        _title_font = QFont(_ui_font_family(), 0)
        _title_font.setPixelSize(17)
        _title_font.setWeight(QFont.Weight.Bold)
        title.setFont(_title_font)
        layout.addWidget(title)

        layout.addWidget(self._section_label("原文"))
        self.source_label = self._content_label(source_text)
        layout.addWidget(self.source_label)

        layout.addWidget(self._section_label("译文"))
        self.translation_label = self._content_label("正在翻译…")
        layout.addWidget(self.translation_label)

        layout.addWidget(self._section_label("回译校验"))
        self.back_translation_label = self._content_label("等待译文…")
        layout.addWidget(self.back_translation_label)

        self.notice = QLabel(
            "Enter 确认替换原输入框中的原文；Esc 取消。仅支持普通单行输入框，"
            "不超过 1000 字、光标在末尾且无选区；密码框、浏览器和自绘输入控件不会被读取或修改。"
        )
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("color:#77758A; font-size:11px;")
        layout.addWidget(self.notice)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self.cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText("取消")
        self.accept_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.accept_button.setText("替换原文")
        self.accept_button.setDefault(True)
        self.accept_button.setEnabled(False)
        # 键盘初始焦点必须落在「替换原文」：否则初始焦点停在「取消」上，
        # 用户按 Enter（说明文案承诺的确认键）会误触取消。译文到达后重新聚焦一次。
        self.accept_button.setFocus()
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.setStyleSheet(
            "QDialog { background:#181527; color:#F6F3FF; border:1px solid #45385B; border-radius: 12px; }"
            "QLabel { color:#F6F3FF; }"
            "QPushButton { min-width:82px; min-height:32px; border:1px solid #57456E; "
            "border-radius: 8px; background:#272138; color:#F6F3FF; padding:0 10px; }"
            "QPushButton:hover { border-color:#FF4D8D; }"
            "QPushButton:disabled { color:#77758A; }"
        )

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color:#AAA4BC; font-size:11px; font-weight:600;")
        return label

    @staticmethod
    def _content_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setMinimumHeight(40)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        label.setStyleSheet(
            "color:#F6F3FF; background:#211C31; border:1px solid #393149; "
            "border-radius: 8px; padding:9px 11px; font-size:13px;"
        )
        return label

    def set_translation(self, result: Dict[str, Any]) -> None:
        if not result.get("ok"):
            self.translation_label.setText("翻译未完成")
            self.back_translation_label.setText(str(result.get("note", "当前无法获取译文")))
            self.notice.setText("未修改原输入内容。请取消后重试或在翻译墙中手动翻译。")
            return
        self.translation_label.setText(str(result.get("translated_text", "") or "（无译文）"))
        self.back_translation_label.setText(
            str(result.get("back_translation", "") or "暂无回译结果")
        )
        self.accept_button.setEnabled(bool(str(result.get("translated_text", "") or "").strip()))


class TripleSpaceAssistant(QObject):
    """Owns the passive hook, asynchronous translate request, preview and exact-source replacement."""

    def __init__(self, config, translator, status_callback, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._config = config
        self._translator = translator
        self._status_callback = status_callback
        self._signals = _AssistantSignals(self)
        self._signals.trigger.connect(self._on_trigger, Qt.ConnectionType.QueuedConnection)
        self._signals.translation_ready.connect(
            self._on_translation_ready, Qt.ConnectionType.QueuedConnection
        )
        self._hook = WindowsTripleSpaceHook(self._signals.trigger.emit)
        self._capture_foreground = 0
        self._pending: Optional[PendingEdit] = None
        self._result: Optional[Dict[str, Any]] = None
        self._dialog: Optional[TranslationPreviewDialog] = None
        self._closed = False
        self._capture_timer = QTimer(self)
        self._capture_timer.setSingleShot(True)
        self._capture_timer.setInterval(85)
        self._capture_timer.timeout.connect(self._capture_and_preview)
        self._hook_installed = self._hook.install()
        if not self._hook_installed:
            self._status_callback(
                "三连空格预览未启用：Windows 全局键盘钩子不可用"
            )

    @property
    def hook_installed(self) -> bool:
        return self._hook_installed

    def _on_trigger(self, foreground_hwnd: int) -> None:
        if self._closed or self._dialog is not None:
            return
        self._capture_foreground = int(foreground_hwnd)
        self._capture_timer.start()

    def _capture_and_preview(self) -> None:
        if self._closed or self._dialog is not None:
            return
        pending = capture_and_remove_trigger_spaces(self._capture_foreground)
        if pending is None:
            return
        self._pending = pending
        source = pending.source_text
        target = str(self._config.settings.get("target_lang", "en-US") or "en-US")
        if target == "auto":
            target = "zh-CN"
        self._result = None
        dialog = TranslationPreviewDialog(source)
        self._dialog = dialog
        dialog.buttons.accepted.disconnect(dialog.accept)
        dialog.buttons.accepted.connect(self._apply_translation)
        dialog.finished.connect(self._on_dialog_finished)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

        def translate_in_background() -> None:
            try:
                result = self._translator.translate(
                    raw_text=source,
                    target_lang=target,
                    trigger_source="TripleSpacePreview",
                    archive_to_wall=False,
                )
            except Exception as exc:
                result = {
                    "ok": False,
                    "note": f"翻译失败：{type(exc).__name__}",
                    "translated_text": "",
                    "back_translation": "",
                }
            try:
                self._signals.translation_ready.emit(result)
            except RuntimeError:
                # The app may close while a network request is still in flight.
                pass

        threading.Thread(
            target=translate_in_background,
            name="CrypticTripleSpaceTranslate",
            daemon=True,
        ).start()

    def _on_translation_ready(self, result: Dict[str, Any]) -> None:
        if self._closed or self._dialog is None:
            return
        self._result = dict(result)
        self._dialog.set_translation(self._result)
        # 译文就绪后把键盘焦点交回「替换原文」，保证 Enter 始终是确认键
        if self._dialog.accept_button.isEnabled():
            self._dialog.accept_button.setFocus()

    def _apply_translation(self) -> None:
        if self._closed or self._pending is None or self._result is None:
            return
        if not self._result.get("ok") or not replace_if_unchanged(
            self._pending, str(self._result.get("translated_text", "") or "")
        ):
            if self._dialog is not None:
                self._dialog.accept_button.setEnabled(False)
                self._dialog.notice.setText(
                    "输入框已变化、应用焦点已切换或控件不再受支持；替换结果无法确认。"
                    "请检查原输入框后取消，未执行第二次写入。"
                )
            self._status_callback("三连空格预览未替换：输入目标已变化或不受支持")
            return
        self._status_callback("三连空格预览已确认并原位替换")
        if self._dialog is not None:
            self._dialog.accept()

    def _on_dialog_finished(self, _result: int) -> None:
        self._dialog = None
        self._pending = None
        self._result = None

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._capture_timer.stop()
        self._hook.uninstall()
        if self._dialog is not None:
            self._dialog.close()
            self._dialog = None
        self._pending = None
        self._result = None
