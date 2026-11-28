import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import worker from '../license-admin/cloudflare_worker_txid_lock.js';
import {
  verifyChainTransfer,
  USDT_CONTRACT_HEX,
  TRANSFER_EVENT_TOPIC,
} from '../license-admin/chain_verifier.js';

globalThis.crypto ??= webcrypto;

const alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
function encodeBase58(bytes) {
  let n = BigInt(`0x${Buffer.from(bytes).toString('hex')}`);
  let result = '';
  while (n > 0n) {
    const r = Number(n % 58n);
    result = alphabet[r] + result;
    n /= 58n;
  }
  for (const byte of bytes) {
    if (byte !== 0) break;
    result = `1${result}`;
  }
  return result;
}
async function makeAddress(hex21) {
  const payload = Buffer.from(hex21, 'hex');
  const first = await crypto.subtle.digest('SHA-256', payload);
  const second = await crypto.subtle.digest('SHA-256', first);
  return encodeBase58(Buffer.concat([payload, Buffer.from(second).subarray(0, 4)]));
}
const merchantHex = `41${'1234567890abcdef1234567890abcdef12345678'}`;
const merchantWallet = await makeAddress(merchantHex);
const txid = 'a'.repeat(64);
const expectedMicro = 15012345;
const amountHex = BigInt(expectedMicro).toString(16).padStart(64, '0');
const recipientHex = merchantHex.slice(2);
const calldata = `a9059cbb${'0'.repeat(24)}${recipientHex}${amountHex}`;
const validTx = {
  txID: txid,
  raw_data: {
    contract: [{
      type: 'TriggerSmartContract',
      parameter: { value: { contract_address: USDT_CONTRACT_HEX, data: calldata } },
    }],
  },
};
const validReceipt = {
  id: txid,
  blockTimeStamp: Date.now() - 30_000,
  receipt: { result: 'SUCCESS' },
  log: [{
    address: USDT_CONTRACT_HEX.slice(2),
    topics: [TRANSFER_EVENT_TOPIC, `${'0'.repeat(24)}${'f'.repeat(40)}`, `${'0'.repeat(24)}${recipientHex}`],
    data: amountHex,
  }],
};
const env = { MERCHANT_WALLET: merchantWallet, TRONGRID_API_KEY: 'test-key' };

async function runScenario({ tx = validTx, receipt = validReceipt, txStatus = 200, receiptStatus = 200 } = {}) {
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    assert.equal(init.method, 'POST');
    const body = JSON.parse(init.body);
    assert.equal(body.value, txid);
    if (String(url).endsWith('/gettransactionbyid')) {
      return new Response(JSON.stringify(tx), { status: txStatus });
    }
    if (String(url).endsWith('/gettransactioninfobyid')) {
      return new Response(JSON.stringify(receipt), { status: receiptStatus });
    }
    throw new Error(`Unexpected test URL ${url}`);
  };
  try {
    return await verifyChainTransfer(txid, expectedMicro, env);
  } finally {
    globalThis.fetch = oldFetch;
  }
}

const health = await worker.fetch(new Request('https://cryptic.test/v1/health'), {});
assert.equal(health.status, 503, 'Worker module must load and fail readiness without production bindings');

const ok = await runScenario();
assert.equal(ok.confirmed, true);
assert.equal(ok.micro, expectedMicro);

await assert.rejects(() => runScenario({ receipt: { ...validReceipt, receipt: { result: 'REVERT' } } }), /执行未成功/);
await assert.rejects(() => runScenario({ receipt: { ...validReceipt, result: 'FAILED' } }), /执行未成功/);
await assert.rejects(() => runScenario({ receipt: { ...validReceipt, log: [] } }), /Transfer 事件/);
await assert.rejects(() => runScenario({ receipt: { ...validReceipt, blockTimeStamp: 0 } }), /时间戳/);
await assert.rejects(() => runScenario({ receipt: { ...validReceipt, blockTimeStamp: Date.now() + 60 * 60 * 1000 } }), /晚于当前时间/);
await assert.rejects(() => runScenario({ receipt: { ...validReceipt, blockTimeStamp: Date.now() - 100 * 60 * 60 * 1000 } }), /超过 72 小时/);
await assert.rejects(() => runScenario({ tx: { ...validTx, txID: 'b'.repeat(64) } }), /TXID 不匹配/);
await assert.rejects(() => runScenario({ tx: { ...validTx, raw_data: { contract: [] } } }), /不是向商户地址转入指定金额/);
await assert.rejects(() => runScenario({ receiptStatus: 503 }), /执行回执查询失败/);
await assert.rejects(() => runScenario({ txStatus: 429 }), /限流/);

console.log('Worker module load/readiness + chain verifier: 11 scenarios passed');
