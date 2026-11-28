#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
模块三：实时穿透区域翻译（锁定区域 + 鼠标穿透 + 动态防抖重绘）
交互规范（用户需求书原文 + 冲突解决矩阵）：
- 置顶且鼠标完全穿透：用户可直接点击/滚动/输入底层应用
- 后台毫秒级对比区域画面变化，停止变化超过 300ms 才静默重绘（DebounceRefreshWatcher）
- 冲突 1（递归死循环）：SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) 让截图永远拍不到本层；
  系统不支持时诚实降级为"手动刷新"模式，绝不拿自己的译文反复 OCR
- 冲突 2：不响应 Esc/双击，只能通过右上角外侧悬浮 ❌ 或再次按下 Alt+Z 关闭
- 冲突 4：默认阅后即焚不入翻译墙，仅 [📌 钉入翻译墙] 手动单次归档
"""
import hashlib
import threading
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from core import screen_capture
from ui.region_selector import pil_to_pixmap

WDA_EXCLUDEFROMCAPTURE = 0x00000011
WATCH_INTERVAL_SEC = 0.1


def image_digest(pil_image: Any) -> str:
    """降采样帧摘要（用于像素级变化对比，性能友好）"""
    thumb = pil_image.convert("RGB")
    thumb.thumbnail((256, 256))
    return hashlib.md5(thumb.tobytes()).hexdigest()


class PenetratingOverlay(QWidget):
    """穿透译文层（鼠标完全穿透）"""

    def __init__(self, initial_image: Any, logical_rect: QRect, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setGeometry(logical_rect)
        self._pixmap: QPixmap = pil_to_pixmap(initial_image)
        self.capture_excluded: bool = False

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self._pixmap)
        painter.end()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_capture_exclusion()

    def set_rendered_image(self, pil_image: Any) -> None:
        self._pixmap = pil_to_pixmap(pil_image)
        self.update()

    def _apply_capture_exclusion(self) -> None:
        """冲突 1 核心：给窗口加 WDA_EXCLUDEFROMCAPTURE，截图 API 永远拍不到本层"""
        try:
            import ctypes

            hwnd = int(self.winId())
            result = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            self.capture_excluded = bool(result)
        except Exception:
            self.capture_excluded = False


class PenetratingControlStrip(QWidget):
    """右上角边缘外侧的极小非穿透控制条：[❌ 关闭] [📌 钉入翻译墙]（手动模式下加 [🔄 刷新]）"""

    def __init__(
        self,
        on_close: Callable[[], None],
        on_pin: Callable[[], None],
        on_manual_refresh: Optional[Callable[[], None]],
        logical_pos,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )
        self.setStyleSheet(
            "QWidget { background:#1F2433; border:1px solid #3A4157; border-radius: 8px; }"
            "QPushButton { background:transparent; border:none; color:#E8EDF8; font-size:13px; }"
            "QPushButton:hover { background:#E23E6B; border-radius: 8px; }"
        )
        self.setGeometry(logical_pos.x(), logical_pos.y(), on_manual_refresh and 138 or 96, 30)

        bar = QHBoxLayout(self)
        bar.setContentsMargins(4, 4, 4, 4)
        bar.setSpacing(4)
        btn_close = QPushButton("❌")
        btn_close.setFixedWidth(28)
        btn_close.setToolTip("关闭实时穿透翻译（也可再次按 Alt+Z）")
        btn_close.clicked.connect(lambda: on_close())
        btn_pin = QPushButton("📌")
        btn_pin.setFixedWidth(28)
        btn_pin.setToolTip("把当前译文手动钉入翻译墙（模块三默认阅后即焚，仅此手动归档）")
        btn_pin.clicked.connect(lambda: on_pin())
        bar.addWidget(btn_close)
        bar.addWidget(btn_pin)
        if on_manual_refresh:
            btn_refresh = QPushButton("🔄")
            btn_refresh.setFixedWidth(28)
            btn_refresh.setToolTip("手动刷新一次译文（系统不支持截图排除时的降级模式）")
            btn_refresh.clicked.connect(lambda: on_manual_refresh())
            bar.addWidget(btn_refresh)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 控制条本身也不能被区域截图拍进去（否则会被 OCR 成 ❌📌 并触发重绘死循环）
        try:
            import ctypes

            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            pass


class PenetratingSession:
    """
    模块三运行会话：聚合穿透层 + 控制条 + 防抖监视线程
    - refresh_fn(pil_image) -> (rendered_pil, note)：由控制器注入（OCR+翻译+渲染）
    - on_status(str)：状态回传
    """

    def __init__(
        self,
        bbox_physical,
        logical_rect: QRect,
        initial_image: Any,
        refresh_fn: Callable[[Any], Any],
        on_status: Callable[[str], None],
        on_closed: Callable[["PenetratingSession"], None],
        on_pin_wall: Callable[["PenetratingSession"], None],
        dpr: float = 1.0,
        dispatch: Optional[Callable[[Callable[[], None]], None]] = None,
        baseline_digest: str = "",
    ) -> None:
        self.bbox_physical = bbox_physical
        self.dpr = dpr
        self._refresh_fn = refresh_fn
        self._on_status = on_status
        self._on_closed = on_closed
        self._on_pin_wall = on_pin_wall
        self._closed = False
        self._busy = threading.Lock()
        self._pin_count = 0
        # 工作线程 → Qt 主线程的投递器（QTimer 在无事件循环的 Python 线程里永远不触发）
        self._dispatch = dispatch

        from core.overlay_logic import DebounceRefreshWatcher

        self.watcher = DebounceRefreshWatcher()
        self.overlay = PenetratingOverlay(initial_image, logical_rect)

        base_digest = baseline_digest or image_digest(initial_image)
        self.watcher.force_baseline(base_digest)

        self.control_strip: Optional[PenetratingControlStrip] = None
        self._thread: Optional[threading.Thread] = None

    def _post(self, fn: Callable[[], None]) -> None:
        """把界面更新投递回主线程；没有投递器时退回 QTimer（仅适用于主线程调用）。"""
        if self._dispatch is not None:
            self._dispatch(fn)
            return
        from PySide6.QtCore import QTimer

        QTimer.singleShot(0, fn)

    def start(self) -> None:
        """显示穿透层；按截图排除能力决定自动重绘或手动刷新模式"""
        self.overlay.show()
        geo = self.overlay.geometry()
        strip_x = geo.right() - 6
        strip_y = geo.top() - 34
        # 选区贴屏顶/屏右时控制条会跑到屏幕外（用户看不到 ❌，又因设计不响应 Esc 而关不掉）
        try:
            screen = QApplication.screenAt(geo.center()) or QApplication.primaryScreen()
            avail = screen.availableGeometry()
            strip_w = 138
            strip_x = min(max(avail.left() + 4, strip_x), max(avail.left() + 4, avail.right() - strip_w - 4))
            if strip_y < avail.top() + 4:
                strip_y = min(avail.bottom() - 34, geo.top() + 4)
            strip_y = max(avail.top() + 4, strip_y)
        except Exception:
            pass
        strip_pos = type("P", (), {"x": lambda s: strip_x, "y": lambda s: strip_y})()
        if self.overlay.capture_excluded:
            self.control_strip = PenetratingControlStrip(
                on_close=self.close,
                on_pin=self.pin_to_wall,
                on_manual_refresh=None,
                logical_pos=strip_pos,
            )
            self.control_strip.show()
            self._on_status("模块三实时穿透已锁定：鼠标穿透开启，截图排除(WDA_EXCLUDEFROMCAPTURE)生效，300ms 防抖自动重绘运行中")
            self._thread = threading.Thread(target=self._watch_loop, daemon=True)
            self._thread.start()
        else:
            self.control_strip = PenetratingControlStrip(
                on_close=self.close,
                on_pin=self.pin_to_wall,
                on_manual_refresh=self.manual_refresh,
                logical_pos=strip_pos,
            )
            self.control_strip.show()
            self._on_status("模块三实时穿透已锁定：本系统不支持 WDA_EXCLUDEFROMCAPTURE，为防递归死循环已降级为手动刷新模式（点 🔄 刷新）")

    def suspend(self) -> None:
        self.watcher.suspend()
        self.overlay.hide()
        if self.control_strip:
            self.control_strip.hide()

    def resume(self) -> None:
        self.watcher.resume()
        self.overlay.show()
        if self.control_strip:
            self.control_strip.show()

    def hide_quiet(self) -> None:
        self.overlay.hide()
        if self.control_strip:
            self.control_strip.hide()

    def show_quiet(self) -> None:
        self.overlay.show()
        if self.control_strip:
            self.control_strip.show()

    def manual_refresh(self) -> None:
        if self._closed:
            return

        def job() -> None:
            if not self._busy.acquire(blocking=False):
                return
            try:
                img = screen_capture.grab_region_physical(self.bbox_physical)
                rendered, note = self._refresh_fn(img)
                if rendered is None:
                    self._on_status(f"模块三刷新失败：{note}")
                    return
                digest = image_digest(img)

                def apply() -> None:
                    if self._closed:
                        return
                    self.overlay.set_rendered_image(rendered)
                    self.watcher.mark_refreshed(digest)
                    self._on_status(f"模块三已重新浸染贴合最新画面（{note}）")

                self._post(apply)
            finally:
                self._busy.release()

        threading.Thread(target=job, daemon=True).start()

    def _watch_loop(self) -> None:
        while not self._closed:
            time.sleep(WATCH_INTERVAL_SEC)
            if self._closed:
                break
            if self.watcher._suspended:
                continue
            try:
                img = screen_capture.grab_region_physical(self.bbox_physical)
                verdict = self.watcher.on_frame_digest(image_digest(img))
                if verdict == "refresh":
                    rendered, note = self._refresh_fn(img)
                    if rendered is None:
                        continue
                    digest = image_digest(img)

                    def apply(rendered=rendered, digest=digest, note=note) -> None:
                        if self._closed:
                            return
                        self.overlay.set_rendered_image(rendered)
                        self.watcher.mark_refreshed(digest)

                    self._post(apply)
            except Exception:
                continue

    def pin_to_wall(self) -> None:
        if self._closed:
            return
        self._pin_count += 1
        self._on_pin_wall(self)

    @property
    def pin_count(self) -> int:
        return self._pin_count

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.overlay.close()
            if self.control_strip:
                self.control_strip.close()
        except Exception:
            pass
        try:
            self._on_closed(self)
        except Exception:
            pass
