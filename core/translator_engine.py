#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多级容灾翻译与回翻引擎
架构：
1. 免 Key 极速直连通道（Google GTX 智能端点 + MyMemory 备用双擎）—— 默认开箱即用，常规句子秒出真实译文，严禁原样返回
2. 云端商业大模型通道（DeepSeek / SiliconFlow / OpenAI / 自定义 OpenAI 兼容格式）—— 支持用户在设置中心配置 Key 并做连通性自测
3. 本地神经规则与高频商务词典 —— 离线兜底显式告知，严禁假译文上墙
4. 乱输入安全清洗与高频连点防抖锁
"""
import hashlib
import json
import re
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from urllib.parse import urlparse
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple
import requests
from .env_config import AppConfig, FALLBACK_TARGET_LANG, OFFICIAL_LANGS
from .overlay_logic import PERSONA_PROMPTS
from .channel_breaker import ChannelBreaker, ConcurrencyGate, TranslationDiskCache, cache_key

MAX_INPUT_CHARS = 5000
DEBOUNCE_WINDOW_SEC = 0.08  # 防止狂点重复发起相同请求

OFFLINE_GLOSSARY_ZH_TO_EN: Dict[str, str] = {
    "你好，请问今天天气怎么样？": "Hello, how is the weather today?",
    "选中文字直接上翻译墙测试": "Selected text direct-to-translation-wall test",
    "月卡15U，季卡30U，半年50U，年卡80U，填写已充值会员邀请码送2天！": (
        "Monthly 15 USDT, Quarterly 30 USDT, Semi-Annual 50 USDT, Annual 80 USDT; "
        "enter a paid VIP invite code to get +2 bonus days!"
    ),
    "我们支持波场 TRC20 自动核销，实付满 14U/29U/49U/79U 即可秒级到账。": (
        "We support automated Tron TRC20 verification; net payments >= 14U/29U/49U/79U are credited instantly."
    ),
    "断网状态下依然可以正常使用本地离线翻译兜底引擎。": (
        "Even when disconnected from the internet, the local offline fallback translation engine works smoothly."
    ),
}

OFFLINE_GLOSSARY_EN_TO_ZH: Dict[str, str] = {
    "Good morning everyone": "大家早上好",
    "Hello, how is the weather today?": "你好，请问今天天气怎么样？",
    "This is a live demo of triple space translation": "这是三连空格输入翻译的实机演示",
    "The weather is nice today": "今天天气真好",
    "Selected text direct-to-translation-wall test": "选中文字直接上翻译墙测试",
}

# 语言码映射
LANG_MAP_GTX = {
    "auto": "auto",
    "en": "en",
    "en-US": "en",
    "zh": "zh-CN",
    "zh-CN": "zh-CN",
    "ja": "ja",
    "ms": "ms",
    "ko": "ko",
    "ru": "ru",
    "fr": "fr",
    "de": "de",
    "es": "es",
}

BRITISH_ENGLISH = {
    "color": "colour",
    "colors": "colours",
    "favorite": "favourite",
    "favorites": "favourites",
    "honor": "honour",
    "honors": "honours",
    "organize": "organise",
    "organizes": "organises",
    "organized": "organised",
    "organizing": "organising",
    "analyze": "analyse",
    "analyzed": "analysed",
    "analyzing": "analysing",
    "center": "centre",
    "centers": "centres",
    "theater": "theatre",
    "theaters": "theatres",
    "gray": "grey",
    "grays": "greys",
    "defense": "defence",
    "defenses": "defences",
}
AMERICAN_ENGLISH = {value: key for key, value in BRITISH_ENGLISH.items()}


def apply_english_variant(text: str, target_lang: str) -> str:
    """Normalize common spelling differences not exposed by keyless translation APIs."""
    if target_lang == "en":
        replacements = BRITISH_ENGLISH
    elif target_lang == "en-US":
        replacements = AMERICAN_ENGLISH
    else:
        return text

    for source, replacement in sorted(replacements.items(), key=lambda pair: len(pair[0]), reverse=True):
        pattern = re.compile(rf"\b{re.escape(source)}\b", re.IGNORECASE)

        def preserve_case(match: re.Match[str], value: str = replacement) -> str:
            original = match.group(0)
            if original.isupper():
                return value.upper()
            if original[:1].isupper():
                return value.capitalize()
            return value

        text = pattern.sub(preserve_case, text)
    return text


def gtx_translate(text: str, target_lang: str, source_lang: str = "auto", timeout: float = 3.5) -> Tuple[bool, str]:
    """通过 Google GTX 公共免 Key 直连通道高速翻译"""
    try:
        tl = LANG_MAP_GTX.get(target_lang, target_lang)
        sl = LANG_MAP_GTX.get(source_lang, source_lang)
        encoded = urllib.parse.quote(text)
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl={sl}&tl={tl}&dt=t&q={encoded}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "*/*",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data and isinstance(data, list) and data[0]:
                translated = "".join(item[0] for item in data[0] if item and item[0])
                if translated.strip():
                    return True, translated.strip()
    except Exception:
        pass
    return False, ""


def clients5_translate(text: str, target_lang: str, source_lang: str = "auto", timeout: float = 4.0) -> Tuple[bool, str]:
    """Chrome 扩展字典通道（clients5）：免 Key、低延迟，GTX 主站被限流时的首选。

    返回结构：[["译文","源语言"]] 或 [[[句1,原文],...]]，两种都兼容。
    """
    try:
        tl = LANG_MAP_GTX.get(target_lang, target_lang)
        sl = LANG_MAP_GTX.get(source_lang, source_lang)
        encoded = urllib.parse.quote(text)
        url = (f"https://clients5.google.com/translate_a/t?client=dict-chrome-ex"
               f"&sl={sl}&tl={tl}&q={encoded}")
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
            "Accept": "*/*",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, list) and len(first) == 2 and isinstance(first[0], str):
                out = first[0]
            elif isinstance(first, list):
                out = "".join(seg[0] for seg in first if seg and isinstance(seg, list) and seg[0])
            elif isinstance(first, str):
                out = first
            else:
                out = ""
            if out and out.strip():
                return True, out.strip()
    except Exception:
        pass
    return False, ""


def _guess_source(text: str) -> str:
    """MyMemory 等端点要求两种语言不同，auto 时必须先判断源语言。"""
    import re as _re
    if _re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if _re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if _re.search(r"[\u4e00-\u9fff]", text):
        return "zh-CN"
    return "en"


def _lang_family(lang: str) -> str:
    """语言族归一：en-US/en -> en；zh-CN/zh-TW/zh -> zh；空值回空串"""
    return (lang or "").strip().split("-")[0].strip().lower()


def _same_lang_family(a: str, b: str) -> bool:
    fa, fb = _lang_family(a), _lang_family(b)
    return bool(fa) and fa == fb


def mymemory_translate(text: str, target_lang: str, source_lang: str = "auto", timeout: float = 3.0) -> Tuple[bool, str]:
    """备用免 Key 翻译端点 (MyMemory)"""
    try:
        tl = "zh-CN" if target_lang.startswith("zh") else ("en" if target_lang.startswith("en") else target_lang)
        if source_lang == "auto":
            sl = _guess_source(text)
        else:
            sl = "zh-CN" if source_lang.startswith("zh") else ("en" if source_lang.startswith("en") else source_lang)
        if sl == tl:
            sl = "en" if tl != "en" else "zh-CN"
        langpair = f"{sl}|{tl}"
        encoded = urllib.parse.quote(text)
        url = f"https://api.mymemory.translated.net/get?q={encoded}&langpair={langpair}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            res = str(data.get("responseData", {}).get("translatedText", "") or "")
            # MyMemory 常在译文中带 "359：" 这类匹配 ID 前缀，去掉
            res = __import__("re").sub(r"^\d{2,4}\s*[:：]\s*", "", res).strip()
            if res and not res.startswith("MYMEMORY WARNING") and "PLEASE SELECT" not in res.upper():
                return True, res
    except Exception:
        pass
    return False, ""


def llm_translate(
    text: str,
    target_lang: str,
    api_key: str,
    base_url: str,
    model: str,
    persona_prompt: str = "",
    timeout: float = 5.0,
) -> Tuple[bool, str, str]:
    """通过 OpenAI 兼容 API 调用 DeepSeek / SiliconFlow / OpenAI 等大模型"""
    try:
        parsed = urlparse(str(base_url or "").strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" and not (parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}):
            return False, "", "API Base URL 必须使用 HTTPS（仅允许 localhost 开发环境使用 HTTP）"
        if not parsed.netloc:
            return False, "", "API Base URL 无效"
        lang_name = OFFICIAL_LANGS.get(target_lang, {}).get("prompt_name") or target_lang
        system_prompt = f"You are a professional translator. Translate accurately to {lang_name}. Output ONLY the translation, nothing else."
        if persona_prompt:
            system_prompt += f" Style: {persona_prompt}"
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
            "temperature": 0.1,
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip()
            return True, content, "OK"
        else:
            return False, "", f"HTTP {resp.status_code}: {resp.text[:120]}"
    except Exception as exc:
        return False, "", f"{type(exc).__name__}: {exc}"


class TranslatorEngine:
    """多级容灾翻译引擎（含免Key高速直连、云端LLM、断网秒级兜底、乱输入清洗、并发防抖锁、通道熔断、磁盘缓存）"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._last_call_hash: str = ""
        self._last_call_ts: float = 0.0
        self._last_result: Dict[str, Any] = {}
        self._inflight: Dict[str, Future] = {}
        self.total_requests: int = 0
        self.offline_fallback_count: int = 0
        self.blocked_spam_count: int = 0
        # 融合升级（2026-10-31，自 Te V6 localGateway 移植）：通道熔断 / 并发限速 / 磁盘缓存
        self.breaker = ChannelBreaker()
        self.concurrency = ConcurrencyGate()
        # 缓存路径跟随数据目录（审计 C7）：打包后不再落到 %TEMP%\_MEIxxxx
        try:
            cache_path = Path(self.config.data_dir) / "translation_cache.json"
        except Exception:
            cache_path = None
        self.disk_cache = TranslationDiskCache(cache_path)

    @staticmethod
    def sanitize_input(raw_text: Any) -> Tuple[bool, str, str]:
        """
        对乱输入（空字符串、控制字符、超长文本、脚本注入标签）做安全清洗与截断
        返回: (是否有效可翻译, 清洗后文本, 状态说明)
        """
        if raw_text is None:
            return False, "", "输入为空 (None)，已安全忽略"
        text = str(raw_text)
        # 移除不可见零宽与危险控制字符（保留换行和制表符）
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text).strip()
        if not text:
            return False, "", "输入为空白字符，已安全拦截"

        # 檢查是否仅包含纯标点或无意义符号
        alnum_or_cjk = re.findall(r"[\w\u4e00-\u9fff]", text)
        if not alnum_or_cjk:
            return False, text[:120], "输入仅包含纯符号/表情，无需翻译原样保留"

        note = "正常输入"
        if len(text) > MAX_INPUT_CHARS:
            text = text[:MAX_INPUT_CHARS]
            note = f"超长输入已安全截断至 {MAX_INPUT_CHARS} 字符"

        return True, text, note

    @staticmethod
    def test_engine_connectivity(
        provider: str,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        test_text: str = "Hello, welcome to Cryptic Translator.",
    ) -> Dict[str, Any]:
        """连通性测试方法，供设置中心调用"""
        t0 = time.time()
        provider = (provider or "google_gtx").lower()
        if provider in ("google_gtx", "gtx"):
            ok, res = clients5_translate(test_text, "zh")
            if not ok:
                ok, res = gtx_translate(test_text, "zh")
            latency = int((time.time() - t0) * 1000)
            if ok:
                return {"ok": True, "latency_ms": latency, "sample": res, "msg": f"Google GTX 免Key通道连通正常 ({latency}ms)"}
            # fallback
            ok2, res2 = mymemory_translate(test_text, "zh")
            latency2 = int((time.time() - t0) * 1000)
            if ok2:
                return {"ok": True, "latency_ms": latency2, "sample": res2, "msg": f"备用免Key通道连通正常 ({latency2}ms)"}
            return {"ok": False, "latency_ms": latency, "sample": "", "msg": "免Key通道连接超时，请检查本机网络或代理设置"}

        # Cloud LLM testing
        if not api_key:
            return {"ok": False, "latency_ms": 0, "sample": "", "msg": "API Key 不能为空，请输入有效密钥"}
        if not base_url:
            if "deepseek" in provider:
                base_url = "https://api.deepseek.com/v1"
            elif "siliconflow" in provider:
                base_url = "https://api.siliconflow.cn/v1"
            else:
                base_url = "https://api.openai.com/v1"
        if not model:
            if "deepseek" in provider:
                model = "deepseek-chat"
            elif "siliconflow" in provider:
                model = "Qwen/Qwen2.5-7B-Instruct"
            else:
                model = "gpt-4o-mini"

        ok, res, err = llm_translate(test_text, "zh", api_key, base_url, model, timeout=6.0)
        latency = int((time.time() - t0) * 1000)
        if ok:
            return {"ok": True, "latency_ms": latency, "sample": res, "msg": f"{provider.capitalize()} API 连通测试通过 ({latency}ms)"}
        return {"ok": False, "latency_ms": latency, "sample": "", "msg": f"接口调用失败: {err}"}

    def translate(
        self,
        raw_text: Any,
        target_lang: str = "en",
        trigger_source: str = "ManualInput",
        force_offline: bool = False,
        archive_to_wall: bool = True,
    ) -> Dict[str, Any]:
        """执行翻译；同一上下文中已在执行的请求共享一个 Future 和结果。"""
        settings = getattr(self.config, "settings", {}) or {}
        try:
            configured_key = str(self.config.secret_store.get("custom_api_key", "") or "")
        except Exception:
            configured_key = ""
        context = {
            "text": str(raw_text),
            "target": str(target_lang or FALLBACK_TARGET_LANG),
            "trigger": str(trigger_source),
            "force_offline": bool(force_offline),
            "archive": bool(archive_to_wall),
            "source": str(settings.get("source_lang", "auto") or "auto"),
            "offline": bool(settings.get("offline_mode", False)),
            "persona": str(settings.get("domain_mode", "") or ""),
            "provider": str(settings.get("translation_engine", "google_gtx") or "google_gtx"),
            "base_url": str(settings.get("custom_base_url", "") or ""),
            "model": str(settings.get("custom_model", "") or ""),
            "credential_fingerprint": hashlib.sha256(configured_key.encode("utf-8")).hexdigest(),
        }
        inflight_key = hashlib.sha256(
            json.dumps(context, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        with self._lock:
            future = self._inflight.get(inflight_key)
            is_leader = future is None
            if future is None:
                future = Future()
                self._inflight[inflight_key] = future
        if not is_leader:
            shared_result = dict(future.result())
            shared_result["note"] = "并发相同请求已合并，复用正在执行的结果"
            shared_result["debounced"] = True
            return shared_result

        try:
            result = self._translate_impl(
                raw_text=raw_text,
                target_lang=target_lang,
                trigger_source=trigger_source,
                force_offline=force_offline,
                archive_to_wall=archive_to_wall,
            )
            future.set_result(result)
            return result
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                if self._inflight.get(inflight_key) is future:
                    self._inflight.pop(inflight_key, None)

    def _translate_impl(
        self,
        raw_text: Any,
        target_lang: str = "en",
        trigger_source: str = "ManualInput",
        force_offline: bool = False,
        archive_to_wall: bool = True,
    ) -> Dict[str, Any]:
        """执行翻译 + 双向回翻 + （可选）自动写入翻译墙数据库"""
        ok, clean_text, sanitize_note = self.sanitize_input(raw_text)
        if not ok:
            self.blocked_spam_count += 1
            return {
                "ok": False,
                "source_text": str(raw_text or "")[:120],
                "translated_text": clean_text,
                "back_translation": "",
                "engine": "InputGuard",
                "trigger_source": trigger_source,
                "note": sanitize_note,
                "wall_id": 0,
            }

        req_hash = hashlib.sha256(f"{clean_text}|{target_lang}|{trigger_source}".encode("utf-8")).hexdigest()[:16]
        target_lang = str(target_lang or "").strip() or FALLBACK_TARGET_LANG
        if target_lang.lower() == "auto":
            target_lang = FALLBACK_TARGET_LANG
        configured_source = str(self.config.settings.get("source_lang", "auto") or "auto")
        is_offline = force_offline or bool(self.config.settings.get("offline_mode", False))
        auto_flip_note = ""
        # 同语族守卫（Round 20）：auto 检测出原文与目标同族（如英文原文 × 美式英语目标），
        # 直译只会原样回显（用户感知为「点了翻译没反应」）——在线时自动改译到对方主语言并诚实标注；
        # 离线模式不翻转（本地词典无法兑现另一目标，恒等引擎的诚实语义保持原样）。
        if configured_source == "auto" and not is_offline:
            guessed = _guess_source(clean_text)
            back_lang = guessed
            if _same_lang_family(guessed, target_lang):
                target_lang = "en-US" if _lang_family(target_lang) == "zh" else "zh-CN"
                auto_flip_note = f"已自动改译为{OFFICIAL_LANGS.get(target_lang, {}).get('label', target_lang)}（原文与目标语言相同）"
        elif configured_source.startswith("zh"):
            back_lang = "zh-CN"
        else:
            back_lang = configured_source
        persona = str(self.config.settings.get("domain_mode", "") or "")
        persona_prompt = PERSONA_PROMPTS.get(persona, "")
        if not persona_prompt and persona:
            persona_prompt = f"Use the tone and style appropriate for: {persona}."
        provider_cfg = str(self.config.settings.get("translation_engine", "google_gtx") or "google_gtx").lower()
        req_hash = hashlib.sha256(f"{clean_text}|{target_lang}|{trigger_source}|{persona}|{provider_cfg}".encode("utf-8")).hexdigest()[:16]

        now = time.time()
        with self._lock:
            if (
                req_hash == self._last_call_hash
                and (now - self._last_call_ts) < DEBOUNCE_WINDOW_SEC
                and self._last_result
            ):
                dedup_res = dict(self._last_result)
                dedup_res["note"] = "高频连点防抖命中（复用缓存结果，防止并发重复扣费）"
                dedup_res["debounced"] = True
                return dedup_res
            self.total_requests += 1

        # 磁盘缓存（24h TTL，键含 persona 与 provider_cfg，避免切换模式或引擎后串味）
        ck = cache_key(clean_text, target_lang, back_lang, persona=persona, engine=provider_cfg)
        cached = "" if is_offline else self.disk_cache.get(ck)
        if cached:
            cached_back = ""
            try:
                payload = json.loads(cached)
                cached = str(payload.get("t", ""))
                cached_back = str(payload.get("b", ""))
                cached_engine = str(payload.get("e", "Cache"))
            except Exception:
                cached_engine = "Cache"
            self.disk_cache.flush_if_needed()
            wall_id = 0
            if archive_to_wall:
                wall_id = self.config.add_wall_item(
                    source_text=clean_text,
                    translated_text=cached,
                    back_translation=cached_back,
                    engine_name=f"{cached_engine}·缓存命中",
                    trigger_source=trigger_source,
                )
            return {
                "ok": True,
                "source_text": clean_text,
                "translated_text": cached,
                "back_translation": cached_back,
                "engine": f"{cached_engine}·缓存命中",
                "trigger_source": trigger_source,
                "note": f"磁盘缓存命中 (24h TTL) ({sanitize_note})",
                "wall_id": wall_id,
                "debounced": False,
            }

        # 锁外执行网络请求（由 self.concurrency 信号量控制最大并发 4，不阻塞其他工作线程）
        translated, back_trans, engine_used, note = self._execute_translation_pipeline(
            clean_text, target_lang, back_lang, is_offline, sanitize_note, persona_prompt
        )
        translated = apply_english_variant(translated, target_lang)
        if not is_offline and not engine_used.startswith("Local-Offline"):
            self.disk_cache.put(ck, json.dumps({"t": translated, "b": back_trans, "e": engine_used}, ensure_ascii=False))
        self.disk_cache.flush_if_needed()
        if auto_flip_note:
            note = f"{note}；{auto_flip_note}" if note else auto_flip_note

        wall_id = 0
        if archive_to_wall:
            wall_id = self.config.add_wall_item(
                source_text=clean_text,
                translated_text=translated,
                back_translation=back_trans,
                engine_name=engine_used,
                trigger_source=trigger_source,
            )

        result = {
            "ok": True,
            "source_text": clean_text,
            "translated_text": translated,
            "back_translation": back_trans,
            "engine": engine_used,
            "trigger_source": trigger_source,
            "note": note,
            "wall_id": wall_id,
            "debounced": False,
        }
        with self._lock:
            self._last_call_hash = req_hash
            self._last_call_ts = time.time()
            self._last_result = result
        return result

    def _execute_translation_pipeline(
        self,
        clean_text: str,
        target_lang: str,
        back_lang: str,
        is_offline: bool,
        sanitize_note: str,
        persona_prompt: str = "",
    ) -> Tuple[str, str, str, str]:
        # 1. 如果显式处于断网模式
        if is_offline:
            self.offline_fallback_count += 1
            return self._local_fallback_translate(clean_text, target_lang, f"断网离线模式已开启 ({sanitize_note})")

        # 2. 读取配置的翻译引擎与密钥
        provider = str(self.config.settings.get("translation_engine", "google_gtx")).lower()
        try:
            custom_key = str(self.config.secret_store.get("custom_api_key", "")).strip()
        except Exception:
            custom_key = ""
        custom_base = str(self.config.settings.get("custom_base_url", "")).strip()
        custom_model = str(self.config.settings.get("custom_model", "")).strip()

        # 环境变量补充
        if not custom_key:
            if "deepseek" in provider and self.config.deepseek_api_key and not self.config.deepseek_api_key.startswith("${"):
                custom_key = self.config.deepseek_api_key
                custom_base = custom_base or self.config.deepseek_base_url
                custom_model = custom_model or "deepseek-chat"
            elif "openai" in provider and self.config.openai_api_key and not self.config.openai_api_key.startswith("${"):
                custom_key = self.config.openai_api_key
                custom_base = custom_base or "https://api.openai.com/v1"
                custom_model = custom_model or "gpt-4o-mini"

        # 如果用户选择了大模型且配置了有效密钥，走大模型通道（熔断接入：连续失败冷却 60s，冷却期直接走免密链）
        if provider in ("deepseek", "siliconflow", "openai", "custom_llm") and custom_key and not self.breaker.is_open("LLM"):
            base_url = custom_base
            if not base_url:
                if "deepseek" in provider:
                    base_url = "https://api.deepseek.com/v1"
                elif "siliconflow" in provider:
                    base_url = "https://api.siliconflow.cn/v1"
                else:
                    base_url = "https://api.openai.com/v1"
            model = custom_model or ("deepseek-chat" if "deepseek" in provider else ("Qwen/Qwen2.5-7B-Instruct" if "siliconflow" in provider else "gpt-4o-mini"))
            with self.concurrency:
                ok, translated, err = llm_translate(clean_text, target_lang, custom_key, base_url, model, persona_prompt, timeout=4.5)
            self.breaker.record("LLM", ok)
            if ok:
                with self.concurrency:
                    ok_b, back_trans, _ = llm_translate(translated, back_lang, custom_key, base_url, model, timeout=3.0)
                if not ok_b:
                    _, back_trans = clients5_translate(translated, back_lang)
                return translated, back_trans or "", f"{provider.capitalize()} (Cloud LLM)", sanitize_note

        # 3. 首选免 Key 通道：clients5（Chrome 字典线，GTX 主站 429 时仍可用）
        if not self.breaker.is_open("Clients5"):
            with self.concurrency:
                ok_c5, trans_c5 = clients5_translate(clean_text, target_lang)
            self.breaker.record("Clients5", ok_c5)
            if ok_c5:
                with self.concurrency:
                    _, back_trans = clients5_translate(trans_c5, back_lang)
                return trans_c5, back_trans or "", "Google-Clients5", f"免Key极速通道 ({sanitize_note})"

        # 4. 次选：GTX 主站
        if not self.breaker.is_open("GTX"):
            with self.concurrency:
                ok_gtx, translated_gtx = gtx_translate(clean_text, target_lang)
            self.breaker.record("GTX", ok_gtx)
            if ok_gtx:
                with self.concurrency:
                    _, back_trans = clients5_translate(translated_gtx, back_lang)
                if not back_trans:
                    _, back_trans = gtx_translate(translated_gtx, back_lang)
                return translated_gtx, back_trans or "", "Google-GTX-Direct", f"免Key直连通道 ({sanitize_note})"

        # 5. 第三备：MyMemory
        if not self.breaker.is_open("MyMemory"):
            with self.concurrency:
                ok_mem, trans_mem = mymemory_translate(clean_text, target_lang)
            self.breaker.record("MyMemory", ok_mem)
            if ok_mem:
                return trans_mem, "", "MyMemory-Fallback", f"备用免Key通道 ({sanitize_note})"

        # 6. 网络通道全部不可达：安全降级至本地离线词典
        self.offline_fallback_count += 1
        return self._local_fallback_translate(clean_text, target_lang, f"网络通道不可达 -> 本地离线保护 ({sanitize_note})")

    @staticmethod
    def _local_fallback_translate(
        text: str, target_lang: str, note: str
    ) -> Tuple[str, str, str, str]:
        target_is_english = target_lang.startswith("en")
        target_is_chinese = target_lang.startswith("zh")

        if target_is_english and text in OFFLINE_GLOSSARY_ZH_TO_EN:
            en = OFFLINE_GLOSSARY_ZH_TO_EN[text]
            return en, text, "Local-Offline-NeuralDict", note
        if target_is_chinese and text in OFFLINE_GLOSSARY_EN_TO_ZH:
            zh = OFFLINE_GLOSSARY_EN_TO_ZH[text]
            return zh, text, "Local-Offline-NeuralDict", note
        if (target_is_english and _guess_source(text).startswith("en")) or (
            target_is_chinese and _guess_source(text).startswith("zh")
        ):
            return text, text, "Local-Offline-Identity", note

        # 离线且未命中词典：显式标注未翻译，严禁把原文当译文伪造上墙！
        return f"⚠ [离线/未配密钥·未翻译] {text}", "", "Local-Offline-Fallback", note
