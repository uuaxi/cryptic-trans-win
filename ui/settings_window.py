from __future__ import annotations
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cryptic 翻译助手 V1.2.0 · 独立设置中心窗口（UI 重构 2 期 · 需求 6 / 8 / 9）
================================================================================
- 无边框子窗口（FramelessWindowHint | Tool），固定 720×560，DWM 圆角 10px 手绘圆角框
- 顶部一条：拖动区（按住顶栏任意空白拖动窗口）+ ✕ 关闭（close()）；Esc 同样关闭
- 左侧 150px 分类卡片（可点）：🎨 外观 / ⌨️ 快捷键 / 🖼️ 截图模块 / 💎 充值激活 / ℹ️ 关于
- 右侧 QStackedWidget 内容栈，每页 QScrollArea 包裹，内容紧凑卡片化（参照原型 7 页设置中心）
- 整窗 QSS 全部由传入 theme dict 令牌拼装（键名与 ui.theme.THEMES 一致），零硬编码颜色
- 窗口自身不做业务：所有动作只经构造注入的回调外发，主窗负责持久化 / 文件夹选择 / 启动模块
- 无头兼容：未安装 PySide6 时模块仍可安全导入（保留纯数据常量，不渲染任何 UI）
================================================================================
对外 API（主窗集成用）：
    win = SettingsWindow(theme_dict, on_set_theme, on_set_reduce_motion,
                         on_open_dir, on_change_dir, on_module,
                         reduce_motion=False, screenshot_dir="", hotkeys={...},
                         hwid="...", invite_code="...", parent=main)
    win.apply_theme(new_theme_dict)      # 主题切换后由主窗回调本方法换肤
    win.set_hotkeys(hotkeys_dict)        # 键弦变更后刷新只读表格
    win.set_screenshot_dir(path)         # 更改目录后刷新显示
    win.show_category(cid)               # 直接定位某分类（appearance/hotkeys/modules/pricing/about）
回调签名：
    on_set_theme(name: str)              # "dark" | "light"
    on_set_reduce_motion(enabled: bool)
    on_open_dir()                        # 打开截图记录目录
    on_change_dir()                      # 更改截图记录目录（主窗弹目录选择框并持久化）
    on_module(module_id: str)            # "immersive" | "workbench" | "penetrating"
