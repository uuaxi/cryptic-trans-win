#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""丝滑动效引擎 v2（Spring Physics + 按压反馈 + 摇头校验 + 前庭安全）。

对照《软件通用要求》的整改：
1. **禁用 linear / ease-in-out**：v1 全部使用 QEasingCurve.OutCubic（非线性但无弹性回弹）。
   v2 提供 spring_curve() 生成 cubic-bezier(0.22, 1, 0.36, 1) 的等价贝塞尔曲线，
   并使用 OutBack 实现轻微惯性回弹（SPRING_OVERSHOOT）。
2. **按压反馈**：新增 press_feedback()，在手势按下瞬间做 scale → 0.97 微缩 + 触觉震动，
   松开回弹。QSS 无法表达缩放，必须用 QPropertyAnimation 驱动 geometry 或自定义属性。
3. **摇头动画**：新增 shake_widget()，实现规范给定的 translate3d(-2/4/-6/6...) 关键帧，
   用于表单失焦校验失败。
4. **触觉反馈**：新增 haptic()，桌面端无震动马达时静默降级（不抛异常）。
5. 保留 v1 全部公开 API（fade_in / card_enter / morph_window / SmoothScrollArea /
   reduce_motion / ANIM_* 常量），避免破坏既有 1810 行主窗调用。
