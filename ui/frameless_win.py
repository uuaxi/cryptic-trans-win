# -*- coding: utf-8 -*-
"""
frameless_win.py — Windows 无边框窗口引擎（纯 ctypes + PySide6，零第三方依赖）
================================================================================

提供两组组件：

  FramelessMixin       QMainWindow 混入：WM_NCHITTEST 八向缩放 + 顶栏系统级拖动
                       + DWM Win11 圆角 / Mica 感材质（Win10 静默降级）
  DragAnywhereFilter   任意空白区"按下即拖动"兜底（手动 move() 实现）

───────────────────────────── 用法示例 ─────────────────────────────

# ---- main_window.py ----
from PySide6.QtCore import Qt, QRect
from PySide6.QtWidgets import QMainWindow
from ui.frameless_win import FramelessMixin, DragAnywhereFilter


class MainWindow(FramelessMixin, QMainWindow):        # ⚠ Mixin 必须写在 QMainWindow
    def __init__(self):                              #   前面（否则其 nativeEvent 会被
        super().__init__()                           #   基类实现遮蔽，拖动/缩放失效）
        self.setWindowFlag(Qt.FramelessWindowHint)   # 去掉系统边框
        self._build_ui()

        # 1) 顶栏登记为 caption 拖动区：优先登记控件（按实时几何命中，自动跟随
        #    布局变化）；也可以登记窗口客户区局部坐标矩形：
        self.register_caption_widget(self.topbar)
        # self.register_caption_rect(QRect(0, 0, self.width(), 48))

        # 2) 顶栏上需要点击的按钮，登记为 interactive：命中它们时返回 HTCLIENT，
        #    不会被误判成拖动标题栏
        for btn in (self.btn_back, self.btn_settings, self.btn_history):
            self.register_interactive_widget(btn)

        # 3) 聊天流空白区拖动兜底（消息气泡等子控件照常收到事件）：
        DragAnywhereFilter.install(self.chat_flow.viewport(), self)

    # 方式 A（推荐）：宿主转发，还可在转发前插入自己的预处理逻辑
    def nativeEvent(self, eventType, message):
        handled, result = self.handle_native_message(message)
        if handled:
            return True, result
        return super().nativeEvent(eventType, message)

    def showEvent(self, event):
        super().showEvent(event)
        # Win11：系统圆角 + Mica 感材质；Win10：属性不存在，静默降级
        self.enable_dwm_round_corners()

# 方式 B：宿主不重写 nativeEvent 时，FramelessMixin 内置的 nativeEvent 会自动
# 完成同样的转发（前提：Mixin 排在 MRO 首位）。

───────────────────────────── 注意事项 ─────────────────────────────
  * register_caption_rect / register_interactive_rect 使用窗口客户区局部坐标
    （逻辑像素，与 self.rect() 同一坐标系），窗口移动不影响其有效性；窗口
    尺寸变化后静态矩形不会自动更新 —— 布局会变的区域请登记控件。
  * 窗口边缘 6 逻辑像素是缩放热区，优先级高于 caption（与系统窗口一致）；
    最大化/全屏时缩放热区自动关闭，caption 仍可双击还原。
  * HTCAPTION 由系统接管道：拖动、双击最大化/还原、Win+方向键贴靠、Aero Snap
    全部免写代码，顶栏不再需要任何鼠标事件处理。
  * handle_native_message 的入参可直接传 nativeEvent 收到的 message
    （shiboken VoidPtr / int 地址均可），也可传已解析的 wintypes.MSG。
  * 若 DWM Backdrop（Mica 感）生效，需把客户区刷成半透明材质才能透出，
    详见 enable_dwm_round_corners 文档字符串。
  * 常量按 winuser.h / dwmapi.h 手工定义；ctypes.wintypes 仅提供 MSG/HWND/
    DWORD 等基础结构类型（不存在 WM_*/HT_*/DWMWA_*，勿凭空引用）。
  * NCHITTEST / DWM 相关逻辑仅 Windows 生效；DragAnywhereFilter 为纯 Qt
    实现，跨平台可用。
"""

from __future__ import annotations

import ctypes
import sys
import weakref
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtWidgets import QWidget

