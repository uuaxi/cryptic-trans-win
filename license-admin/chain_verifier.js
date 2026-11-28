/**
 * Server-side TRON payment verification for Cryptic Cloud Commerce.
 * Requires a solidified transaction, successful smart-contract receipt, the
 * official USDT-TRC20 contract, exact recipient/amount calldata and a matching
 * canonical Transfer event emitted in the execution receipt.
 */
export const USDT_CONTRACT_HEX = "41a614f803b6fd780986a42c78ec9c7f77e6ded13c";
export const TRANSFER_EVENT_TOPIC = "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef";
export const TRONGRID = "https://api.trongrid.io";
export const MAX_TX_AGE_MS = 72 * 60 * 60 * 1000;
export const FUTURE_SKEW_MS = 5 * 60 * 1000;

const hex = (bytes) => Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");

export async function b58ToHexAddress(value) {
  const alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
  if (typeof value !== "string" || !value.startsWith("T")) return "";
  let n = 0n;
  for (const ch of value) {
    const i = alphabet.indexOf(ch);
    if (i < 0) return "";
    n = n * 58n + BigInt(i);
  }
  const body = [];
  while (n > 0n) { body.push(Number(n & 255n)); n >>= 8n; }
  body.reverse();
  let zeros = 0;
  for (const ch of value) { if (ch === "1") zeros++; else break; }
  const full = new Uint8Array([...new Array(zeros).fill(0), ...body]);
  if (full.length !== 25) return "";
  const payload = full.slice(0, 21);
  if (payload[0] !== 0x41) return "";
  const first = await crypto.subtle.digest("SHA-256", payload);
  const second = await crypto.subtle.digest("SHA-256", first);
  const checksum = new Uint8Array(second).slice(0, 4);
  return checksum.every((b, i) => b === full[21 + i]) ? hex(payload) : "";
}

export function normalizeHexAddress(value) {
  let s = String(value || "").replace(/^0x/i, "").toLowerCase();
  if (/^[0-9a-f]{40}$/.test(s)) s = `41${s}`;
  return /^[0-9a-f]{42}$/.test(s) ? s : "";
}

export async function verifyChainTransfer(txid, expectedMicro, env) {
  if (!/^[0-9a-f]{64}$/.test(String(txid || ""))) throw new Error("TXID 格式非法");
  if (!Number.isSafeInteger(Number(expectedMicro)) || Number(expectedMicro) <= 0) throw new Error("订单金额非法");
  const headers = { accept: "application/json" };
  if (env.TRONGRID_API_KEY) headers["TRON-PRO-API-KEY"] = env.TRONGRID_API_KEY;

  // The solidified transaction provides the calldata, not the contract result.
  const txResponse = await fetch(`${TRONGRID}/walletsolidity/gettransactionbyid`, {
    method: "POST", headers: { ...headers, "content-type": "application/json" },
    body: JSON.stringify({ value: txid }), signal: AbortSignal.timeout(9000),
  });
  if (txResponse.status === 429) throw new Error("链上查询服务限流，请稍后重试");
  if (!txResponse.ok) throw new Error(`链上交易正文查询失败 HTTP ${txResponse.status}`);
  const tx = await txResponse.json();
  if (!tx || !tx.raw_data) throw new Error("链上交易正文不存在或尚未固化确认");
  if (String(tx.txID || "").toLowerCase() !== txid) throw new Error("链上返回的 TXID 不匹配");

  // Only the SolidityNode receipt proves that the contract execution succeeded.
  const receiptResponse = await fetch(`${TRONGRID}/walletsolidity/gettransactioninfobyid`, {
    method: "POST", headers: { ...headers, "content-type": "application/json" },
    body: JSON.stringify({ value: txid }), signal: AbortSignal.timeout(9000),
  });
  if (receiptResponse.status === 429) throw new Error("链上回执查询服务限流，请稍后重试");
  if (!receiptResponse.ok) throw new Error(`链上执行回执查询失败 HTTP ${receiptResponse.status}`);
  const receipt = await receiptResponse.json();
  if (!receipt || String(receipt.id || "").toLowerCase() !== txid) {
    throw new Error("交易尚未进入可确认的固化区块；请稍后使用同一 TXID 重试");
  }
  if (String(receipt.result || "").toUpperCase() === "FAILED" ||
      String(receipt.receipt?.result || "").toUpperCase() !== "SUCCESS") {
    throw new Error("链上智能合约执行未成功，拒绝核销");
  }

  const ts = Number(receipt.blockTimeStamp || 0);
  const now = Date.now();
  if (!Number.isFinite(ts) || ts <= 0) throw new Error("链上固化回执缺少有效区块时间戳");
  if (ts > now + FUTURE_SKEW_MS) throw new Error("链上交易时间晚于当前时间，拒绝核销");
  if (now - ts > MAX_TX_AGE_MS) throw new Error("该交易已超过 72 小时自助核销期限");

  const merchantHex = await b58ToHexAddress(env.MERCHANT_WALLET);
  if (!merchantHex) throw new Error("商户收款地址未正确配置或 Base58Check 校验失败");
  const merchantEvm = merchantHex.slice(2);

  // Inspect actual transaction calldata and require transfer(address,uint256).
  const contracts = tx.raw_data?.contract || [];
  let bodyMatched = false;
  for (const contract of contracts) {
    if (contract.type !== "TriggerSmartContract") continue;
    const value = contract.parameter?.value || {};
    if (normalizeHexAddress(value.contract_address) !== USDT_CONTRACT_HEX) continue;
    const data = String(value.data || "").toLowerCase();
    if (!/^a9059cbb[0-9a-f]{128}$/.test(data)) continue;
    const recipientHex = data.slice(32, 72);
    const micro = BigInt(`0x${data.slice(72, 136)}`);
    if (recipientHex === merchantEvm && micro === BigInt(expectedMicro)) bodyMatched = true;
  }
  if (!bodyMatched) throw new Error("交易正文不是向商户地址转入指定金额的官方 USDT-TRC20 转账");

  // Require the emitted Transfer log too, not only caller-supplied calldata.
  const logs = Array.isArray(receipt.log) ? receipt.log : [];
  const eventMatched = logs.some((log) => {
    const topics = Array.isArray(log.topics) ? log.topics : [];
    const contractHex = normalizeHexAddress(log.address);
    const recipientTopic = String(topics[2] || "").toLowerCase();
    const amountData = String(log.data || "").toLowerCase();
    if (contractHex !== USDT_CONTRACT_HEX || String(topics[0] || "").toLowerCase() !== TRANSFER_EVENT_TOPIC) return false;
    if (!/^0{24}[0-9a-f]{40}$/.test(recipientTopic) || recipientTopic.slice(-40) !== merchantEvm) return false;
    if (!/^[0-9a-f]{64}$/.test(amountData)) return false;
    return BigInt(`0x${amountData}`) === BigInt(expectedMicro);
  });
  if (!eventMatched) throw new Error("固化回执中未找到匹配官方 USDT 合约、收款地址和金额的 Transfer 事件");

  return { micro: Number(expectedMicro), timestamp: ts, confirmed: true };
}
