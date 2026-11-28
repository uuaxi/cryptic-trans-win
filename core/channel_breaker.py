# -*- coding: utf-8 -*-
"""
通道熔断器 + 全局并发限速 + 翻译磁盘缓存
（自 Te V6 localGateway 商业级容灾矩阵移植，2026-10-31 融合升级）

设计原则（青龙式稳定规范）：
- 连续失败自动熔断冷却，避免每条消息都干等超时；
- 冷却结束自动半开恢复探测；
- 全局并发限速保护免密通道，防止高频并发触发上游风控；
- 翻译结果磁盘持久化（TTL 24h），命中直接返回，省 API 与延迟。

V1.2.4 修复（审计 C7）：
1. 落盘带时间戳（``{key: [ts, value]}``），跨重启 TTL 真实生效；旧版无时间戳格式
   以文件 mtime 作为基准续期，过期即丢，不再「每次重启永久续期」。
2. 缓存目录不再写死模块常量：由 AppConfig.data_dir 注入，打包后不会落进
   %TEMP%\\_MEIxxxx 解包目录（那里重启即消失、还可能只读）。
3. 写盘失败不再静默吞掉：记录 last_error 供诊断，并在下次成功时自动恢复。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

# ---------- 熔断参数（与 localGateway 对齐） ----------
BREAKER_THRESHOLD = 3              # 连续失败 N 次触发熔断
BREAKER_COOLDOWN_SEC = 60.0        # 冷却 60 秒后半开探测

# ---------- 缓存参数（与 localGateway 对齐） ----------
CACHE_TTL_SEC = 24 * 60 * 60       # 24 小时
CACHE_MAX = 5000                   # 容量上限，超出淘汰最旧

# 默认缓存文件（仅未注入路径时使用；正式运行由 AppConfig.data_dir 注入）
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_CACHE_FILE = _DATA_DIR / "translation_cache.json"
CACHE_FORMAT_VERSION = 2


def cache_key(text: str, target_lang: str, back_lang: str, persona: str = "", engine: str = "") -> str:
    """缓存键：文本+目标语+回翻语+场景人设+引擎模式（防切换人设或大模型后命中旧缓存串味）"""
    raw = f"{text}|{target_lang}|{back_lang}|{persona}|{engine}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


class ChannelBreaker:
    """线程安全的通道熔断器：name -> {fails, open_at}"""

    def __init__(self, threshold: int = BREAKER_THRESHOLD, cooldown_sec: float = BREAKER_COOLDOWN_SEC):
        self._lock = threading.Lock()
        self._threshold = threshold
        self._cooldown = cooldown_sec
        self._channels: Dict[str, dict] = {}

    def is_open(self, name: str) -> bool:
        """熔断开启中（冷却期内跳过该通道）；冷却结束自动半开恢复探测"""
        with self._lock:
            b = self._channels.get(name)
            if not b or not b["open_at"]:
                return False
            if time.time() - b["open_at"] >= self._cooldown:
                b["fails"] = 0
                b["open_at"] = 0.0
                return False
            return True

    def record(self, name: str, ok: bool) -> None:
        """记录通道调用结果；连续失败达阈值即熔断"""
        with self._lock:
            b = self._channels.setdefault(name, {"fails": 0, "open_at": 0.0})
            if ok:
                b["fails"] = 0
                b["open_at"] = 0.0
                return
            b["fails"] += 1
            if b["fails"] >= self._threshold and not b["open_at"]:
                b["open_at"] = time.time()

    def status(self) -> Dict[str, str]:
        """通道健康状态快照：ok / cooling"""
        with self._lock:
            now = time.time()
            return {
                name: ("cooling" if b["open_at"] and now - b["open_at"] < self._cooldown else "ok")
                for name, b in self._channels.items()
            }


class ConcurrencyGate:
    """全局并发限速（保护免密通道，防多会话高频并发触发风控）"""

    def __init__(self, max_concurrent: int = 4):
        self._sem = threading.BoundedSemaphore(max_concurrent)

    def __enter__(self):
        self._sem.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._sem.release()
        return False


class TranslationDiskCache:
    """翻译结果磁盘缓存：TTL 24h，容量 5000，启动加载、落盘节流、覆盖写。

    - ``cache_file``：缓存文件路径（正式运行由 AppConfig.data_dir 注入，打包后可持久化）
    - 测试环境：设 CRYPTIC_DISABLE_DISK_CACHE=1 全局禁用（防测试间/测试与生产相互污染）
    """

    def __init__(self, cache_file: Optional[Path] = None) -> None:
        self._enabled = not os.environ.get("CRYPTIC_DISABLE_DISK_CACHE")
        self._lock = threading.Lock()
        self._mem: Dict[str, Tuple[float, str]] = {}   # key -> (ts, value)
        self._dirty = False
        self._last_flush = 0.0
        self.cache_file: Path = Path(cache_file) if cache_file else _CACHE_FILE
        self.last_error: str = ""
        if self._enabled:
            self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        try:
            if not self.cache_file.exists():
                return
            raw = self.cache_file.read_text(encoding="utf-8")
            data = json.loads(raw)
            try:
                file_mtime = self.cache_file.stat().st_mtime
            except OSError:
                file_mtime = time.time()
            now = time.time()
            loaded: Dict[str, Tuple[float, str]] = {}
            if isinstance(data, dict) and isinstance(data.get("items"), dict):
                data = data["items"]   # 现行包裹格式 {"v": 2, "items": {...}}
            if isinstance(data, dict):
                for k, item in data.items():
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        try:
                            ts = float(item[0])
                        except (TypeError, ValueError):
                            continue
                        loaded[str(k)] = (ts, str(item[1]))
                    elif isinstance(item, str):
                        loaded[str(k)] = (now, item)
            elif isinstance(data, list):
                # 旧版格式 [[k, v], ...]：无时间戳 → 用文件 mtime 作为保守基准，
                # 超过 TTL 的条目直接丢弃（修复「每次重启都续期」）。
                for item in data:
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        loaded[str(item[0])] = (file_mtime, str(item[1]))
            # 启动即清理过期条目，避免内存被无效数据占满
            self._mem = {k: v for k, v in loaded.items() if now - v[0] <= CACHE_TTL_SEC}
        except Exception as exc:
            self._mem = {}
            self.last_error = f"缓存读取失败: {type(exc).__name__}: {exc}"

    def _snapshot(self) -> Dict[str, List[Union[float, str]]]:
        return {k: [ts, v] for k, (ts, v) in self._mem.items()}

    def flush_if_needed(self, min_interval_sec: float = 5.0) -> None:
        """节流落盘：距上次落盘超 min_interval 且有脏数据才写盘（防每条消息都写磁盘）"""
        if not self._enabled:
            return
        with self._lock:
            if not self._dirty or (time.time() - self._last_flush) < min_interval_sec:
                return
            snapshot = self._snapshot()
            self._dirty = False
            self._last_flush = time.time()
            target = self.cache_file
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(json.dumps({"v": CACHE_FORMAT_VERSION, "items": snapshot}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
            self.last_error = ""
        except Exception as exc:
            self.last_error = f"缓存写入失败: {type(exc).__name__}: {exc}"
            with self._lock:
                self._dirty = True   # 下次继续尝试，避免数据永久丢失

    def flush_now(self) -> None:
        """立即落盘（退出前调用，保证最后几条也写进去）"""
        if not self._enabled:
            return
        with self._lock:
            self._last_flush = 0.0
        self.flush_if_needed(min_interval_sec=0.0)

    # ---------- 读写 ----------
    def get(self, key: str) -> Optional[str]:
        if not self._enabled:
            return None
        with self._lock:
            hit = self._mem.get(key)
            if not hit:
                return None
            ts, value = hit
            if time.time() - ts > CACHE_TTL_SEC:
                del self._mem[key]
                self._dirty = True
                return None
            return value

    def put(self, key: str, value: str) -> None:
        if not self._enabled:
            return
        with self._lock:
            if len(self._mem) >= CACHE_MAX:
                for k, _ in sorted(self._mem.items(), key=lambda kv: kv[1][0])[: max(1, CACHE_MAX // 10)]:
                    del self._mem[k]
            self._mem[key] = (time.time(), value)
            self._dirty = True

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
            self._dirty = True
        self.flush_now()

    def __len__(self) -> int:
        with self._lock:
            return len(self._mem)