__all__ = [
    "FramelessMixin",
    "DragAnywhereFilter",
    "WM_NCHITTEST",
    "HTNOWHERE", "HTCLIENT", "HTCAPTION",
    "HTLEFT", "HTRIGHT", "HTTOP", "HTTOPLEFT", "HTTOPRIGHT",
    "HTBOTTOM", "HTBOTTOMLEFT", "HTBOTTOMRIGHT",
    "DWMWA_WINDOW_CORNER_PREFERENCE", "DWMWA_SYSTEMBACKDROP_TYPE",
    "DWMWCP_ROUND", "DWMSBT_TRANSIENTWINDOW",
    "GET_X_LPARAM", "GET_Y_LPARAM", "MARGINS", "RESIZE_BORDER_PX",
]


# ---------------------------------------------------------------------------
# Win32 常量（按 winuser.h / dwmapi.h 手工定义）
# ---------------------------------------------------------------------------
WM_NCHITTEST = 0x0084            # 命中测试消息

HTNOWHERE = 0                    # 屏幕上窗口之外的任何地方
HTCLIENT = 1                     # 客户区
HTCAPTION = 2                    # 标题栏（系统级拖动区）
HTLEFT = 10                      # 左缩放边
HTRIGHT = 11                     # 右缩放边
HTTOP = 12                       # 上缩放边
HTTOPLEFT = 13                   # 左上角
HTTOPRIGHT = 14                  # 右上角
HTBOTTOM = 15                    # 下缩放边
HTBOTTOMLEFT = 16                # 左下角
HTBOTTOMRIGHT = 17               # 右下角

DWMWA_WINDOW_CORNER_PREFERENCE = 33    # Win11 圆角偏好
DWMWA_SYSTEMBACKDROP_TYPE = 38         # Win11 22H2 系统材质（Mica/Acrylic）

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2                  # 系统标准小圆弧
DWMWCP_ROUNDSMALL = 3

DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2             # Mica
DWMSBT_TRANSIENTWINDOW = 3        # 瞬态材质（Acrylic 感，本模块采用）
DWMSBT_TABBEDWINDOW = 4

S_OK = 0                          # HRESULT 成功

RESIZE_BORDER_PX = 6              # 边缘缩放热区宽度（逻辑像素）


class MARGINS(ctypes.Structure):
    """dwmapi.h 的 MARGINS 结构（wintypes 未提供，手工定义）。"""
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


def GET_X_LPARAM(lparam: int) -> int:
    """winuser 宏 GET_X_LPARAM：取 lParam 低 16 位并按有符号 short 解读
    （多显示器负坐标安全）。"""
    return ctypes.c_short(lparam & 0xFFFF).value


def GET_Y_LPARAM(lparam: int) -> int:
    """winuser 宏 GET_Y_LPARAM：取 lParam 高 16 位并按有符号 short 解读。"""
    return ctypes.c_short((lparam >> 16) & 0xFFFF).value


def _dwm_set_window_attribute(hwnd: int, attribute: int, value: int) -> bool:
    """写一个 DWORD 型 DWM 属性。返回 False 表示系统不支持或调用失败，
    调用方据此静默降级（Win10 上属性 33/38 均返回失败码）。"""
    try:
        dwmapi = ctypes.windll.dwmapi
    except AttributeError:                        # 非 Windows 平台
        return False
    dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]
    dwmapi.DwmSetWindowAttribute.restype = ctypes.HRESULT
    boxed = ctypes.c_int(value)
    try:
        hr = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), attribute, ctypes.byref(boxed), ctypes.sizeof(boxed)
        )
    except OSError:
        return False
    return hr == S_OK


def _dwm_extend_frame_into_client_area(hwnd: int, margins: MARGINS) -> bool:
    """把 DWM 绘制的 frame 边距扩进客户区（激活 Backdrop 材质绘制用）。"""
    try:
        dwmapi = ctypes.windll.dwmapi
    except AttributeError:
        return False
    dwmapi.DwmExtendFrameIntoClientArea.argtypes = [
        wintypes.HWND, ctypes.POINTER(MARGINS),
    ]
    dwmapi.DwmExtendFrameIntoClientArea.restype = ctypes.HRESULT
    try:
        hr = dwmapi.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))
    except OSError:
        return False
    return hr == S_OK