"""
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from PySide6.QtCore import QObject, QPoint, QRectF, QRunnable, QThreadPool, Qt, Signal
    from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPixmap
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSizePolicy,
        QStackedWidget,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
    HAS_PYSIDE6 = True

    class _CommerceTaskSignals(QObject):
        finished = Signal(str, object)

    class _CommerceTask(QRunnable):
        def __init__(self, task_id: str, callback: Callable[[], Any]):
            super().__init__()
            self.task_id = task_id
            self.callback = callback
            self.signals = _CommerceTaskSignals()

        def run(self) -> None:
            try:
                result = self.callback()
            except Exception as exc:
                result = (False, f"云端操作失败（{type(exc).__name__}）；请稍后刷新状态。")
            self.signals.finished.emit(self.task_id, result)
except ImportError:
    HAS_PYSIDE6 = False

# 动效引擎按需加载（同包模块，不引入新依赖）；无 PySide6 环境自动回退
if HAS_PYSIDE6:
    from ui.theme import get_theme
    try:
        from ui.motion import ANIM_ENTER_MS, fade_in
        HAS_MOTION = True
    except Exception:
        HAS_MOTION = False
    try:
        from ui import material as M
        HAS_MATERIAL = True
    except Exception:
        HAS_MATERIAL = False
else:
    HAS_MATERIAL = False
    HAS_MOTION = False
    ANIM_ENTER_MS = 240

    def get_theme(name: str = "") -> Dict[str, str]:
        return {}

try:
    from core.pricing_referral_engine import PRICING_TIERS
    from core.env_config import (
        APP_BUILD,
        APP_TITLE_FULL,
        APP_VERSION,
        OFFICIAL_LANGS,
        WALL_MAX_VIP_CHOICES,
        WALL_MAX_FREE,
    )
    from core.overlay_logic import PERSONA_MODES, PERSONA_ICONS
except Exception:
    APP_TITLE_FULL = "Cryptic 翻译助手 V1.2.4"
    APP_VERSION = "V1.2.4"
    APP_BUILD = "20261125"
    # 与 core 模块保持一致的静态回退快照（仅展示用）
    PRICING_TIERS: Dict[str, Dict[str, Any]] = {
        "month_30d": {
            "name": "月卡 (30天)",
            "price_usdt": 15.0,
            "cny_display": "¥108",
            "myr_display": "RM 68",
            "daily_quota": 3500,
        },
        "quarter_90d": {
            "name": "季卡 (90天·主力爆款)",
            "price_usdt": 30.0,
            "cny_display": "¥218",
            "myr_display": "RM 135",
            "daily_quota": 4000,
        },
        "half_year_180d": {
            "name": "半年卡 (180天·工作室首选)",
            "price_usdt": 50.0,
            "cny_display": "¥358",
            "myr_display": "RM 225",
            "daily_quota": 5000,
        },
        "year_365d": {
            "name": "年卡 (365天·旗舰)",
            "price_usdt": 80.0,
            "cny_display": "¥568",
            "myr_display": "RM 358",
            "daily_quota": 6000,
        },
        "lifetime_100y": {
            "name": "终身买断 (单机)",
            "price_usdt": 150.0,
            "min_accept_usdt": 149.0,
            "days": 36500,
            "is_lifetime": True,
            "validity": "单机终身",
        },
    }
    OFFICIAL_LANGS: Dict[str, Dict[str, str]] = {
        "en": {"label": "英语", "flag": "🇬🇧"},
        "en-US": {"label": "英语US", "flag": "🇺🇸"},
        "zh": {"label": "中文", "flag": "🇨🇳"},
        "ja": {"label": "日语", "flag": "🇯🇵"},
        "ms": {"label": "马来语", "flag": "🇲🇾"},
    }
    WALL_MAX_VIP_CHOICES = (50, 100, 200)
    WALL_MAX_FREE = 30
    PERSONA_MODES = ["职场商务", "学术论文", "跨境电商", "游戏黑话", "日常口语", "代码技术"]
    PERSONA_ICONS = {"职场商务": "💼", "学术论文": "🎓", "跨境电商": "🛒", "游戏黑话": "🎮", "日常口语": "☕", "代码技术": "💻"}

__all__ = [
    "SettingsWindow",
    "WINDOW_W",
    "WINDOW_H",
    "NAV_WIDTH",
    "CATEGORY_DEFS",
    "MODULE_DEFS",
    "ACTION_META",
    "HOTKEY_SLOT_HINT",
]

# ============================ 窗口几何常量 ============================
WINDOW_W = 860          # 固定宽（860x660：7 个页面在 1080p/1366x768 上都不挤）
WINDOW_H = 660          # 固定高
NAV_WIDTH = 150         # 左侧分类栏宽
CORNER_RADIUS = 12      # 窗口圆角半径（px）
TITLEBAR_H = 46         # 顶栏高度

# ============================ 分类与模块定义 ============================
CATEGORY_DEFS: Tuple[Tuple[str, str], ...] = (
    ("appearance", "🎨  外观"),
    ("translation", "🌐  翻译源"),
    ("hotkeys", "⌨️  快捷键"),
    ("modules", "🖼️  截图模块"),
    ("quick", "🧩  快捷选择"),
    ("pricing", "💎  充值激活"),
    ("about", "ℹ️  关于"),
)

MODULE_DEFS: Tuple[Dict[str, str], ...] = (
    {
        "id": "immersive",
        "icon": "🫧",
        "name": "模块一 · 单次原地浸染",
        "chord": "Alt+Q",
        "desc": "拖拽框选屏幕任意区域，译文原位覆盖原图；阅读完毕双击或按 Esc 退出，"
                "原图与译文自动归档翻译墙。即用即走，不留痕迹。",
    },
    {
        "id": "workbench",
        "icon": "🧰",
        "name": "模块二 · 翻译标注截图工作台",
        "chord": "Alt+S / Alt+A",
        "desc": "框选截图进入标注台：箭头、画笔、马赛克、OCR 翻译一应俱全；"
                "保存只进剪贴板与「截图记录」隔离文件夹，绝不混入翻译墙。",
    },
    {
        "id": "penetrating",
        "icon": "🪟",
        "name": "模块三 · 实时穿透翻译",
        "chord": "Alt+Z",
        "desc": "框选锁定一块屏幕区域，OCR 结果持续原位覆盖（阅后即焚，不产生翻译墙记录）；"
                "再次 Alt+Z 或按 Esc 关闭。",
    },
)

# ============================ 快捷键槽位（动作中文对照表 · 内置） ============================
# (槽位ID, 中文名, 默认键弦) —— 与 core/env_config.py 默认 hotkeys 一一对应，共 12 个槽位
ACTION_META: Tuple[Tuple[str, str, str], ...] = (
    ("DirectToWall", "静默上墙（零弹窗）", "Ctrl + Q"),
    ("DoubleCtrlTranslate", "双击 Ctrl 直接翻译", "Ctrl + Ctrl"),
    ("ScreenshotInPlace", "模块一 · 原地浸染", "Alt + Q"),
    ("ScreenshotWorkbench", "模块二 · 截图工作台", "Alt + S"),
    ("ScreenshotWorkbenchAlias", "模块二 · 备用触发键", "Alt + A"),
    ("FullScreenClickThrough", "模块三 · 实时穿透", "Alt + Z"),
    ("WakeWall", "全局唤起翻译墙", "Alt + W"),
    ("ReservedSlot1", "预留槽位 1 · 框选静默上墙", "Alt + 1"),
    ("ReservedSlot2", "预留槽位 2 · 复制最新译文", "Alt + 2"),
    ("ReservedSlot3", "预留槽位 3 · 老板键秒隐", "Alt + 3"),
    ("ReservedSlot4", "预留槽位 4 · 切换场景模式", "Alt + 4"),
    ("ReservedSlot5", "预留槽位 5 · 清空翻译墙", "Alt + 5"),
)

# 第一列「动作槽位」给用户看的中文短名（内部 action_id 只进 tooltip，英文长 ID 会截断且不可读）
ACTION_SLOT_NAMES: Dict[str, str] = {
    "DirectToWall": "划选静默上墙",
    "DoubleCtrlTranslate": "双击 Ctrl 翻译",
    "ScreenshotInPlace": "模块一 · 浸染",
    "ScreenshotWorkbench": "模块二 · 工作台",
    "ScreenshotWorkbenchAlias": "模块二 · 备用键",
    "FullScreenClickThrough": "模块三 · 穿透",
    "WakeWall": "唤起翻译墙",
    "ReservedSlot1": "预留槽位 1",
    "ReservedSlot2": "预留槽位 2",
    "ReservedSlot3": "预留槽位 3",
    "ReservedSlot4": "预留槽位 4",
    "ReservedSlot5": "预留槽位 5",
}

HOTKEY_SLOT_HINT = (
    "12 个槽位 = 2 个高频主键（静默上墙 / 双击 Ctrl）+ 5 个功能键（Alt+Q 浸染 · "
    "Alt+S 与 Alt+A 工作台 · Alt+Z 穿透 · Alt+W 唤墙）+ 5 个 Ctrl+K 预留槽位（框选上墙 / 复制最新 / "
    "老板键 / 切换模式 / 清空翻译墙）。"
)

HOTKEY_EDIT_NOTE = (
    "点击每行「修改」即可录制新键弦：支持 Ctrl / Alt / Shift + 1~3 键与双击 Ctrl；"
    "录制期间程序会临时挂起全局热键（避免吞键与误触发），保存后免重启立即生效。"
)

HOTKEY_PROTECTED_NOTE = (
    "保护规则：Ctrl+C / V / X / Z / A / S 系统键不可单独占用（可组多键弦）；"
    "与其他程序冲突的键弦由 Windows 拒绝，改绑后自动回退低级钩子兑底。"
)

FISSION_RULES: Tuple[str, ...] = (
    "• 邀请码仅【已充值 VIP】有效，免费号邀请码直接拦截（防女巫）",
    "• 新客填写有效邀请码：新客立得 +2 天（每台机器码终身限 1 次），邀请人即时 +3 天",
    "• 受邀新客完成首次真实充值后，邀请人再额外 +15 天",
    "• 30 天内补差价无损升档：月卡补 15U 升季卡 · 补 35U 升半年卡 · 补 65U 升年卡",
)

TIER_ORDER: Tuple[str, ...] = (
    "month_30d",
    "quarter_90d",
    "half_year_180d",
    "year_365d",
    "lifetime_100y",
)

_THEME_DESCS: Dict[str, str] = {
    "dark": "洋葱 Tor 风格 · 深炭紫底",
    "light": "原型默认 · 白卡浅灰蓝",
}


# 无 PySide6 环境的导入安全基类：仅记录构造参数，绝不触碰任何 Qt 能力
if not HAS_PYSIDE6:
    class _HeadlessWindowBase:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._headless_init_args = (args, kwargs)


class QComboBoxProxy:
    """data 绑定的下拉框安全代理（无头环境为哑实现）"""

    def __init__(self) -> None:
        if HAS_PYSIDE6:
            from PySide6.QtWidgets import QComboBox

            self.combo: Any = QComboBox()
        else:
            self.combo = None

    def add_item(self, label: str, data: str) -> None:
        if self.combo is not None:
            self.combo.addItem(label, data)

    def current_data(self) -> str:
        if self.combo is not None:
            return str(self.combo.currentData() or "")
        return ""


# --------------------------------------------------------------------------- #
# 上游配置项校验器（失焦即验用）
# 返回 None = 通过；返回字符串 = 错误原因（供 ValidatedLineEdit 显示红框 + 摇头）
# --------------------------------------------------------------------------- #
import re as _re_for_validate


def _validate_api_key(raw: str):
    """API Key 软校验：允许留空（走免 Key 通道）；非空时校验长度与字符集。"""
    v = (raw or "").strip()
    if not v:
        return None
    if len(v) < 16:
        return "密钥过短，至少 16 位"
    if len(v) > 256:
        return "密钥过长，请检查是否粘贴多余内容"
    if _re_for_validate.search(r"\s", v):
        return "密钥不能包含空格"
    return None


def _validate_url(raw: str):
    """端点 URL 校验：允许留空（用官方默认）；非空时必须是 http(s) + 含域名。"""
    v = (raw or "").strip()
    if not v:
        return None
    if not _re_for_validate.match(r"^https?://", v, _re_for_validate.I):
        return "需以 http:// 或 https:// 开头"
    host = v.split("://", 1)[-1].split("/", 1)[0]
    if not host or "." not in host:
        return "缺少有效域名"
    if " " in v:
        return "地址不能包含空格"
    return None


def _validate_model(raw: str):
    """模型名校验：允许留空（用引擎默认）；非空时禁止空格、长度 1–64。"""
    v = (raw or "").strip()
    if not v:
        return None
    if len(v) > 64:
        return "模型名过长，最多 64 字符"
    if _re_for_validate.search(r"\s", v):
        return "模型名不能包含空格"
    return None


_SettingsBase = QWidget if HAS_PYSIDE6 else _HeadlessWindowBase



# 规范原子组件（触控热区 / 表单校验）：模块被误删导致设置中心启动即崩，此处恢复
try:
    from ui.atoms import (
        FieldSpec,
        Formatters,
        ValidatedLineEdit,
        wrap_touch,
    )
except Exception:
    FieldSpec = None            # type: ignore[assignment]
    Formatters = None           # type: ignore[assignment]
    ValidatedLineEdit = None    # type: ignore[assignment]
    wrap_touch = None           # type: ignore[assignment]

class SettingsWindow(_SettingsBase):
    """独立设置中心窗口：只渲染与外发回调，不做任何业务（持久化/启动模块全部由主窗承担）"""

    def __init__(
        self,
        theme: Dict[str, str],
        on_set_theme: Optional[Callable[[str], None]] = None,
        on_set_reduce_motion: Optional[Callable[[bool], None]] = None,
        on_open_dir: Optional[Callable[[], None]] = None,
        on_change_dir: Optional[Callable[[], None]] = None,
        on_module: Optional[Callable[[str], None]] = None,
        *,
        reduce_motion: bool = False,
        screenshot_dir: str = "",
        hotkeys: Optional[Dict[str, Dict[str, Any]]] = None,
        hwid: str = "",
        invite_code: str = "",
        on_quick_changed: Optional[Callable[[], None]] = None,
        on_bg_changed: Optional[Callable[[], None]] = None,
        on_redeem_txid: Optional[Callable[[str, str], Tuple[bool, str]]] = None,
        on_create_payment_intent: Optional[Callable[[str], Tuple[bool, str, str]]] = None,
        on_activate_key: Optional[Callable[[str], Tuple[bool, str]]] = None,
        on_apply_invite: Optional[Callable[[str], Tuple[bool, str]]] = None,
        on_refresh_status: Optional[Callable[[], Dict[str, Any]]] = None,
        on_rebind_hotkey: Optional[Callable[[str, str, List[str]], Tuple[bool, str]]] = None,
        on_hotkey_recording: Optional[Callable[[bool], None]] = None,
        is_paid_vip: bool = False,
        config: Optional[Any] = None,
        parent: Optional[Any] = None,
    ) -> None:
        super().__init__(parent)
        # ---------- 纯数据成员（无头/图形两态共用） ----------
        self._theme: Dict[str, str] = dict(theme or get_theme(""))
        self._cb_set_theme = on_set_theme
        self._cb_set_reduce_motion = on_set_reduce_motion
        self._cb_open_dir = on_open_dir
        self._cb_change_dir = on_change_dir
        self._cb_module = on_module
        self._cb_quick_changed = on_quick_changed
        self._cb_bg_changed = on_bg_changed
        self._cb_redeem_txid = on_redeem_txid
        self._cb_create_payment_intent = on_create_payment_intent
        self._cb_activate_key = on_activate_key
        self._cb_apply_invite = on_apply_invite
        self._cb_refresh_status = on_refresh_status
        self._cb_rebind_hotkey = on_rebind_hotkey
        self._cb_hotkey_recording = on_hotkey_recording
        self._is_paid_vip = bool(is_paid_vip)
        self._config = config
        self._reduce_motion = bool(reduce_motion)
        self._screenshot_dir = str(screenshot_dir or "")
        self._hotkeys: Dict[str, Dict[str, Any]] = dict(hotkeys or {})
        self._hwid = str(hwid or "")
        self._invite_code = str(invite_code or "")
        self._drag_pos: Optional[QPoint] = None
        self._fade_done = False
        # ---------- GUI 成员占位（native 构建时赋值） ----------
        self._btn_close: Any = None
        self._nav_buttons: List[Any] = []
        self._nav_group: Any = None
        self._stack: Any = None
        self._theme_buttons: List[Any] = []
        self._rm_check: Any = None
        self._hotkey_table: Any = None
        self._dir_label: Any = None
        self._lbl_hwid_val: Any = None
        self._lbl_invite_val: Any = None
        self._lbl_vip_badge: Any = None
        self._lbl_recharge_status: Any = None
        self._lbl_payment_wallet: Any = None
        self._btn_copy_payment_wallet: Any = None
        self._payment_wallet: str = ""
        # Keep background QR/commerce tasks alive until their Qt signals return.
        # These are initialized even before the native UI is built.
        self._commerce_tasks: Dict[str, Any] = {}
        self._commerce_task_state: Dict[str, Any] = {}
        self._inp_txid: Any = None
        self._inp_key: Any = None
        self._inp_invite: Any = None
        self._combo_tier: Any = None
        if not HAS_PYSIDE6:
            return None
        self._build_window()

    # ============================ 对外公共方法 ============================
    def apply_theme(self, theme: Dict[str, str]) -> None:
        """主窗切换主题后调用：整窗按新令牌重建 QSS 并重绘"""
        self._theme = dict(theme or {})
        if not HAS_PYSIDE6:
            return None
        self.setStyleSheet(self._build_qss())
        self.update()

    def set_hotkeys(self, hotkeys: Dict[str, Dict[str, Any]]) -> None:
        """刷新只读键弦表格（主窗保存 app_settings.json 后调用）"""
        self._hotkeys = dict(hotkeys or {})
        self._reload_hotkeys_table()

    def set_screenshot_dir(self, path: str) -> None:
        """刷新截图记录目录显示（主窗完成更改与持久化后调用）"""
        self._screenshot_dir = str(path or "")
        self._sync_dir_label()

    def show_category(self, cid: str) -> None:
        """定位到指定分类页（供主窗从充值按钮等入口直达）"""
        for idx, (cat_id, _label) in enumerate(CATEGORY_DEFS):
            if cat_id == cid and self._stack is not None:
                self._switch_category(idx)
                return None
        return None

    # ============================ 事件：拖动 / 圆角 / 淡入 / Esc ============================
    def paintEvent(self, event: Any) -> None:
        if not HAS_PYSIDE6:
            return None
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(
            QRectF(0.5, 0.5, float(self.width()) - 1.0, float(self.height()) - 1.0),
            float(CORNER_RADIUS),
            float(CORNER_RADIUS),
        )
        painter.fillPath(path, QColor(self._c("window_bg")))
        painter.setPen(QColor(self._c("panel_border")))
        painter.drawPath(path)

    def showEvent(self, event: Any) -> None:
        if HAS_PYSIDE6:
            if not self._fade_done and HAS_MOTION:
                self._fade_done = True
                fade_in(self, ms=ANIM_ENTER_MS)
            super().showEvent(event)
        return None

    def mousePressEvent(self, event: Any) -> None:
        if HAS_PYSIDE6 and event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self._in_title_drag_zone(pos):
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return None
        if HAS_PYSIDE6:
            super().mousePressEvent(event)
        return None

    def mouseMoveEvent(self, event: Any) -> None:
        if HAS_PYSIDE6 and self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return None
        if HAS_PYSIDE6:
            super().mouseMoveEvent(event)
        return None

    def mouseReleaseEvent(self, event: Any) -> None:
        self._drag_pos = None
        if HAS_PYSIDE6:
            super().mouseReleaseEvent(event)
        return None

    def keyPressEvent(self, event: Any) -> None:
        if HAS_PYSIDE6 and event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return None
        if HAS_PYSIDE6:
            super().keyPressEvent(event)
        return None

    def _in_title_drag_zone(self, pos: QPoint) -> bool:
        """光标下控件属于顶栏（且不是关闭按钮）即可拖动"""
        widget = self.childAt(pos)
        while widget is not None and widget is not self:
            if widget is self._btn_close:
                return False
            if widget.objectName() == "titleBar":
                return True
            widget = widget.parentWidget()
        return False

    # ============================ 窗口骨架 ============================
    def _build_window(self) -> None:
        self.setObjectName("settingsWindow")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(WINDOW_W, WINDOW_H)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._make_title_bar())
        root.addWidget(self._make_body(), 1)
        self._switch_category(0)
        self.setStyleSheet(self._build_qss())

    def _make_title_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("titleBar")
        bar.setFixedHeight(TITLEBAR_H)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 8, 0)
        lay.setSpacing(8)
        title = QLabel("⚙️  设置中心")
        title.setObjectName("titleLabel")
        lay.addWidget(title)
        subtitle = QLabel(APP_TITLE_FULL)
        subtitle.setObjectName("subtitleLabel")
        lay.addWidget(subtitle)
        lay.addStretch(1)
        self._btn_close = QPushButton("✕")
        self._btn_close.setObjectName("closeBtn")
        # 触控热区：视觉 34x28，命中区强制 44x44
        self._btn_close.setFixedSize(34, 28)
        self._btn_close.setMinimumHeight(44)
        self._btn_close.setMinimumWidth(44)
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.setToolTip("关闭（Esc）")
        self._btn_close.clicked.connect(self._on_close_clicked)
        lay.addWidget(self._btn_close)
        return bar

    def _make_body(self) -> QWidget:
        body = QWidget()
        lay = QHBoxLayout(body)
        lay.setContentsMargins(12, 8, 12, 12)
        lay.setSpacing(8)
        nav = self._make_nav()
        stack = self._make_stack()
        # Theme v3：仅给两个大面板挂柔和投影（数量级 2，无性能风险）
        if HAS_MATERIAL:
            is_dark = bool(self._theme.get("is_dark"))
            M.apply_soft_shadow(nav, blur=24, dy=8, alpha=0.04, dark=is_dark)
            M.apply_soft_shadow(stack, blur=24, dy=8, alpha=0.04, dark=is_dark)
        lay.addWidget(nav)
        lay.addWidget(stack, 1)
        return body

    def _make_nav(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("navPanel")
        panel.setFixedWidth(NAV_WIDTH)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(4)
        self._nav_group = QButtonGroup(panel)
        self._nav_group.setExclusive(True)
        self._nav_buttons = []
        for idx, (_cid, label) in enumerate(CATEGORY_DEFS):
            btn = QPushButton(label)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self._switch_category(i))
            self._nav_group.addButton(btn, idx)
            lay.addWidget(btn)
            self._nav_buttons.append(btn)
        lay.addStretch(1)
        version = QLabel(f"Cryptic {APP_VERSION}")
        version.setObjectName("hintText")
        version.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(version)
        return panel

    def _make_stack(self) -> QStackedWidget:
        self._stack = QStackedWidget()
        for page in (
            self._page_appearance(),
            self._page_translation(),
            self._page_hotkeys(),
            self._page_modules(),
            self._page_quick(),
            self._page_pricing(),
            self._page_about(),
        ):
            self._stack.addWidget(self._wrap_scroll(page))
        return self._stack

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("pageScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def _switch_category(self, idx: int) -> None:
        if self._stack is not None and 0 <= idx < self._stack.count():
            self._stack.setCurrentIndex(idx)
        if self._nav_group is not None:
            btn = self._nav_group.button(idx)
            if btn is not None:
                btn.setChecked(True)

    # ============================ 页面一：外观 ============================
    def _page_appearance(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("🎨  外观"))
        lay.addWidget(self._header_label("主题皮肤 · 点击即切换，主窗口与本窗口同步换肤"))

        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        current = str(self._theme.get("name", "dark"))
        self._theme_buttons = []
        for name, icon, label in (
            ("dark", "🌙", "晚上暗紫"),
            ("light", "☀️", "白天浅色"),
        ):
            theme_meta = get_theme(name)
            desc = _THEME_DESCS.get(name, "")
            text = f"{icon}  {label}\n{desc}\n主色 {theme_meta.get('primary', '')}"
            btn = QPushButton(text)
            btn.setObjectName("themeBtn")
            btn.setProperty("themeName", name)
            btn.setCheckable(True)
            btn.setFixedHeight(96)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setChecked(name == current)
            btn.clicked.connect(lambda _checked=False, n=name: self._on_theme_card_clicked(n))
            self._theme_buttons.append(btn)
            theme_row.addWidget(btn)
        lay.addLayout(theme_row)

        lay.addSpacing(4)
        lay.addWidget(self._section_label("✨  动效"))
        self._rm_check = QCheckBox("减少动效（前庭安全 · 低配设备推荐）")
        self._rm_check.setChecked(self._reduce_motion)
        self._rm_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rm_check.toggled.connect(self._on_reduce_motion_toggled)
        lay.addWidget(self._rm_check)
        lay.addWidget(self._hint_label("勾选后全部位移动画降级为淡切/直切（motion.py 全局尊重该开关）。"))

        lay.addSpacing(4)
        lay.addWidget(self._section_label("📁  截图记录目录"))
        dir_card = QFrame()
        dir_card.setObjectName("noteCard")
        dir_lay = QVBoxLayout(dir_card)
        dir_lay.setContentsMargins(12, 8, 12, 8)
        dir_lay.setSpacing(8)
        self._dir_label = QLabel("")
        self._dir_label.setObjectName("valueText")
        dir_lay.addWidget(self._dir_label)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        open_btn = QPushButton("打开")
        open_btn.setObjectName("ghostBtn")
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.clicked.connect(lambda: self._fire(self._cb_open_dir))
        btn_row.addWidget(open_btn)
        change_btn = QPushButton("更改…")
        change_btn.setObjectName("primaryBtn")
        change_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        change_btn.clicked.connect(lambda: self._fire(self._cb_change_dir))
        btn_row.addWidget(change_btn)
        dir_lay.addLayout(btn_row)
        lay.addWidget(dir_card)

        lay.addStretch(1)
        self._sync_dir_label()
        return page

    def _on_theme_card_clicked(self, name: str) -> None:
        for btn in self._theme_buttons:
            btn.setChecked(str(btn.property("themeName")) == name)
        self.apply_theme(get_theme(name))
        self._fire(self._cb_set_theme, name)

    def _on_reduce_motion_toggled(self, checked: bool) -> None:
        self._reduce_motion = bool(checked)
        self._fire(self._cb_set_reduce_motion, bool(checked))

    def _sync_dir_label(self) -> None:
        if self._dir_label is None:
            return None
        text = self._screenshot_dir or "默认位置（跟随程序 data 目录）"
        metrics = QFontMetrics(self._dir_label.font())
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, 300)
        self._dir_label.setText(elided)
        self._dir_label.setToolTip(text)
        return None

    # ============================ 页面二：翻译源与大模型 ============================
    def _page_translation(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("🌐  翻译引擎与大模型源"))
        lay.addWidget(self._header_label("支持免 Key 高速直连及 DeepSeek / 硅基流动 / OpenAI 自定义 API Key"))

        # 说明卡片
        intro = QFrame()
        intro.setObjectName("noteCard")
        in_lay = QVBoxLayout(intro)
        in_lay.setContentsMargins(12, 8, 12, 8)
        in_lay.setSpacing(4)
        in_lay.addWidget(self._note_label("⚡ 默认推荐【Google GTX 高速直连】：零配置免 Key，常规句子秒级返回准确译文。"))
        in_lay.addWidget(self._note_label("🤖 若需高专业度、游戏黑话或深度润色，可在此配置大模型专属 API Key 与端点。"))
        lay.addWidget(intro)

        # 卡片 1：引擎选择
        card_eng = QFrame()
        card_eng.setObjectName("card")
        c1_lay = QVBoxLayout(card_eng)
        c1_lay.setContentsMargins(16, 12, 16, 12)
        c1_lay.setSpacing(8)
        c1_lay.addWidget(self._card_title_label("【翻译引擎模式】"))

        self._combo_trans_engine = QComboBox()
        self._combo_trans_engine.addItem("⚡ Google GTX 高速直连 (免 Key 极速通道 · 默认推荐)", "google_gtx")
        self._combo_trans_engine.addItem("🐳 DeepSeek 官方大模型 (需 API Key)", "deepseek")
        self._combo_trans_engine.addItem("⚡ SiliconFlow 硅基流动 (需 API Key)", "siliconflow")
        self._combo_trans_engine.addItem("🧠 OpenAI 官方通道 (需 API Key)", "openai")
        self._combo_trans_engine.addItem("🛠️ 自定义兼容接口 (OpenAI 协议 Base URL)", "custom_llm")

        cur_eng = "google_gtx"
        if self._config is not None:
            cur_eng = str(self._config.settings.get("translation_engine", "google_gtx"))
        idx = self._combo_trans_engine.findData(cur_eng)
        if idx >= 0:
            self._combo_trans_engine.setCurrentIndex(idx)
        self._combo_trans_engine.currentIndexChanged.connect(self._on_trans_engine_changed)
        c1_lay.addWidget(self._combo_trans_engine)
        lay.addWidget(card_eng)

        # 卡片 2：密钥与端点配置
        card_cfg = QFrame()
        card_cfg.setObjectName("card")
        c2_lay = QVBoxLayout(card_cfg)
        c2_lay.setContentsMargins(16, 12, 16, 12)
        c2_lay.setSpacing(8)
        c2_lay.addWidget(self._card_title_label("【大模型与自定义端点参数】"))

        c2_lay.addWidget(self._card_text("API 密钥 (API Key):"))
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        # 失焦即验：Key 只做长度与字符集软校验（空值放行，走免 Key 通道）
        self._inp_trans_key = self._make_validated(
            placeholder="留空则走免 Key 通道；输入 sk-xxxx 启用大模型",
            validator=_validate_api_key,
            required=False,
        )
        self._inp_trans_key.setEchoMode(QLineEdit.EchoMode.Password)
        if self._config is not None:
            try:
                self._inp_trans_key.setText(str(self._config.secret_store.get("custom_api_key", "")))
            except Exception:
                self._inp_trans_key.setText("")
        key_row.addWidget(self._inp_trans_key, 1)

        btn_eye = QPushButton("👁")
        btn_eye.setObjectName("ghostBtn")
        btn_eye.setFixedSize(36, 32)
        btn_eye.setToolTip("显示/隐藏密钥")
        btn_eye.clicked.connect(self._toggle_key_echo)
        # 触控热区放大到 44x44（视觉仍 36x32，规范「点击热区放大」）
        if wrap_touch is not None:
            key_row.addWidget(wrap_touch(btn_eye, theme=self._theme))
        else:
            key_row.addWidget(btn_eye)
        c2_lay.addLayout(key_row)

        c2_lay.addWidget(self._card_text("接口地址 (Base URL):"))
        # 失焦即验：URL 必须 http(s) 且含域名
        self._inp_trans_url = self._make_validated(
            placeholder="默认官方端点（如 https://api.deepseek.com/v1）",
            validator=_validate_url,
            required=False,
        )
        if self._config is not None:
            self._inp_trans_url.setText(str(self._config.settings.get("custom_base_url", "")))
        c2_lay.addWidget(self._inp_trans_url)

        c2_lay.addWidget(self._card_text("模型名称 (Model):"))
        # 失焦即验：模型名禁止空格，长度 1–64
        self._inp_trans_model = self._make_validated(
            placeholder="如 deepseek-chat / Qwen/Qwen2.5-7B-Instruct / gpt-4o-mini",
            validator=_validate_model,
            required=False,
        )
        if self._config is not None:
            self._inp_trans_model.setText(str(self._config.settings.get("custom_model", "")))
        c2_lay.addWidget(self._inp_trans_model)

        self._check_offline_mode = QCheckBox("断网离线保护（检测到无网络时自动使用本地离线词典）")
        is_off = False
        if self._config is not None:
            is_off = bool(self._config.settings.get("offline_mode", False))
        self._check_offline_mode.setChecked(is_off)
        c2_lay.addWidget(self._check_offline_mode)

        lay.addWidget(card_cfg)

        # 卡片 3：连通性测试与保存
        card_act = QFrame()
        card_act.setObjectName("card")
        c3_lay = QVBoxLayout(card_act)
        c3_lay.setContentsMargins(16, 12, 16, 12)
        c3_lay.setSpacing(8)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        btn_test = QPushButton("⚡ 一键连通性自测")
        btn_test.setObjectName("ghostBtn")
        btn_test.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_test.clicked.connect(self._on_click_test_trans)
        act_row.addWidget(btn_test)

        btn_save = QPushButton("💾 保存翻译配置")
        btn_save.setObjectName("primaryBtn")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self._on_click_save_trans)
        act_row.addWidget(btn_save)
        c3_lay.addLayout(act_row)

        self._lbl_trans_status = QLabel("")
        self._lbl_trans_status.setVisible(False)
        self._lbl_trans_status.setWordWrap(True)
        c3_lay.addWidget(self._lbl_trans_status)

        lay.addWidget(card_act)
        lay.addStretch(1)
        return page

    def _make_validated(self, placeholder: str, validator, required: bool = False):
        """构造失焦即验输入框（原子组件）；原子层缺失时降级为普通 QLineEdit。

        《软件通用要求 · 智能表单校验》：必须在失焦瞬间校验，
        失败时红框 + 水平弹性摇头，禁止等点"提交"才报错。
        """
        if ValidatedLineEdit is None or FieldSpec is None:
            box = QLineEdit()
            box.setPlaceholderText(placeholder)
            box.setMinimumHeight(44)   # 触控热区 44px
            return box
        spec = FieldSpec(
            name=placeholder[:12],
            placeholder=placeholder,
            formatter=Formatters.none,
            validator=validator,
            required=required,
        )
        return ValidatedLineEdit(spec=spec, theme=self._theme, parent=self)

    def _toggle_key_echo(self) -> None:
        if self._inp_trans_key is None:
            return
        if self._inp_trans_key.echoMode() == QLineEdit.EchoMode.Password:
            self._inp_trans_key.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self._inp_trans_key.setEchoMode(QLineEdit.EchoMode.Password)

    def _on_trans_engine_changed(self, idx: int) -> None:
        if self._combo_trans_engine is None:
            return
        provider = str(self._combo_trans_engine.currentData() or "google_gtx")
        if provider == "deepseek":
            if not self._inp_trans_url.text().strip():
                self._inp_trans_url.setText("https://api.deepseek.com/v1")
            if not self._inp_trans_model.text().strip():
                self._inp_trans_model.setText("deepseek-chat")
        elif provider == "siliconflow":
            if not self._inp_trans_url.text().strip():
                self._inp_trans_url.setText("https://api.siliconflow.cn/v1")
            if not self._inp_trans_model.text().strip():
                self._inp_trans_model.setText("Qwen/Qwen2.5-7B-Instruct")
        elif provider == "openai":
            if not self._inp_trans_url.text().strip():
                self._inp_trans_url.setText("https://api.openai.com/v1")
            if not self._inp_trans_model.text().strip():
                self._inp_trans_model.setText("gpt-4o-mini")

    def _show_trans_status(self, success: bool, message: str) -> None:
        if self._lbl_trans_status is None:
            return
        self._lbl_trans_status.setVisible(True)
        color = "#10B981" if success else "#EF4444"
        self._lbl_trans_status.setStyleSheet(
            f"padding: 8px 12px; border-radius: 8px; font-weight: 600; "
            f"background: {'rgba(16, 185, 129, 0.12)' if success else 'rgba(239, 68, 68, 0.12)'}; color: {color};"
        )
        self._lbl_trans_status.setText(message)

    def _validate_trans_inputs(self) -> Tuple[bool, str]:
        for field in (self._inp_trans_key, self._inp_trans_url, self._inp_trans_model):
            if field is not None and hasattr(field, "validate_now"):
                if not field.validate_now(shake=True):
                    return False, str(getattr(field, "error", "") or "表单参数格式有误，请修正标红项")
        return True, ""

    def _on_click_test_trans(self) -> None:
        v_ok, v_err = self._validate_trans_inputs()
        if not v_ok:
            self._show_trans_status(False, f"❌ 参数校验未通过：{v_err}")
            return
        provider = str(self._combo_trans_engine.currentData() or "google_gtx") if self._combo_trans_engine else "google_gtx"
        key = self._inp_trans_key.text().strip() if self._inp_trans_key else ""
        url = self._inp_trans_url.text().strip() if self._inp_trans_url else ""
        model = self._inp_trans_model.text().strip() if self._inp_trans_model else ""
        self._show_trans_status(True, "⏳ 正在发起翻译端点连通性测试...")
        if HAS_PYSIDE6:
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()

        from core.translator_engine import TranslatorEngine
        res = TranslatorEngine.test_engine_connectivity(provider, key, url, model)
        if res.get("ok"):
            self._show_trans_status(True, f"✅ {res.get('msg')} | 示例: '{res.get('sample')}'")
        else:
            self._show_trans_status(False, f"❌ 测试失败: {res.get('msg')}")

    def _on_click_save_trans(self) -> None:
        if self._config is None:
            self._show_trans_status(False, "配置管理器未连接")
            return
        v_ok, v_err = self._validate_trans_inputs()
        if not v_ok:
            self._show_trans_status(False, f"❌ 无法保存：{v_err}")
            return
        provider = str(self._combo_trans_engine.currentData() or "google_gtx") if self._combo_trans_engine else "google_gtx"
        key = self._inp_trans_key.text().strip() if self._inp_trans_key else ""
        url = self._inp_trans_url.text().strip() if self._inp_trans_url else ""
        model = self._inp_trans_model.text().strip() if self._inp_trans_model else ""
        offline = bool(self._check_offline_mode.isChecked()) if self._check_offline_mode else False

        try:
            self._config.secret_store.set("custom_api_key", key)
            self._config.settings.pop("custom_api_key", None)
            self._config.settings["translation_engine"] = provider
            self._config.settings["custom_base_url"] = url
            self._config.settings["custom_model"] = model
            self._config.settings["offline_mode"] = offline
            self._config.save_settings()
            self._config.clear_legacy_api_key_conflicts()
            self._show_trans_status(True, "✅ 翻译引擎配置已保存；API Key 已存入系统安全凭据存储。")
        except Exception as exc:
            self._show_trans_status(False, f"❌ 安全保存 API Key 失败：{type(exc).__name__}: {exc}")

    # ============================ 页面三：快捷键 ============================
    def _page_hotkeys(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("⌨️  快捷键"))
        lay.addWidget(self._header_label("全局动作键弦一览（点「修改」录制新键弦，免重启生效）"))

        table = QTableWidget(0, 4)
        table.setObjectName("hotkeyTable")
        table.setHorizontalHeaderLabels(["动作槽位", "功能", "当前键弦", "操作"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        table.setAlternatingRowColors(True)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        table.setColumnWidth(0, 148)
        table.setColumnWidth(1, 168)
        table.setColumnWidth(2, 104)
        table.setMinimumHeight(336)
        self._hotkey_table = table
        self._reload_hotkeys_table()
        lay.addWidget(table)

        self._lbl_hotkey_status = QLabel("")
        self._lbl_hotkey_status.setObjectName("hotkeyStatus")
        self._lbl_hotkey_status.setWordWrap(True)
        self._lbl_hotkey_status.setVisible(False)
        lay.addWidget(self._lbl_hotkey_status)

        note = QFrame()
        note.setObjectName("noteCard")
        note_lay = QVBoxLayout(note)
        note_lay.setContentsMargins(12, 8, 12, 8)
        note_lay.setSpacing(4)
        note_lay.addWidget(self._note_label(HOTKEY_EDIT_NOTE))
        note_lay.addWidget(self._note_label(HOTKEY_PROTECTED_NOTE))
        lay.addWidget(note)

        lay.addWidget(self._hint_label(HOTKEY_SLOT_HINT))
        lay.addStretch(1)
        return page

    def _reload_hotkeys_table(self) -> None:
        if self._hotkey_table is None:
            return None
        rows: List[Tuple[str, str, str]] = []
        known_ids = {action_id for action_id, _cn, _chord in ACTION_META}
        for action_id, cn, default_chord in ACTION_META:
            info = self._hotkeys.get(action_id)
            rows.append((action_id, cn, self._format_chord(info, default_chord)))
        for action_id, info in self._hotkeys.items():
            if action_id in known_ids:
                continue
            cn = str(info.get("desc", "") or action_id)
            rows.append((action_id, cn, self._format_chord(info, "未设置")))
        table = self._hotkey_table
        table.setRowCount(len(rows))
        for r, (action_id, cn, chord) in enumerate(rows):
            slot_label = ACTION_SLOT_NAMES.get(action_id, action_id)
            for col, text in enumerate((slot_label, cn, chord)):
                item = QTableWidgetItem(text)
                item.setToolTip(action_id if col == 0 else text)
                table.setItem(r, col, item)
            edit_btn = QPushButton("修改")
            edit_btn.setObjectName("ghostBtn")
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setToolTip(f"录制新的键弦替换「{cn}」当前键弦")
            edit_btn.clicked.connect(lambda _checked=False, aid=action_id, cn=cn: self._on_edit_hotkey(aid, cn))
            table.setCellWidget(r, 3, edit_btn)
        return None

    def _on_edit_hotkey(self, action_id: str, action_label: str) -> None:
        """打开录制对话框：录制期间挂起原生热键（防吞键/误触发），确认后经回调校验并持久化"""
        try:
            from ui.chord_recorder import ChordRecorderDialog
        except Exception as exc:
            self._show_hotkey_status(False, f"录制组件加载失败：{type(exc).__name__}: {exc}")
            return
        info = self._hotkeys.get(action_id) or {}
        if callable(self._cb_hotkey_recording):
            try:
                self._cb_hotkey_recording(True)
            except Exception:
                pass
        try:
            dlg = ChordRecorderDialog(
                self._theme,
                action_label,
                current_modifier=str(info.get("modifier", "") or ""),
                current_keys=[str(k) for k in (info.get("keys") or [])],
                parent=self,
            )
            chosen = dlg.exec() == ChordRecorderDialog.DialogCode.Accepted
            chord = dlg.result_chord() if chosen else None
        finally:
            if callable(self._cb_hotkey_recording):
                try:
                    self._cb_hotkey_recording(False)
                except Exception:
                    pass
        if not chord:
            return
        modifier, keys = chord
        ok, msg = False, "改绑回调未注入"
        if callable(self._cb_rebind_hotkey):
            ok, msg = self._cb_rebind_hotkey(action_id, modifier, keys) or (False, "改绑回调返回异常")
        if ok and self._config is not None:
            # 与主窗共享同一 config 实例：绑定成功后立即同步本窗表格
            self.set_hotkeys(dict(self._config.settings.get("hotkeys", {}) or {}))
        self._show_hotkey_status(bool(ok), msg)

    def _show_hotkey_status(self, ok: bool, msg: str) -> None:
        lbl = getattr(self, "_lbl_hotkey_status", None)
        if lbl is None or not msg:
            return
        color = "#10B981" if ok else "#EF4444"
        bg = "rgba(16, 185, 129, 0.12)" if ok else "rgba(239, 68, 68, 0.12)"
        lbl.setStyleSheet(
            f"padding: 7px 12px; border-radius: 8px; font-weight: 600; font-size: 12px; "
            f"background: {bg}; color: {color};"
        )
        lbl.setText(("✅ " if ok else "❌ ") + msg)
        lbl.setVisible(True)

    @staticmethod
    def _format_chord(info: Optional[Dict[str, Any]], fallback: str) -> str:
        if not info:
            return fallback
        modifier = str(info.get("modifier", "") or "").strip()
        keys = [str(k).strip() for k in (info.get("keys") or []) if str(k).strip()]
        parts = ([modifier] if modifier else []) + keys
        return " + ".join(parts) if parts else fallback

    # ============================ 页面三：截图模块 ============================
    def _page_modules(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("🖼️  截图模块"))
        lay.addWidget(self._header_label("三大截图模块 · 点击「启动」立即开始（也可用全局键弦触发）"))

        for module in MODULE_DEFS:
            card = QFrame()
            card.setObjectName("card")
            card_lay = QHBoxLayout(card)
            card_lay.setContentsMargins(16, 12, 16, 12)
            card_lay.setSpacing(12)
            text_col = QVBoxLayout()
            text_col.setSpacing(4)
            title = QLabel(f"{module['icon']}  {module['name']}　·　{module['chord']}")
            title.setObjectName("cardTitle")
            text_col.addWidget(title)
            desc = QLabel(module["desc"])
            desc.setObjectName("cardText")
            desc.setWordWrap(True)
            text_col.addWidget(desc)
            card_lay.addLayout(text_col, 1)
            launch = QPushButton("启动")
            launch.setObjectName("primaryBtn")
            launch.setCursor(Qt.CursorShape.PointingHandCursor)
            launch.clicked.connect(lambda _checked=False, mid=str(module["id"]): self._fire(self._cb_module, mid))
            card_lay.addWidget(launch, 0, Qt.AlignmentFlag.AlignTop)
            lay.addWidget(card)

        # OCR 运行组件状态（V1.2.4）：截图翻译的前提，缺组件在这里一眼能看到，
        # 而不是等用户框选完才提示「识别不到文字」。
        try:
            from core.ocr_engine import ocr_components_present
            ready, note = ocr_components_present()
        except Exception as exc:
            ready, note = False, f"OCR 状态检查失败：{type(exc).__name__}"
        status = QLabel(("✅ " if ready else "⚠️ ") + note)
        status.setObjectName("ocrStatus")
        status.setWordWrap(True)
        status.setStyleSheet(
            f"color: {self._theme.get('semantic_success' if ready else 'semantic_warning', '#FF9F0A')};"
            f" font-size: 12px; font-weight: 600; background: transparent; border: none;"
        )
        lay.addWidget(status)

        lay.addWidget(self._hint_label("三个模块互不阻塞：浸染归档翻译墙、工作台物理隔离、穿透阅后即焚。"))
        lay.addStretch(1)
        return page

    # ============================ 页面四：快捷选择管理 ============================
    def _page_quick(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("🧩  快捷选择"))
        lay.addWidget(self._header_label("左侧边栏的快捷翻译选择：官方语言 / 内置模式 / 自定义个性翻译"))

        qs = {}
        if self._config is not None:
            qs = self._config.settings.get("quick_select", {}) or {}

        # —— 官方语言（国旗）——
        lay.addWidget(self._card_title_label("🌍 官方语言（勾选=出现在左侧边栏）"))
        official_row = QWidget()
        # 网格 3 列换行：单行 QHBoxLayout 塞 5 个 chip 会超出页宽被右缘截断（Round 20 修复）
        off_lay = QGridLayout(official_row)
        off_lay.setContentsMargins(0, 0, 0, 0)
        off_lay.setHorizontalSpacing(10)
        off_lay.setVerticalSpacing(6)
        off_state = qs.get("official", {}) or {}
        for idx, (code, meta) in enumerate(OFFICIAL_LANGS.items()):
            cb = QCheckBox(f"{meta.get('flag', '🌐')} {meta.get('label', code)}")
            cb.setChecked(bool(off_state.get(code, False)))
            cb.toggled.connect(lambda on, c=code: self._quick_set_official(c, on))
            off_lay.addWidget(cb, idx // 3, idx % 3)
        off_lay.setColumnStretch(3, 1)
        lay.addWidget(official_row)

        # —— 内置翻译模式（不可改名，仅开关）——
        lay.addWidget(self._card_title_label("🧠 内置翻译模式（只可开关，不可改名）"))
        builtin_row = QWidget()
        b_lay = QGridLayout(builtin_row)
        b_lay.setContentsMargins(0, 0, 0, 0)
        b_lay.setHorizontalSpacing(10)
        b_lay.setVerticalSpacing(6)
        b_state = qs.get("builtin", {}) or {}
        for idx, mode in enumerate(PERSONA_MODES):
            cb = QCheckBox(f"{PERSONA_ICONS.get(mode, '💬')} {mode}")
            cb.setChecked(bool(b_state.get(mode, True)))
            cb.toggled.connect(lambda on, m=mode: self._quick_set_builtin(m, on))
            b_lay.addWidget(cb, idx // 3, idx % 3)
        b_lay.setColumnStretch(3, 1)
        lay.addWidget(builtin_row)

        # —— 自定义个性翻译 ——
        lay.addWidget(self._card_title_label("✨ 自定义个性翻译（最多 4 字名 + 目标语言 + 图标）"))
        self._custom_list_host = QVBoxLayout()
        self._custom_list_host.setSpacing(4)
        lay.addLayout(self._custom_list_host)
        add_row = QHBoxLayout()
        self._inp_custom_name = QLineEdit()
        self._inp_custom_name.setMaxLength(4)
        self._inp_custom_name.setPlaceholderText("名字（≤4字，如：打工好累）")
        self._inp_custom_name.setFixedWidth(170)
        self._combo_custom_lang = QComboBoxProxy()
        for code, meta in OFFICIAL_LANGS.items():
            self._combo_custom_lang.add_item(f"{meta.get('flag', '')} {meta.get('label', code)}（{code}）", code)
        add_row.addWidget(self._inp_custom_name)
        add_row.addWidget(self._combo_custom_lang.combo)
        btn_add = QPushButton("＋ 新增个性翻译")
        btn_add.setObjectName("primaryBtn")
        btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add.clicked.connect(self._quick_add_custom)
        add_row.addWidget(btn_add)
        add_row.addStretch(1)
        lay.addLayout(add_row)
        self._rebuild_custom_rows()

        # —— 背景图 ——
        lay.addWidget(self._card_title_label("🖼 翻译墙背景（可自定义图片）"))
        bg_row = QHBoxLayout()
        bg_path = ""
        if self._config is not None:
            bg_path = str(self._config.settings.get("custom_bg", "") or "")
        self._lbl_bg_path = QLabel(bg_path or "未设置（使用主题默认背景）")
        self._lbl_bg_path.setObjectName("hintText")
        btn_bg_pick = QPushButton("选择背景图…")
        btn_bg_pick.setObjectName("ghostBtn")
        btn_bg_pick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_bg_pick.clicked.connect(self._pick_bg)
        btn_bg_clear = QPushButton("恢复默认")
        btn_bg_clear.setObjectName("ghostBtn")
        btn_bg_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_bg_clear.clicked.connect(self._clear_bg)
        bg_row.addWidget(self._lbl_bg_path, 1)
        bg_row.addWidget(btn_bg_pick)
        bg_row.addWidget(btn_bg_clear)
        lay.addLayout(bg_row)

        # —— 翻译墙容量（支持充值/邀请激活后免重启实时解锁）——
        lay.addWidget(self._card_title_label("🧱 翻译墙容量（本地保留条数）"))
        cap_row = QHBoxLayout()
        self._lbl_cap_hint = self._note_label(
            "可选保留条数：" if self._is_paid_vip else f"免费版固定 {WALL_MAX_FREE} 条 · 解锁 VIP 后可调"
        )
        cap_row.addWidget(self._lbl_cap_hint)
        current = 50
        if self._config is not None:
            try:
                current = int(self._config.settings.get("wall_max_cards", 50))
            except Exception:
                current = 50
        self._cap_group = QButtonGroup(self)
        self._cap_radios: List[Any] = []
        for i, v in enumerate(WALL_MAX_VIP_CHOICES):
            rb = QRadioButton(f"{v} 条")
            rb.setChecked(v == current)
            rb.setEnabled(bool(self._is_paid_vip))
            rb.toggled.connect(lambda on, val=v: self._set_wall_cap(val, on))
            self._cap_group.addButton(rb, i)
            self._cap_radios.append(rb)
            cap_row.addWidget(rb)
        cap_row.addStretch(1)
        lay.addLayout(cap_row)

        lay.addStretch(1)
        return page

    def _card_title_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("cardTitle")
        return lbl

    # ---- 快捷选择：持久化与联动 ----
    def _persist_quick(self) -> None:
        if self._config is not None:
            self._config.save_settings()
        if callable(self._cb_quick_changed):
            self._cb_quick_changed()

    def _quick_set_official(self, code: str, on: bool) -> None:
        if self._config is None:
            return
        qs = self._config.settings.setdefault("quick_select", {})
        qs.setdefault("official", {})[code] = bool(on)
        self._persist_quick()

    def _quick_set_builtin(self, mode: str, on: bool) -> None:
        if self._config is None:
            return
        qs = self._config.settings.setdefault("quick_select", {})
        qs.setdefault("builtin", {})[mode] = bool(on)
        self._persist_quick()

    def _quick_add_custom(self) -> None:
        if self._config is None:
            return
        name = self._inp_custom_name.text().strip()[:4]
        if not name:
            return
        qs = self._config.settings.setdefault("quick_select", {})
        customs = qs.setdefault("customs", [])
        import uuid

        customs.append({
            "id": f"c{uuid.uuid4().hex[:8]}",
            "name": name,
            "lang": self._combo_custom_lang.current_data(),
            "icon": "",
            "enabled": True,
        })
        self._inp_custom_name.clear()
        self._persist_quick()
        self._rebuild_custom_rows()

    def _quick_del_custom(self, cid: str) -> None:
        if self._config is None:
            return
        qs = self._config.settings.setdefault("quick_select", {})
        qs["customs"] = [c for c in (qs.get("customs", []) or []) if str(c.get("id")) != cid]
        self._persist_quick()
        self._rebuild_custom_rows()

    def _quick_pick_icon(self, cid: str) -> None:
        if self._config is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择个性翻译图标", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.ico)")
        if not path:
            return
        qs = self._config.settings.setdefault("quick_select", {})
        for c in qs.setdefault("customs", []):
            if str(c.get("id")) == cid:
                c["icon"] = path
        self._persist_quick()
        self._rebuild_custom_rows()

    def _rebuild_custom_rows(self) -> None:
        if self._config is None or not hasattr(self, "_custom_list_host"):
            return
        while self._custom_list_host.count():
            it = self._custom_list_host.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        qs = self._config.settings.get("quick_select", {}) or {}
        for c in (qs.get("customs", []) or []):
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(8)
            name = QLabel(f"✨ {str(c.get('name', ''))[:4]}（{str(c.get('lang', ''))}）")
            name.setObjectName("valueText")
            rl.addWidget(name)
            btn_icon = QPushButton("更换图标")
            btn_icon.setObjectName("ghostBtn")
            btn_icon.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_icon.clicked.connect(lambda _=False, cid=str(c.get("id")): self._quick_pick_icon(cid))
            rl.addWidget(btn_icon)
            btn_del = QPushButton("删除")
            btn_del.setObjectName("ghostBtn")
            btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_del.clicked.connect(lambda _=False, cid=str(c.get("id")): self._quick_del_custom(cid))
            rl.addWidget(btn_del)
            rl.addStretch(1)
            self._custom_list_host.addWidget(row)

    def _pick_bg(self) -> None:
        if self._config is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择翻译墙背景图", "", "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        self._config.settings["custom_bg"] = path
        self._config.save_settings()
        self._lbl_bg_path.setText(path)
        if callable(self._cb_bg_changed):
            self._cb_bg_changed()

    def _clear_bg(self) -> None:
        if self._config is None:
            return
        self._config.settings["custom_bg"] = ""
        self._config.save_settings()
        self._lbl_bg_path.setText("未设置（使用主题默认背景）")
        if callable(self._cb_bg_changed):
            self._cb_bg_changed()

    def _set_wall_cap(self, value: int, on: bool) -> None:
        if self._config is None or not on:
            return
        self._config.settings["wall_max_cards"] = int(value)
        self._config.save_settings()
        try:
            self._config.trim_wall_to_capacity()
        except Exception:
            pass

    # ============================ 页面五：充值激活 ============================
    def _page_pricing(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("💎  充值激活与会员中心"))
        lay.addWidget(self._header_label("链上自助核销 · 商业卡密激活 · 邀请码裂变三通道闭环"))

        # 1. 结果反馈区（高亮显示操作结果）
        self._lbl_recharge_status = QLabel("")
        self._lbl_recharge_status.setObjectName("cardText")
        self._lbl_recharge_status.setWordWrap(True)
        self._lbl_recharge_status.setVisible(False)
        lay.addWidget(self._lbl_recharge_status)

        # 2. 本机身份卡（置顶展示）
        lay.addWidget(self._make_identity_card())

        # 3. 三通道充值卡片
        lay.addWidget(self._make_channels_card())

        # 4. 定价档位卡片列表
        lay.addWidget(self._section_label("📊  订阅档位参考"))
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for i, code in enumerate(TIER_ORDER):
            tier = dict(PRICING_TIERS.get(code, {}))
            grid.addWidget(self._tier_card(tier), i // 2, i % 2)
        lay.addWidget(grid_host)

        # 5. 邀请裂变规则
        fission = QFrame()
        fission.setObjectName("noteCard")
        fis_lay = QVBoxLayout(fission)
        fis_lay.setContentsMargins(12, 8, 12, 8)
        fis_lay.setSpacing(4)
        fis_title = QLabel("🤝  邀请裂变规则（防女巫铁律）")
        fis_title.setObjectName("cardTitle")
        fis_lay.addWidget(fis_title)
        for line in FISSION_RULES:
            fis_lay.addWidget(self._note_label(line))
        lay.addWidget(fission)

        lay.addStretch(1)
        # 初始化刷新身份显示
        self.refresh_identity()
        return page

    def _make_identity_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        title = QLabel("🔐  本机设备与会员身份")
        title.setObjectName("cardTitle")
        top_row.addWidget(title)
        top_row.addStretch(1)

        self._lbl_vip_badge = QLabel("👤 免费用户")
        self._lbl_vip_badge.setObjectName("cardTitle")
        top_row.addWidget(self._lbl_vip_badge)
        lay.addLayout(top_row)

        # 机器码行
        hwid_row = QHBoxLayout()
        hwid_row.setSpacing(8)
        lbl_hwid_title = QLabel("本机机器码：")
        lbl_hwid_title.setObjectName("cardText")
        hwid_row.addWidget(lbl_hwid_title)
        self._lbl_hwid_val = QLabel(self._hwid or "计算中...")
        self._lbl_hwid_val.setObjectName("valueText")
        self._lbl_hwid_val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hwid_row.addWidget(self._lbl_hwid_val, 1)
        btn_copy_hwid = QPushButton("复制机器码")
        btn_copy_hwid.setObjectName("ghostBtn")
        btn_copy_hwid.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy_hwid.clicked.connect(lambda: self._copy_text(self._hwid, "机器码"))
        hwid_row.addWidget(btn_copy_hwid)
        lay.addLayout(hwid_row)

        if not self._invite_code and self._hwid:
            try:
                from core.pricing_referral_engine import PricingReferralEngine

                self._invite_code = PricingReferralEngine.generate_invite_code(self._hwid)
            except Exception:
                pass

        # 邀请码行
        inv_row = QHBoxLayout()
        inv_row.setSpacing(10)
        lbl_inv_title = QLabel("我的专属邀请码：")
        lbl_inv_title.setObjectName("cardText")
        inv_row.addWidget(lbl_inv_title)
        self._lbl_invite_val = QLabel(self._invite_code or "INV-PENDING")
        self._lbl_invite_val.setObjectName("inviteBadge")
        self._lbl_invite_val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inv_row.addWidget(self._lbl_invite_val)
        btn_copy_inv = QPushButton("复制邀请码")
        btn_copy_inv.setObjectName("primaryBtn")
        btn_copy_inv.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy_inv.clicked.connect(lambda: self._copy_text(self._invite_code, "邀请码"))
        inv_row.addWidget(btn_copy_inv)
        inv_row.addStretch(1)
        lay.addLayout(inv_row)

        lay.addWidget(self._hint_label("提示：一机一码持久绑定；仅付费 VIP 的邀请码可激活他人并享裂变加时。"))
        return card

    def _make_channels_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)

        title = QLabel("⚡  三通道充值与激活")
        title.setObjectName("cardTitle")
        lay.addWidget(title)

        # 通道一：USDT-TRC20 链上自助核销。收款地址只能来自本次服务端订单，
        # 不从客户端硬编码地址/静态二维码读取，避免客户端配置与生产商户钱包不一致。
        lay.addWidget(self._card_title_label("【通道一】波场 USDT (TRC20) 云端订单核验（需先生成唯一订单金额）"))
        w_row = QHBoxLayout()
        w_row.setSpacing(8)
        self._lbl_payment_wallet = QLabel("本次订单收款地址：请先连接云端并生成支付订单")
        self._lbl_payment_wallet.setObjectName("valueText")
        self._lbl_payment_wallet.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        w_row.addWidget(self._lbl_payment_wallet, 1)
        self._btn_copy_payment_wallet = QPushButton("📋 复制收款地址")
        self._btn_copy_payment_wallet.setObjectName("ghostBtn")
        self._btn_copy_payment_wallet.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_copy_payment_wallet.setEnabled(False)
        self._btn_copy_payment_wallet.clicked.connect(self._copy_payment_wallet)
        w_row.addWidget(self._btn_copy_payment_wallet)
        lay.addLayout(w_row)

        self._lbl_payment_intent = QLabel("请先生成本次支付订单。系统会分配唯一金额；必须按显示金额精确转账，不能只按套餐标价转账。")
        self._lbl_payment_intent.setObjectName("hintText")
        self._lbl_payment_intent.setWordWrap(True)
        lay.addWidget(self._lbl_payment_intent)

        tx_row = QHBoxLayout()
        tx_row.setSpacing(8)
        self._combo_tier = QComboBox()
        self._combo_tier.setMinimumWidth(160)
        for code in TIER_ORDER:
            t = PRICING_TIERS.get(code, {})
            self._combo_tier.addItem(f"{t.get('name', code)} - {t.get('price_usdt', 0):g}U", code)
        tx_row.addWidget(self._combo_tier)

        self._btn_create_payment_intent = QPushButton("生成支付订单")
        self._btn_create_payment_intent.setObjectName("ghostBtn")
        self._btn_create_payment_intent.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_create_payment_intent.clicked.connect(self._on_click_create_payment_intent)
        tx_row.addWidget(self._btn_create_payment_intent)

        self._inp_txid = QLineEdit()
        self._inp_txid.setPlaceholderText("粘贴 64 位波场 TXID")
        tx_row.addWidget(self._inp_txid, 1)

        self._btn_redeem_payment = QPushButton("链上核销激活")
        self._btn_redeem_payment.setObjectName("primaryBtn")
        self._btn_redeem_payment.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_redeem_payment.clicked.connect(self._on_click_redeem_txid)
        tx_row.addWidget(self._btn_redeem_payment)
        lay.addLayout(tx_row)

        # 通道二：专属商业授权码（卡密）激活
        lay.addWidget(self._card_title_label("【通道二】专属商业授权码激活（发卡台 / 代理商专属卡密）"))
        card_row = QHBoxLayout()
        card_row.setSpacing(8)
        self._inp_key = QLineEdit()
        self._inp_key.setPlaceholderText("粘贴授权码，格式：CPTC-YYYYMMDD-16位HEX")
        card_row.addWidget(self._inp_key, 1)
        btn_act_key = QPushButton("立即激活")
        btn_act_key.setObjectName("primaryBtn")
        btn_act_key.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_act_key.clicked.connect(self._on_click_activate_key)
        card_row.addWidget(btn_act_key)
        lay.addLayout(card_row)

        # 通道三：填写好友邀请码
        lay.addWidget(self._card_title_label("【通道三】填写好友 VIP 邀请码（新客立享 +2 天福利）"))
        inv_row = QHBoxLayout()
        inv_row.setSpacing(8)
        self._inp_invite = QLineEdit()
        self._inp_invite.setPlaceholderText("输入已充值 VIP 好友的邀请码，格式：INV-XXXXXX")
        inv_row.addWidget(self._inp_invite, 1)
        self._btn_apply_invite = QPushButton("领取 +2 天")
        self._btn_apply_invite.setObjectName("ghostBtn")
        self._btn_apply_invite.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_apply_invite.clicked.connect(self._on_click_apply_invite)
        inv_row.addWidget(self._btn_apply_invite)
        lay.addLayout(inv_row)

        return card

    def _copy_payment_wallet(self) -> None:
        self._copy_text(self._payment_wallet, "本次订单收款地址")

    def _copy_text(self, text: str, label_name: str) -> None:
        if not text:
            return
        if HAS_PYSIDE6:
            from PySide6.QtGui import QGuiApplication
            clip = QGuiApplication.clipboard()
            if clip is not None:
                clip.setText(text)
        self._show_recharge_status(True, f"✅ 已复制{label_name}到剪贴板！")

    def _show_recharge_status(self, success: bool, message: str) -> None:
        if self._lbl_recharge_status is None:
            return
        self._lbl_recharge_status.setVisible(True)
        color = "#10B981" if success else "#EF4444"
        self._lbl_recharge_status.setStyleSheet(
            f"padding: 8px 12px; border-radius: 8px; font-weight: 600; "
            f"background: {'rgba(16, 185, 129, 0.12)' if success else 'rgba(239, 68, 68, 0.12)'}; color: {color};"
        )
        self._lbl_recharge_status.setText(message)

    def _run_commerce_action(self, task_id: str, callback: Callable[[], Any],
                             on_finished: Callable[[Any], None],
                             busy_buttons: List[Tuple[Any, str]]) -> None:
        """Run network-bound commercial actions off the Qt UI thread."""
        if not HAS_PYSIDE6:
            try:
                on_finished(callback())
            except Exception as exc:
                on_finished((False, f"操作失败（{type(exc).__name__}）。"))
            return
        if task_id in self._commerce_tasks:
            self._show_recharge_status(False, "该操作正在处理中，请勿重复点击。")
            return
        button_state = []
        for button, busy_text in busy_buttons:
            if button is not None:
                button_state.append((button, button.text()))
                button.setEnabled(False)
                button.setText(busy_text)
        self._commerce_task_state[task_id] = (on_finished, button_state)
        task = _CommerceTask(task_id, callback)
        task.signals.finished.connect(self._on_commerce_task_finished)
        self._commerce_tasks[task_id] = task
        QThreadPool.globalInstance().start(task)

    def _on_commerce_task_finished(self, task_id: str, result: Any) -> None:
        state = self._commerce_task_state.pop(task_id, None)
        self._commerce_tasks.pop(task_id, None)
        if not state:
            return
        on_finished, button_state = state
        for button, original_text in button_state:
            try:
                button.setText(original_text)
                button.setEnabled(True)
            except RuntimeError:
                pass
        try:
            on_finished(result)
        except Exception as exc:
            self._show_recharge_status(False, f"界面更新失败（{type(exc).__name__}），请重新打开会员页刷新状态。")

    def _on_click_create_payment_intent(self) -> None:
        tier_code = (self._combo_tier.currentData() if self._combo_tier else "") or "month_30d"
        if callable(self._cb_create_payment_intent):
            self._run_commerce_action(
                "create_payment_intent",
                lambda: self._cb_create_payment_intent(tier_code),
                self._finish_create_payment_intent,
                [(self._btn_create_payment_intent, "正在创建订单…")],
            )
        else:
            message = "云端订单服务未连接；未生成支付订单，请勿转账。"
            if self._lbl_payment_intent is not None:
                self._lbl_payment_intent.setText(message)
            self._show_recharge_status(False, message)

    def _finish_create_payment_intent(self, result: Any) -> None:
        if not isinstance(result, tuple) or len(result) < 2:
            result = (False, "云端订单返回格式错误；未生成可付款订单。", "")
        ok, msg = bool(result[0]), str(result[1])
        wallet = str(result[2] or "") if len(result) >= 3 else ""
        self._payment_wallet = wallet if ok and wallet.startswith("T") else ""
        if self._lbl_payment_wallet is not None:
            self._lbl_payment_wallet.setText(
                f"本次订单收款地址：{self._payment_wallet}" if self._payment_wallet
                else "本次订单收款地址：尚未获得有效的服务端商户地址"
            )
        if self._btn_copy_payment_wallet is not None:
            self._btn_copy_payment_wallet.setEnabled(bool(self._payment_wallet))
        if self._lbl_payment_intent is not None:
            self._lbl_payment_intent.setText(msg)
        self._show_recharge_status(ok, msg)

    def _on_click_redeem_txid(self) -> None:
        txid = (self._inp_txid.text() if self._inp_txid else "").strip()
        tier_code = (self._combo_tier.currentData() if self._combo_tier else "") or "month_30d"
        if not txid:
            self._show_recharge_status(False, "❌ 请先粘贴 64 位波场 TRC20 交易哈希 (TXID)")
            return
        if callable(self._cb_redeem_txid):
            self._run_commerce_action(
                "redeem_payment",
                lambda: self._cb_redeem_txid(txid, tier_code),
                self._finish_redeem_payment,
                [(self._btn_redeem_payment, "正在核验链上交易…")],
            )
        else:
            self._show_recharge_status(False, "❌ 云端订单服务未连接，请勿重复转账")

    def _finish_redeem_payment(self, result: Any) -> None:
        ok = bool(result[0]) if isinstance(result, tuple) and len(result) >= 2 else False
        msg = str(result[1]) if isinstance(result, tuple) and len(result) >= 2 else "核销响应格式错误。"
        self._show_recharge_status(ok, msg)
        if ok:
            if self._inp_txid:
                self._inp_txid.clear()
            self.refresh_identity()

    def _on_click_activate_key(self) -> None:
        key = (self._inp_key.text() if self._inp_key else "").strip()
        if not key:
            self._show_recharge_status(False, "❌ 请输入专属商业授权码 (CPTC-YYYYMMDD-HEX)")
            return
        if callable(self._cb_activate_key):
            ok, msg = self._cb_activate_key(key)
            self._show_recharge_status(ok, msg)
            if ok:
                if self._inp_key:
                    self._inp_key.clear()
                self.refresh_identity()
        else:
            self._show_recharge_status(False, "❌ 客户端授权服务未连接，请联系作者人工核验")

    def _on_click_apply_invite(self) -> None:
        inv = (self._inp_invite.text() if self._inp_invite else "").strip()
        if not inv:
            self._show_recharge_status(False, "❌ 请输入好友的专属邀请码 (INV-XXXXXX)")
            return
        if callable(self._cb_apply_invite):
            self._run_commerce_action(
                "apply_referral",
                lambda: self._cb_apply_invite(inv),
                self._finish_apply_invite,
                [(self._btn_apply_invite, "正在验证邀请码…")],
            )
        else:
            self._show_recharge_status(False, "❌ 云端邀请服务未连接")

    def _finish_apply_invite(self, result: Any) -> None:
        ok = bool(result[0]) if isinstance(result, tuple) and len(result) >= 2 else False
        msg = str(result[1]) if isinstance(result, tuple) and len(result) >= 2 else "邀请码验证响应格式错误。"
        self._show_recharge_status(ok, msg)
        if ok:
            if self._inp_invite:
                self._inp_invite.clear()
            self.refresh_identity()

    def refresh_identity(self) -> None:
        """从配置和状态刷新本机机器码、邀请码与 VIP 状态"""
        if not HAS_PYSIDE6:
            return
        info: Dict[str, Any] = {}
        if callable(self._cb_refresh_status):
            try:
                info = self._cb_refresh_status() or {}
            except Exception:
                pass
        elif self._config is not None:
            try:
                from core.pricing_referral_engine import PricingReferralEngine
                pe = PricingReferralEngine(self._config)
                hwid = str(self._config.settings.get("hwid", "") or self._hwid).strip().upper()
                if hwid:
                    info = pe.ensure_user(hwid)
            except Exception:
                pass

        if info:
            self._hwid = str(info.get("hwid", self._hwid))
            self._invite_code = str(info.get("invite_code", self._invite_code))
            is_paid_vip = bool(info.get("is_paid_vip", False))
            is_vip = bool(info.get("is_vip_active", is_paid_vip))
            is_trial = bool(info.get("is_trial_vip", False))
            rem_days = float(info.get("remaining_days", 0.0))
            expire_ts = float(info.get("vip_expire_at", 0.0))
            is_lifetime = bool(info.get("is_lifetime", rem_days > 3000 and is_paid_vip))
        else:
            is_paid_vip = self._is_paid_vip
            is_vip = self._is_paid_vip
            is_trial = False
            rem_days = 0.0
            expire_ts = 0.0
            is_lifetime = False

        self._is_paid_vip = is_vip
        for rb in getattr(self, "_cap_radios", []):
            try:
                rb.setEnabled(bool(is_vip))
            except Exception:
                pass
        if getattr(self, "_lbl_cap_hint", None) is not None:
            self._lbl_cap_hint.setText(
                "可选保留条数：" if is_vip else f"免费版固定 {WALL_MAX_FREE} 条 · 解锁 VIP 后可调"
            )

        if not self._invite_code and self._hwid:
            try:
                from core.pricing_referral_engine import PricingReferralEngine

                self._invite_code = PricingReferralEngine.generate_invite_code(self._hwid)
            except Exception:
                pass

        if self._lbl_hwid_val is not None:
            self._lbl_hwid_val.setText(self._hwid or "未就绪")
        if self._lbl_invite_val is not None:
            self._lbl_invite_val.setText(self._invite_code or "INV-PENDING")
        if self._lbl_vip_badge is not None:
            if is_vip:
                import datetime
                exp_str = datetime.datetime.fromtimestamp(expire_ts).strftime("%Y-%m-%d") if expire_ts > 0 else "长期有效"
                if is_lifetime:
                    badge_text = "💎 尊享终身 VIP · 永久有效"
                elif is_trial:
                    badge_text = f"🎁 受邀体验 VIP · 剩余 {rem_days:.1f} 天 (至 {exp_str})"
                else:
                    badge_text = f"💎 付费尊享 VIP · 剩余 {rem_days:.1f} 天 (至 {exp_str})"
                self._lbl_vip_badge.setText(badge_text)
                self._lbl_vip_badge.setStyleSheet("color: #10B981; font-weight: 700;")
            else:
                self._lbl_vip_badge.setText("👤 免费用户（未激活）")
                self._lbl_vip_badge.setStyleSheet("color: #64748B; font-weight: 600;")

    def _tier_card(self, tier: Dict[str, Any]) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(112)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(4)
        name = QLabel(str(tier.get("name", "套餐")))
        name.setObjectName("cardTitle")
        lay.addWidget(name)
        price = QLabel(f"{tier.get('price_usdt', 0):g} U")
        price.setObjectName("priceText")
        lay.addWidget(price)
        sub_bits = []
        if tier.get("cny_display"):
            sub_bits.append(f"≈ {tier['cny_display']}")
        if tier.get("myr_display"):
            sub_bits.append(str(tier["myr_display"]))
        if sub_bits:
            sub = QLabel(" · ".join(sub_bits))
            sub.setObjectName("hintText")
            lay.addWidget(sub)
        if tier.get("daily_quota"):
            quota = QLabel(f"每日额度 {tier['daily_quota']}")
            quota.setObjectName("hintText")
            lay.addWidget(quota)
        lay.addStretch(1)
        return card

    # ============================ 页面五：关于 ============================
    def _page_about(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 24)
        lay.setSpacing(8)

        lay.addWidget(self._section_label("ℹ️  关于"))
        logo = QLabel("⏳ Cryptic 翻译聊天助手")
        logo.setObjectName("titleLabel")
        lay.addWidget(logo)
        lay.addWidget(self._header_label(f"版本 {APP_VERSION}（Build {APP_BUILD} · 规范原子组件收口：二次确认/空态/Toast/表单校验 + 字体栈与栅格合规）"))

        # 一机一码与专属邀请码信息卡片
        ident_card = QFrame()
        ident_card.setObjectName("card")
        i_lay = QVBoxLayout(ident_card)
        i_lay.setContentsMargins(16, 12, 16, 12)
        i_lay.setSpacing(8)
        i_title = QLabel("👤  本机一码与专属邀请码")
        i_title.setObjectName("cardTitle")
        i_lay.addWidget(i_title)

        hwid_row = QHBoxLayout()
        hwid_row.addWidget(QLabel("机器识别码 (HWID)："))
        lbl_h = QLabel(self._hwid or "未就绪")
        lbl_h.setObjectName("valueText")
        lbl_h.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hwid_row.addWidget(lbl_h, 1)
        btn_c_h = QPushButton("复制")
        btn_c_h.setObjectName("ghostBtn")
        btn_c_h.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_c_h.clicked.connect(lambda: self._copy_text(self._hwid, "机器识别码"))
        hwid_row.addWidget(btn_c_h)
        i_lay.addLayout(hwid_row)

        if not self._invite_code and self._hwid:
            try:
                from core.pricing_referral_engine import PricingReferralEngine

                self._invite_code = PricingReferralEngine.generate_invite_code(self._hwid)
            except Exception:
                pass

        inv_row = QHBoxLayout()
        inv_row.addWidget(QLabel("专属邀请码："))
        lbl_i = QLabel(self._invite_code or "INV-PENDING")
        lbl_i.setObjectName("inviteBadge")
        lbl_i.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inv_row.addWidget(lbl_i)
        btn_c_i = QPushButton("复制邀请码")
        btn_c_i.setObjectName("primaryBtn")
        btn_c_i.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_c_i.clicked.connect(lambda: self._copy_text(self._invite_code, "邀请码"))
        inv_row.addWidget(btn_c_i)
        inv_row.addStretch(1)
        i_lay.addLayout(inv_row)
        lay.addWidget(ident_card)

        engine = QFrame()
        engine.setObjectName("card")
        e_lay = QVBoxLayout(engine)
        e_lay.setContentsMargins(16, 12, 16, 12)
        e_lay.setSpacing(4)
        e_title = QLabel("🛠  引擎与运行时")
        e_title.setObjectName("cardTitle")
        e_lay.addWidget(e_title)
        e_lay.addWidget(self._card_text("Python 3.13 · PySide6 6.12（Qt Widgets 界面）"))
        e_lay.addWidget(self._card_text("RapidOCR 本地离线 OCR · 翻译管线本地化，不留存屏幕内容"))
        e_lay.addWidget(self._card_text("Windows RegisterHotKey + 低级钩子混合热键（单键弦 / 多键弦）"))
        lay.addWidget(engine)

        design = QFrame()
        design.setObjectName("card")
        d_lay = QVBoxLayout(design)
        d_lay.setContentsMargins(16, 12, 16, 12)
        d_lay.setSpacing(4)
        d_title = QLabel("📐  设计规范出处")
        d_title.setObjectName("cardTitle")
        d_lay.addWidget(d_title)
        d_lay.addWidget(self._card_text("《01_UI与交互设计全案规范书》· Cryptic_V1.0_Interactive_UI_Suite.html 第 7 屏「设置中心」原型"))
        d_lay.addWidget(self._card_text("动效遵循 craft-animation-discipline 纪律：150 / 240 / 360ms · OutCubic · 前庭安全开关"))
        lay.addWidget(design)

        lay.addStretch(1)
        return page

    # ============================ 小部件工厂 ============================
    def _section_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("class", "sectionLabel")
        return label

    def _header_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("subtitleLabel")
        return label

    def _hint_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("hintText")
        label.setWordWrap(True)
        return label

    def _note_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("noteText")
        label.setWordWrap(True)
        return label

    def _card_text(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("cardText")
        label.setWordWrap(True)
        return label

    # ============================ 动作分发 ============================
    @staticmethod
    def _fire(callback: Optional[Callable[..., Any]], *args: Any) -> None:
        if callable(callback):
            callback(*args)

    def _on_close_clicked(self) -> None:
        self.close()

    # ============================ 令牌取色 ============================
    def _c(self, key: str, fallback_key: str = "panel_bg") -> str:
        value = str(self._theme.get(key, "") or "")
        if not value:
            value = str(self._theme.get(fallback_key, "") or "")
        return value or "transparent"

    # ============================ QSS（全部由 theme 令牌拼装，零硬编码颜色） ============================
    def _build_qss(self) -> str:
        C = self._c
        hairline = C("hairline") if "hairline" in self._theme else C("panel_border")
        top_glow = C("top_glow") if "top_glow" in self._theme else "rgba(255,255,255,0.05)"
        return f"""
