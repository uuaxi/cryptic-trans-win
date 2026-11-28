CREATE TABLE IF NOT EXISTS devices (
  hwid TEXT PRIMARY KEY,
  token_hash TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  revoked_at INTEGER
);

CREATE TABLE IF NOT EXISTS profiles (
  hwid TEXT PRIMARY KEY,
  invite_code TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_intents (
  id TEXT PRIMARY KEY,
  hwid TEXT NOT NULL,
  plan_code TEXT NOT NULL,
  amount_micro INTEGER NOT NULL,
  token_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('pending', 'processing', 'paid', 'entitled', 'cancelled', 'expired')),
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  paid_txid TEXT,
  paid_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_payment_intents_hwid_status ON payment_intents(hwid, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_intents_active_amount_unique
  ON payment_intents(amount_micro) WHERE status IN ('pending', 'processing');
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_intents_one_active_per_hwid
  ON payment_intents(hwid) WHERE status IN ('pending', 'processing');

CREATE TABLE IF NOT EXISTS orders (
  txid TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL UNIQUE,
  hwid TEXT NOT NULL,
  plan_code TEXT NOT NULL,
  amount_micro INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_hwid ON orders(hwid);

CREATE TABLE IF NOT EXISTS entitlements (
  hwid TEXT PRIMARY KEY,
  expires_at INTEGER NOT NULL DEFAULT 0,
  is_paid_vip INTEGER NOT NULL DEFAULT 0 CHECK(is_paid_vip IN (0, 1)),
  is_lifetime INTEGER NOT NULL DEFAULT 0 CHECK(is_lifetime IN (0, 1)),
  is_trial INTEGER NOT NULL DEFAULT 0 CHECK(is_trial IN (0, 1)),
  total_paid_micro INTEGER NOT NULL DEFAULT 0,
  invited_by_code TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS referrals (
  invitee_hwid TEXT PRIMARY KEY,
  inviter_hwid TEXT NOT NULL,
  invite_code TEXT NOT NULL,
  claim_id TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  rewarded_at INTEGER
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event TEXT NOT NULL,
  hwid TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  details_json TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_logs_hwid_created ON audit_logs(hwid, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_audit_txid_unique
  ON audit_logs(event, ref_id) WHERE event = 'payment_redeemed';

CREATE TABLE IF NOT EXISTS rate_limits (
  rate_key TEXT NOT NULL,
  bucket INTEGER NOT NULL,
  hits INTEGER NOT NULL,
  PRIMARY KEY(rate_key, bucket)
);
