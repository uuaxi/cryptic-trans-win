from __future__ import annotations
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.env_config import AppConfig, is_user_vip_active, APP_VERSION
from core.pricing_referral_engine import PricingReferralEngine
from core.chain_verify import _check_tx_timestamp_freshness, _claim_txid_cloud_worker, verify_trc20_txid
from core.secure_store import SecretStore
from core.translator_engine import llm_translate
from core.license_client import verify_license_key, activate_with_key
import core.entitlements as entitlements


class TestCrypticCommerceSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.config = AppConfig(data_dir=self.data_dir)
        self.hwid = self.config.settings["hwid"]
        self.engine = PricingReferralEngine(self.config)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _b64u(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _signed_entitlement(self, hwid: str, *, token_exp=None, expires_at=None, paid=True):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        key = Ed25519PrivateKey.generate()
        pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        now = int(time.time())
        payload = {
            "iss": "cryptic-license-service", "v": 1, "hwid": hwid,
            "is_paid_vip": paid, "is_trial_vip": not paid, "is_lifetime": False,
            "expires_at": expires_at if expires_at is not None else now + 86400,
            "token_exp": token_exp if token_exp is not None else now + 3600,
            "iat": now, "total_paid_usdt": 15.0, "invite_code": "INV-ABC123",
            "invited_by_code": "",
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        token = self._b64u(raw) + "." + self._b64u(key.sign(raw))
        return pub, token

    def test_01_version_and_compilation(self):
        self.assertEqual(APP_VERSION, "V1.2.4")
        for path in ROOT.rglob("*.py"):
            if any(part in {".venv", "__pycache__"} for part in path.parts):
                continue
            compile(path.read_text(encoding="utf-8"), str(path), "exec")

    def test_02_missing_stale_and_future_timestamps_fail(self):
        now_ms = int(time.time() * 1000)
        self.assertFalse(_check_tx_timestamp_freshness({}, 72)[0])
        self.assertFalse(_check_tx_timestamp_freshness({"block_timestamp": "NaN"}, 72)[0])
        self.assertFalse(_check_tx_timestamp_freshness({"block_timestamp": now_ms + 24 * 3600 * 1000}, 72)[0])
        self.assertTrue(_check_tx_timestamp_freshness({"block_timestamp": now_ms + 120_000}, 72)[0])
        self.assertFalse(_check_tx_timestamp_freshness({"block_timestamp": now_ms - 100 * 3600 * 1000}, 72)[0])
        self.assertFalse(_check_tx_timestamp_freshness({"block_timestamp": now_ms}, 0)[0])

    def test_03_legacy_client_side_claim_is_disabled(self):
        txid = "a" * 64
        for worker_url in ("", "https://api.cryptic-translator.com", "https://store.workers.dev"):
            ok, _ = _claim_txid_cloud_worker(worker_url, txid, self.hwid, 15.0)
            self.assertFalse(ok)
        ok, amount, _ = verify_trc20_txid(
            txid, "TValidAddress", 15.0,
            worker_url="https://store.workers.dev", hwid=self.hwid,
        )
        self.assertFalse(ok)
        self.assertEqual(amount, 0.0)

    def test_04_local_payment_and_referral_cannot_grant(self):
        ok, msg, _ = self.engine.redeem_trc20_order(self.hwid, "b" * 64, 150.0)
        self.assertFalse(ok)
        self.assertIn("云端", msg)
        ok, msg, _ = self.engine.apply_referral_code(self.hwid, "INV-ABC123")
        self.assertFalse(ok)
        self.assertIn("云端", msg)
        self.assertFalse(self.engine.ensure_user(self.hwid)["is_vip_active"])

    def test_05_forged_local_hmac_fields_do_not_grant_vip(self):
        now = time.time()
        forged = {
            "hwid": self.hwid, "is_paid_vip": 1, "is_lifetime": True,
            "vip_expire_at": now + 3600 * 24 * 3650,
            "vip_receipt": "deadbeef", "created_at": now - 100,
        }
        self.assertEqual(is_user_vip_active(forged, self.hwid), (False, False))

    def test_06_server_ed25519_entitlement_verified_and_bound(self):
        pub, token = self._signed_entitlement(self.hwid)
        with patch.object(entitlements, "ENTITLEMENT_PUBLIC_KEY_HEX", pub):
            self.assertEqual(is_user_vip_active({"hwid": self.hwid, "entitlement_token": token}, self.hwid), (True, True))
            self.assertEqual(is_user_vip_active({"hwid": self.hwid, "entitlement_token": token}, "CPTC-0000-0000-0000"), (False, False))
            broken = token[:-4] + "AAAA"
            self.assertEqual(is_user_vip_active({"hwid": self.hwid, "entitlement_token": broken}, self.hwid), (False, False))
        pub, expired = self._signed_entitlement(self.hwid, token_exp=int(time.time()) - 1)
        with patch.object(entitlements, "ENTITLEMENT_PUBLIC_KEY_HEX", pub):
            self.assertEqual(is_user_vip_active({"hwid": self.hwid, "entitlement_token": expired}, self.hwid), (False, False))

    def test_07_signed_offline_card_works_without_shared_hmac(self):
        from cryptography.hazmat.primitives.asymmetric import ed25519
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        private = ed25519.Ed25519PrivateKey.generate()
        public_hex = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        payload = f"CPTC|{self.hwid}|99991231".encode()
        card = f"CPTC-99991231-{private.sign(payload).hex().upper()}"
        with patch("core.license_client._candidate_pubkeys", return_value=[public_hex]):
            ok, msg = activate_with_key(self.config, card)
            self.assertTrue(ok, msg)
            self.assertTrue(self.engine.ensure_user(self.hwid)["is_paid_vip"])
            ok2, _ = activate_with_key(self.config, card)
            self.assertFalse(ok2)

    def test_08_state_atomic_backup_and_corrupt_recovery(self):
        self.config.save_state({"users": {}, "orders": {}, "marker": "good"})
        self.config.save_state({"users": {}, "orders": {}, "marker": "new"})
        self.config.state_file.write_text("{bad json", encoding="utf-8")
        recovered = self.config.load_state()
        self.assertEqual(recovered.get("marker"), "good")
        self.assertTrue(list(self.data_dir.glob("cryptic_state.json.corrupt-*")))

    def test_09_api_key_secret_not_written_to_settings_json(self):
        self.config.secret_store.set("custom_api_key", "sk-test-secret-value-123456")
        self.config.settings["custom_api_key"] = "sk-test-secret-value-123456"
        self.config.save_settings()
        persisted = self.config.settings_file.read_text(encoding="utf-8")
        self.assertNotIn("sk-test-secret-value-123456", persisted)
        self.assertEqual(self.config.secret_store.get("custom_api_key"), "sk-test-secret-value-123456")

    def test_10_llm_http_endpoint_rejected(self):
        with patch("core.translator_engine.requests.post") as post:
            ok, _, msg = llm_translate("hello", "zh", "secret-key-abcdefgh", "http://example.com/v1", "test-model")
            self.assertFalse(ok)
            self.assertIn("HTTPS", msg)
            post.assert_not_called()

    def test_10_payment_intent_reuses_unexpired_order(self):
        from core.commerce_client import CommerceClient
        client = CommerceClient(self.config, self.engine)
        self.config.worker_url = "https://cryptic.example.workers.dev"
        client.base_url = self.config.worker_url
        pending = {
            "intent_id": "intent-abc", "claim_token": "x" * 48,
            "plan_code": "month_30d", "amount_usdt": "15.012345",
            "wallet": "T" + "1" * 33, "expires_at": (time.time() + 900) * 1000,
        }
        self.config.secret_store.set("pending_payment_intent", json.dumps(pending))
        with patch.object(client, "ensure_device") as ensure, patch.object(client, "_call") as call:
            result = client.create_payment_intent("month_30d")
            self.assertEqual(result, pending)
            ensure.assert_called_once()
            call.assert_not_called()

    def test_10b_settings_commerce_tasks_are_initialized_before_ui(self):
        source = (ROOT / "ui" / "settings_window.py").read_text(encoding="utf-8")
        init = source.split("class SettingsWindow", 1)[1].split("# ============================ 对外公共方法", 1)[0]
        self.assertIn('self._commerce_tasks: Dict[str, Any] = {}', init)
        self.assertIn('self._commerce_task_state: Dict[str, Any] = {}', init)

    def test_10c_valid_cached_entitlement_skips_synchronous_network_refresh(self):
        from core.commerce_client import CommerceClient
        pub, token = self._signed_entitlement(self.hwid, token_exp=int(time.time()) + 3600)
        user = self.engine.ensure_user(self.hwid)
        state = self.config.load_state()
        state.setdefault("users", {}).setdefault(self.hwid, {}).update({"entitlement_token": token})
        self.config.save_state(state)
        client = CommerceClient(self.config, self.engine)
        with patch.object(entitlements, "ENTITLEMENT_PUBLIC_KEY_HEX", pub), \
             patch.object(client, "ensure_device") as ensure, \
             patch.object(client, "_call") as call:
            client.refresh_entitlement()
            ensure.assert_not_called()
            call.assert_not_called()

    def test_11_environment_cannot_add_license_trust_anchor(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from core import license_client
        key = Ed25519PrivateKey.generate()
        pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        with patch.dict(os.environ, {"CRYPTIC_ED25519_PUBKEY_HEX": pub}):
            self.assertNotIn(pub, license_client._candidate_pubkeys())

    def test_13_issue_card_requires_matching_admin_key(self):
        script = ROOT / "license-admin" / "issue_card.py"
        missing = subprocess.run(
            [sys.executable, str(script), "--hwid", "CPTC-ABCD-1234-5678"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("--private-key-pem", missing.stderr)
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
        key = Ed25519PrivateKey.generate()
        bad_pem = self.data_dir / "wrong-admin.pem"
        bad_pem.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        wrong = subprocess.run(
            [sys.executable, str(script), "--private-key-pem", str(bad_pem), "--hwid", "CPTC-ABCD-1234-5678"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("未被当前客户端信任", wrong.stderr)

    def test_14_worker_chain_verification_scenarios(self):
        run = subprocess.run(["node", str(ROOT / "tests" / "test_worker_chain_verifier.mjs")], cwd=ROOT, capture_output=True, text=True)
        if run.returncode != 0 and "not found" in (run.stderr + run.stdout).lower():
            self.skipTest("Node.js not installed")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn("11 scenarios passed", run.stdout)

    def test_15_worker_syntax_and_main_self_check(self):
        for worker_file in ("cloudflare_worker_txid_lock.js", "chain_verifier.js"):
            node = subprocess.run(["node", "--check", str(ROOT / "license-admin" / worker_file)], capture_output=True, text=True)
            self.assertEqual(node.returncode, 0, node.stderr)
        if node.returncode != 0 and "not found" in (node.stderr + node.stdout).lower():
            self.skipTest("Node.js not installed")
        self.assertEqual(node.returncode, 0, node.stderr)
        run = subprocess.run([sys.executable, "main.py", "--self-check"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("[OK]", run.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