QWidget {{ background: transparent; font-size: 13px; }}
QLabel {{ background: transparent; color: {C("src")}; }}
#titleLabel {{ color: {C("title_text")}; font-size: 15px; font-weight: 600; letter-spacing: 0.4px; background: transparent; }}
#subtitleLabel {{ color: {C("meta")}; font-size: 11px; background: transparent; }}
#titleBar {{ background: {C("panel_grad_a") if "panel_grad_a" in self._theme else C("panel_bg")};
             border-bottom: 1px solid {hairline};
             border-top-left-radius: {CORNER_RADIUS}px; border-top-right-radius: {CORNER_RADIUS}px; }}
#closeBtn {{ background: transparent; color: {C("meta")}; border: 1px solid transparent;
             border-radius: 8px; padding: 2px 10px; font-size: 14px; font-weight: 600; }}
#closeBtn:hover {{ background: {C("err_bg")}; color: {C("err_text")}; border: 1px solid {C("err_border")}; }}
#navPanel {{ background: {C("panel_grad_a") if "panel_grad_a" in self._theme else C("panel_bg")};
             border: 1px solid {hairline}; border-radius: {CORNER_RADIUS}px; }}
#navBtn {{ background: transparent; color: {C("chip_text")}; border: 1px solid transparent;
           border-radius: 8px; padding: 8px 10px 8px 12px; text-align: left; font-size: 13px; }}
