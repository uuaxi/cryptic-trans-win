/**
 * Cryptic Cloud Commerce Worker (Cloudflare Workers + D1)
 *
 * Required bindings/secrets:
 *   D1 binding: DB
 *   Secret: MERCHANT_WALLET
 *   Secret: ENTITLEMENT_SIGNING_PRIVATE_KEY_B64 (base64 of PKCS#8 DER Ed25519 private key)
 *   Optional secret: TRONGRID_API_KEY
 *
 * This replaces the unsafe KV get-then-put TXID lock. Client requests are
 * authenticated with a per-installation token; payment intents allocate a
 * unique six-decimal USDT amount; the Worker independently verifies the
 * confirmed USDT-TRC20 transfer and atomically consumes the intent/TXID in D1.
 */
import { verifyChainTransfer, b58ToHexAddress } from "./chain_verifier.js";

const ENTITLEMENT_PUBLIC_KEY_HEX = "9898f97dbfaa2638d1ac431af0c70bcba6fe226a7d9b9adc2b269af3568dc4bc";
const TOKEN_TTL_SECONDS = 24 * 60 * 60;
const INTENT_TTL_MS = 30 * 60 * 1000;
const PLANS = {
  month_30d: { priceMicro: 15000000, days: 30, lifetime: false },
  quarter_90d: { priceMicro: 30000000, days: 90, lifetime: false },
  half_year_180d: { priceMicro: 50000000, days: 180, lifetime: false },
  year_365d: { priceMicro: 80000000, days: 365, lifetime: false },
  lifetime_100y: { priceMicro: 150000000, days: 36500, lifetime: true },
};

const enc = new TextEncoder();
const json = (obj, status = 200) => new Response(JSON.stringify(obj), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});
const b64u = (bytes) => {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
};
const fromB64 = (s) => Uint8Array.from(atob(s), c => c.charCodeAt(0));
const hex = (bytes) => Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
const fromHex = (value) => Uint8Array.from(String(value).match(/.{2}/g) || [], pair => parseInt(pair, 16));
const randomToken = (size = 32) => {
  const bytes = crypto.getRandomValues(new Uint8Array(size));
  return b64u(bytes);
};
const sha256Hex = async (value) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(value))));
const validHwid = (s) => typeof s === "string" && /^[A-Z0-9-]{8,64}$/.test(s);
const validTxid = (s) => typeof s === "string" && /^[0-9a-f]{64}$/.test(s);
const asMicro = (n) => Math.round(Number(n) * 1e6);
const amountString = (micro) => `${Math.floor(micro / 1e6)}.${String(micro % 1e6).padStart(6, "0")}`;

async function enforceRateLimit(env, key, limit, windowMs = 60 * 60 * 1000) {
  const bucket = Math.floor(Date.now() / windowMs);
  await env.DB.prepare(`INSERT INTO rate_limits (rate_key, bucket, hits) VALUES (?, ?, 1)
    ON CONFLICT(rate_key, bucket) DO UPDATE SET hits = hits + 1`).bind(key, bucket).run();
  const row = await env.DB.prepare("SELECT hits FROM rate_limits WHERE rate_key = ? AND bucket = ?").bind(key, bucket).first();
  return Number(row?.hits || 0) <= limit;
}

async function authenticate(request, env) {
  const bearer = request.headers.get("authorization") || "";
  const token = bearer.startsWith("Bearer ") ? bearer.slice(7).trim() : "";
  if (!token || token.length < 40) return null;
  const tokenHash = await sha256Hex(token);
  return await env.DB.prepare(
    "SELECT hwid FROM devices WHERE token_hash = ? AND revoked_at IS NULL"
  ).bind(tokenHash).first();
}

async function loadVerifiedSigningKey(env) {
  if (!env.ENTITLEMENT_SIGNING_PRIVATE_KEY_B64) throw new Error("服务端权益签名密钥未配置");
  const der = fromB64(env.ENTITLEMENT_SIGNING_PRIVATE_KEY_B64);
  const privateKey = await crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
  const publicKey = await crypto.subtle.importKey(
    "raw", fromHex(ENTITLEMENT_PUBLIC_KEY_HEX), { name: "Ed25519" }, false, ["verify"]
  );
  const challenge = enc.encode("cryptic-license-service-key-check-v1");
  const signature = await crypto.subtle.sign("Ed25519", privateKey, challenge);
  if (!await crypto.subtle.verify("Ed25519", publicKey, signature, challenge)) {
    throw new Error("服务端签名私钥与客户端固定公钥不匹配；已阻止收款核销");
  }
  return privateKey;
}