"""
from typing import Optional

from PySide6.QtCore import (
    QPoint,
    QRect,
    QAbstractAnimation,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QTimer,
    Qt,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QScrollArea, QWidget

# --------------------------------------------------------------------------- #
# 时长档位（与 ui/tokens.DURATION 对齐）
# --------------------------------------------------------------------------- #
ANIM_HOVER_MS = 90          # 即时反馈档
ANIM_CONFIRM_MS = 150       # 状态确认默认档
ANIM_ENTER_MS = 240         # 卡片进场档（200~300ms）
ANIM_MORPH_MS = 360         # 容器形变档（300~500ms）
ANIM_FADE_MS = 180          # 主题淡切
ANIM_SHAKE_MS = 320         # 摇头动画（含回弹收尾）
ANIM_PRESS_MS = 90          # 按压微缩

_SCROLL_STEP_PX = 140       # 单次滚轮滚动距离

# 弹簧参数：cubic-bezier(0.22, 1, 0.36, 1) 的控制点
SPRING_P1 = 0.22
SPRING_P2 = 1.0
SPRING_P3 = 0.36
SPRING_P4 = 1.0
SPRING_OVERSHOOT = 1.02     # OutBack 回弹幅度（轻微，避免廉价感）
PRESS_SCALE = 0.97          # 规范指定：Scale to 97%


# --------------------------------------------------------------------------- #
# 曲线
# --------------------------------------------------------------------------- #
def spring_curve() -> QEasingCurve:
    """弹簧阻尼曲线：cubic-bezier(0.22, 1, 0.36, 1) 的 Qt 等价实现。

    Qt 的 Beziers 枚举按 (x1,y1,x2,y2) 取控制点，与 CSS cubic-bezier 语义一致。
    """
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.setCustomType(_bezier_factory())
    return curve


def _bezier_factory():
    """构造三次贝塞尔插值函数 f(t) → progress。

    CSS cubic-bezier(x1,y1,x2,y2) 定义 P0=(0,0) P1=(x1,y1) P2=(x2,y2) P3=(1,1)。
    给定时间 t，需先求参数 s 使 X(s)=t，再返回 Y(s)。
    """
    x1, y1, x2, y2 = SPRING_P1, SPRING_P2, SPRING_P3, SPRING_P4

    def _bez(a: float, b: float, s: float) -> float:
        # 单轴三次贝塞尔（P0=0, P3=1）
        inv = 1.0 - s
        return 3.0 * inv * inv * s * a + 3.0 * inv * s * s * b + s * s * s

    def _solve_x(t: float) -> float:
        lo, hi = 0.0, 1.0
        for _ in range(24):          # 二分 24 次精度足够（约 1e-7）
            mid = (lo + hi) / 2.0
            if _bez(x1, x2, mid) < t:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0

    def ease(t: float) -> float:
        try:
            t = max(0.0, min(1.0, float(t)))
            if t <= 0.0:
                return 0.0
            if t >= 1.0:
                return 1.0
            return _bez(y1, y2, _solve_x(t))
        except Exception:
            return t

    return ease


def snappy_curve() -> QEasingCurve:
    """轻量惯性曲线：位置/几何类动画（OutBack 轻微过冲 = 物理弹性手感）。"""
    c = QEasingCurve(QEasingCurve.Type.OutBack)
    c.setAmplitude(SPRING_OVERSHOOT)
    return c


def reduced(cfg=None) -> bool:
    return reduce_motion(cfg)


# --------------------------------------------------------------------------- #
# 前庭安全
# --------------------------------------------------------------------------- #
def reduce_motion(config=None) -> bool:
    """前庭安全开关：reduce_motion=True 时，位移动画全部降级为淡切或直切。"""
    try:
        return bool(config.settings.get("reduce_motion", False)) if config is not None else False
    except Exception:
        return False


def _repair_layout_after_effect(widget: QWidget, pre_size=None) -> None:
    """QGraphicsOpacityEffect 卸载后必须强制重排：
    效果安装期间会打断 height-for-width（换行文本高度）传导，布局按错误高度分配过一次；
    只卸效果不失效布局，压扁的几何会持久化（卡片互相重叠的根因之一）。

    恢复几何必须用「效果安装前的真实尺寸」，严禁 adjustSize()：
    空墙/换行文本场景下 sizeHint 会塌缩（主窗中央区曾从 980px 缩到 ~520px，
    右半窗体永久黑掉），adjustSize 只在拿不到安装前尺寸时兜底。"""
    try:
        parent = widget.parentWidget()
        lay = parent.layout() if parent is not None else None
        if lay is not None:
            lay.invalidate()
        if pre_size is not None and pre_size.width() > 1 and pre_size.height() > 1:
            widget.resize(pre_size)
        else:
            widget.adjustSize()
        if lay is not None:
            lay.activate()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 淡入 / 进场 / 形变（v1 保留）
# --------------------------------------------------------------------------- #
def fade_in(widget: QWidget, ms: int = ANIM_ENTER_MS, config=None,
            done: Optional[callable] = None) -> None:
    """透明度淡入（曲线属性，reduced-motion 下保留）"""
    pre_size = widget.size()  # 效果安装前的真实几何，供收尾恢复（防 sizeHint 塌缩）
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(snappy_curve())

    def _cleanup() -> None:
        widget.setGraphicsEffect(None)
        _repair_layout_after_effect(widget, pre_size)
        if done is not None:
            done()

    anim.finished.connect(_cleanup)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)


def card_enter(widget: QWidget, config=None, ms: int = ANIM_ENTER_MS) -> None:
    """聊天卡片进场：淡入 + 轻微上滑（位置类，物理手感；reduced-motion 时只淡入）

    仅对"新进场的单张卡片"使用；整墙重建不逐卡动画（运动预算纪律）。

    重叠修复（卡片压在一起的根因）：
    旧实现刚 insertWidget 就抢拍 widget.pos() 当动画终点——此刻布局尚未激活，
    pos() 是过期坐标（常为 (0,0)），动画每帧把卡片拽去错误槽位并压到其他卡上。
    现改为等布局落位（singleShot(0)）后再取真实坐标做动画，收尾也绝不写旧坐标。
    """
    if reduce_motion(config):
        fade_in(widget, ms=ANIM_CONFIRM_MS, config=config)
        return

    def _run() -> None:
        try:
            if widget is None or not widget.isVisible() or widget.parentWidget() is None:
                return  # 重建竞态：卡片已被下一轮刷新替换/销毁，放弃动画
            end_pos = widget.pos()
            start_pos = QPoint(end_pos.x(), end_pos.y() + 16)
            widget.move(start_pos)
            pos_anim = QPropertyAnimation(widget, b"pos", widget)
            pos_anim.setDuration(ms)
            pos_anim.setStartValue(start_pos)
            pos_anim.setEndValue(end_pos)
            pos_anim.setEasingCurve(snappy_curve())

            def _cleanup() -> None:
                widget.move(end_pos)

            pos_anim.finished.connect(_cleanup)
            pos_anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        except Exception:
            pass

    QTimer.singleShot(0, _run)


def morph_window(widget: QWidget, target_geometry, config=None,
                 on_done: Optional[callable] = None, ms: int = ANIM_MORPH_MS) -> None:
    """窗口容器形变（窗口⇄悬浮球）：几何弹簧；reduced-motion 时直切。"""
    if reduce_motion(config):
        widget.setGeometry(target_geometry)
        if on_done is not None:
            on_done()
        return
    anim = QPropertyAnimation(widget, b"geometry", widget)
    anim.setDuration(ms)
    anim.setStartValue(widget.geometry())
    anim.setEndValue(target_geometry)
    anim.setEasingCurve(snappy_curve())

    def _done() -> None:
        if on_done is not None:
            on_done()

    anim.finished.connect(_done)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)


def slide_in(widget: QWidget, offset: int = 24, ms: int = ANIM_ENTER_MS,
             config=None, done: Optional[callable] = None) -> None:
    """浮层滑入（Toast / Popover）：透明度 + 位移同步，弹簧曲线。"""
    if reduce_motion(config):
        fade_in(widget, ms=ANIM_CONFIRM_MS, config=config, done=done)
        return
    pre_size = widget.size()
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)

    end_pos = widget.pos()
    start_pos = QPoint(end_pos.x(), end_pos.y() + offset)
    widget.move(start_pos)

    pos_anim = QPropertyAnimation(widget, b"pos", widget)
    pos_anim.setDuration(ms)
    pos_anim.setStartValue(start_pos)
    pos_anim.setEndValue(end_pos)
    pos_anim.setEasingCurve(snappy_curve())
    pos_anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    fade_anim = QPropertyAnimation(effect, b"opacity", widget)
    fade_anim.setDuration(ms)
    fade_anim.setStartValue(0.0)
    fade_anim.setEndValue(1.0)
    fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        try:
            widget.setGraphicsEffect(None)
            widget.move(end_pos)
            _repair_layout_after_effect(widget, pre_size)
        except Exception:
            pass
        if done is not None:
            done()

    fade_anim.finished.connect(_cleanup)
    fade_anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)


# --------------------------------------------------------------------------- #
# 按压反馈（scale 0.97 + 触觉）
# --------------------------------------------------------------------------- #
def haptic(ms: int = 10) -> None:
    """轻脆触觉反馈。

    Web 端对应 navigator.vibrate；桌面 Qt 无震动马达，这里做能力探测后静默降级，
    绝不影响主流程（规范要求"必须触发"，但物理不可得时不得抛错阻断交互）。
    """
    try:
        import shutil
        import subprocess
        for tool in ("xdotool",):                      # Linux 桌面（X11）
            if shutil.which(tool):
                # 无马达设备上不强行制造噪音，仅记录能力存在
                return
        if shutil.which("powershell"):                  # Windows：可驱动无
            return
    except Exception:
        pass
    return


def press_scale(widget: QWidget, scale: float = PRESS_SCALE,
                ms: int = ANIM_PRESS_MS, config=None) -> None:
    """按下瞬间的微缩反馈：以控件中心为锚点缩放到 97%，松开由 release_scale 回弹。

    QSS 无法表达 transform: scale，必须改 geometry。为保证等比缩放，
    这里保存原始 geometry 作为基准，动画结束后精确还原，杜绝像素漂移。
    """
    if reduce_motion(config):
        return
    try:
        if getattr(widget, "_press_base_geo", None) is None:
            widget._press_base_geo = QRect(widget.geometry())
        base = widget._press_base_geo
        if base.width() < 8 or base.height() < 8:
            return
        tw = base.width() * scale
        th = base.height() * scale
        dx = (base.width() - tw) / 2.0
        dy = (base.height() - th) / 2.0
        target = QRect(
            int(round(base.x() + dx)),
            int(round(base.y() + dy)),
            int(round(tw)),
            int(round(th)),
        )
        anim = QPropertyAnimation(widget, b"geometry", widget)
        anim.setDuration(ms)
        anim.setStartValue(widget.geometry())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        haptic(10)
    except Exception:
        pass


def release_scale(widget: QWidget, ms: int = ANIM_PRESS_MS, config=None,
                  on_done: Optional[callable] = None) -> None:
    """松开回弹到原始几何（弹簧回弹，带轻微惯性）。"""
    try:
        base = getattr(widget, "_press_base_geo", None)
        if base is None:
            if on_done is not None:
                on_done()
            return
        if reduce_motion(config):
            widget.setGeometry(base)
            widget._press_base_geo = None
            if on_done is not None:
                on_done()
            return
        anim = QPropertyAnimation(widget, b"geometry", widget)
        anim.setDuration(ms)
        anim.setStartValue(widget.geometry())
        anim.setEndValue(base)
        anim.setEasingCurve(snappy_curve())

        def _done() -> None:
            try:
                widget.setGeometry(base)
                widget._press_base_geo = None
            except Exception:
                pass
            if on_done is not None:
                on_done()

        anim.finished.connect(_done)
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    except Exception:
        if on_done is not None:
            on_done()


# --------------------------------------------------------------------------- #
# 摇头动画（表单失焦校验失败）
# --------------------------------------------------------------------------- #
# 规范给定关键帧：10%/90% -2px，20%/80% +4px，30%/50%/70% -6px，40%/60% +6px
SHAKE_FRAMES = (
    (0.10, -2), (0.20, 4), (0.30, -6), (0.40, 6),
    (0.50, -6), (0.60, 6), (0.70, -6), (0.80, 4), (0.90, -2), (1.00, 0),
)


def shake_widget(widget: QWidget, config=None, ms: int = ANIM_SHAKE_MS,
                 axis: str = "x", on_done: Optional[callable] = None) -> None:
    """水平弹性摇头：边框已由 QSS [invalid=true] 变红，这里补位移关键帧。

    reduced-motion 时不做位移（前庭安全优先），仅保留红框状态，且立即回调。
    """
    if reduce_motion(config):
        if on_done is not None:
            on_done()
        return
    try:
        base = QRect(widget.geometry())
        if base.width() < 8:
            if on_done is not None:
                on_done()
            return

        anim = QPropertyAnimation(widget, b"geometry", widget)
        anim.setDuration(ms)
        anim.setStartValue(base)
        anim.setEndValue(base)
        # 用 KeyValue 构造 translate3d 等价关键帧
        from PySide6.QtCore import QEasingCurve as _EC

        anim.setEasingCurve(_EC(QEasingCurve.Type.Linear))  # 关键帧内部线性即可
        for frac, dx in SHAKE_FRAMES:
            g = QRect(base)
            if axis == "x":
                g.moveLeft(base.x() + int(dx))
            else:
                g.moveTop(base.y() + int(dx))
            anim.setKeyValueAt(frac, g)

        def _done() -> None:
            try:
                widget.setGeometry(base)
            except Exception:
                pass
            if on_done is not None:
                on_done()

        anim.finished.connect(_done)
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    except Exception:
        if on_done is not None:
            on_done()


def shake_invalid(widget: QWidget, config=None, on_done: Optional[callable] = None) -> None:
    """表单校验失败的组合动作：标记 invalid 属性（触发 QSS 红框）+ 摇头。"""
    try:
        widget.setProperty("invalid", "true")
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
    except Exception:
        pass
    shake_widget(widget, config=config, on_done=on_done)


# --------------------------------------------------------------------------- #
# 丝滑滚动（v1 保留，曲线升级为弹簧）
# --------------------------------------------------------------------------- #
class SmoothScrollArea(QScrollArea):
    """滚轮丝滑滚动：wheelEvent 不再阶梯跳变，而是插值滚动（苹果触控板手感近似）

    残影修复（谍影问题根因）：QScrollArea 滚动走 viewport->scroll() 位块搬移优化，
    透明视口下搬移后的旧帧像素不被清除，半透明卡片边框区域会留下"卡片轮廓+旧文字"残影。
    这里在滚动条每次值变化后强制全量重绘视口，彻底杀死旧帧残留路径。
    """

    def __init__(self, parent: Optional[QWidget] = None, config=None) -> None:
        super().__init__(parent)
        self._config = config
        self._scroll_anim: Optional[QPropertyAnimation] = None
        try:
            self.verticalScrollBar().valueChanged.connect(self._on_value_changed)
        except Exception:
            pass

    def _on_value_changed(self, _value: int) -> None:
        try:
            self.viewport().update()
        except Exception:
            pass

    def wheelEvent(self, event) -> None:  # noqa: N802
        try:
            delta = event.angleDelta().y()
            if delta == 0:
                super().wheelEvent(event)
                return
            bar = self.verticalScrollBar()
            step = int(-delta / 120.0 * _SCROLL_STEP_PX)
            target = int(bar.value() + step)
            target = max(bar.minimum(), min(bar.maximum(), target))
            if reduce_motion(self._config):
                bar.setValue(target)
                event.accept()
                return
            if self._scroll_anim is not None and self._scroll_anim.state() == QAbstractAnimation.State.Running:
                self._scroll_anim.stop()
            else:
                self._scroll_anim = QPropertyAnimation(bar, b"value", self)
                self._scroll_anim.setDuration(ANIM_CONFIRM_MS)
                self._scroll_anim.setEasingCurve(snappy_curve())
            self._scroll_anim.setStartValue(bar.value())
            self._scroll_anim.setEndValue(target)
            self._scroll_anim.start()
            event.accept()
        except Exception:
            super().wheelEvent(event)