#navBtn:hover {{ background: {C("btn_grad_hover_a") if "btn_grad_hover_a" in self._theme else C("btn_hover_bg")};
                 color: {C("btn_text")}; }}
#navBtn:checked {{ background: {C("primary_grad_a") if "primary_grad_a" in self._theme else C("primary")};
                   color: #FFFFFF; border: 1px solid {top_glow};
                   font-weight: 600; }}
#pageScroll {{ background: {C("panel_bg")}; border: 1px solid {hairline}; border-radius: {CORNER_RADIUS}px; }}
#pageScroll > QWidget > QWidget {{ background: transparent; }}
.sectionLabel {{ color: {C("meta")}; font-size: 12px; font-weight: 700; letter-spacing: 1px; background: transparent; }}
QFrame#card {{ background: {C("card_grad_a") if "card_grad_a" in self._theme else C("card_bg")};
               border: 1px solid {hairline}; border-top-color: {top_glow}; border-radius: {CORNER_RADIUS}px; }}
QFrame#card:hover {{ border: 1px solid {C("card_hover_border")}; }}
.cardTitle {{ color: {C("title_text")}; font-size: 13px; font-weight: 600; background: transparent; }}
.cardText {{ color: {C("src")}; font-size: 12px; background: transparent; }}
#themeBtn {{ background: {C("card_grad_a") if "card_grad_a" in self._theme else C("card_bg")};
             color: {C("src")}; border: 1px solid {hairline};
             border-radius: {CORNER_RADIUS}px; padding: 10px; font-size: 12px; }}