class FramelessMixin:
    """
    QMainWindow 无边框增强混入（配合 Qt.FramelessWindowHint 使用）。

    ⚠ 继承顺序必须写成 (FramelessMixin, QMainWindow)：Python 按基类声明顺序
      建立 MRO，若把 Mixin 写在后面，其 nativeEvent 会被 QWidget 的实现遮蔽，
      拖动/缩放会静默失效。

    能力：
      1. WM_NCHITTEST 命中测试（handle_native_message，另有内置 nativeEvent 转发）：
         · 窗口边缘 6 逻辑像素 → 八向系统缩放（HTLEFT ... HTBOTTOMRIGHT）；
         · 宿主登记的 caption 矩形/控件 → HTCAPTION（系统接管道：拖动、双击
           最大化/还原、Win+方向键贴靠、Aero Snap 全部免写代码）；
         · caption 内命中宿主登记的 interactive 矩形/控件 → HTCLIENT（按钮可点）。
      2. 区域登记：register_caption_rect / register_interactive_rect（静态矩形，
         窗口客户区局部坐标），register_caption_widget / register_interactive_widget
         （控件，按实时几何换算，自动跟随布局变化）。
      3. enable_dwm_round_corners()：Win11 系统圆角 + Mica 感材质，Win10 静默降级。

    子类可覆盖类属性 RESIZE_BORDER_PX 调整缩放热区宽度。
    """

    RESIZE_BORDER_PX = RESIZE_BORDER_PX

    # ------------------------------------------------------------------ 登记接口
    def register_caption_rect(self, qrect: QRect) -> None:
        """登记 caption（标题栏拖动）矩形。qrect 为窗口客户区局部坐标（逻辑像素，
        与 self.rect() 同一坐标系）：窗口移动不影响有效性，窗口尺寸变化后不会
        自动更新，布局会变的区域请改用 register_caption_widget。"""
        self._frameless_registry()["caption_rects"].append(QRect(qrect))

    def register_interactive_rect(self, qrect: QRect) -> None:
        """登记 interactive（可点击、禁用拖动判定）矩形，坐标系同上。"""
        self._frameless_registry()["interactive_rects"].append(QRect(qrect))

    def register_caption_widget(self, widget: QWidget) -> None:
        """登记 caption 控件：命中判定按控件当前几何实时换算，自动跟随布局变化
        （控件隐藏期间不参与命中）。"""
        refs = self._frameless_registry()["caption_widgets"]
        if not any(ref() is widget for ref in refs):
            refs.append(weakref.ref(widget))

    def register_interactive_widget(self, widget: QWidget) -> None:
        """登记 interactive 控件：顶栏按钮等需要点击的部件登记后不会被误判为拖动区。"""
        refs = self._frameless_registry()["interactive_widgets"]
        if not any(ref() is widget for ref in refs):
            refs.append(weakref.ref(widget))

    def clear_caption_areas(self) -> None:
        """清空全部 caption 登记（静态矩形与控件），用于 UI 重建后重新登记。"""
        state = self._frameless_registry()
        state["caption_rects"].clear()
        state["caption_widgets"].clear()

    def clear_interactive_areas(self) -> None:
        """清空全部 interactive 登记（静态矩形与控件）。"""
        state = self._frameless_registry()
        state["interactive_rects"].clear()
        state["interactive_widgets"].clear()

    # ------------------------------------------------------------------ 内部
    def _frameless_registry(self) -> dict:
        """惰性登记表：混入不定义 __init__，避免与宿主构造链纠缠。"""
        data = getattr(self, "_frameless_data", None)
        if data is None:
            data = {
                "caption_rects": [],
                "caption_widgets": [],
                "interactive_rects": [],
                "interactive_widgets": [],
            }
            self._frameless_data = data
        return data

    def _collect_rects(self, state: dict, rect_key: str, widget_key: str) -> list:
        """汇总静态矩形 + 控件实时几何（均为窗口客户区局部坐标），顺带清理失效弱引用。"""
        rects = [QRect(r) for r in state[rect_key]]
        alive = []
        for ref in state[widget_key]:
            widget = ref()
            if widget is None:
                continue
            alive.append(ref)
            if not widget.isVisible():
                continue
            top_left = self.mapFromGlobal(widget.mapToGlobal(QPoint(0, 0)))
            rects.append(QRect(top_left, widget.size()))
        state[widget_key] = alive
        return rects

    def _caption_hit(self, local: QPointF) -> bool:
        """local（窗口客户区局部坐标）是否落在任一 caption 登记区内。"""
        state = self._frameless_registry()
        for rect in self._collect_rects(state, "caption_rects", "caption_widgets"):
            if QRectF(rect).contains(local):
                return True
        return False

    def interactive_widget_at(self, window_local: QPoint) -> bool:
        """窗口客户区局部坐标处是否落在已登记 interactive 矩形/控件内
        （公开接口，DragAnywhereFilter 亦复用）。"""
        state = self._frameless_registry()
        point = QPoint(window_local)
        for rect in self._collect_rects(state, "interactive_rects", "interactive_widgets"):
            if rect.contains(point):
                return True
        return False

    # ------------------------------------------------------------------ 原生消息
    def nativeEvent(self, eventType, message):
        """内置转发模板：先交 handle_native_message 判定，未处理的消息回退基类
        默认实现。宿主可照抄本逻辑自行重写 nativeEvent 以插入自定义预处理
        （MRO 要求 Mixin 排在 QMainWindow 之前）。"""
        try:
            handled, result = self.handle_native_message(message)
        except Exception:
            # WndProc 内不允许向外抛异常：任何意外都回退系统默认处理，避免崩溃
            handled, result = False, 0
        if handled:
            return True, result
        try:
            return super().nativeEvent(eventType, message)
        except TypeError:
            return False, 0

    def handle_native_message(self, msg) -> tuple:
        """
        WM_NCHITTEST 处理模板，返回 (是否已处理, WndProc 返回值)。

        参数 msg：nativeEvent 收到的原始 message（shiboken VoidPtr / int 地址均可），
        或已解析的 ctypes.wintypes.MSG。仅拦截 WM_NCHITTEST，其余消息原样放行。
        """
        if sys.platform != "win32":
            return False, 0
        if not isinstance(msg, wintypes.MSG):
            try:
                address = int(msg)
            except (TypeError, ValueError):
                return False, 0
            if address == 0:
                return False, 0
            msg = wintypes.MSG.from_address(address)
        if msg.message != WM_NCHITTEST:
            return False, 0

        # lParam 物理像素 → Qt 逻辑坐标（按窗口所在屏的 devicePixelRatio 换算；
        # 混合 DPI 多显示器下以本窗口所在屏为准）
        x = GET_X_LPARAM(msg.lParam)
        y = GET_Y_LPARAM(msg.lParam)
        dpr = self.devicePixelRatioF() or 1.0
        local = self.mapFromGlobal(QPointF(x / dpr, y / dpr))

        border = float(getattr(self, "RESIZE_BORDER_PX", RESIZE_BORDER_PX))
        width, height = self.width(), self.height()
        # 最大化/全屏时关闭缩放热区（caption 保留：双击可还原）
        resizable = not (self.isMaximized() or self.isFullScreen())

        if resizable:
            on_left = local.x() <= border
            on_right = local.x() >= width - border
            on_top = local.y() <= border
            on_bottom = local.y() >= height - border
            # 角优先（与系统窗口一致），再判四边
            if on_top and on_left:
                return True, HTTOPLEFT
            if on_top and on_right:
                return True, HTTOPRIGHT
            if on_bottom and on_left:
                return True, HTBOTTOMLEFT
            if on_bottom and on_right:
                return True, HTBOTTOMRIGHT
            if on_left:
                return True, HTLEFT
            if on_right:
                return True, HTRIGHT
            if on_top:
                return True, HTTOP
            if on_bottom:
                return True, HTBOTTOM

        # caption 热区：登记矩形内、且不在 interactive 登记内 → 系统级拖动
        if self._caption_hit(local) and not self.interactive_widget_at(local.toPoint()):
            return True, HTCAPTION
        # 其余一律按客户区处理，避免无框架窗口出现异常的默认命中结果
        return True, HTCLIENT

    # ------------------------------------------------------------------ DWM 视觉
    def enable_dwm_round_corners(self, widget: QWidget | None = None) -> tuple:
        """
        开启 Win11 系统圆角 + Mica 感材质；逐项尝试、失败静默降级（Win10 上两个
        属性均不存在，返回 (False, False)，窗口照常无圆角无材质，不报错）。

        返回 (round_ok, backdrop_ok)。

        ⚠ Backdrop 说明：DWM 在窗口最底层绘制材质，Qt 默认的不透明客户区画刷会
          把它完全盖住。若要让材质透出，宿主需在 show() 之前
              setAttribute(Qt.WA_TranslucentBackground)
          并把客户区背景刷成半透明（如样式表 background: rgba(28,28,32,200)，
          或 paintEvent 中 fillRect 半透明底色）。不在意材质时可忽略本返回值，
          圆角独立生效，互不影响。
        """
        widget = widget if widget is not None else self
        hwnd = int(widget.winId())            # winId() 会强制创建原生窗口句柄
        round_ok = _dwm_set_window_attribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND
        )
        backdrop_ok = _dwm_set_window_attribute(
            hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_TRANSIENTWINDOW
        )
        if backdrop_ok:
            # 纯 WS_POPUP 无边框窗口默认没有 DWM 绘制的 frame 区域，材质可能不渲染；
            # 把 frame 边距扩进客户区以激活材质绘制（配合客户区半透明底色生效，
            # 参见微软 DWM customframe 文档：扩展区域需 alpha=0 像素才可见）。失败静默。
            _dwm_extend_frame_into_client_area(hwnd, MARGINS(1, 1, 1, 1))
        return round_ok, backdrop_ok


