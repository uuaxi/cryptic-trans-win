from __future__ import annotations
import sqlite3
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestD1PaymentIdempotency(unittest.TestCase):
    """Run the Worker D1 transaction pattern against SQLite's transaction engine."""

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript((ROOT / "license-admin" / "schema.sql").read_text(encoding="utf-8"))
        self.now_ms = int(time.time() * 1000)
        self.now_sec = self.now_ms // 1000
        self.hwid = "CPTC-ABCD-1234-5678"
        self.db.execute(
            "INSERT INTO profiles (hwid, invite_code, created_at) VALUES (?, ?, ?)",
            (self.hwid, "INV-ABC123", self.now_ms),
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def _add_intent(self, intent_id: str, token_hash: str, amount_micro: int = 15001234):
        self.db.execute(
            """INSERT INTO payment_intents
               (id, hwid, plan_code, amount_micro, token_hash, status, created_at, expires_at)
               VALUES (?, ?, 'month_30d', ?, ?, 'pending', ?, ?)""",
            (intent_id, self.hwid, amount_micro, token_hash, self.now_ms, self.now_ms + 1800000),
        )
        self.db.commit()

    def _redeem_transaction(self, intent_id: str, token_hash: str, txid: str):
        """Mirror the ordered Worker D1 batch. Any constraint error rolls back all changes."""
        try:
            self.db.execute("BEGIN IMMEDIATE")
            r0 = self.db.execute(
                """UPDATE payment_intents SET status = 'processing'
                   WHERE id = ? AND hwid = ? AND status = 'pending'
                     AND token_hash = ? AND expires_at >= ?""",
                (intent_id, self.hwid, token_hash, self.now_ms),
            )
            r1 = self.db.execute(
                """INSERT INTO orders (txid, intent_id, hwid, plan_code, amount_micro, created_at)
                   SELECT ?, id, hwid, plan_code, amount_micro, ? FROM payment_intents
                   WHERE id = ? AND hwid = ? AND status = 'processing'
                     AND token_hash = ? AND expires_at >= ?""",
                (txid, self.now_ms, intent_id, self.hwid, token_hash, self.now_ms),
            )
            r2 = self.db.execute(
                """UPDATE payment_intents SET status = 'paid', paid_txid = ?, paid_at = ?
                   WHERE id = ? AND hwid = ? AND status = 'processing'
                     AND EXISTS (SELECT 1 FROM orders WHERE txid = ? AND intent_id = ? AND hwid = ?)""",
                (txid, self.now_ms, intent_id, self.hwid, txid, intent_id, self.hwid),
            )
            r3 = self.db.execute(
                """INSERT INTO entitlements (hwid, expires_at, is_paid_vip, is_lifetime, is_trial,
                       total_paid_micro, invited_by_code, updated_at)
                   SELECT i.hwid, MAX(COALESCE(e.expires_at, ?), ?) + 30 * 86400,
                       1, 0, 0, COALESCE(e.total_paid_micro, 0) + i.amount_micro,
                       COALESCE(e.invited_by_code, ''), ?
                   FROM payment_intents i LEFT JOIN entitlements e ON e.hwid = i.hwid
                   WHERE i.id = ? AND i.status = 'paid' AND i.paid_txid = ?
                     AND EXISTS (SELECT 1 FROM orders o WHERE o.txid = ? AND o.intent_id = i.id AND o.hwid = i.hwid)
                   ON CONFLICT(hwid) DO UPDATE SET expires_at = excluded.expires_at,
                     is_paid_vip = 1, total_paid_micro = excluded.total_paid_micro, updated_at = excluded.updated_at""",
                (self.now_sec, self.now_sec, self.now_ms, intent_id, txid, txid),
            )
            self.db.execute(
                """UPDATE entitlements SET expires_at = expires_at + 15 * 86400, updated_at = ?
                   WHERE hwid = (SELECT inviter_hwid FROM referrals WHERE invitee_hwid = ? AND rewarded_at IS NULL)
                     AND EXISTS (SELECT 1 FROM payment_intents WHERE id = ? AND status = 'paid' AND paid_txid = ?)
                     AND EXISTS (SELECT 1 FROM referrals WHERE invitee_hwid = ? AND rewarded_at IS NULL)""",
                (self.now_ms, self.hwid, intent_id, txid, self.hwid),
            )
            self.db.execute(
                """UPDATE referrals SET rewarded_at = ? WHERE invitee_hwid = ? AND rewarded_at IS NULL
                   AND EXISTS (SELECT 1 FROM payment_intents WHERE id = ? AND status = 'paid' AND paid_txid = ?)""",
                (self.now_ms, self.hwid, intent_id, txid),
            )
            r6 = self.db.execute(
                """UPDATE payment_intents SET status = 'entitled'
                   WHERE id = ? AND hwid = ? AND status = 'paid' AND paid_txid = ?""",
                (intent_id, self.hwid, txid),
            )
            self.db.execute(
                """INSERT OR IGNORE INTO audit_logs (event, hwid, ref_id, details_json, created_at)
                   SELECT 'payment_redeemed', ?, ?, '{}', ? FROM payment_intents
                   WHERE id = ? AND status = 'entitled' AND paid_at = ?""",
                (self.hwid, txid, self.now_ms, intent_id, self.now_ms),
            )
            self.db.commit()
            return [r0.rowcount, r1.rowcount, r2.rowcount, r3.rowcount, r6.rowcount]
        except Exception:
            self.db.rollback()
            raise

    def test_same_intent_replay_does_not_accrue_twice(self):
        self._add_intent("intent-1", "hash-1")
        first = self._redeem_transaction("intent-1", "hash-1", "a" * 64)
        self.assertEqual(first, [1, 1, 1, 1, 1])
        entitlement_before = self.db.execute(
            "SELECT expires_at, total_paid_micro FROM entitlements WHERE hwid = ?", (self.hwid,)
        ).fetchone()
        second = self._redeem_transaction("intent-1", "hash-1", "a" * 64)
        entitlement_after = self.db.execute(
            "SELECT expires_at, total_paid_micro FROM entitlements WHERE hwid = ?", (self.hwid,)
        ).fetchone()
        self.assertEqual(second, [0, 0, 0, 0, 0])
        self.assertEqual(entitlement_after, entitlement_before)
        self.assertEqual(
            self.db.execute("SELECT status FROM payment_intents WHERE id='intent-1'").fetchone()[0],
            "entitled",
        )
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit_logs WHERE event='payment_redeemed'").fetchone()[0], 1)

    def test_only_one_pending_intent_per_device(self):
        self._add_intent("intent-1", "hash-1", 15001234)
        with self.assertRaises(sqlite3.IntegrityError):
            self._add_intent("intent-2", "hash-2", 15001235)
        count = self.db.execute(
            "SELECT COUNT(*) FROM payment_intents WHERE hwid = ? AND status IN ('pending','processing')",
            (self.hwid,),
        ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_same_txid_on_another_intent_rolls_back_claim(self):
        self._add_intent("intent-1", "hash-1")
        self._redeem_transaction("intent-1", "hash-1", "b" * 64)
        self._add_intent("intent-2", "hash-2", 15001235)
        with self.assertRaises(sqlite3.IntegrityError):
            self._redeem_transaction("intent-2", "hash-2", "b" * 64)
        self.assertEqual(
            self.db.execute("SELECT status FROM payment_intents WHERE id='intent-2'").fetchone()[0],
            "pending",
        )
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0], 1)

    def test_worker_source_uses_finalized_state_and_strict_unique_insert(self):
        source = (ROOT / "license-admin" / "cloudflare_worker_txid_lock.js").read_text(encoding="utf-8")
        schema = (ROOT / "license-admin" / "schema.sql").read_text(encoding="utf-8")
        self.assertIn("status = 'processing'", source)
        self.assertIn("status = 'entitled'", source)
        self.assertIn("INSERT INTO orders (txid", source)
        self.assertNotIn("INSERT OR IGNORE INTO orders", source)
        self.assertIn('intent.status === "entitled" && intent.paid_txid === txid', source)
        self.assertIn("existingReferral", source)
        self.assertIn("idempotent_recovery: true", source)
        self.assertIn("'entitled'", schema)
        # Chain payment cannot be confirmed by transaction calldata alone:
        # require solidified execution receipt and canonical USDT Transfer log.
        chain_source = (ROOT / "license-admin" / "chain_verifier.js").read_text(encoding="utf-8")
        self.assertIn("/walletsolidity/gettransactionbyid", chain_source)
        self.assertIn("/walletsolidity/gettransactioninfobyid", chain_source)
        self.assertIn("receipt.receipt?.result", chain_source)
        self.assertIn("TRANSFER_EVENT_TOPIC", chain_source)
        self.assertIn("idx_payment_intents_active_amount_unique", schema)
        self.assertIn("idx_payment_intents_one_active_per_hwid", schema)
        self.assertIn("idx_payment_audit_txid_unique", schema)
        # Cloud private key is checked against the exact client-pinned public key.
        self.assertIn("loadVerifiedSigningKey(env)", source)
        self.assertIn("cryptic-license-service-key-check-v1", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