#themeBtn:hover {{ border: 1px solid {C("card_hover_border")}; }}
#themeBtn:checked {{ border: 2px solid {C("primary")}; color: {C("title_text")}; font-weight: 600; }}
#primaryBtn {{ background: {C("primary_grad_a") if "primary_grad_a" in self._theme else C("primary")};
               color: #FFFFFF; border: none; border-radius: 8px; padding: 7px 18px; font-weight: 600; }}
#primaryBtn:hover {{ background: {C("primary_hover")}; }}
#primaryBtn:pressed {{ background: {C("primary_grad_press_a") if "primary_grad_press_a" in self._theme else C("primary")}; }}
#ghostBtn {{ background: {C("btn_grad_a") if "btn_grad_a" in self._theme else C("btn_bg")};
             color: {C("btn_text")}; border: 1px solid {hairline};
             border-top-color: {top_glow}; border-radius: 8px; padding: 6px 14px; }}
#ghostBtn:hover {{ background: {C("btn_grad_hover_a") if "btn_grad_hover_a" in self._theme else C("btn_hover_bg")};
                   border: 1px solid {C("btn_hover_border")}; }}
#ghostBtn:pressed {{ background: {C("btn_grad_press_a") if "btn_grad_press_a" in self._theme else C("btn_hover_bg")}; }}
QFrame#noteCard {{ background: {C("copy_bg")};
                   border: 1px solid {hairline}; border-radius: 8px; }}
