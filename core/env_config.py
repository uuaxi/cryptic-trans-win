#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
环境变量配置、免费可商用中文字体加载与本地原子持久化存储中心
严格遵循：
1. 所有密钥一律通过环境变量 os.getenv() 占位读取，绝不硬编码明文。
2. 状态存储采用原子 JSON 写入，并以线程锁和协作式跨进程文件锁保护完整读改写事务。
"""
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .file_lock import get_file_lock

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


# ===== 版本标识（单一事实来源：main.py / settings_window.py / 发布文档统一引用）=====
APP_NAME = "Cryptic 翻译助手"
APP_VERSION = "V1.2.4"
APP_BUILD = "20261125"
APP_TITLE_FULL = f"{APP_NAME} {APP_VERSION}"

# 字体优先级（严格对齐《软件通用要求》「标准字体」条款）：
#   英文/数字强制 SF Pro (Display/Text)，中文统一苹方 (PingFang SC)。
# 旧版列表里连 PingFang SC 都不存在、且以 Microsoft YaHei 兜底，属规范违反项，已修正。
# 排列策略：先苹果官方栈（macOS 原生命中）→ 鸿蒙/安卓官方栈 → 开源思源 → 最后才兜底雅黑
# （雅黑仅在极端 Windows 无苹方/无思源环境作为最后逃生舱，不再作为首选）。
UI_FONT_STACK: List[str] = [
    "SF Pro Display",       # 英文/数字大字号首选（Apple 官方）
    "SF Pro Text",          # 英文/数字正文首选（Apple 官方）
    "PingFang SC",          # 中文首选（Apple 官方，规范点名）
    "HarmonyOS Sans SC",    # 鸿蒙官方无衬线（免费商用）
    "Noto Sans SC",         # 思源黑体（免费商用，跨平台覆盖最广）
    "Source Han Sans SC",   # 思源黑体别名（Adobe 命名）
    "MiSans",               # 小米官方（免费商用）
    "Alibaba PuHuiTi 2.0",  # 阿里普惠体（免费商用）
    "Microsoft YaHei",      # 最后兜底：仅在上述全部缺失时使用
    "Droid Sans Fallback",  # 终极兜底（Android 无字库环境）
]

# 兼容旧引用名（多处代码仍以 FREE_COMMERCIAL_CJK_FONTS[0] 取首选）
FREE_COMMERCIAL_CJK_FONTS: List[str] = UI_FONT_STACK

# ===== 翻译墙容量策略 =====
WALL_MAX_FREE = 30                      # 免费用户固定 30 条（超出淘汰最旧一条）
WALL_MAX_VIP_CHOICES = (50, 100, 200)   # 付费 VIP 可选上限
WALL_MAX_VIP_DEFAULT = 50

# ===== 侧栏快捷选择：官方语言表（国旗 + 短名） =====
OFFICIAL_LANGS: Dict[str, Dict[str, str]] = {
    "en":    {"label": "英式英语", "flag": "🇬🇧", "prompt_name": "British English"},
    "en-US": {"label": "美式英语", "flag": "🇺🇸", "prompt_name": "American English"},
    "zh":    {"label": "中文简体", "flag": "🇨🇳", "prompt_name": "Simplified Chinese"},
    "ja":    {"label": "标准日语", "flag": "🇯🇵", "prompt_name": "Japanese"},
    "ms":    {"label": "马来西亚语", "flag": "🇲🇾", "prompt_name": "Malay"},
}
FALLBACK_TARGET_LANG = "zh-CN"          # 侧栏取消选择后回落到的默认官方语言（中文用户主流去向；默认 en 曾让英文输入原样回显，用户感知为「翻译坏了」）
DEFAULT_PERSONA_ICON = "👧"             # 自定义翻译未设置图标时的默认少女 logo



# ===== 授权验证：仅信任服务端 Ed25519 权益凭证或商户 Ed25519 离线卡密 =====
def compute_vip_receipt(user_dict: Dict[str, Any]) -> str:
    """Deprecated: 客户端不再签发自身 VIP 收据。保留符号仅用于旧版本兼容。"""
    return ""


def verify_vip_receipt(user_dict: Dict[str, Any], expected_hwid: str = "") -> bool:
    """旧版共享 HMAC 收据不再作为授权依据；仅接受非权益免费态。"""
    if not isinstance(user_dict, dict):
        return False
    try:
        return (
            int(user_dict.get("is_paid_vip", 0) or 0) == 0
            and not bool(user_dict.get("is_lifetime", False))
            and not str(user_dict.get("entitlement_token", "") or "").strip()
            and not str(user_dict.get("license_key", "") or "").strip()
        )
    except Exception:
        return False


def is_user_vip_active(
    user_dict: Dict[str, Any],
    expected_hwid: str = "",
    now_ts: Optional[float] = None,
) -> tuple[bool, bool]:
    """只按公钥驗签的云端权益凭证或商户签名卡密判定会员状态。"""
    if not isinstance(user_dict, dict):
        return False, False
    now = time.time() if now_ts is None else float(now_ts)
    token = str(user_dict.get("entitlement_token", "") or "").strip()
    if token:
        try:
            from .entitlements import verify_entitlement_token
            claims = verify_entitlement_token(token, expected_hwid, now)
            lifetime = claims.get("is_lifetime") is True
            active = lifetime or float(claims.get("expires_at", 0) or 0) > now
            paid = claims.get("is_paid_vip") is True
            return bool(active), bool(active and paid)
        except Exception:
            pass
    # 商户离线 Ed25519 卡密。该路径不使用客户端共享密钥。
    license_key = str(user_dict.get("license_key", "") or "").strip()
    if license_key:
        try:
            from .license_client import verify_license_key
            ok, _msg, expiry = verify_license_key(license_key, expected_hwid or str(user_dict.get("hwid", "")))
            if ok:
                return True, True
        except Exception:
            pass
    return False, False

class StateUpdate:
    """update_state 的返回值包装：value = 对外结果，dirty = 是否需要落盘。"""

    __slots__ = ("value", "dirty")

    def __init__(self, value: Any = None, dirty: bool = True) -> None:
        self.value = value
        self.dirty = bool(dirty)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"StateUpdate(value={self.value!r}, dirty={self.dirty})"


def crash_log_dir() -> Path:
    """崩溃日志目录（与 AppConfig 数据目录同一套解析，供全局异常钩子在 AppConfig 之外使用）"""
    try:
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).resolve().parent / "data"
            try:
                base.mkdir(parents=True, exist_ok=True)
                (base / ".write_test").touch()
                (base / ".write_test").unlink()
            except Exception:
                appdata = os.getenv("APPDATA") or os.getenv("LOCALAPPDATA") or str(Path.home())
                base = Path(appdata) / "Cryptic" / "data"
        else:
            base = (Path(__file__).resolve().parent.parent / "data").resolve()
        logs = base / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        return logs
    except Exception:
        return Path(os.getenv("TEMP", ".")) / "cryptic_crash_logs"


class AppConfig:
    """全局运行期与环境变量配置管理"""

    _io_lock = threading.RLock()

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        import sys
        if data_dir is not None:
            base = Path(data_dir).resolve()
        elif getattr(sys, "frozen", False):
            # PyInstaller 打包环境：必须锁定到持久化可写目录，严禁落在 %TEMP%\_MEIxxxx 解包目录
            exe_dir = Path(sys.executable).resolve().parent
            portable_data = exe_dir / "data"
            is_writable = False
            try:
                portable_data.mkdir(parents=True, exist_ok=True)
                test_file = portable_data / ".write_test"
                test_file.touch()
                test_file.unlink()
                is_writable = True
            except Exception:
                is_writable = False

            if is_writable:
                base = portable_data
            else:
                appdata = os.getenv("APPDATA") or os.getenv("LOCALAPPDATA") or str(Path.home())
                base = Path(appdata) / "Cryptic" / "data"
        else:
            base = (Path(__file__).resolve().parent.parent / "data").resolve()

        base.mkdir(parents=True, exist_ok=True)
        self.data_dir: Path = base
        self.settings_file: Path = self.data_dir / "app_settings.json"
        self.state_file: Path = self.data_dir / "cryptic_state.json"
        self._state_process_lock = get_file_lock(
            self.state_file.with_suffix(self.state_file.suffix + ".lock")
        )
        # 启动期非致命告警（凭据库重建 / 迁移失败等），由界面读取后以 Toast 提示，
        # 绝不因这些可恢复问题阻断启动（审计 C5）。
        self.startup_warnings: List[str] = []
        self._legacy_key_migrated: bool = True

        # 所有敏感密钥统一通过 os.getenv 占位读取
        self.deepseek_api_key: str = os.getenv("CRYPTIC_DEEPSEEK_API_KEY", "")
        self.deepseek_base_url: str = os.getenv("CRYPTIC_DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
        self.qwen_api_key: str = os.getenv("CRYPTIC_QWEN_API_KEY", "")
        self.openai_api_key: str = os.getenv("CRYPTIC_OPENAI_API_KEY", "")
        self.trc20_wallet: str = os.getenv("CRYPTIC_TRC20_WALLET", "").strip()
        self.trongrid_api_key: str = os.getenv("CRYPTIC_TRONGRID_API_KEY", "")
        self.worker_url: str = os.getenv("CRYPTIC_CLOUDFLARE_WORKER_URL", "").strip()
        chosen_font = os.getenv("CRYPTIC_UI_FONT_FAMILY", "")
        if not chosen_font:
            try:
                from PySide6.QtCore import QCoreApplication
                from PySide6.QtGui import QFontDatabase
                # 既有潜伏缺陷（Round 18 发现并修复）：Qt6 的 QFontDatabase.families()
                # 必须存在 QGuiApplication 实例，否则 Qt 原生 abort（0xC0000409），
                # Python 的 try/except 拦不住。无头环境（pytest/脚本）直接跳过字体探测，
                # 回退 FREE_COMMERCIAL_CJK_FONTS 首选——这正是字体未找到时的既定兜底。
                if QCoreApplication.instance() is not None:
                    fams = set(QFontDatabase.families())
                    for candidate in FREE_COMMERCIAL_CJK_FONTS:
                        if candidate in fams:
                            chosen_font = candidate
                            break
            except Exception:
                pass
        self.font_family: str = chosen_font or FREE_COMMERCIAL_CJK_FONTS[0]

        self._ensure_state_store()
        self.settings: Dict[str, Any] = self.load_settings()
        from .secure_store import SecretStore
        self.secret_store = SecretStore(self.data_dir)
        # 迁移旧版本明文 API Key 至 DPAPI/受限权限凭据库，并从 JSON 移除。
        # 关键（审计 C5）：只有「加密库写入成功」之后才允许从设置里删掉明文；
        # 写入失败时保留明文并在下次启动重试，绝不把用户密钥搞丢。
        legacy_key = str(self.settings.get("custom_api_key", "") or "").strip()
        if legacy_key:
            try:
                stored_key = self.secret_store.get("custom_api_key")
                if not stored_key:
                    self.secret_store.set("custom_api_key", legacy_key)
                    self._legacy_key_migrated = True
                elif stored_key == legacy_key:
                    self._legacy_key_migrated = True
                else:
                    # 两份都非空且不同：先把旧值保存在安全凭据库备用槽位，
                    # 再允许清除 settings JSON 中的明文副本。
                    conflict_slot = "custom_api_key_legacy_conflict"
                    for suffix in range(1, 101):
                        alternate = self.secret_store.get(conflict_slot)
                        if not alternate or alternate == legacy_key:
                            if not alternate:
                                self.secret_store.set(conflict_slot, legacy_key)
                            break
                        conflict_slot = f"custom_api_key_legacy_conflict_{suffix + 1}"
                    else:
                        raise RuntimeError("API Key 冲突备份槽位已满")
                    self._legacy_key_migrated = True
                    self.startup_warnings.append(
                        "检测到安全凭据库与旧设置中的 API Key 冲突；当前继续使用安全凭据库主值，"
                        "旧设置值已加密保存在备用凭据项；确认当前配置后保存一次翻译引擎设置即可清理备用值"
                    )
            except Exception as exc:
                self._legacy_key_migrated = False
                self.startup_warnings.append(
                    f"API Key 安全迁移未完成（{type(exc).__name__}），已保留原值，下次启动会重试"
                )
            self.save_settings()
        # 凭据库损坏自愈提示（审计 C5）
        for event in getattr(self.secret_store, "corruption_events", []):
            self.startup_warnings.append(f"安全凭据库已自动重建：{event}")

        # 真实硬件指纹确保与持久化（防漂移 + 旧占位 HWID 迁移）
        from .hwid import ensure_hwid
        old_hwid = str(self.settings.get("hwid", "") or "").strip().upper()
        real_hwid = ensure_hwid(self.settings, save_hook=self.save_settings)
        if old_hwid and old_hwid != real_hwid:
            self._migrate_legacy_hwid(old_hwid, real_hwid)

    def _migrate_legacy_hwid(self, old_hwid: str, new_hwid: str) -> None:
        """当旧占位指纹升级为真实硬件指纹时，无损迁移 users 与 orders 记录"""
        with self._io_lock, self._state_process_lock:
            try:
                state = self.load_state()
                users = state.setdefault("users", {})
                if old_hwid in users and new_hwid not in users:
                    old_u = users.pop(old_hwid)
                    was_valid = verify_vip_receipt(old_u, old_hwid)
                    old_u["hwid"] = new_hwid
                    if was_valid:
                        old_u["vip_receipt"] = compute_vip_receipt(old_u)
                    users[new_hwid] = old_u
                orders = state.setdefault("orders", {})
                for order in orders.values():
                    if isinstance(order, dict) and order.get("hwid") == old_hwid:
                        order["hwid"] = new_hwid
                self.save_state(state)
            except Exception:
                pass

    def _default_state(self) -> Dict[str, Any]:
        return {
            "next_wall_id": 1,
            "translation_wall": [],
            "users": {},
            "orders": {},
            "referral_logs": {},
        }

    def _ensure_state_store(self) -> None:
        with self._io_lock, self._state_process_lock:
            if not self.state_file.exists():
                self.save_state(self._default_state())

    @staticmethod
    def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
        import tempfile
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        # Keep last known-good copy before replacing the primary file.
        if path.exists():
            backup = path.with_suffix(path.suffix + ".bak")
            backup_tmp = ""
            try:
                backup_fd, backup_tmp = tempfile.mkstemp(
                    prefix=f".{backup.name}.", suffix=".tmp", dir=str(path.parent)
                )
                with os.fdopen(backup_fd, "wb") as f:
                    f.write(path.read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(backup_tmp, backup)
                backup_tmp = ""
                if os.name == "posix":
                    os.chmod(backup, 0o600)
            except OSError:
                pass
            finally:
                if backup_tmp:
                    try:
                        os.unlink(backup_tmp)
                    except FileNotFoundError:
                        pass
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
            try:
                dir_fd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass

    def _read_json_with_backup(self, path: Path) -> Optional[Dict[str, Any]]:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            # Preserve damaged data for recovery instead of silently overwriting it.
            stamp = time.strftime("%Y%m%d-%H%M%S")
            corrupt_path = path.with_name(path.name + f".corrupt-{stamp}")
            try:
                os.replace(path, corrupt_path)
            except OSError:
                pass
            backup = path.with_suffix(path.suffix + ".bak")
            if backup.exists():
                try:
                    recovered = json.loads(backup.read_text(encoding="utf-8"))
                    if isinstance(recovered, dict):
                        self._atomic_write_json(path, recovered)
                        return recovered
                except Exception:
                    pass
            return None

    # 状态文件必须存在的子结构：缺哪个补哪个，其余字段原样保留（审计 C9）
    _STATE_SUBSTRUCTS: Dict[str, Any] = {
        "users": dict,
        "orders": dict,
        "referral_logs": dict,
        "translation_wall": list,
    }

    def _migrate_state(self, data: Dict[str, Any]) -> bool:
        """增量迁移：只补缺失字段，绝不因为缺 users 就把 orders / 翻译墙清空。"""
        changed = False
        for key, factory in self._STATE_SUBSTRUCTS.items():
            value = data.get(key)
            if not isinstance(value, factory):
                # 类型不对（例如被人工改成 null/字符串）时补默认值，但不动其它字段
                data[key] = factory()
                changed = True
        try:
            next_id = int(data.get("next_wall_id", 0) or 0)
        except (TypeError, ValueError):
            next_id = 0
        max_id = 0
        for item in data.get("translation_wall", []) or []:
            if isinstance(item, dict):
                try:
                    max_id = max(max_id, int(item.get("id", 0) or 0))
                except (TypeError, ValueError):
                    continue
        if next_id <= max_id:
            data["next_wall_id"] = max_id + 1
            changed = True
        return changed

    def load_state(self) -> Dict[str, Any]:
        with self._io_lock, self._state_process_lock:
            data = self._read_json_with_backup(self.state_file)
            if isinstance(data, dict):
                if self._migrate_state(data):
                    self.save_state(data)
                self._sanitize_legacy_wall(data)
                return data
            state = self._default_state()
            self.save_state(state)
            return state

    def update_state(self, mutator) -> Any:
        """原子「读-改-写」：整段持锁，杜绝 load / save 之间的丢失更新（审计 C6）。

        mutator(state) 返回 StateUpdate(value, dirty)；dirty=True 才落盘，
        返回 None 等价于「未改动」。线程锁与路径级跨进程锁覆盖完整读改写区间。
        """
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            outcome = mutator(state)
            if outcome is None:
                return None
            dirty = bool(getattr(outcome, "dirty", True))
            if dirty:
                self.save_state(state)
            return getattr(outcome, "value", outcome)

    # 历史版本离线引擎会给译文加 "[中文离线译文] "/"[EN-Offline] " 前缀；启动时静默剥离旧污染
    _LEGACY_PREFIXES = ("[中文离线译文] ", "[EN-Offline] ", "[中文离线译文]", "[EN-Offline]")

    def _sanitize_legacy_wall(self, data: Dict[str, Any]) -> None:
        changed = False
        for item in data.get("translation_wall", []) or []:
            if not isinstance(item, dict):
                continue
            for key in ("translated_text", "back_translation"):
                text = str(item.get(key, "") or "")
                stripped = text
                while stripped.startswith(self._LEGACY_PREFIXES):
                    for p in self._LEGACY_PREFIXES:
                        if stripped.startswith(p):
                            stripped = stripped[len(p):]
                            break
                if stripped != text:
                    item[key] = stripped
                    changed = True
        if changed:
            self.save_state(data)

    def save_state(self, state: Dict[str, Any]) -> None:
        with self._io_lock, self._state_process_lock:
            self._atomic_write_json(self.state_file, state)

    def default_settings(self) -> Dict[str, Any]:
        return {
            "version": "1.0.0",
            "ui_language": "zh-CN",
            "font_family": self.font_family,
            "source_lang": "auto",
            "target_lang": FALLBACK_TARGET_LANG,
            "overlay_target_lang": "zh-CN",
            "ui_theme": "dark",
            "domain_mode": "职场商务",
            "offline_mode": False,
            "reduce_motion": False,
            "hwid": "",
            "screenshot_dir": "",
            "wall_max_cards": WALL_MAX_VIP_DEFAULT,
            "custom_bg": "",
            "translation_engine": "google_gtx",
            "custom_base_url": "",
            "custom_model": "",
            "quick_select": {
                "enabled": True,
                "official": {"en": True, "en-US": True, "zh": True, "ja": False, "ms": False},
                "builtin": {
                    "职场商务": True, "学术论文": True, "跨境电商": True,
                    "游戏黑话": True, "日常口语": True, "代码技术": True,
                },
                "customs": [],
                "order": [],
                "icon_overrides": {},
            },
            "workbench_state": {"tool": "arrow", "color": "#FF3B30", "translate_on": False, "target_lang": "zh-CN"},
            "hotkeys": {
                "DirectToWall": {"modifier": "Ctrl", "keys": ["Q"], "desc": "直接上翻译墙（零弹窗静默上墙）"},
                "DoubleCtrlTranslate": {"modifier": "Ctrl", "keys": ["Ctrl"], "desc": "双击 Ctrl 输入框直接替换上屏"},
                "ScreenshotInPlace": {"modifier": "Alt", "keys": ["Q"], "desc": "模块一：单次原地浸染翻译（即用即走+归档翻译墙）"},
                "ScreenshotWorkbench": {"modifier": "Alt", "keys": ["S"], "desc": "模块二：翻译与标注截图工作台（物理隔离归档）"},
                "ScreenshotWorkbenchAlias": {"modifier": "Alt", "keys": ["A"], "desc": "模块二备用触发键（与 Alt+S 等效）"},
                "FullScreenClickThrough": {"modifier": "Alt", "keys": ["Z"], "desc": "模块三：实时穿透区域翻译（再次 Alt+Z 关闭）"},
                # V1.2.4（审计 C3）：默认键从 Ctrl+K+N 挪走——Ctrl+K 是 VSCode 命令面板、
                # 浏览器搜索等大量软件的常用快捷键，默认占用会直接抢走用户按键。
                "ReservedSlot1": {"modifier": "Alt", "keys": ["1"], "desc": "预留槽位 #1：截图框选直接静默上墙"},
                "ReservedSlot2": {"modifier": "Alt", "keys": ["2"], "desc": "预留槽位 #2：复制最新一条翻译墙译文"},
                "ReservedSlot3": {"modifier": "Alt", "keys": ["3"], "desc": "预留槽位 #3：老板键秒隐/恢复全部窗口"},
                "ReservedSlot4": {"modifier": "Alt", "keys": ["4"], "desc": "预留槽位 #4：切换电商客服/游戏/商务模式"},
                "ReservedSlot5": {"modifier": "Alt", "keys": ["5"], "desc": "预留槽位 #5：清空翻译墙历史并释放缓存"},
                "WakeWall": {"modifier": "Alt", "keys": ["W"], "desc": "全局唤起：后台一键拉起翻译墙并直达输入框，再按隐藏"},
            },
        }

    # 旧版默认键位 → V1.2.4 新默认（只迁移「从未改过」的项，用户自定义键一律保留）
    _LEGACY_DEFAULT_CHORDS = {
        "ReservedSlot1": ("Ctrl", ["K", "1"], "Alt", ["1"]),
        "ReservedSlot2": ("Ctrl", ["K", "2"], "Alt", ["2"]),
        "ReservedSlot3": ("Ctrl", ["K", "3"], "Alt", ["3"]),
        "ReservedSlot4": ("Ctrl", ["K", "4"], "Alt", ["4"]),
        "ReservedSlot5": ("Ctrl", ["K", "5"], "Alt", ["5"]),
    }

    @classmethod
    def _migrate_hotkey_defaults(cls, merged: Dict[str, Any], saved: Dict[str, Any]) -> Dict[str, Any]:
        for action_id, (old_mod, old_keys, new_mod, new_keys) in cls._LEGACY_DEFAULT_CHORDS.items():
            item = saved.get(action_id)
            if not isinstance(item, dict):
                continue
            if str(item.get("modifier", "")).capitalize() == old_mod and [str(k).upper() for k in item.get("keys", [])] == old_keys:
                merged[action_id] = dict(merged.get(action_id, {}))
                merged[action_id]["modifier"] = new_mod
                merged[action_id]["keys"] = list(new_keys)
        return merged

    def load_settings(self) -> Dict[str, Any]:
        with self._io_lock:
            data = self._read_json_with_backup(self.settings_file)
            if isinstance(data, dict):
                merged = self.default_settings()
                merged.update(data)
                if isinstance(data.get("hotkeys"), dict):
                    merged_hk = self.default_settings()["hotkeys"]
                    merged_hk.update(data["hotkeys"])
                    merged["hotkeys"] = self._migrate_hotkey_defaults(merged_hk, data["hotkeys"])
                if isinstance(data.get("quick_select"), dict):
                    merged_qs = self.default_settings()["quick_select"]
                    merged_qs.update(data["quick_select"])
                    merged["quick_select"] = merged_qs
                return merged
            defaults = self.default_settings()
            self.save_settings(defaults)
            return defaults

    def save_settings(self, new_settings: Optional[Dict[str, Any]] = None) -> None:
        with self._io_lock:
            if new_settings is not None:
                self.settings = new_settings
            # Never serialize API credentials into app_settings.json.
            # 例外：迁移到加密库失败时保留明文，避免直接丢掉用户唯一的密钥副本。
            if getattr(self, "_legacy_key_migrated", True):
                self.settings.pop("custom_api_key", None)
            self._atomic_write_json(self.settings_file, self.settings)

    def clear_legacy_api_key_conflicts(self) -> None:
        """在用户显式保存当前翻译引擎配置后，清理已安全备份的旧 Key 副本。"""
        slots = ["custom_api_key_legacy_conflict"] + [
            f"custom_api_key_legacy_conflict_{suffix}" for suffix in range(2, 101)
        ]
        self.secret_store.delete_many(slots)

    # ===== 翻译墙容量：免费固定 30；付费 VIP 按设置 50/100/200 =====
    def wall_capacity(self) -> int:
        try:
            hwid = str(self.settings.get("hwid", "") or "").strip().upper()
            if hwid:
                state = self.load_state()
                user = state.get("users", {}).get(hwid, {})
                active_vip, _paid_active = is_user_vip_active(user, hwid)
                if active_vip:
                    value = int(self.settings.get("wall_max_cards", WALL_MAX_VIP_DEFAULT))
                    return value if value in WALL_MAX_VIP_CHOICES else WALL_MAX_VIP_DEFAULT
        except Exception:
            pass
        return WALL_MAX_FREE

    def add_wall_item(
        self,
        source_text: str,
        translated_text: str,
        back_translation: str,
        engine_name: str,
        trigger_source: str,
        image_original: Optional[str] = None,
        image_rendered: Optional[str] = None,
    ) -> int:
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            wall_id = int(state.get("next_wall_id", 1))
            item = {
                "id": wall_id,
                "source_text": source_text,
                "translated_text": translated_text,
                "back_translation": back_translation,
                "engine_name": engine_name,
                "trigger_source": trigger_source,
                "created_at": time.time(),
            }
            if image_original:
                item["image_original"] = image_original
            if image_rendered:
                item["image_rendered"] = image_rendered
            wall_list = state.setdefault("translation_wall", [])
            if len(wall_list) >= 200:  # 绝对防卡死硬上限
                state["translation_wall"] = wall_list[-199:]
            state["translation_wall"].append(item)
            # 容量策略：免费 30 / VIP 50/100/200，超出立即淘汰最旧一条（行为如常，只是最上方旧气泡消失）
            capacity = self.wall_capacity()
            wall_list = state["translation_wall"]
            if len(wall_list) > capacity:
                state["translation_wall"] = wall_list[len(wall_list) - capacity:]
            state["next_wall_id"] = wall_id + 1
            self.save_state(state)
            return wall_id

    def trim_wall_to_capacity(self) -> int:
        """按当前容量策略淘汰最旧卡片（免费 30 / VIP 50/100/200），返回删除条数"""
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            wall_list = state.setdefault("translation_wall", [])
            capacity = max(1, int(self.wall_capacity()))
            overflow = len(wall_list) - capacity
            if overflow > 0:
                state["translation_wall"] = wall_list[overflow:]
                self.save_state(state)
            return max(0, overflow)

    def delete_wall_item(self, wall_id: int) -> bool:
        """删除翻译墙上指定一条气泡"""
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            wall_list = state.get("translation_wall", [])
            kept = [x for x in wall_list if int(x.get("id", 0)) != int(wall_id)]
            if len(kept) != len(wall_list):
                state["translation_wall"] = kept
                self.save_state(state)
                return True
            return False

    def list_wall_items(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            items = list(state.get("translation_wall", []))
            items.sort(key=lambda x: int(x.get("id", 0)), reverse=True)
            return items[:limit]

    def load_wall_items(self, limit: int = 200) -> List[Dict[str, Any]]:
        """兼容性别名：供主窗口清空前统计条数使用"""
        return self.list_wall_items(limit=limit)

    def clear_wall_items(self) -> int:
        with self._io_lock, self._state_process_lock:
            state = self.load_state()
            deleted = len(state.get("translation_wall", []))
            state["translation_wall"] = []
            self.save_state(state)
            return deleted