async function signEntitlement(env, row) {
  const privateKey = await loadVerifiedSigningKey(env);
  const now = Math.floor(Date.now() / 1000);
  const exp = Number(row.expires_at || 0);
  const lifetime = Number(row.is_lifetime || 0) === 1;
  const payload = {
    iss: "cryptic-license-service", v: 1, hwid: row.hwid,
    is_paid_vip: Number(row.is_paid_vip || 0) === 1,
    is_trial_vip: Number(row.is_trial || 0) === 1,
    is_lifetime: lifetime,
    expires_at: exp,
    token_exp: Math.min(now + TOKEN_TTL_SECONDS, lifetime ? now + TOKEN_TTL_SECONDS : exp),
    iat: now,
    total_paid_usdt: Number(row.total_paid_micro || 0) / 1e6,
    invite_code: row.invite_code || "",
    invited_by_code: row.invited_by_code || "",
  };
  const payloadBytes = enc.encode(JSON.stringify(payload));
  const signature = new Uint8Array(await crypto.subtle.sign("Ed25519", privateKey, payloadBytes));
  return `${b64u(payloadBytes)}.${b64u(signature)}`;
}

async function getOrCreateProfile(env, hwid) {
  let profile = await env.DB.prepare("SELECT hwid, invite_code FROM profiles WHERE hwid = ?").bind(hwid).first();
  if (!profile) {
    // Match the deterministic six-hex invite code already shown by the client UI.
    const digest = await sha256Hex(hwid);
    const code = `INV-${digest.slice(0, 6).toUpperCase()}`;
    try {
      await env.DB.prepare("INSERT INTO profiles (hwid, invite_code, created_at) VALUES (?, ?, ?)").bind(hwid, code, Date.now()).run();
      profile = { hwid, invite_code: code };
    } catch (_) {
      // A very rare 24-bit collision must not silently attach the wrong profile.
      profile = await env.DB.prepare("SELECT hwid, invite_code FROM profiles WHERE hwid = ?").bind(hwid).first();
    }
  }
  if (!profile) throw new Error("无法创建会员档案，请重试");
  return profile;
}

async function entitlementFor(env, hwid) {
  const profile = await getOrCreateProfile(env, hwid);
  let row = await env.DB.prepare(`
    SELECT e.hwid, e.expires_at, e.is_paid_vip, e.is_lifetime, e.is_trial,
           e.total_paid_micro, e.invited_by_code, p.invite_code
      FROM entitlements e JOIN profiles p ON p.hwid = e.hwid WHERE e.hwid = ?
  `).bind(hwid).first();
  if (!row) {
    row = { hwid, expires_at: 0, is_paid_vip: 0, is_lifetime: 0, is_trial: 0, total_paid_micro: 0, invited_by_code: "", invite_code: profile.invite_code };
  }
  return row;
}

