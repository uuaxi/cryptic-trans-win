#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Toast —— 顶部胶囊非阻断提示 + 断网自动监听。

《软件通用要求 · 网络降级优雅提示》：
    严禁弹窗阻断操作。应当在屏幕顶部或底部滑出一个精致的、
    不占用操作空间的全局 Toast："网络连接已断开，正在尝试重连..."。

实现要点：
- 胶囊形（高度 44 → 圆角 = 高度/2），毛玻璃底色 + 20px 模糊质感
- 顶部居中滑入（outCubic/spring），停留 3.2s 后自动淡出，不阻断任何操作
- 队列式：连续提示依次展示，不互相覆盖
- NetworkMonitor：定时探活，状态翻转时自动弹对应 Toast（断开/恢复）
"""
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import tokens as TK
from ..motion import snappy_curve

TOAST_H = 44                 # 胶囊高度（44 同时满足触控最小热区直觉）
TOAST_RADIUS = TOAST_H // 2  # 22 → 胶囊
TOAST_PAD_H = TK.SPACE["4"]  # 16
TOAST_DWELL_MS = 3200        # 停留时长
TOAST_FADE_MS = 200          # 淡出时长


class Toast(QWidget):
    """单条提示条。由 ToastManager 统一驱动，不建议直接实例化。"""

    def __init__(self, message: str, theme: Optional[Dict[str, str]] = None,
                 kind: str = "info", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.T = theme or {}
        self._message = message or ""
        self._kind = kind
        self._opacity = 1.0

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        font = QFont()
        font.setPixelSize(TK.TYPE_SCALE["footnote"])
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)

        w = self._measure_width()
        self.setFixedSize(w, TK.snap(TOAST_H))

    def _measure_width(self) -> int:
        from PySide6.QtGui import QFontMetrics

        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(self._message)
        dot = TK.SPACE["2"] * 2          # 状态点 + 间隙
        w = text_w + dot + TOAST_PAD_H * 2
        return max(TK.snap(160), min(TK.snap(560), TK.snap(w)))

    def _accent(self) -> QColor:
        T = self.T
        if self._kind == "error":
            return QColor(T.get("semantic_danger", "#FF3B30"))
        if self._kind == "success":
            return QColor(T.get("semantic_success", "#34C759"))
        if self._kind == "warning":
            return QColor(T.get("semantic_warning", "#FF9500"))
        return QColor(T.get("accent_primary", "#007AFF"))

    def paintEvent(self, event) -> None:  # noqa: N802
        T = self.T
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, TOAST_RADIUS, TOAST_RADIUS)

        # 半透明玻璃底（浅色 rgba(255,255,255,.9) / 深色 rgba(44,44,46,.92)）
        if T.get("is_dark"):
            bg = QColor(44, 44, 46, 235)
            border = QColor(255, 255, 255, 24)
            fg = QColor(T.get("text_primary", "#F5F5F7"))
        else:
            bg = QColor(255, 255, 255, 235)
            border = QColor(0, 0, 0, 16)
            fg = QColor(T.get("text_primary", "#1D1D1F"))

        # 多层弥散阴影（浅色模式）
        if not T.get("is_dark"):
            for grow, alpha in ((TK.snap(12), 6), (TK.snap(6), 10)):
                sp = QPainterPath()
                sp.addRoundedRect(
                    rect.adjusted(-grow, -grow + 4, grow, grow + 4),
                    TOAST_RADIUS + grow,
                    TOAST_RADIUS + grow,
                )
                p.fillPath(sp, QColor(0, 0, 0, alpha))

        p.fillPath(path, bg)
        pen = QPen(border)
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.drawPath(path)

        # 左侧状态点（6px 实心圆，语义色）
        dot_r = 3.0
        cx = TOAST_PAD_H + dot_r
        cy = self.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent())
        p.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))

        # 文本
        p.setPen(fg)
        text_left = cx + dot_r + TK.SPACE["2"]
        from PySide6.QtCore import QRectF as _R

        t_rect = _R(text_left, 0, self.width() - text_left - TOAST_PAD_H, self.height())
        p.drawText(t_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self._message)
        p.end()


class ToastManager(QObject):
    """全局单例式提示管理器：队列 + 自动定位到父窗口顶部居中。"""

    _instance: Optional["ToastManager"] = None

    def __init__(self, parent: Optional[QWidget] = None,
                 theme: Optional[Dict[str, str]] = None) -> None:
        super().__init__(parent)
        self._anchor: Optional[QWidget] = parent
        self.T: Dict[str, str] = dict(theme or {})
        self._queue: List[Toast] = []
        self._current: Optional[Toast] = None
        self._fade: Optional[QPropertyAnimationLike] = None  # type: ignore

    # ---------------- 单例 ----------------
    @classmethod
    def instance(cls) -> "ToastManager":
        if cls._instance is None:
            cls._instance = ToastManager()
        return cls._instance

    def bind(self, anchor: QWidget, theme: Optional[Dict[str, str]] = None) -> "ToastManager":
        """绑定宿主窗口与主题（每次主题切换后需重新 bind 以更新配色）。"""
        self._anchor = anchor
        if theme:
            self.T = dict(theme)
        return self

    # ---------------- 对外 API ----------------
    def show(self, message: str, kind: str = "info", dwell_ms: int = TOAST_DWELL_MS) -> None:  # noqa: A003
        toast = Toast(message, theme=self.T, kind=kind, parent=self._anchor)
        self._queue.append(toast)
        if self._current is None:
            self._next()

    def info(self, message: str) -> None:
        self.show(message, "info")

    def success(self, message: str) -> None:
        self.show(message, "success")

    def warning(self, message: str) -> None:
        self.show(message, "warning")

    def error(self, message: str) -> None:
        self.show(message, "error")

    # ---------------- 内部驱动 ----------------
    def _next(self) -> None:
        if not self._queue:
            self._current = None
            return
        toast = self._queue.pop(0)
        self._current = toast
        self._place(toast)
        toast.show()
        toast.raise_()
        QTimer.singleShot(TOAST_DWELL_MS, lambda t=toast: self._dismiss(t))

    def _place(self, toast: Toast) -> None:
        anchor = self._anchor
        if anchor is None:
            return
        try:
            g = anchor.geometry()
            x = g.x() + (g.width() - toast.width()) // 2
            y = g.y() + TK.SPACE["3"]          # 顶部 12px
            toast.move(QPoint(x, y))
        except Exception:
            pass

    def _dismiss(self, toast: Toast) -> None:
        try:
            if toast is None:
                return
            from PySide6.QtWidgets import QGraphicsOpacityEffect
            from PySide6.QtCore import QPropertyAnimation

            eff = QGraphicsOpacityEffect(toast)
            toast.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b"opacity", toast)
            anim.setDuration(TOAST_FADE_MS)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(snappy_curve())

            def _done() -> None:
                try:
                    toast.setGraphicsEffect(None)
                    toast.hide()
                    toast.deleteLater()
                except Exception:
                    pass
                if self._current is toast:
                    self._current = None
                self._next()

            anim.finished.connect(_done)
            anim.start()
        except Exception:
            try:
                toast.hide()
                toast.deleteLater()
            except Exception:
                pass
            if self._current is toast:
                self._current = None
            self._next()


class QPropertyAnimationLike:  # pragma: no cover - 仅类型占位
    pass


class NetworkMonitor(QObject):
    """断网自动监听：状态翻转时才提示，绝不重复打扰。

    探活策略（可插拔）：
    - 优先用系统 DNS 解析（socket）判断连通性，零依赖
    - 每 interval_ms 轮询一次；通过 probe 注入自定义探针（如已有的 API 心跳）
    """

    state_changed = Signal(bool)   # True = 在线

    def __init__(
        self,
        theme: Optional[Dict[str, str]] = None,
        interval_ms: int = 5000,
        probe=None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._online = True
        self._probe = probe or self._default_probe
        self._toast = ToastManager.instance()
        if theme:
            self._toast.T = dict(theme)
        self._timer = QTimer(self)
        self._timer.setInterval(max(1000, int(interval_ms)))
        self._timer.timeout.connect(self._check)

    # 探活目标：IP 直接连 53 端口（TCP 连通性），再补一次真实域名解析。
    # 审计 C2：旧实现用 socket.gethostbyname("8.8.8.8")，IP 字面量根本不会发起任何
    # 网络 I/O，解析器彻底打瘫也返回成功 → 断网永远显示「在线」；同时
    # socket.setdefaulttimeout 是进程级全局设置，会拖累所有后续请求。
    PROBE_TCP_TARGETS = (("223.5.5.5", 53), ("1.1.1.1", 53), ("8.8.8.8", 53))
    PROBE_DNS_HOSTS = ("www.baidu.com", "www.cloudflare.com")
    PROBE_TIMEOUT_SEC = 1.2

    @classmethod
    def _default_probe(cls) -> bool:
        """真实连通性探测：DNS 解析（真实域名）+ TCP 握手，不污染全局 socket 超时。"""
        import socket

        for host in cls.PROBE_DNS_HOSTS:
            try:
                socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
                return True
            except Exception:
                continue
        for host, port in cls.PROBE_TCP_TARGETS:
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(cls.PROBE_TIMEOUT_SEC)   # 局部超时，绝不 setdefaulttimeout
                sock.connect((host, port))
                return True
            except Exception:
                continue
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
        return False

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self._check()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _check(self) -> None:
        try:
            now_online = bool(self._probe())
        except Exception:
            now_online = True      # 探针异常不误报断网
        if now_online == self._online:
            return
        self._online = now_online
        try:
            self.state_changed.emit(now_online)
        except Exception:
            pass
        if now_online:
            self._toast.success("网络连接已恢复")
        else:
            self._toast.warning("网络连接已断开，正在尝试重连…")

    @property
    def online(self) -> bool:
        return self._online