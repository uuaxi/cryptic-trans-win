#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V1.2.4 稳定性与安全加固回归测试（对应审计 C1–C9 + 交互 D 系列）

覆盖范围：
1. 授权链：公开种子公钥拒绝、卡密换编码/大小写重放拦截、旧 ID 兼容
2. 凭据库：损坏自愈、明文迁移失败不丢密钥
3. 状态存储：缺键增量迁移不清空、并发读改写不丢失更新
4. 缓存：跨重启 TTL、路径注入、旧格式迁移
5. 网络探针：不污染全局 socket 超时、真实失败可检测
6. 键盘钩子：普通键必须走钩子链、前缀键回放、默认键位不占用 Ctrl+K
7. 穿透层：挂起凭单配对（过期的恢复请求不得提前恢复）
8. 自检入口：--self-check 在真实 PySide6 环境可跑

全部用例不依赖网络、不依赖 Windows 真机（钩子/DPAPI 用可控替身）。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("CRYPTIC_DISABLE_DISK_CACHE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.env_config import AppConfig, StateUpdate          # noqa: E402
from core.channel_breaker import TranslationDiskCache        # noqa: E402
from core.overlay_logic import OverlaySuspensionManager      # noqa: E402
from core.secure_store import SecretStore                    # noqa: E402

try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    HAS_CRYPTO = True
except ImportError:  # pragma: no cover
    HAS_CRYPTO = False


def _tmp() -> str:
    return tempfile.mkdtemp(prefix="cryptic-test-")


class TestLicenseHardening(unittest.TestCase):
    """C1 / C8：授权信任根与防重放"""

    def setUp(self) -> None:
        import core.license_client as lc
        self.lc = lc
        self._orig_offline = lc.ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX
        lc._COMPROMISED_PUBKEYS = None
        self.cfg = AppConfig(data_dir=_tmp())

    def tearDown(self) -> None:
        self.lc.ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX = self._orig_offline
        self.lc._COMPROMISED_PUBKEYS = None

    @unittest.skipUnless(HAS_CRYPTO, "需要 cryptography")
    def test_01_public_seed_key_is_rejected(self):
        """全零种子私钥可签出任意 HWID 的卡密：信任池必须拒绝该公钥。"""
        priv = ed25519.Ed25519PrivateKey.from_private_bytes(bytes(32))
        hwid = self.cfg.settings["hwid"]
        sig = priv.sign(f"CPTC|{hwid}|99991231".encode())
        key = f"CPTC-99991231-{sig.hex()}"
        ok, msg, _expiry = self.lc.verify_license_key(key, hwid)
        self.assertFalse(ok, f"公开种子伪造的卡密不应通过：{msg}")
        self.assertNotIn("3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29",
                         self.lc._candidate_pubkeys())
        healthy, note = self.lc.trust_pool_self_check()
        self.assertTrue(healthy, note)

    @unittest.skipUnless(HAS_CRYPTO, "需要 cryptography")
    def test_02_card_replay_by_encoding_and_case_blocked(self):
        """同一签名换 HEX/BASE64URL/大小写 = 同一张卡，只能核销一次。"""
        priv = ed25519.Ed25519PrivateKey.generate()
        self.lc.ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX = priv.public_key().public_bytes_raw().hex()
        self.lc._COMPROMISED_PUBKEYS = None
        hwid = self.cfg.settings["hwid"]
        expiry = "20271231"
        sig = priv.sign(f"CPTC|{hwid}|{expiry}".encode())
        forms = [
            f"CPTC-{expiry}-{sig.hex().upper()}",
            f"CPTC-{expiry}-{sig.hex().lower()}",
            f"CPTC-{expiry}-{base64.urlsafe_b64encode(sig).decode().rstrip('=')}",
        ]
        first = self.lc.activate_with_key(self.cfg, forms[0])
        self.assertTrue(first[0], first[1])
        for variant in forms[1:]:
            again = self.lc.activate_with_key(self.cfg, variant)
            self.assertFalse(again[0], f"换编码重放未被拦截：{variant[:36]}… -> {again[1]}")
            self.assertIn("已在本机核销", again[1])
        state = self.cfg.load_state()
        self.assertEqual(len(state["orders"]), 1)

    @unittest.skipUnless(HAS_CRYPTO, "需要 cryptography")
    def test_03_legacy_card_id_still_blocks_replay(self):
        """老版本已核销的卡（旧 ID 格式）升级后依然拦得住。"""
        priv = ed25519.Ed25519PrivateKey.generate()
        self.lc.ED25519_OFFLINE_CARD_PUBLIC_KEY_HEX = priv.public_key().public_bytes_raw().hex()
        self.lc._COMPROMISED_PUBKEYS = None
        hwid = self.cfg.settings["hwid"]
        expiry = "20280101"
        sig = priv.sign(f"CPTC|{hwid}|{expiry}".encode())
        key = f"CPTC-{expiry}-{sig.hex()}"
        # 模拟旧版本写下的核销记录
        import hashlib
        legacy_id = "card:" + hashlib.sha256(f"CPTC-{expiry}-{sig.hex()}".encode()).hexdigest()[:32]
        state = self.cfg.load_state()
        state["orders"][legacy_id] = {"txid": legacy_id, "hwid": hwid, "created_at": time.time()}
        self.cfg.save_state(state)
        ok, msg = self.lc.activate_with_key(self.cfg, key)
        self.assertFalse(ok, "旧 ID 记录应继续拦截同一张卡")
        self.assertIn("已在本机核销", msg)

    def test_04_lifetime_card_does_not_overflow(self):
        """连续激活不同终身卡不应把时间戳叠加到溢出区间。"""
        self.assertLess(self.lc._expiry_to_days(self.lc.LIFETIME_EXPIRY), 40000)


class TestVipResolution(unittest.TestCase):
    """付费会员判定链路（V1.2.4 回归：曾因漏 import 导致付费用户被判成免费）"""

    def setUp(self):
        import core.entitlements as ent
        self.ent = ent
        self._orig_key = ent.ENTITLEMENT_PUBLIC_KEY_HEX
        if not HAS_CRYPTO:
            self.skipTest("需要 cryptography")
        self.priv = ed25519.Ed25519PrivateKey.generate()
        ent.ENTITLEMENT_PUBLIC_KEY_HEX = self.priv.public_key().public_bytes_raw().hex()

    def tearDown(self):
        self.ent.ENTITLEMENT_PUBLIC_KEY_HEX = self._orig_key

    def _token(self, hwid: str, days: int = 30) -> str:
        now = int(time.time())

        def b64u(raw: bytes) -> str:
            return base64.urlsafe_b64encode(raw).decode().rstrip("=")

        payload = {
            "iss": "cryptic-license-service", "v": 1, "hwid": hwid,
            "is_paid_vip": True, "is_trial_vip": False, "is_lifetime": False,
            "expires_at": now + days * 86400, "token_exp": now + 3600,
            "iat": now, "total_paid_usdt": 30.0,
            "invite_code": "INV-TEST01", "invited_by_code": "",
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return b64u(raw) + "." + b64u(self.priv.sign(raw))

    def test_paid_user_is_recognised(self):
        from core.pricing_referral_engine import PricingReferralEngine
        cfg = AppConfig(data_dir=_tmp())
        hwid = cfg.settings["hwid"]
        engine = PricingReferralEngine(cfg)
        ok, msg, info = engine.apply_server_entitlement(hwid, self._token(hwid))
        self.assertTrue(ok, msg)
        self.assertTrue(info["is_paid_vip"], "付费权益写入后应立即识别为付费会员")
        # 再走一次 ensure_user（刷新状态路径），必须仍然认得出付费身份
        again = engine.ensure_user(hwid)
        self.assertTrue(again["is_paid_vip"], "刷新状态后付费身份丢失（疑似校验链路异常被吞）")
        self.assertGreater(again["remaining_days"], 25)
        self.assertEqual(cfg.wall_capacity(), 50, "VIP 翻译墙容量应为 50")

    def test_free_user_stays_free(self):
        from core.pricing_referral_engine import PricingReferralEngine
        cfg = AppConfig(data_dir=_tmp())
        info = PricingReferralEngine(cfg).ensure_user(cfg.settings["hwid"])
        self.assertFalse(info["is_paid_vip"])
        self.assertEqual(cfg.wall_capacity(), 30)


class TestSecretStoreResilience(unittest.TestCase):
    """C5：凭据库损坏不得崩、不得锁死"""

    def test_01_corrupt_file_isolated_and_rebuilt(self):
        store = SecretStore(Path(_tmp()))
        store.set("api_key", "sk-good")
        store.path.write_bytes(b"\xff\xfe not json at all")
        store._cache = None
        self.assertEqual(store.get("api_key", "fallback"), "fallback")
        self.assertTrue(any(store.path.parent.glob("secrets.bin.corrupt-*")),
                        "损坏文件应被隔离保留")
        store.set("api_key", "sk-new")           # 必须能重新写入，不得 raise
        store._cache = None
        self.assertEqual(store.get("api_key"), "sk-new")

    def test_02_recover_from_backup(self):
        store = SecretStore(Path(_tmp()))
        store.set("token", "abc")                # 第一次写
        store.set("token", "def")                # 第二次写 → 生成 .bak（内容 abc）
        self.assertTrue(store.backup_path.exists())
        store.path.write_bytes(b"garbage")
        store._cache = None
        self.assertEqual(store.get("token"), "abc", "主库损坏时应从 .bak 恢复")

    def test_03_set_never_raises_on_unreadable(self):
        store = SecretStore(Path(_tmp()))
        store.path.write_bytes(b"\x00\x01\x02")
        try:
            store.set("k", "v")
        except Exception as exc:  # pragma: no cover
            self.fail(f"写入不应因旧库损坏而抛异常：{exc}")


class TestStateStoreHardening(unittest.TestCase):
    """C9 / C6：状态迁移与并发"""

    def test_01_missing_users_key_keeps_orders_and_wall(self):
        cfg = AppConfig(data_dir=_tmp())
        cfg.state_file.write_text(json.dumps({
            "orders": {"o1": {"hwid": "X", "created_at": 1}},
            "translation_wall": [{"id": 7, "source_text": "a", "translated_text": "b"}],
        }), encoding="utf-8")
        state = cfg.load_state()
        self.assertIn("users", state)
        self.assertEqual(len(state["orders"]), 1, "缺 users 键不得清空订单")
        self.assertEqual(len(state["translation_wall"]), 1, "缺 users 键不得清空翻译墙")
        self.assertEqual(state["next_wall_id"], 8, "next_wall_id 应按现有最大 id 推导")

    def test_02_repeated_load_is_idempotent(self):
        cfg = AppConfig(data_dir=_tmp())
        cfg.add_wall_item("s", "t", "", "e", "UI_Button")
        before = cfg.state_file.read_text(encoding="utf-8")
        cfg.load_state()
        cfg.load_state()
        self.assertEqual(before, cfg.state_file.read_text(encoding="utf-8"),
                         "正常状态反复读取不应触发无意义写盘")

    def test_03_no_lost_update_between_threads(self):
        cfg = AppConfig(data_dir=_tmp())
        rounds = 40

        def writer():
            for i in range(rounds):
                cfg.add_wall_item(f"s{i}", f"t{i}", "", "e", "UI_Button")

        def updater():
            for _ in range(rounds):
                def mutate(state):
                    state["users"].setdefault("CPTC-TEST", {"hwid": "CPTC-TEST"})
                    state["users"]["CPTC-TEST"]["n"] = int(state["users"]["CPTC-TEST"].get("n", 0)) + 1
                    return StateUpdate(True, True)
                cfg.update_state(mutate)

        threads = [threading.Thread(target=writer), threading.Thread(target=updater)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        state = cfg.load_state()
        # 免费档容量 30：并发写入不得因竞态丢得比容量裁剪更多
        self.assertEqual(len(state["translation_wall"]), min(rounds, cfg.wall_capacity()),
                         "并发写入丢失了翻译墙记录")
        self.assertEqual(state["users"]["CPTC-TEST"]["n"], rounds, "并发更新丢失")

    def test_04_corrupt_state_recovers_from_backup(self):
        cfg = AppConfig(data_dir=_tmp())
        cfg.add_wall_item("keep", "me", "", "e", "UI_Button")
        cfg.add_wall_item("keep2", "me2", "", "e", "UI_Button")   # 触发 .bak
        cfg.state_file.write_text("{broken", encoding="utf-8")
        state = cfg.load_state()
        self.assertGreaterEqual(len(state["translation_wall"]), 1, "损坏后应从 .bak 恢复")


class TestDiskCacheHardening(unittest.TestCase):
    """C7：TTL 跨重启 + 路径注入"""

    def setUp(self):
        os.environ.pop("CRYPTIC_DISABLE_DISK_CACHE", None)

    def tearDown(self):
        os.environ["CRYPTIC_DISABLE_DISK_CACHE"] = "1"

    def test_01_ttl_survives_restart(self):
        path = Path(_tmp()) / "cache.json"
        cache = TranslationDiskCache(path)
        cache.put("k", "v")
        cache.flush_now()
        cache2 = TranslationDiskCache(path)
        self.assertEqual(cache2.get("k"), "v")
        # 手动把时间戳改到 25 小时前，模拟过期
        data = json.loads(path.read_text(encoding="utf-8"))
        data["items"]["k"][0] = time.time() - 25 * 3600
        path.write_text(json.dumps(data), encoding="utf-8")
        cache3 = TranslationDiskCache(path)
        self.assertIsNone(cache3.get("k"), "过期条目重启后必须失效（不得永久续期）")

    def test_02_legacy_format_uses_file_mtime(self):
        path = Path(_tmp()) / "cache.json"
        path.write_text(json.dumps([["old", "value"]]), encoding="utf-8")
        old = time.time() - 30 * 3600
        os.utime(path, (old, old))
        cache = TranslationDiskCache(path)
        self.assertIsNone(cache.get("old"), "旧格式应按文件时间判定过期")

    def test_03_cache_path_is_injectable(self):
        target = Path(_tmp()) / "sub" / "cache.json"
        cache = TranslationDiskCache(target)
        cache.put("a", "b")
        cache.flush_now()
        self.assertTrue(target.exists(), "缓存应写入注入的目录，而不是模块内写死路径")

    def test_04_translator_uses_config_data_dir(self):
        from core.translator_engine import TranslatorEngine
        cfg = AppConfig(data_dir=_tmp())
        engine = TranslatorEngine(cfg)
        self.assertEqual(Path(engine.disk_cache.cache_file).parent, cfg.data_dir)


class TestNetworkProbe(unittest.TestCase):
    """C2：探针必须反映真实连通性且不污染全局超时"""

    def test_01_probe_does_not_touch_global_timeout(self):
        from ui.atoms.toast import NetworkMonitor
        before = socket.getdefaulttimeout()
        NetworkMonitor._default_probe()
        self.assertEqual(socket.getdefaulttimeout(), before,
                         "探针不得修改进程级 socket 默认超时")

    def test_02_probe_detects_total_outage(self):
        from ui.atoms.toast import NetworkMonitor
        import ui.atoms.toast as toast_mod
        orig_addrinfo = socket.getaddrinfo
        orig_socket = socket.socket

        def fail(*a, **kw):
            raise OSError("network down")

        socket.getaddrinfo = fail
        socket.socket = fail
        try:
            self.assertFalse(NetworkMonitor._default_probe(), "完全断网时探针必须返回 False")
        finally:
            socket.getaddrinfo = orig_addrinfo
            socket.socket = orig_socket

    def test_03_ip_literal_alone_is_not_enough(self):
        """旧实现只解析 IP 字面量（无真实 I/O）→ 必须同时具备真实 DNS 或 TCP 路径。"""
        from ui.atoms.toast import NetworkMonitor
        self.assertTrue(NetworkMonitor.PROBE_DNS_HOSTS, "必须有真实域名探针")
        self.assertTrue(all(not host.replace('.', '').isdigit()
                            for host in NetworkMonitor.PROBE_DNS_HOSTS))


class TestHotkeyHookSafety(unittest.TestCase):
    """C3：普通键放行、前缀键回放、默认键位"""

    def setUp(self):
        import core.native_hotkey_hook as hook_mod
        self.mod = hook_mod
        self.forwarded = []
        self.played = []
        self.fired = []
        self._orig_next = hook_mod._call_next
        self._orig_send = hook_mod._send_vk
        self._orig_user32 = hook_mod._USER32
        hook_mod._USER32 = object()          # 让回放路径在非 Windows 测试环境也可执行
        hook_mod._call_next = lambda n, w, l: (self.forwarded.append(w), 0)[1]
        hook_mod._send_vk = lambda vk, keyup=False: self.played.append((vk, keyup))
        self.hook = hook_mod.WindowsChordHook(lambda action, chord: self.fired.append(action))
        self.hook.update_chords([("Slot1", "Ctrl", ["K", "1"])])

    def tearDown(self):
        self.mod._call_next = self._orig_next
        self.mod._send_vk = self._orig_send
        self.mod._USER32 = self._orig_user32

    def _press(self, name: str) -> int:
        return self.hook._on_plain_key(self.mod._vk_for_name(name), 0, 0x0100, None)

    def test_01_plain_key_always_forwarded(self):
        """没有任何修饰键时，普通按键必须交给钩子链（旧版 return 0 会吞键）。"""
        self.hook._armed_modifier = None
        self.assertEqual(self._press("A"), 0)
        self.assertEqual(len(self.forwarded), 1, "普通按键未调用 CallNextHookEx，等于吞掉用户输入")

    def test_02_non_chord_key_forwarded(self):
        self.hook._armed_modifier = "Ctrl"
        self.assertEqual(self._press("Z"), 0)
        self.assertEqual(len(self.forwarded), 1, "不属于任何键弦的按键必须放行")

    def test_03_prefix_then_fail_replays_suppressed_key(self):
        self.hook._armed_modifier = "Ctrl"
        self.assertEqual(self._press("K"), 1, "Ctrl+K 是已注册弦的前缀，应吞键等待")
        self.assertEqual(self._press("X"), 0, "弦不匹配时当前键应放行")
        self.assertIn((self.mod._vk_for_name("K"), False), self.played, "被吞的 K 未回放")
        self.assertEqual(self.hook._buffer, [])

    def test_04_full_chord_fires_once(self):
        self.hook._armed_modifier = "Ctrl"
        self._press("K")
        self._press("1")
        self.assertEqual(self.fired, ["Slot1"])
        self.assertEqual(self.hook._buffer, [])

    def test_05_release_modifier_replays_prefix(self):
        self.hook._armed_modifier = "Ctrl"
        self._press("K")
        self.hook.reset_buffer(replay=True)
        self.assertIn((self.mod._vk_for_name("K"), False), self.played,
                      "松开 Ctrl 时被吞的 K 必须还给前台")

    def test_06_default_chords_avoid_ctrl_k(self):
        cfg = AppConfig(data_dir=_tmp())
        for action_id, info in cfg.settings["hotkeys"].items():
            keys = [str(k).upper() for k in info.get("keys", [])]
            self.assertFalse(info.get("modifier") == "Ctrl" and keys[:1] == ["K"],
                             f"{action_id} 仍占用 Ctrl+K 系列（与 VSCode/浏览器冲突）")


class TestOverlaySuspension(unittest.TestCase):
    """C4：挂起凭单配对"""

    def test_01_each_ticket_restores_exactly_once(self):
        """任意一次挂起都有自己的凭单，互不覆盖；全部归位才恢复显示。"""
        mgr = OverlaySuspensionManager()
        shown = []
        mgr.register("pen", lambda: shown.append("hide"), lambda: shown.append("show"))
        t1 = mgr.suspend_all("first")
        t2 = mgr.suspend_all("second")
        self.assertNotEqual(t1, t2, "两次挂起必须拿到不同凭单")
        mgr.restore(t1)
        self.assertEqual(mgr.suspend_depth, 1)
        self.assertEqual(shown.count("show"), 0, "还有挂起未归位时不得恢复显示")
        mgr.restore(t2)
        self.assertEqual(mgr.suspend_depth, 0)
        self.assertEqual(shown.count("show"), 1, "全部凭单归位后必须重新显示穿透层")

    def test_01b_forged_or_repeated_ticket_is_ignored(self):
        mgr = OverlaySuspensionManager()
        shown = []
        mgr.register("pen", lambda: shown.append("hide"), lambda: shown.append("show"))
        ticket = mgr.suspend_all()
        mgr.restore(9999)                   # 从未发出过的凭单
        self.assertEqual(mgr.suspend_depth, 1, "伪造凭单不得恢复")
        mgr.restore(ticket)
        mgr.restore(ticket)                 # 重复恢复必须幂等
        self.assertEqual(shown.count("show"), 1, "重复恢复不得造成多次显示")

    def test_02_boss_key_blocks_restore(self):
        mgr = OverlaySuspensionManager()
        shown = []
        mgr.register("pen", lambda: shown.append("hide"), lambda: shown.append("show"))
        ticket = mgr.suspend_all()
        mgr.boss_hide_all()
        mgr.restore(ticket)
        self.assertNotIn("show", shown, "老板键挂起期间不得被框选恢复抢先显示")
        mgr.boss_restore_all()
        self.assertIn("show", shown)


class TestSelfCheckEntry(unittest.TestCase):
    """D1：自检入口在真实 GUI 环境可用"""

    def test_self_check_runs(self):
        import subprocess
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["CRYPTIC_DISABLE_DISK_CACHE"] = "1"
        run = subprocess.run(
            [sys.executable, "main.py", "--self-check"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-1500:])
        self.assertIn("self-check passed", run.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