#noteText {{ color: {C("copy_text")}; font-size: 12px; background: transparent; }}
#hintText {{ color: {C("meta")}; font-size: 11px; background: transparent; }}
#valueText {{ color: {C("src")}; font-size: 12px; background: transparent; }}
#inviteBadge {{ color: {C("accent_primary")}; background: {C("direct_btn_bg")}; border: 1px solid {C("direct_btn_border")}; border-radius: 8px; padding: 4px 10px; font-size: 14px; font-weight: 700; font-family: "SF Mono", "Consolas", monospace; }}
#priceText {{ color: {C("direct_btn_text")}; font-size: 20px; font-weight: 700; background: transparent; }}
QCheckBox {{ color: {C("src")}; font-size: 13px; spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 8px;
                        border: 1px solid {C("input_border")}; background: {C("input_grad_a") if "input_grad_a" in self._theme else C("card_bg")}; }}
QCheckBox::indicator:hover {{ border: 1px solid {C("card_hover_border")}; }}
QCheckBox::indicator:checked {{ background: {C("primary")}; border: 1px solid {C("primary")};
                                image: none; }}
#hotkeyTable {{ background: transparent; alternate-background-color: {C("stream_bg")};
                color: {C("src")}; border: 1px solid {hairline}; border-radius: 8px;
                gridline-color: {hairline}; font-size: 12px; }}