export default {
  async scheduled(_event, env, ctx) {
    if (!env.DB) return;
    const now = Date.now();
    const hourBucket = Math.floor(now / (60 * 60 * 1000));
    ctx.waitUntil(Promise.all([
      env.DB.prepare("UPDATE payment_intents SET status = 'expired' WHERE status = 'pending' AND expires_at < ?").bind(now).run(),
      env.DB.prepare("DELETE FROM rate_limits WHERE bucket < ?").bind(hourBucket - 48).run(),
    ]));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/v1/health") {
      try {
        if (!env.DB) throw new Error("D1 binding DB 未配置");
        await env.DB.prepare("SELECT COUNT(*) AS n FROM payment_intents").first();
        if (!await b58ToHexAddress(env.MERCHANT_WALLET)) throw new Error("商户钱包未配置或地址校验失败");
        await loadVerifiedSigningKey(env);
        return json({ ok: true, service: "cryptic-commerce", version: 3, ready: true });
      } catch (_) {
        return json({ ok: false, service: "cryptic-commerce", ready: false, msg: "服务端未就绪：请检查 D1 schema、商户钱包和权益签名密钥" }, 503);
      }
    }
    if (!env.DB) return json({ ok: false, msg: "D1 binding DB 未配置" }, 503);
    if (url.pathname === "/v1/txid/claim") return json({ ok: false, msg: "旧版 TXID claim 接口已禁用，请使用支付订单流程" }, 410);

    try {
      if (request.method === "POST" && url.pathname === "/v1/device/register") {
        const clientIp = request.headers.get("CF-Connecting-IP") || "";
        if (clientIp) {
          const ipKey = await sha256Hex(clientIp);
          if (!(await enforceRateLimit(env, `register-ip:${ipKey}`, 20)))
            return json({ ok: false, msg: "设备注册请求过于频繁，请稍后再试" }, 429);
        }
        const body = await request.json();
        const hwid = String(body.hwid || "").trim().toUpperCase();
        const token = String(body.device_token || "");
        if (!validHwid(hwid) || token.length < 40 || token.length > 256) return json({ ok: false, msg: "设备注册参数非法" }, 400);
        const tokenHash = await sha256Hex(token);
        const existing = await env.DB.prepare("SELECT token_hash FROM devices WHERE hwid = ? AND revoked_at IS NULL").bind(hwid).first();
        if (existing && existing.token_hash !== tokenHash) return json({ ok: false, msg: "该机器码已绑定其他安装凭据，请通过管理员设备解绑流程处理" }, 409);
        await env.DB.prepare("INSERT OR IGNORE INTO devices (hwid, token_hash, created_at) VALUES (?, ?, ?)").bind(hwid, tokenHash, Date.now()).run();
        await getOrCreateProfile(env, hwid);
        return json({ ok: true, hwid });
      }

      const device = await authenticate(request, env);
      if (!device) return json({ ok: false, msg: "设备身份验证失败，请重新绑定或联系支持" }, 401);
      const hwid = device.hwid;

      if (request.method === "GET" && url.pathname === "/v1/me") {
        const row = await entitlementFor(env, hwid);
        const token = Number(row.expires_at) > Math.floor(Date.now() / 1000) || Number(row.is_lifetime) === 1 ? await signEntitlement(env, row) : "";
        return json({ ok: true, entitlement_token: token, invite_code: row.invite_code, is_vip_active: !!token });
      }

      if (request.method === "POST" && url.pathname === "/v1/payment-intents") {
        if (!(await enforceRateLimit(env, `intent:${hwid}`, 5))) return json({ ok: false, msg: "订单创建请求过于频繁，请稍后再试" }, 429);
        const body = await request.json();
        const planCode = String(body.plan_code || "");
        const plan = PLANS[planCode];
        if (!plan) return json({ ok: false, msg: "会员套餐代码无效" }, 400);
        const now = Date.now();
        const merchantWallet = await b58ToHexAddress(env.MERCHANT_WALLET);
        if (!merchantWallet) return json({ ok: false, msg: "商户收款钱包未配置或地址校验失败；未创建支付订单" }, 503);
        await env.DB.prepare("UPDATE payment_intents SET status = 'expired' WHERE status = 'pending' AND expires_at < ?").bind(now).run();
        await env.DB.prepare("UPDATE payment_intents SET status = 'cancelled' WHERE hwid = ? AND status = 'pending'").bind(hwid).run();
        const intentId = crypto.randomUUID();
        const claimToken = randomToken(32);
        const tokenHash = await sha256Hex(claimToken);
        const expiresAt = now + INTENT_TTL_MS;
        // A partial unique D1 index guarantees no two active orders share an amount.
        // Retry random six-decimal tails on collision instead of risking TXID front-running.
        let amountMicro = 0;
        let inserted = false;
        for (let attempt = 0; attempt < 8; attempt++) {
          amountMicro = plan.priceMicro + (crypto.getRandomValues(new Uint32Array(1))[0] % 9999) + 1;
          try {
            await env.DB.prepare(`INSERT INTO payment_intents
              (id, hwid, plan_code, amount_micro, token_hash, status, created_at, expires_at)
              VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)`)
              .bind(intentId, hwid, planCode, amountMicro, tokenHash, now, expiresAt).run();
            inserted = true;
            break;
          } catch (error) {
            if (!String(error?.message || error).includes("UNIQUE constraint failed")) throw error;
          }
        }
        if (!inserted) return json({ ok: false, msg: "暂时无法分配唯一支付金额，请稍后重新生成订单" }, 503);
        return json({ ok: true, intent_id: intentId, claim_token: claimToken, plan_code: planCode,
          amount_micro: amountMicro, amount_usdt: amountString(amountMicro), wallet: env.MERCHANT_WALLET,
          expires_at: expiresAt });
      }

      if (request.method === "POST" && url.pathname === "/v1/payments/redeem") {
        if (!(await enforceRateLimit(env, `redeem:${hwid}`, 10))) return json({ ok: false, msg: "核销请求过于频繁，请稍后再试" }, 429);
        const body = await request.json();
        const txid = String(body.txid || "").trim().toLowerCase();
        const intentId = String(body.intent_id || "");
        const claimToken = String(body.claim_token || "");
        if (!validTxid(txid) || !intentId || claimToken.length < 32) return json({ ok: false, msg: "TXID 或支付订单凭据格式非法" }, 400);
        const intent = await env.DB.prepare("SELECT * FROM payment_intents WHERE id = ? AND hwid = ?").bind(intentId, hwid).first();
        if (!intent) return json({ ok: false, msg: "支付订单不存在或不属于本设备" }, 409);
        // Idempotent recovery: if the first successful response was lost in transit,
        // the same device/order/TXID receives the already-issued entitlement again.
        // This does not re-verify or re-accrue the payment and cannot change the TXID.
        if (intent.status === "entitled" && intent.paid_txid === txid) {
          const recoveredRow = await entitlementFor(env, hwid);
          return json({ ok: true, txid, amount_usdt: amountString(Number(intent.amount_micro)),
            entitlement_token: await signEntitlement(env, recoveredRow), idempotent_recovery: true });
        }
        if (intent.status !== "pending") return json({ ok: false, msg: "支付订单已处理、已取消或正在核销" }, 409);
        if (Number(intent.expires_at) < Date.now()) return json({ ok: false, msg: "支付订单已过期，请重新生成订单" }, 410);
        if (await sha256Hex(claimToken) !== intent.token_hash) return json({ ok: false, msg: "支付订单凭据不匹配" }, 403);
        const plan = PLANS[intent.plan_code];
        if (!plan) return json({ ok: false, msg: "支付订单套餐配置不存在" }, 500);
        await loadVerifiedSigningKey(env); // fail before consuming an order if signing config is wrong
        const transfer = await verifyChainTransfer(txid, Number(intent.amount_micro), env);
        const nowMs = Date.now();
        const nowSec = Math.floor(nowMs / 1000);
        const days = plan.days;
        const isLifetime = plan.lifetime ? 1 : 0;
        let batchResults;
        try {
          batchResults = await env.DB.batch([
            // Claim the intent exactly once inside the same D1 transaction.
            // Concurrent/replayed requests can no longer re-enter entitlement accrual.
            env.DB.prepare(`UPDATE payment_intents SET status = 'processing'
              WHERE id = ? AND hwid = ? AND status = 'pending' AND token_hash = ? AND expires_at >= ?`)
              .bind(intentId, hwid, intent.token_hash, nowMs),
            // Intentionally do NOT use OR IGNORE: duplicate TXID or intent conflicts
            // must abort and roll back the whole D1 batch.
            env.DB.prepare(`INSERT INTO orders (txid, intent_id, hwid, plan_code, amount_micro, created_at)
              SELECT ?, id, hwid, plan_code, amount_micro, ? FROM payment_intents
              WHERE id = ? AND hwid = ? AND status = 'processing' AND token_hash = ? AND expires_at >= ?`)
              .bind(txid, nowMs, intentId, hwid, intent.token_hash, nowMs),
            env.DB.prepare(`UPDATE payment_intents SET status = 'paid', paid_txid = ?, paid_at = ?
              WHERE id = ? AND hwid = ? AND status = 'processing'
                AND EXISTS (SELECT 1 FROM orders WHERE txid = ? AND intent_id = ? AND hwid = ?)`)
              .bind(txid, nowMs, intentId, hwid, txid, intentId, hwid),
            env.DB.prepare(`INSERT INTO entitlements (hwid, expires_at, is_paid_vip, is_lifetime, is_trial, total_paid_micro, invited_by_code, updated_at)
              SELECT i.hwid,
                CASE WHEN ? = 1 THEN 253402300799 ELSE MAX(COALESCE(e.expires_at, ?), ?) + ? * 86400 END,
                1, ?, 0, COALESCE(e.total_paid_micro, 0) + i.amount_micro,
                COALESCE(e.invited_by_code, ''), ?
              FROM payment_intents i LEFT JOIN entitlements e ON e.hwid = i.hwid
              WHERE i.id = ? AND i.status = 'paid' AND i.paid_txid = ?
                AND EXISTS (SELECT 1 FROM orders o WHERE o.txid = ? AND o.intent_id = i.id AND o.hwid = i.hwid)
              ON CONFLICT(hwid) DO UPDATE SET expires_at = excluded.expires_at, is_paid_vip = 1,
                is_lifetime = MAX(entitlements.is_lifetime, excluded.is_lifetime), is_trial = 0,
                total_paid_micro = excluded.total_paid_micro, updated_at = excluded.updated_at`)
              .bind(isLifetime, nowSec, nowSec, days, isLifetime, nowMs, intentId, txid, txid),
            env.DB.prepare(`UPDATE entitlements SET expires_at = MAX(expires_at, ?) + 15 * 86400, updated_at = ?
              WHERE hwid = (SELECT inviter_hwid FROM referrals WHERE invitee_hwid = ? AND rewarded_at IS NULL)
                AND EXISTS (SELECT 1 FROM payment_intents WHERE id = ? AND status = 'paid' AND paid_txid = ?)
                AND EXISTS (SELECT 1 FROM referrals WHERE invitee_hwid = ? AND rewarded_at IS NULL)`)
              .bind(nowSec, nowMs, hwid, intentId, txid, hwid),
            env.DB.prepare(`UPDATE referrals SET rewarded_at = ? WHERE invitee_hwid = ? AND rewarded_at IS NULL
              AND EXISTS (SELECT 1 FROM payment_intents WHERE id = ? AND status = 'paid' AND paid_txid = ?)`)
              .bind(nowMs, hwid, intentId, txid),
            // Finalize only after entitlement and referral side effects have been applied.
            // A replay can no longer select this order as status='paid'.
            env.DB.prepare(`UPDATE payment_intents SET status = 'entitled'
              WHERE id = ? AND hwid = ? AND status = 'paid' AND paid_txid = ?`)
              .bind(intentId, hwid, txid),
            env.DB.prepare(`INSERT OR IGNORE INTO audit_logs (event, hwid, ref_id, details_json, created_at)
              SELECT 'payment_redeemed', ?, ?, ?, ? FROM payment_intents
              WHERE id = ? AND status = 'entitled' AND paid_at = ?`)
              .bind(hwid, txid, JSON.stringify({ plan_code: intent.plan_code, amount_micro: transfer.micro }), nowMs, intentId, nowMs),
          ]);
        } catch (_) {
          // D1 batch is transactional: a uniqueness/constraint error rolls back
          // the claim, order, entitlement, referral bonus and audit row together.
          return json({ ok: false, msg: "订单已被处理或 TXID 已被使用；本次事务已回滚，未重复开通会员" }, 409);
        }
        if (!batchResults[0]?.meta?.changes || !batchResults[1]?.meta?.changes ||
            !batchResults[2]?.meta?.changes || !batchResults[3]?.meta?.changes ||
            !batchResults[6]?.meta?.changes) {
          return json({ ok: false, msg: "订单状态已变化或核销条件不再成立；未重复开通会员" }, 409);
        }
        const row = await entitlementFor(env, hwid);
        const entitlementToken = await signEntitlement(env, row);
        return json({ ok: true, txid, amount_usdt: amountString(transfer.micro), entitlement_token: entitlementToken });
      }

      if (request.method === "POST" && url.pathname === "/v1/referrals/apply") {
        if (!(await enforceRateLimit(env, `referral:${hwid}`, 3))) return json({ ok: false, msg: "邀请码验证请求过于频繁，请稍后再试" }, 429);
        await loadVerifiedSigningKey(env); // do not grant trial/referral state if credentials cannot be signed
        const body = await request.json();
        const code = String(body.invite_code || "").trim().toUpperCase();
        if (!/^INV-[A-Z0-9]{6}$/.test(code)) return json({ ok: false, msg: "邀请码格式非法" }, 400);
        // Idempotent invite redemption: a lost response must not turn a successful
        // one-time invite into an apparent failure on retry or issue a second bonus.
        const existingReferral = await env.DB.prepare("SELECT invite_code FROM referrals WHERE invitee_hwid = ?").bind(hwid).first();
        if (existingReferral) {
          if (existingReferral.invite_code !== code) return json({ ok: false, msg: "本设备已经使用过其他邀请码，不能重复领取" }, 409);
          const recoveredRow = await entitlementFor(env, hwid);
          if (Number(recoveredRow.expires_at) <= Math.floor(Date.now() / 1000))
            return json({ ok: false, msg: "该邀请码的试用权益已到期" }, 409);
          return json({ ok: true, entitlement_token: await signEntitlement(env, recoveredRow),
            msg: "邀请码权益此前已成功发放，本次已恢复同步", idempotent_recovery: true });
        }
        const inviter = await env.DB.prepare(`SELECT p.hwid, e.expires_at, e.is_paid_vip, e.is_lifetime
          FROM profiles p JOIN entitlements e ON e.hwid = p.hwid WHERE p.invite_code = ?`).bind(code).first();
        const nowSec = Math.floor(Date.now() / 1000);
        if (!inviter || Number(inviter.is_paid_vip) !== 1 || (Number(inviter.is_lifetime) !== 1 && Number(inviter.expires_at) <= nowSec))
          return json({ ok: false, msg: "邀请码不存在或所属邀请人不是有效付费 VIP" }, 404);
        if (inviter.hwid === hwid) return json({ ok: false, msg: "不能填写自己的邀请码" }, 400);
        const own = await entitlementFor(env, hwid);
        if (Number(own.is_paid_vip || 0) === 1) return json({ ok: false, msg: "已付费会员不能领取新客邀请体验" }, 409);
        const claimId = crypto.randomUUID();
        const nowMs = Date.now();
        const results = await env.DB.batch([
          env.DB.prepare("INSERT INTO referrals (invitee_hwid, inviter_hwid, invite_code, claim_id, created_at) VALUES (?, ?, ?, ?, ?)")
            .bind(hwid, inviter.hwid, code, claimId, nowMs),
          env.DB.prepare(`INSERT INTO entitlements (hwid, expires_at, is_paid_vip, is_lifetime, is_trial, total_paid_micro, invited_by_code, updated_at)
            VALUES (?, ?, 0, 0, 1, 0, ?, ?)
            ON CONFLICT(hwid) DO UPDATE SET expires_at = MAX(entitlements.expires_at, ?) + 2 * 86400,
              is_trial = 1, invited_by_code = excluded.invited_by_code, updated_at = excluded.updated_at`)
            .bind(hwid, nowSec + 2 * 86400, code, nowMs, nowSec),
          env.DB.prepare("UPDATE entitlements SET expires_at = MAX(expires_at, ?) + 3 * 86400, updated_at = ? WHERE hwid = ? AND EXISTS (SELECT 1 FROM referrals WHERE claim_id = ?)")
            .bind(nowSec, nowMs, inviter.hwid, claimId),
          env.DB.prepare("INSERT INTO audit_logs (event, hwid, ref_id, details_json, created_at) VALUES ('referral_applied', ?, ?, ?, ?)")
            .bind(hwid, code, JSON.stringify({ inviter_hwid: inviter.hwid, claim_id: claimId }), nowMs),
        ]);
        if (!results[0]?.meta?.changes) return json({ ok: false, msg: "该设备已经领取过邀请奖励" }, 409);
        const row = await entitlementFor(env, hwid);
        return json({ ok: true, entitlement_token: await signEntitlement(env, row), msg: "邀请验证成功，体验权益已发放" });
      }

      return json({ ok: false, msg: "Not Found" }, 404);
    } catch (error) {
      // Keep internal implementation details out of public responses. The
      // Cloudflare dashboard retains the request logs for operator diagnosis.
      console.error("cryptic-commerce request failed", {
        path: url.pathname,
        name: String(error?.name || "Error"),
      });
      return json({ ok: false, msg: "云端服务暂时无法完成请求；请刷新状态后再确认结果，切勿重复付款" }, 503);
    }
  },
};
