#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
模块二：翻译与标注截图工作台（物理隔离 + 独立归档）
交互规范（用户需求书原文）：
- 带画图工具和翻译开关：[🌐 翻译成<语言>] [➡️ 箭头] [⬜ 方框] [🎨 颜色] [💾 保存]
- 保存只进系统剪贴板 + 独立【截图记录】隔离文件夹，绝不进翻译墙
- 自动记忆上次使用的工具/颜色/翻译开关；可重新框选继续快速标注
- Enter 或 [💾 保存] 完成，Esc 放弃
"""
import time
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.overlay_logic import ScreenshotFolderPolicy
from ui.region_selector import pil_to_pixmap
from ui.theme import get_theme

COLOR_PALETTE = ["#FF3B30", "#FFCC00", "#34C759", "#0A84FF", "#FFFFFF", "#111111"]
TOOL_ARROW = "arrow"
TOOL_RECT = "rect"


class _WorkbenchHeader(QFrame):
    """可拖动的标题条（无边框窗口必须有明确的移动抓手）"""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            handle = win.windowHandle() if win is not None else None
            if handle is not None:
                handle.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)


class ScreenshotWorkbench(QWidget):
    """
    截图工作台编辑窗：
    - base_image: 框选截取的 PIL 原图（翻译开关开启后切换为浸染译文图）
    - annotations: 标注层（arrow/rect 列表），始终绘制在最上层
    - on_status(str): 状态回传；on_saved(path): 保存完成；on_reselect(): 重新框选
    """

    translateToggled = Signal(bool)

    def __init__(
        self,
        base_image: Any,
        initial_state: Dict[str, Any],
        ocr_translate_fn: Callable[[Any, str], Any],
        on_status: Callable[[str], None],
        on_saved: Callable[[str], None],
        on_reselect: Callable[[], None],
        save_dir_resolver: Callable[[], Any],
        target_lang: str = "zh-CN",
        target_lang_display: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._base_original = base_image.convert("RGB")
        self._base_current = self._base_original.copy()
        self._base_translated: Optional[Any] = None
        self._ocr_translate_fn = ocr_translate_fn  # (pil_image, target_lang) -> (rendered_pil, note)
        self._on_status = on_status
        self._on_saved = on_saved
        self._on_reselect = on_reselect

        state = initial_state or {}
        # 主题令牌：标题条小字取 text_placeholder（旧版漏初始化 self._theme，
        # 一构造就 AttributeError，截图工作台直接不可用）
        self._theme: Dict[str, Any] = get_theme(str(state.get("theme", "") or ""))
        self.tool: str = state.get("tool", TOOL_ARROW) if state.get("tool") in (TOOL_ARROW, TOOL_RECT) else TOOL_ARROW
        self.color: str = state.get("color", COLOR_PALETTE[0]) if state.get("color") in COLOR_PALETTE else COLOR_PALETTE[0]
        self.translate_on: bool = bool(state.get("translate_on", False))
        # 目标语言永远跟当前设置走，不能被上次保存的旧状态覆盖（否则用户改成英文后，
        # 工作台仍偷偷翻成中文）。
        self.target_lang: str = str(target_lang or "zh-CN")
        self.target_lang_display: str = str(target_lang_display or self.target_lang)
        self._color_idx = COLOR_PALETTE.index(self.color)
        self._save_dir_resolver: Callable[[], Any] = save_dir_resolver
        self._suppress_close_status = False

        self.annotations: List[Dict[str, Any]] = []
        self._drag_start: Optional[QPoint] = None
        self._drag_current: Optional[QPoint] = None
        self._display_scale = 1.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.setWindowTitle("Cryptic 截图工作台")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # —— 标题条：明确可拖动 + 关闭按钮（旧版无边框且无关闭按钮，Esc 失焦就关不掉）——
        header = _WorkbenchHeader()
        header.setObjectName("wbHeader")
        header.setCursor(Qt.CursorShape.SizeAllCursor)
        header.setStyleSheet(
            "#wbHeader { background:#1F2433; border:1px solid #3A4157; border-radius: 8px; }"
            "#wbHeader QLabel { color:#D8DEF0; border:none; background:transparent; }"
            "#wbHeader QPushButton { color:#FFB4C8; background:transparent; border:none;"
            " font-size:15px; font-weight:700; padding:0 6px; }"
            "#wbHeader QPushButton:hover { color:#FFFFFF; background:#E23E6B; border-radius: 8px; }"
        )
        head_lay = QHBoxLayout(header)
        head_lay.setContentsMargins(8, 4, 4, 4)
        head_lay.setSpacing(8)
        title = QLabel("✂️ Cryptic 截图工作台")
        title.setStyleSheet("font-size:12px; font-weight:600;")
        hint = QLabel("拖动标题移动 · Enter 保存 · Esc 放弃 · Ctrl+Z 撤销")
        hint.setStyleSheet(f"font-size:11px; color:{self._theme.get('text_placeholder', '#6E6E73')};")
        self._hint_label = hint
        btn_close = QPushButton("✕")
        # 触控热区 44x44（视觉仍 26x22）
        btn_close.setFixedSize(26, 22)
        btn_close.setMinimumSize(44, 44)
        btn_close.setToolTip("关闭工作台（不保存）")
        btn_close.clicked.connect(self._discard)
        head_lay.addWidget(title)
        head_lay.addWidget(hint, 1)
        head_lay.addWidget(btn_close)
        layout.addWidget(header)

        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setMouseTracking(True)
        layout.addWidget(self.canvas)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.btn_translate = QPushButton(f"🌐 翻译成{self.target_lang_display}")
        self.btn_translate.setCheckable(True)
        self.btn_translate.setChecked(self.translate_on)
        self.btn_translate.clicked.connect(self._toggle_translate)
        self.btn_arrow = QPushButton("➡️ 箭头")
        self.btn_arrow.clicked.connect(lambda: self._pick_tool(TOOL_ARROW))
        self.btn_rect = QPushButton("⬜ 方框")
        self.btn_rect.clicked.connect(lambda: self._pick_tool(TOOL_RECT))
        self.btn_color = QPushButton(f"🎨 {self.color}")
        self.btn_color.clicked.connect(self._cycle_color)
        self.btn_reselect = QPushButton("🔲 重新框选")
        self.btn_reselect.clicked.connect(self._reselect)
        self.btn_save = QPushButton("💾 保存")
        self.btn_save.clicked.connect(self.save_result)
        for b in (self.btn_translate, self.btn_arrow, self.btn_rect, self.btn_color, self.btn_reselect, self.btn_save):
            bar.addWidget(b)
        layout.addLayout(bar)

        self._refresh_tool_buttons()
        self._sync_display()
        self._sync_translate_base(async_start=True)

    def _set_hint(self, text: str) -> None:
        try:
            self._hint_label.setText(text)
        except Exception:
            pass

    # ===== 状态记忆 =====
    def current_state(self) -> Dict[str, Any]:
        return {
            "tool": self.tool,
            "color": self.color,
            "translate_on": self.translate_on,
        }

    # ===== 工具条 =====
    def _pick_tool(self, tool: str) -> None:
        self.tool = tool
        self._refresh_tool_buttons()

    def _cycle_color(self) -> None:
        self._color_idx = (self._color_idx + 1) % len(COLOR_PALETTE)
        self.color = COLOR_PALETTE[self._color_idx]
        self.btn_color.setText(f"🎨 {self.color}")
        self._refresh_tool_buttons()

    def _refresh_tool_buttons(self) -> None:
        self.btn_arrow.setText(f"{'✅ ' if self.tool == TOOL_ARROW else ''}➡️ 箭头")
        self.btn_rect.setText(f"{'✅ ' if self.tool == TOOL_RECT else ''}⬜ 方框")

    def _reselect(self) -> None:
        self._push_state()
        self._suppress_close_status = True
        self.close()
        self._on_reselect()

    def _discard(self) -> None:
        """显式关闭/ Esc：不保存任何文件，回到正常状态。"""
        self._suppress_close_status = True
        self._on_status("截图工作台：已关闭（未保存）")
        self.close()

    def _toggle_translate(self) -> None:
        self.translate_on = self.btn_translate.isChecked()
        self._sync_translate_base(async_start=True)
        self._push_state()

    def _push_state(self) -> None:
        try:
            self.translateToggled.emit(self.translate_on)
        except Exception:
            pass

    # ===== 底图翻译切换 =====
    def _sync_translate_base(self, async_start: bool = False) -> None:
        if not self.translate_on:
            self._base_current = self._base_original.copy()
            self._sync_display()
            self._on_status("截图工作台：翻译已关闭，恢复原图底图")
            return
        if self._base_translated is not None:
            self._base_current = self._base_translated.copy()
            self._sync_display()
            return
        self._on_status("截图工作台：正在 OCR 识别并翻译底图...")
        self._set_hint("正在 OCR 识别并翻译底图…（大图可能需要几秒）")
        # 控制器侧 ocr_translate_fn 自己会起工作线程并通过主线程信号回投结果；
        # 这里绝不能从 Python 线程里 QTimer.singleShot（没有事件循环，定时器永不触发）。
        try:
            result_img, note = self._ocr_translate_fn(self._base_original, self.target_lang)
        except Exception as exc:
            result_img, note = None, f"翻译失败: {type(exc).__name__}: {exc}"
        if result_img is not None or not str(note).startswith("正在后台"):
            self._apply_translate_result(result_img, note)

    def _apply_translate_result(self, result_img: Optional[Any], note: str) -> None:
        if result_img is not None:
            self._base_translated = result_img
        if not self.translate_on:
            # 翻译结果回来时用户已把开关关掉：缓存结果，绝不强行切底图
            return
        if result_img is None:
            self.btn_translate.setChecked(False)
            self.translate_on = False
            self._on_status(f"截图工作台：{note}（已自动关闭翻译开关）")
            self._set_hint(f"翻译失败：{note}")
            self._base_current = self._base_original.copy()
        else:
            self._base_current = result_img.copy()
            self._on_status(f"截图工作台：底图已切换为译文浸染版（{note}），标注保留在最上层")
            self._set_hint(f"译文已就绪（{note}）· 可继续标注或 Enter 保存")
        self._sync_display()

    # ===== 标注绘制 =====
    def _sync_display(self) -> None:
        composite = self._composite_pil()
        pixmap = pil_to_pixmap(composite)
        try:
            avail = QGuiApplication.primaryScreen().availableGeometry()
            max_w = max(320, min(1100, avail.width() - 60, pixmap.width()))
            max_h = max(220, min(640, avail.height() - 150, pixmap.height()))
        except Exception:
            max_w = min(1100, pixmap.width())
            max_h = min(640, pixmap.height())
        scaled = pixmap.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._display_scale = scaled.width() / max(1, pixmap.width())
        self.canvas.setPixmap(scaled)
        self.adjustSize()

    def _composite_pil(self):
        base = self._base_current.copy()
        if self.annotations:
            from PIL import Image, ImageDraw

            layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            width = max(3, int(base.size[1] / 240))
            for ann in self.annotations:
                # 每条标注用落笔当时的颜色（否则换色会把历史箭头/方框一起改色）
                color = self._qt_color_to_rgb(str(ann.get("color") or self.color))
                if ann["tool"] == TOOL_ARROW:
                    self._draw_arrow_pil(draw, ann["x0"], ann["y0"], ann["x1"], ann["y1"], color, width)
                else:
                    draw.rectangle(
                        [min(ann["x0"], ann["x1"]), min(ann["y0"], ann["y1"]), max(ann["x0"], ann["x1"]), max(ann["y0"], ann["y1"])],
                        outline=color + (255,),
                        width=width,
                    )
            base = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
        return base

    @staticmethod
    def _qt_color_to_rgb(hex_color: str):
        c = QColor(hex_color)
        return (c.red(), c.green(), c.blue())

    @staticmethod
    def _draw_arrow_pil(draw, x0, y0, x1, y1, color, width) -> None:
        import math

        draw.line([x0, y0, x1, y1], fill=color + (255,), width=width)
        angle = math.atan2(y1 - y0, x1 - x0)
        head = max(10, width * 4)
        for delta in (math.pi * 0.85, -math.pi * 0.85):
            hx = x1 + head * math.cos(angle + delta)
            hy = y1 + head * math.sin(angle + delta)
            draw.line([x1, y1, hx, hy], fill=color + (255,), width=width)

    def _widget_to_image(self, pos: QPoint):
        pm = self.canvas.pixmap()
        if pm is None:
            return None
        geo = self.canvas.geometry()
        local = self.canvas.mapFrom(self, pos)
        # 画布内居中的 pixmap 偏移
        ox = max(0, (geo.width() - pm.width()) // 2)
        oy = max(0, (geo.height() - pm.height()) // 2)
        px = local.x() - ox
        py = local.y() - oy
        if px < 0 or py < 0 or px >= pm.width() or py >= pm.height():
            px = max(0, min(pm.width() - 1, px))
            py = max(0, min(pm.height() - 1, py))
        img_w, img_h = self._base_current.size
        ix = int(px * img_w / max(1, pm.width()))
        iy = int(py * img_h / max(1, pm.height()))
        return (max(0, min(img_w - 1, ix)), max(0, min(img_h - 1, iy)))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.geometry().contains(event.position().toPoint()):
            pt = self._widget_to_image(event.position().toPoint())
            if pt:
                self._drag_start = pt
                self._drag_current = pt
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_start is not None:
            pt = self._widget_to_image(event.position().toPoint())
            if pt:
                self._drag_current = pt
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            pt = self._widget_to_image(event.position().toPoint()) or self._drag_current or self._drag_start
            x0, y0 = self._drag_start
            x1, y1 = pt
            if abs(x1 - x0) > 4 or abs(y1 - y0) > 4:
                self.annotations.append({"tool": self.tool, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "color": self.color})
                self._sync_display()
            self._drag_start = None
            self._drag_current = None
            event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._discard()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.save_result()
        elif event.matches(QKeySequence.StandardKey.Undo) or (
            event.key() == Qt.Key.Key_Z and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            if self.annotations:
                self.annotations.pop()
                self._sync_display()
                self._on_status("截图工作台：已撤销最后一笔标注")
                event.accept()
                return
            super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    # ===== 保存（物理隔离：只进剪贴板 + 截图记录文件夹） =====
    def save_result(self, *args) -> Optional[str]:
        try:
            composite = self._composite_pil()
            save_dir = self._save_dir_resolver()
            path = save_dir / ScreenshotFolderPolicy.build_filename(time.time())
            # 极端情况下同毫秒连按两次保存：自动加序号，绝不覆盖上一张
            if path.exists():
                for n in range(1, 1000):
                    candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
                    if not candidate.exists():
                        path = candidate
                        break
            composite.save(str(path), format="PNG")
            self._copy_to_clipboard(composite)
            self._push_state()
            self._on_saved(str(path))
            self._suppress_close_status = True
            self.close()
            return str(path)
        except Exception as exc:
            self._on_status(f"截图工作台保存失败: {type(exc).__name__}: {exc}")
            return None

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._suppress_close_status:
            self._on_status("截图工作台：已关闭，未保存任何文件")
            self._suppress_close_status = True
        super().closeEvent(event)

    def _copy_to_clipboard(self, pil_image: Any) -> None:
        rgb = pil_image.convert("RGB")
        w, h = rgb.size
        img = QImage(rgb.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888)
        QApplication.clipboard().setImage(img)