#hotkeyTable::item {{ padding: 4px 8px; }}
#hotkeyTable QHeaderView::section {{ background: transparent; color: {C("meta")}; border: none;
                                    border-bottom: 1px solid {hairline}; padding: 6px 8px;
                                    font-size: 12px; font-weight: 600; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C("chip_border")}; border-radius: 8px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {C("card_hover_border")}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C("chip_border")}; border-radius: 8px; min-width: 32px; }}
QScrollBar::handle:horizontal:hover {{ background: {C("card_hover_border")}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
/* 去渐变整改：原输入框/下拉用 qlineargradient 内凹渐变，违反「严禁滥用渐变色」。
   现改纯色平面 + 聚焦主色描边；圆角 8→12（栅格档位）；内边距 6px10px→8px12px（4 的倍数）。 */
QLineEdit {{ background: {C("card_bg")}; color: {C("tgt")};
             border: 1px solid {C("input_border")}; border-radius: 12px;
             padding: 8px 12px; font-size: 13px; selection-background-color: {C("primary")}; selection-color: #FFF; }}
QLineEdit:focus {{ border: 1px solid {C("primary")}; }}
QLineEdit[invalid="true"] {{ border: 1px solid {C("semantic_danger")}; }}
QComboBox {{ background: {C("btn_bg")}; color: {C("tgt")};
             border: 1px solid {C("input_border")}; border-radius: 12px; padding: 8px 12px; font-size: 13px; }}
QComboBox:hover {{ border: 1px solid {C("btn_hover_border")}; }}
QComboBox:focus {{ border: 1px solid {C("primary")}; }}
QComboBox QAbstractItemView {{ background: {C("panel_bg")}; color: {C("tgt")}; selection-background-color: {C("chip_active")}; border-radius: 12px; padding: 4px; }}
"""
