#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Legacy compatibility guards for the retired client-side payment flow.

Commercial payments are now created and redeemed only through CommerceClient
and the Cloudflare/D1 order service. This module deliberately cannot approve a
TXID or grant membership locally. The timestamp helper remains for migration
and security regression tests.
"""
from __future__ import annotations
import time
from typing import Tuple

DEFAULT_TX_MAX_AGE_HOURS = 72.0


def _check_tx_timestamp_freshness(tx: dict, max_age_hours: float) -> Tuple[bool, str]:
    """Strictly validate a millisecond timestamp; reject missing/invalid/stale/future values."""
    if not isinstance(tx, dict):
        return False, "链上交易数据格式非法"
    if not isinstance(max_age_hours, (int, float)) or max_age_hours <= 0:
        return False, "交易时效配置非法：max_age_hours 必须大于 0"
    raw_ts = tx.get("block_timestamp")
    if raw_ts in (None, ""):
        raw_ts = (tx.get("raw_data") or {}).get("timestamp")
    if isinstance(raw_ts, bool):
        return False, "链上交易时间戳非法"
    try:
        ts_ms = int(raw_ts)
    except (TypeError, ValueError, OverflowError):
        return False, "链上交易缺少有效区块时间戳，无法安全核销"
    if ts_ms <= 0:
        return False, "链上交易时间戳非法，无法安全核销"
    tx_sec = ts_ms / 1000.0
    now = time.time()
    if tx_sec > now + 300:
        return False, "链上交易时间明显晚于当前时间，拒绝核销"
    age_hours = max(0.0, (now - tx_sec) / 3600.0)
    if age_hours > max_age_hours:
        return False, (
            f"该笔交易发生于 {age_hours:.1f} 小时前，已超过 {max_age_hours:.0f} 小时自助核销有效期，"
            "请联系商家人工核验"
        )
    return True, ""


def _claim_txid_cloud_worker(worker_url: str, txid: str, hwid: str, amount_usdt: float) -> Tuple[bool, str]:
    """Retired API compatibility stub: the old unbound TXID claim endpoint is disabled."""
    return False, "旧版 TXID 单步核销接口已禁用。请通过应用生成唯一支付订单并使用订单凭据核销。"


def verify_trc20_txid(
    txid: str,
    expect_wallet_base58: str,
    min_usdt: float,
    api_key: str = "",
    timeout: float = 8.0,
    max_age_hours: float = DEFAULT_TX_MAX_AGE_HOURS,
    worker_url: str = "",
    hwid: str = "",
) -> Tuple[bool, float, str]:
    """Retired local validator. Always refuses to grant membership outside the order flow."""
    return (
        False,
        0.0,
        "旧版客户端直接核验 TXID 的付款流程已禁用。请先在会员中心生成云端支付订单，再提交 TXID。",
    )
