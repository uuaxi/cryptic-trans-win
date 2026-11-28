#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三大截图模块总控制器（仅原生 PySide6 环境实例化，headless 测试不得触达）：
- 模块一 Alt+Q：单次原地浸染（选区 -> OCR -> 翻译 -> 原位渲染 -> 双击/Esc 销毁并归档翻译墙）
- 模块二 Alt+S / Alt+A：截图工作台（标注 + 翻译开关 -> 剪贴板 + 截图记录隔离文件夹，绝不入墙）
- 模块三 Alt+Z：实时穿透区域翻译（锁定 + 鼠标穿透 + 300ms 防抖重绘 + 手动钉墙）
- 冲突仲裁：模块一/二进入框选瞬间自动挂起模块三，截图完成后恢复（冲突场景 3）
- 原生全局热键：WH_KEYBOARD_LL 低级键盘钩子 + 模块一激活期全屏双击监听（冲突场景 2）
命名说明：suspend_ticket 是 OverlaySuspensionManager.suspend_all() 返回的挂起嵌套深度整数，用于配对恢复，非任何凭据。
"""
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QRect, Signal
from PySide6.QtWidgets import QApplication

from core import screen_capture
from core.env_config import OFFICIAL_LANGS
from core.native_hotkey_hook import RegisterHotKeyService, WindowsChordHook, WindowsDoubleClickHook
from core.ocr_engine import get_shared_ocr_engine
from core.overlay_logic import (
    OverlaySuspensionManager,
    ScreenshotFolderPolicy,
    SelectionSessionGuard,
)
from ui import dpi_mapping
from ui.overlay_renderer import render_translated_patches, render_transparent_translated_patches
from ui.region_selector import RegionSelector

try:
    from ui.immersive_overlay import ImmersiveOverlay
    from ui.overlay_hint import OverlayHint
    from ui.penetrating_overlay import PenetratingSession, image_digest
    from ui.screenshot_workbench import ScreenshotWorkbench
    HAS_OVERLAY_VIEWS = True
except Exception:  # pragma: no cover - 仅异常环境降级
    HAS_OVERLAY_VIEWS = False


class _MainThreadCaller(QObject):
    """把工作线程结果安全投递回 Qt 主线程（跨线程队列信号）"""

    _fire = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._fire.connect(self._run)

    def _run(self, fn) -> None:
        try:
            fn()
        except Exception:
            pass

    def call(self, fn: Callable[[], None]) -> None:
        self._fire.emit(fn)


class OverlayController:
    def __init__(
        self,
        window,
        config,
        translator,
        log_fn: Callable[[str], None],
        install_global_hooks: bool = True,
    ) -> None:
        self.window = window
        self.config = config
        self.translator = translator
        self._log = log_fn

        self.ocr = get_shared_ocr_engine()
        self.suspension = OverlaySuspensionManager()
        self.session_guard = SelectionSessionGuard()
        self.screenshot_policy = ScreenshotFolderPolicy(
            config.data_dir, str(config.settings.get("screenshot_dir", "") or "")
        )

        self._caller = _MainThreadCaller()
        self._selector: Optional[RegionSelector] = None
        # 审计 C4：挂起凭单不再用共享字段（旧版两次框选叠加时 ticket 被覆盖，
        # 旧截图线程回来会用错凭单恢复，导致穿透层永久不可见）。每个 selector 自带凭单。
        self._pending_suspend_ticket: int = 0
        self._pending_bbox: Optional[Tuple[int, int, int, int]] = None
        self._active_session_id: int = 0
        self.immersive: Optional[Any] = None
        self.workbench: Optional[Any] = None
        self.pen_session: Optional[Any] = None
        self._pen_last: Tuple[str, str] = ("", "")
        self._busy_hint: Optional[Any] = None
        self._immersive_token: int = 0
        self._pen_token: int = 0

        self.kb_hook: Optional[WindowsChordHook] = None
        self.mouse_hook: Optional[WindowsDoubleClickHook] = None
        self.hotkey_service: Optional[RegisterHotKeyService] = None
        if install_global_hooks and screen_capture.is_windows():
            # 混合热键架构：单修饰键+单主键走 RegisterHotKey/WM_HOTKEY（零逐键回调，最稳）；
            # 多键弦（如 Ctrl+A+S+D）才走 WH_KEYBOARD_LL 低级钩子
            self.hotkey_service = RegisterHotKeyService()
            self.hotkey_service.on_hotkey = self._on_native_chord
            self.hotkey_service.install()
            self.kb_hook = WindowsChordHook(self._on_native_chord)
            self.mouse_hook = WindowsDoubleClickHook(self._on_global_double_click)
            self.kb_hook.install()
            self.mouse_hook.install()
            self.refresh_native_chords()

        # 预热【截图记录】隔离文件夹（初始化即创建，需求原文）
        try:
            self.screenshot_policy.ensure_dir()
        except Exception:
            pass

    # ===== 原生热键 =====
    def refresh_native_chords(self) -> None:
        multi_key_items = []
        if self.hotkey_service is not None:
            # 先注销旧热键再重注册：改绑后旧键弦才能彻底释放（否则 OS 层仍被占用）
            self.hotkey_service.unregister_hotkeys()
            for action_id, info in self.config.settings.get("hotkeys", {}).items():
                mod = info.get("modifier", "")
                keys = [k for k in info.get("keys", []) if k and k.strip()]
                if self.hotkey_service.register_chord(action_id, mod, keys):
                    continue  # 已由 RegisterHotKey 接管
                # 单键注册失败（被占用/非法）或多键弦 -> 统一交给低级钩子兑底
                multi_key_items.append((action_id, mod, keys))
        else:
            for action_id, info in self.config.settings.get("hotkeys", {}).items():
                multi_key_items.append((action_id, info.get("modifier", ""), list(info.get("keys", []))))
        if self.kb_hook is not None:
            self.kb_hook.update_chords(multi_key_items)

    def suppress_native_hotkeys(self, active: bool) -> None:
        """键弦录制期挂起原生热键（Round 18）：
        active=True：RegisterHotKey 真注销（OS 层会吞键，仅忽略 WM_HOTKEY 不够）+ LL 钩子直通；
        active=False：LL 钩子恢复拦截；RegisterHotKey 由调用方随后的 refresh_native_chords 重注册。"""
        if self.hotkey_service is not None and active:
            self.hotkey_service.unregister_hotkeys()
        if self.kb_hook is not None:
            self.kb_hook.set_suppressed(bool(active))

    def _on_native_chord(self, action_id: str, chord_str: str) -> None:
        cb = self.window.hotkey_engine.callbacks.get(action_id)
        if cb:
            self._caller.call(lambda: cb(action_id, chord_str))

    def _on_global_double_click(self) -> None:
        if self.immersive is not None:
            self._caller.call(self._dismiss_immersive)

    # ===== 通用管线：OCR -> 逐行翻译 -> 原位渲染 =====
    def _close_busy(self) -> None:
        if self._busy_hint is not None:
            try:
                self._busy_hint.close()
            except Exception:
                pass
            self._busy_hint = None

    def _show_busy(self, bbox, text: str) -> None:
        """在选区中心显示“正在识别/翻译”提示：OCR 首帧要 2~4 秒，不能让用户以为没反应。"""
        self._close_busy()
        if not HAS_OVERLAY_VIEWS:
            return
        try:
            hint = OverlayHint(self._logical_rect(bbox), text)
            hint.show()
            self._busy_hint = hint
        except Exception:
            self._busy_hint = None

    def _notify(self, bbox, text: str, ms: int = 2600) -> None:
        self._close_busy()
        if not HAS_OVERLAY_VIEWS:
            self._log(text)
            return
        try:
            hint = OverlayHint(self._logical_rect(bbox), text, auto_close_ms=ms)
            hint.show()
            self._busy_hint = hint
        except Exception:
            self._log(text)

    def _translate_lines(self, texts: List[str], target_lang: str, trigger: str) -> List[str]:
        out: List[str] = []
        for t in texts:
            res = self.translator.translate(
                raw_text=t,
                target_lang=target_lang,
                trigger_source=trigger,
                archive_to_wall=False,
            )
            out.append(res.get("translated_text", "") if res.get("ok") else "")
        return out

    def _ocr_translate_render(self, pil_image: Any, target_lang: str, trigger: str, transparent: bool = False):
        """工作线程内调用；返回 (rendered_pil, source_joined, translation_joined, note)"""
        lines = self.ocr.recognize_pil(pil_image)
        lines = self.ocr.sort_lines_reading_order(lines)
        if not lines:
            reason = "OCR 未识别到文字" if self.ocr.available else f"OCR 引擎不可用（{self.ocr.unavailable_reason}）"
            return None, "", "", reason
        texts = [ln["text"] for ln in lines]
        translations = self._translate_lines(texts, target_lang, trigger)
        renderer = render_transparent_translated_patches if transparent else render_translated_patches
        rendered = renderer(pil_image, lines, translations)
        note = f"RapidOCR 识别 {len(lines)} 行"
        return rendered, " / ".join(texts), " / ".join(translations), note

    # ===== 框选会话（冲突场景 3：模块一/二框选期间挂起模块三） =====
    def _open_selector(self, owner: str, mode: str) -> None:
        ok, msg = self.session_guard.try_begin(owner)
        if not ok:
            self._log(f"框选被拒：{msg}")
            return
        self._close_busy()
        ticket = self.suspension.suspend_all(f"{owner}-selection")
        self._pending_suspend_ticket = ticket
        self._active_session_id += 1
        session_id = self._active_session_id
        hint = {
            "immersive": "单次原地浸染：拖拽框选要翻译的区域（Esc 取消）",
            "workbench": "截图工作台：拖拽框选截图区域（Esc 取消）",
            "penetrating": "实时穿透翻译：拖拽框选要锁定的区域（Esc 取消）",
            "slot1": "截图框选直接静默上墙：拖拽框选（Esc 取消）",
        }[mode]
        self._selector = RegionSelector(
            mode=mode,
            on_selected=self._on_region_selected,
            on_cancelled=self._on_region_cancelled,
            hint_text=hint,
        )
        # 本次会话专属凭单：后续恢复只认自己这一张，绝不串台
        self._selector.suspend_ticket = ticket
        self._selector.session_id = session_id
        self._selector.show()
        self._log(f"已进入框选模式[{owner}]：模块三穿透层已自动挂起，屏幕已冻结")

    def _on_region_cancelled(self, selector: Optional[RegionSelector] = None) -> None:
        sel = selector if selector is not None else self._selector
        owner = getattr(sel, "mode", "unknown")
        ticket = int(getattr(sel, "suspend_ticket", 0) or 0)
        self.session_guard.end(owner)
        if self._selector is sel:
            self._selector = None
        self.suspension.restore(ticket)
        self._log("框选已取消（Esc），屏幕恢复正常，模块三穿透层已恢复显示")

    def _on_region_selected(self, bbox, selector: RegionSelector) -> None:
        owner = selector.mode
        ticket = int(getattr(selector, "suspend_ticket", self._pending_suspend_ticket) or 0)
        session_id = int(getattr(selector, "session_id", 0) or 0)
        if self._selector is selector:
            self._selector = None
        self._pending_bbox = bbox

        def capture_job() -> None:
            img = None
            err_text = ""
            try:
                time.sleep(0.12)  # 等选择器窗口完全消失，避免被截进画面
                img = screen_capture.grab_region_physical(bbox)
            except Exception as exc:
                # exc 在 except 块结束时被解释器删除，lambda 延后到主线程才执行，
                # 直接捕获会 NameError（错误日志静默丢失）→ 先绑定到局部变量
                err_text = f"区域截取失败: {type(exc).__name__}: {exc}"

            def finish() -> None:
                # 审计 C4：恢复与解锁都只针对本次会话；异常/失败路径也必须走一遍，
                # 否则穿透层会永久停在挂起状态（旧版正是「失焦一次就再也不显示」）。
                if err_text:
                    self._log(err_text)
                self.suspension.restore(ticket)
                self.session_guard.end(owner)
                self._active_session_id = max(self._active_session_id, session_id)
                self._after_capture(owner, bbox, img)

            self._caller.call(finish)

        threading.Thread(target=capture_job, daemon=True).start()

    def _after_capture(self, owner: str, bbox, img: Optional[Any]) -> None:
        # 挂起恢复已在 finish() 完成，这里只负责分发后续处理
        if img is None:
            return
        if owner == "immersive":
            self._run_immersive_pipeline(bbox, img)
        elif owner == "workbench":
            self._open_workbench(bbox, img)
        elif owner == "penetrating":
            self._start_penetrating(bbox, img)
        elif owner == "slot1":
            self._slot1_archive(img)

    # ===== 模块一：单次原地浸染 =====
    def start_immersive(self) -> None:
        self._immersive_token += 1
        self._open_selector("immersive", "immersive")

    def _run_immersive_pipeline(self, bbox, img: Any) -> None:
        target = str(self.config.settings.get("overlay_target_lang", "zh-CN"))
        token = self._immersive_token
        self._show_busy(bbox, "正在 OCR 识别并翻译…")

        def job() -> None:
            rendered, src, trans, note = self._ocr_translate_render(img, target, "ImmersiveOverlay(Alt+Q)")
            self._caller.call(lambda: self._show_immersive(bbox, img, rendered, src, trans, note, token))

        threading.Thread(target=job, daemon=True).start()

    def _show_immersive(self, bbox, original_img: Any, rendered: Optional[Any], src: str, trans: str, note: str, token: int = -1) -> None:
        if token >= 0 and token != self._immersive_token:
            return  # 用户已开始新一轮框选，旧结果直接丢弃，绝不弹出幽灵层
        self._close_busy()
        if rendered is None:
            self._log(f"原地浸染取消：{note}")
            self._notify(bbox, f"未识别到可翻译文字：{note}", 3000)
            return
        logical = self._logical_rect(bbox)
        self._immersive_ctx = {
            "bbox": bbox,
            "original": original_img,
            "rendered": rendered,
            "source": src,
            "translation": trans,
        }
        if self.mouse_hook:
            self.mouse_hook.set_enabled(True)
        self.immersive = ImmersiveOverlay(rendered, logical, on_dismiss=self._dismiss_immersive)
        self.immersive.show()
        self.immersive.activateWindow()
        self._log(f"原地浸染已生效（{note}）：阅读完毕后【双击任意位置】或按 Esc 销毁，原图与译文将自动归档翻译墙")

    def _dismiss_immersive(self) -> None:
        """销毁浸染层的同一毫秒把原图+译文静默推入翻译墙（需求原文强绑定）"""
        if self.immersive is None:
            return
        ctx = getattr(self, "_immersive_ctx", None)
        self.immersive = None
        if self.mouse_hook:
            self.mouse_hook.set_enabled(False)
        if not ctx:
            return
        try:
            wall_img_dir = self.config.data_dir / "wall_images"
            wall_img_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            orig_path = wall_img_dir / f"浸染原图_{ts}.png"
            rend_path = wall_img_dir / f"浸染译文_{ts}.png"
            ctx["original"].save(str(orig_path), format="PNG")
            ctx["rendered"].save(str(rend_path), format="PNG")
            wall_id = self.config.add_wall_item(
                source_text=ctx["source"] or "（OCR 无文本）",
                translated_text=ctx["translation"] or "（无译文）",
                back_translation="",
                engine_name="RapidOCR + Cryptic 翻译引擎",
                trigger_source="ImmersiveOverlay(Alt+Q 单次原地浸染)",
                image_original=str(orig_path),
                image_rendered=str(rend_path),
            )
            self._log(f"浸染层已销毁，本次翻译已静默归档翻译墙 -> #{wall_id}")
            if hasattr(self.window, "refresh_wall_list"):
                self.window.refresh_wall_list(animate_last=True)
        except Exception as exc:
            self._log(f"浸染归档失败: {type(exc).__name__}: {exc}")

    # ===== 模块二：截图工作台 =====
    def start_workbench(self) -> None:
        self._open_selector("workbench", "workbench")

    def _open_workbench(self, bbox, img: Any) -> None:
        if not HAS_OVERLAY_VIEWS:
            self._log("截图工作台视图模块加载失败，无法打开")
            return
        target = str(self.config.settings.get("overlay_target_lang", "zh-CN"))

        def workbench_translate(pil_image: Any, lang: str):
            def job() -> None:
                try:
                    rendered, src, trans, note = self._ocr_translate_render(pil_image, lang, "ScreenshotWorkbench")
                except Exception as exc:
                    rendered, note = None, f"翻译失败: {type(exc).__name__}: {exc}"
                self._caller.call(lambda: self._workbench_apply_translate(rendered, note))

            threading.Thread(target=job, daemon=True).start()
            return None, "正在后台 OCR+翻译..."

        logical = self._logical_rect(bbox)
        state = dict(self.config.settings.get("workbench_state", {}) or {})
        lang_label = str(OFFICIAL_LANGS.get(target, {}).get("label") or ("中文简体" if target.startswith("zh") else target))
        self.workbench = ScreenshotWorkbench(
            base_image=img,
            initial_state=state,
            ocr_translate_fn=workbench_translate,
            on_status=self._log,
            on_saved=self._on_workbench_saved,
            on_reselect=self._workbench_reselect,
            save_dir_resolver=lambda: self.screenshot_policy.ensure_dir(),
            target_lang=target,
            target_lang_display=lang_label,
        )
        # 工作台贴着选区左上角浮出，但要夹在屏幕可用区域内，避免选屏底时工具栏跑出屏幕
        self.workbench.adjustSize()
        try:
            screen = QApplication.screenAt(logical.center()) or QApplication.primaryScreen()
            avail = screen.availableGeometry()
            wb = self.workbench.frameGeometry()
            wx = min(max(avail.left() + 8, logical.x()), max(avail.left() + 8, avail.right() - wb.width() - 8))
            wy = min(max(avail.top() + 8, logical.y()), max(avail.top() + 8, avail.bottom() - wb.height() - 8))
            self.workbench.move(wx, wy)
        except Exception:
            self.workbench.move(max(0, logical.x()), max(0, logical.y()))
        self.workbench.show()
        self.workbench.activateWindow()
        self._log("截图工作台已打开：标注保存在最上层；保存只进剪贴板与【截图记录】隔离文件夹，绝不进翻译墙")

    def _workbench_apply_translate(self, rendered, note: str) -> None:
        if self.workbench is None:
            return
        self.workbench._apply_translate_result(rendered, note)

    def _on_workbench_saved(self, path: str) -> None:
        if self.workbench is not None:
            self.config.settings["workbench_state"] = self.workbench.current_state()
            self.config.save_settings()
            self.workbench = None
        self._log(f"截图已静默保存（物理隔离）：{path}；已同步写入系统剪贴板；翻译墙不收录该文件夹任何变动")

    def _workbench_reselect(self) -> None:
        self.workbench = None
        self.start_workbench()

    # ===== 模块三：实时穿透 =====
    def toggle_penetrating(self) -> None:
        if self.pen_session is not None:
            self.close_penetrating()
            return
        self._pen_token += 1
        self._open_selector("penetrating", "penetrating")

    def _start_penetrating(self, bbox, img: Any) -> None:
        if not HAS_OVERLAY_VIEWS:
            self._log("穿透层视图模块加载失败，无法开启")
            return
        target = str(self.config.settings.get("overlay_target_lang", "zh-CN"))
        token = self._pen_token
        self._show_busy(bbox, "正在 OCR 识别并锁定区域…")

        def job() -> None:
            rendered, src, trans, note = self._ocr_translate_render(
                img, target, "PenetratingOverlay(Alt+Z)", transparent=True
            )
            self._caller.call(lambda: self._show_penetrating(bbox, img, rendered, src, trans, note, token))

        threading.Thread(target=job, daemon=True).start()

    def _show_penetrating(self, bbox, original_img, rendered: Optional[Any], src: str, trans: str, note: str, token: int = -1) -> None:
        if token >= 0 and token != self._pen_token:
            return
        self._close_busy()
        if rendered is None:
            self._log(f"实时穿透取消：{note}")
            self._notify(bbox, f"区域翻译未完成：{note}", 3200)
            return
        self._pen_last = (src, trans)
        logical = self._logical_rect(bbox)
        self.pen_session = PenetratingSession(
            bbox_physical=bbox,
            logical_rect=logical,
            initial_image=rendered,
            refresh_fn=self._pen_refresh_safe,
            on_status=self._log,
            on_closed=self._on_pen_closed,
            on_pin_wall=self._pin_penetrating,
            dispatch=self._caller.call,
            baseline_digest=image_digest(original_img),
        )
        self.suspension.register("penetrating", hide_fn=self.pen_session.suspend, show_fn=self.pen_session.resume)
        self.pen_session.start()

    def _pen_refresh_safe(self, pil_image: Any):
        try:
            rendered, src, trans, note = self._ocr_translate_render(
                pil_image,
                str(self.config.settings.get("overlay_target_lang", "zh-CN")),
                "PenetratingOverlay(防抖重绘)",
                transparent=True,
            )
            if rendered is not None:
                self._pen_last = (src, trans)
                return rendered, note
            return None, note
        except Exception as exc:
            return None, f"重绘失败: {type(exc).__name__}: {exc}"

    def _on_pen_closed(self, session) -> None:
        self.suspension.unregister("penetrating")
        self.pen_session = None
        self._log("模块三实时穿透已关闭（阅后即焚，未产生翻译墙记录）")

    def _pin_penetrating(self, session) -> None:
        src, trans = self._pen_last
        wall_id = self.config.add_wall_item(
            source_text=src or "（无文本）",
            translated_text=trans or "（无译文）",
            back_translation="",
            engine_name="RapidOCR + Cryptic 翻译引擎",
            trigger_source=f"PenetratingOverlay(📌 手动钉入 #{session.pin_count})",
        )
        self._log(f"当前穿透译文已手动钉入翻译墙 -> #{wall_id}")
        if hasattr(self.window, "refresh_wall_list"):
            self.window.refresh_wall_list(animate_last=True)

    def close_penetrating(self) -> None:
        if self.pen_session is not None:
            self.pen_session.close()

    # ===== 预留槽位 #1：截图框选直接静默上墙（真实 OCR） =====
    def slot1_ocr_to_wall(self) -> None:
        self._open_selector("slot1", "slot1")

    def _slot1_archive(self, img: Any) -> None:
        target = str(self.config.settings.get("overlay_target_lang", "zh-CN"))

        def job() -> None:
            rendered, src, trans, note = self._ocr_translate_render(img, target, "ReservedSlot1(截图静默上墙)")
            self._caller.call(lambda: self._slot1_archive_done(src, trans, note))

        threading.Thread(target=job, daemon=True).start()

    def _slot1_archive_done(self, src: str, trans: str, note: str) -> None:
        if not src:
            self._log(f"槽位#1 静默上墙取消：{note}")
            return
        wall_id = self.config.add_wall_item(
            source_text=src,
            translated_text=trans,
            back_translation="",
            engine_name="RapidOCR + Cryptic 翻译引擎",
            trigger_source="ReservedSlot1(截图框选直接静默上墙)",
        )
        self._log(f"槽位#1 截图 OCR 直接静默上墙完成 -> #{wall_id}（{note}）")
        if hasattr(self.window, "refresh_wall_list"):
            self.window.refresh_wall_list(animate_last=True)

    # ===== 老板键（含全部悬浮层） =====
    def boss_key_toggle(self) -> bool:
        hide = not bool(self.window.is_window_hidden_by_boss_key)
        self.window.is_window_hidden_by_boss_key = hide
        if hide:
            self.suspension.boss_hide_all()
            self.window.hide()
            self._log("老板键：已秒隐主窗口与全部悬浮层")
        else:
            self.window.show()
            self.suspension.boss_restore_all()
            self._log("老板键：已恢复主窗口与全部悬浮层")
        return hide

    # ===== 修改截图记录目录 =====
    def set_screenshot_dir(self, new_dir: str) -> None:
        self.config.settings["screenshot_dir"] = new_dir
        self.config.save_settings()
        self.screenshot_policy = ScreenshotFolderPolicy(self.config.data_dir, new_dir)
        self.screenshot_policy.ensure_dir()
        self._log(f"【截图记录】隔离文件夹已更新为：{self.screenshot_policy.resolve_dir()}")

    # ===== 坐标与收尾 =====
    def _logical_rect(self, bbox) -> QRect:
        """物理 bbox -> Qt 逻辑矩形：混合 DPI 下按「物理重叠面积最大的屏」的 DPR 逐屏反算；
        描述符不可用时回退主屏单一 DPR 换算（与旧版一致）。"""
        screens = dpi_mapping.collect_screen_descriptors()
        if screens:
            x, y, w, h = screen_capture.physical_bbox_to_logical_rect_multi(bbox, screens)
            return QRect(int(x), int(y), int(w), int(h))
        app = QApplication.instance()
        screen = app.primaryScreen()
        return screen_capture.physical_bbox_to_logical_rect(bbox, screen.virtualGeometry(), screen.devicePixelRatio())

    def shutdown(self) -> None:
        if self.pen_session is not None:
            self.pen_session.close()
        if self.hotkey_service is not None:
            self.hotkey_service.unregister_all()
        if self.kb_hook:
            self.kb_hook.uninstall()
        if self.mouse_hook:
            self.mouse_hook.uninstall()