class DragAnywhereFilter(QObject):
    """
    任意空白区拖动兜底（手动 move() 实现，不经过 NCHITTEST/HTCAPTION）。

    在 target_widget 上按下鼠标左键、且落点不属于可交互子控件/宿主窗口
    interactive 登记区时，接管鼠标并随移动 window.move(...)；作为"聊天流空白区
    也能拖动"的兜底方案，与 FramelessMixin 的 HTCAPTION 方案互补。

    用法：
        flt = DragAnywhereFilter.install(chat_flow.viewport(), main_window)
        flt.add_interactive_widget(some_button)    # 可选：额外排除某个控件

    注意：
      * target 必须是真正接收鼠标按下的部件（如 QScrollArea 的 viewport() 或
        聊天流容器本身）；消息气泡等子控件优先收到事件，行为不受本过滤器影响。
      * 拖动期间按下/移动/释放事件会被消费，target 自身不会收到这次手势。
      * 最大化/全屏时不启动拖动；纯 Qt 实现，跨平台可用。
    """

    def __init__(self, window, parent: QObject | None = None):
        super().__init__(parent if parent is not None else window)
        self._window = window
        self._dragging = False
        self._press_global = QPoint()
        self._origin_topleft = QPoint()
        self._interactive_refs = []            # list[weakref.ref]

    @classmethod
    def install(cls, target_widget: QWidget, window):
        """把过滤器装到 target_widget 上并返回实例（便于后续 add_interactive_widget）。"""
        flt = cls(window)
        target_widget.installEventFilter(flt)
        return flt

    def add_interactive_widget(self, widget: QWidget) -> None:
        """额外排除：按在该控件上（或其把鼠标事件透传给 target）时不启动窗口拖动。"""
        if widget is None:
            return
        if not any(ref() is widget for ref in self._interactive_refs):
            self._interactive_refs.append(weakref.ref(widget))

    def _prune_interactive(self) -> None:
        self._interactive_refs = [r for r in self._interactive_refs if r() is not None]

    def _over_interactive(self, target: QWidget, pos: QPoint) -> bool:
        """pos 为 target 局部坐标：先查过滤器自身登记的控件链，再查宿主窗口的
        interactive 登记（若宿主是 FramelessMixin 使用者）。"""
        self._prune_interactive()
        node = target.childAt(pos)
        while node is not None and node is not target:
            for ref in self._interactive_refs:
                if ref() is node:
                    return True
            node = node.parentWidget()
        window_check = getattr(self._window, "interactive_widget_at", None)
        if window_check is not None:
            window_local = self._window.mapFromGlobal(target.mapToGlobal(pos))
            return bool(window_check(window_local))
        return False

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()

        if etype == QEvent.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if not self._can_start_drag(obj):
                return False
            if self._over_interactive(obj, event.position().toPoint()):
                return False
            self._dragging = True
            self._press_global = event.globalPosition().toPoint()
            self._origin_topleft = self._window.frameGeometry().topLeft()
            if isinstance(obj, QWidget):
                obj.grabMouse()                # 接管鼠标：快速甩动也不丢 MouseMove
            return True

        if self._dragging and etype == QEvent.MouseMove:
            delta = event.globalPosition().toPoint() - self._press_global
            self._window.move(self._origin_topleft + delta)
            return True

        if self._dragging and etype in (QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick):
            self._dragging = False
            if isinstance(obj, QWidget):
                obj.releaseMouse()
            return True

        return False

    def _can_start_drag(self, obj) -> bool:
        if not isinstance(obj, QWidget) or self._window is None:
            return False
        if self._window.isMaximized() or self._window.isFullScreen():
            return False
        return True
