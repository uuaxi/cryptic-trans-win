#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三大截图/浸染/穿透模块的纯逻辑中枢（零 Qt 依赖，headless 测试可直接导入）：
1. OverlaySuspensionManager —— 全局选区互斥挂起机制（冲突场景 3）：
   模块一/二进入框选瞬间，自动隐藏全部模块三穿透层；截图完成后恢复。
2. DebounceRefreshWatcher —— 模块三动态防抖重绘状态机（300ms 防抖，冲突场景 1 的配套）：
   画面持续变化时保持等待，停止变化超过防抖窗口才触发一次重绘。
3. ScreenshotFolderPolicy —— 截图记录物理隔离文件夹（功能二）：
   默认与翻译墙数据目录同级创建【截图记录】，翻译墙永远不会监听/收录该目录（冲突场景 4）。
4. SelectionSessionGuard —— 任意时刻至多一个框选会话。
"""
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

PENETRATION_DEBOUNCE_SEC = 0.3  # 需求规范：停止滑动/打字 300ms 后才重绘


class OverlaySuspensionManager:
    """模块三穿透层的全局挂起/恢复管理（支持嵌套挂起与老板键总隐）

    V1.2.4（审计 C4）：凭单改为「单调递增 + 待恢复集合」语义。
    旧版把「嵌套深度」当凭单，两次嵌套挂起后第一次 restore 把深度减到 1，
    第二次拿到的凭单值 2 就再也不匹配了 → 穿透层永久停在隐藏状态。
    现在每张凭单只能用一次，全部凭单归位（且老板键未生效）才真正恢复显示；
    重复 restore 同一张凭单是幂等的，不会误恢复，也不会漏恢复。
    """

    def __init__(self) -> None:
        self._members: Dict[str, Dict[str, Callable[[], None]]] = {}
        self._pending: set = set()
        self._ticket_seq: int = 0
        self._boss_hidden: bool = False

    def register(self, member_id: str, hide_fn: Callable[[], None], show_fn: Callable[[], None]) -> None:
        self._members[member_id] = {"hide": hide_fn, "show": show_fn}

    def unregister(self, member_id: str) -> None:
        self._members.pop(member_id, None)

    def suspend_all(self, reason: str = "") -> int:
        """隐藏全部穿透层，返回本次挂起凭单（单调递增，仅用于配对恢复，非任何凭据）"""
        self._ticket_seq += 1
        ticket = self._ticket_seq
        self._pending.add(ticket)
        for member in self._members.values():
            try:
                member["hide"]()
            except Exception:
                pass
        return ticket

    def restore(self, ticket: int) -> None:
        """凭单恢复：只认尚未使用过的凭单；全部归位后才重新显示。"""
        try:
            ticket = int(ticket)
        except (TypeError, ValueError):
            return
        if ticket not in self._pending:
            return  # 过期/重复/伪造的恢复请求直接忽略，防止误恢复
        self._pending.discard(ticket)
        if self._pending or self._boss_hidden:
            return
        for member in self._members.values():
            try:
                member["show"]()
            except Exception:
                pass

    def boss_hide_all(self) -> None:
        self._boss_hidden = True
        for member in self._members.values():
            try:
                member["hide"]()
            except Exception:
                pass

    def boss_restore_all(self) -> None:
        self._boss_hidden = False
        if not self._pending:
            for member in self._members.values():
                try:
                    member["show"]()
                except Exception:
                    pass

    @property
    def suspend_depth(self) -> int:
        return len(self._pending)

    @property
    def pending_tickets(self):
        return frozenset(self._pending)

    @property
    def member_count(self) -> int:
        return len(self._members)


class DebounceRefreshWatcher:
    """
    模块三画面变化监测 + 300ms 防抖状态机（纯逻辑，帧以字节摘要注入，便于 headless 测试）：
    - on_frame_digest(digest) 返回 'refresh' 表示应触发一次重绘（调用方负责真正重绘并回写 mark_refreshed）
    - 画面未变：不做任何事；画面变化：进入 pending，静默超过防抖窗口才放行
    - suspend() 期间完全冻结（配合选区互斥挂起）
    """

    def __init__(self, debounce_sec: float = PENETRATION_DEBOUNCE_SEC, clock: Optional[Callable[[], float]] = None) -> None:
        self._debounce_sec = debounce_sec
        self._clock = clock or time.monotonic
        self._last_refreshed_digest: str = ""
        self._pending_digest: str = ""
        self._pending_since: float = 0.0
        self._suspended: bool = False

    def suspend(self) -> None:
        self._suspended = True

    def resume(self) -> None:
        self._suspended = False
        self._pending_digest = ""

    def mark_refreshed(self, digest: str) -> None:
        self._last_refreshed_digest = digest
        self._pending_digest = ""

    def force_baseline(self, digest: str) -> None:
        """首帧基准：把当前画面视为已渲染内容，防止启动即误触发"""
        self._last_refreshed_digest = digest
        self._pending_digest = ""

    def on_frame_digest(self, digest: str) -> str:
        if self._suspended:
            return "suspended"
        if digest == self._last_refreshed_digest:
            self._pending_digest = ""
            return "stable"
        if digest == self._pending_digest:
            if (self._clock() - self._pending_since) >= self._debounce_sec:
                return "refresh"
            return "pending"
        self._pending_digest = digest
        self._pending_since = self._clock()
        return "pending"


class ScreenshotFolderPolicy:
    """【截图记录】物理隔离文件夹策略：与翻译墙数据目录同级，翻译墙永不收录"""

    FOLDER_NAME = "截图记录"

    def __init__(self, data_dir: Path, custom_dir: str = "") -> None:
        self._data_dir = Path(data_dir)
        self._custom_dir = str(custom_dir or "").strip()

    def resolve_dir(self) -> Path:
        if self._custom_dir:
            base = Path(self._custom_dir)
        else:
            base = self._data_dir.parent / self.FOLDER_NAME
        return base

    def ensure_dir(self) -> Path:
        path = self.resolve_dir()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def build_filename(ts: Optional[float] = None) -> str:
        stamp = ts if ts is not None else time.time()
        t = time.localtime(stamp)
        # 毫秒级后缀：同一秒内连拍两张不会互相覆盖
        millis = int((stamp - int(stamp)) * 1000) if isinstance(stamp, float) else 0
        return f"Cryptic截图_{time.strftime('%Y%m%d_%H%M%S', t)}_{millis:03d}.png"

    @staticmethod
    def is_inside_screenshot_folder(path: Path, data_dir: Path, custom_dir: str = "") -> bool:
        """判断某路径是否位于隔离文件夹内（翻译墙数据监听器的白名单过滤依据）"""
        try:
            resolved = Path(path).resolve()
            base = ScreenshotFolderPolicy(data_dir, custom_dir).resolve_dir().resolve()
            return resolved == base or base in resolved.parents
        except Exception:
            return False


class SelectionSessionGuard:
    """任意时刻至多一个框选会话（模块一/二/三共用），防止快捷键连按叠加多个选择器"""

    def __init__(self) -> None:
        self._active_owner: str = ""

    def try_begin(self, owner: str) -> Tuple[bool, str]:
        if self._active_owner:
            return False, f"已有框选会话 [{self._active_owner}] 进行中，请先完成或按 Esc 取消"
        self._active_owner = owner
        return True, "ok"

    def end(self, owner: str) -> None:
        if self._active_owner == owner:
            self._active_owner = ""


# ===== 翻译墙共用常量（GUI 与无头测试共用；按原型 Cryptic_V1.0_Interactive_UI_Suite.html 第 1 屏） =====
PERSONA_MODES = ["职场商务", "学术论文", "跨境电商", "游戏黑话", "日常口语", "代码技术"]
PERSONA_ICONS = {"职场商务": "💼", "学术论文": "🎓", "跨境电商": "🛒", "游戏黑话": "🎮", "日常口语": "☕", "代码技术": "💻"}
PERSONA_PROMPTS = {
    "职场商务": "Use professional business register, concise and polite wording.",
    "学术论文": "Use formal academic register with precise terminology.",
    "跨境电商": "Use e-commerce seller tone, natural and persuasive.",
    "游戏黑话": "Use gamer slang and community jargon naturally.",
    "日常口语": "Use casual spoken style, short natural sentences.",
    "代码技术": "Keep technical terms and code identifiers untranslated.",
}

# 官方语言下拉（quick_select.official 控制侧栏可见性；本表只管下拉框与语言码解析）
# 语言下拉显示名：纯文字，不带 emoji（emoji 在部分机器渲染成方块/彩色字，
# 且会把下拉撑宽导致窄窗被裁）。国旗由侧栏的矢量圆形徽标承担。
LANG_OPTIONS = [
    ("auto", "自动检测"),
    ("en", "英式英语"),
    ("en-US", "美式英语"),
    ("zh", "中文"),
    ("ja", "日语"),
    ("ms", "马来语"),
]
