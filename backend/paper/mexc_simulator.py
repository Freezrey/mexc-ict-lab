"""MEXC USDT-M Perpetual Cross-Margin Paper Trading Simulator.

Models real MEXC contract specs (contractSize, maxLeverage, maintenanceMarginRate, lot steps),
exact $1.00 SL-loss sizing with 0.8% min SL floor, maker/taker fees, stop slippage,
live 8-hour funding rates, Cross-Margin liquidation checks, and exports dashboard JSON
for both the local workbench and standalone GitHub Pages dashboard.
"""

from __future__ import annotations

import csv
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

from backend.backtest.engine import detect_latest_signal, get_btc_macro_status
from backend.backtest.schema import StrategyConfig
from backend.data.mexc_loader import (
    OHLCV_COLUMNS,
    TIMEFRAME_SECONDS,
    clean_ohlcv_df,
    df_to_candle_dicts,
)
from backend.scripts.scan_top100 import _is_crypto_symbol, _ticker_quote_volume
from backend.smc.detector import detect_smc

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
PAPER_DIR = ROOT_DIR / "paper_trading"
STATE_PATH = PAPER_DIR / "state.json"
TRADES_CSV_PATH = PAPER_DIR / "trades.csv"
EQUITY_CSV_PATH = PAPER_DIR / "equity_log.csv"
DASHBOARD_JSON_PATH = ROOT_DIR / "docs" / "data" / "dashboard.json"
DEFAULT_STRATEGY_PATH = ROOT_DIR / "strategies" / "ict_2022_1h_1d_filtered_50usd.json"

DEFAULT_INITIAL_EQUITY = 50.0
DEFAULT_RISK_USD = 1.0
DEFAULT_MAX_OPEN = 3
DEFAULT_TOP_N = 30
MAX_SEEN_SIGNALS = 600
CHART_BAR_LIMIT = 140


def _now_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _extract_contract_spec(symbol: str, market: dict[str, Any] | None) -> dict[str, Any]:
    if not market:
        return {
            "symbol": symbol,
            "contract_size": 1.0,
            "max_leverage": 50.0,
            "mmr": 0.004,
            "min_contracts": 1.0,
            "amount_step": 1.0,
        }
    info = market.get("info") or {}
    limits = market.get("limits") or {}
    precision = market.get("precision") or {}

    cs_raw = market.get("contractSize") or info.get("contractSize") or 1.0
    try:
        contract_size = max(1e-12, float(cs_raw))
    except (TypeError, ValueError):
        contract_size = 1.0

    lev_raw = (limits.get("leverage") or {}).get("max") or info.get("maxLeverage") or 50.0
    try:
        max_leverage = max(1.0, min(200.0, float(lev_raw)))
    except (TypeError, ValueError):
        max_leverage = 50.0

    mmr_raw = info.get("maintenanceMarginRate") or info.get("mmr") or 0.004
    try:
        mmr = max(0.002, min(0.05, float(mmr_raw)))
    except (TypeError, ValueError):
        mmr = 0.004

    min_amt_raw = (limits.get("amount") or {}).get("min") or info.get("minVol") or 1.0
    try:
        min_contracts = max(1e-9, float(min_amt_raw))
    except (TypeError, ValueError):
        min_contracts = 1.0

    prec_amt = precision.get("amount")
    if isinstance(prec_amt, int) and prec_amt >= 0:
        amount_step = 10.0 ** (-prec_amt)
    elif isinstance(prec_amt, float) and 0 < prec_amt <= 1.0:
        amount_step = prec_amt
    elif isinstance(prec_amt, float) and prec_amt > 1.0:
        amount_step = float(prec_amt)
    else:
        amount_step = min_contracts

    return {
        "symbol": symbol,
        "contract_size": contract_size,
        "max_leverage": max_leverage,
        "mmr": mmr,
        "min_contracts": min_contracts,
        "amount_step": amount_step,
    }


def size_mexc_position(
    entry_price: float,
    sl_price: float,
    risk_usd: float,
    spec: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Compute exact MEXC contract quantity sized to lose ~$risk_usd at SL."""
    sl_dist = abs(entry_price - sl_price)
    if entry_price <= 0 or sl_dist <= 0 or risk_usd <= 0:
        return None, "invalid price/SL distance"

    contract_size = float(spec["contract_size"])
    step = float(spec["amount_step"])
    min_c = float(spec["min_contracts"])
    max_lev = float(spec["max_leverage"])
    mmr = float(spec["mmr"])

    raw_base_qty = risk_usd / sl_dist
    raw_contracts = raw_base_qty / contract_size
    # Round to nearest allowed step (prefer flooring, fall back to min_c if close enough)
    if step > 0:
        floored = math.floor(raw_contracts / step) * step
        contracts = floored if floored >= min_c else min_c
    else:
        contracts = max(min_c, raw_contracts)

    contracts = round(contracts, 8)
    base_qty = contracts * contract_size
    actual_risk_usd = base_qty * sl_dist
    if actual_risk_usd > risk_usd * 1.35:
        return None, f"min lot forces ${actual_risk_usd:.2f} risk (> $1.35 cap)"

    notional_usd = base_qty * entry_price
    initial_margin_usd = notional_usd / max_lev
    mmr_usd = notional_usd * mmr
    return {
        "contracts": contracts,
        "contract_size": contract_size,
        "base_qty": base_qty,
        "notional_usd": round(notional_usd, 4),
        "actual_risk_usd": round(actual_risk_usd, 4),
        "max_leverage": max_lev,
        "initial_margin_usd": round(initial_margin_usd, 4),
        "mmr": mmr,
        "mmr_usd": round(mmr_usd, 4),
    }, None


def create_initial_state(
    initial_equity: float = DEFAULT_INITIAL_EQUITY,
    risk_usd: float = DEFAULT_RISK_USD,
    max_open: int = DEFAULT_MAX_OPEN,
    strategy_name: str = "ict_2022_1h_1d_filtered_50usd",
    strategy_title: str = "ICT 2022 CE Filtered ($50 / $1 Risk, 4.5R)",
    now_sec: int | None = None,
) -> dict[str, Any]:
    ts = int(now_sec if now_sec is not None else time.time())
    return {
        "version": 1,
        "started_at": ts,
        "last_scan_at": None,
        "strategy_name": strategy_name,
        "strategy_title": strategy_title,
        "initial_equity": float(initial_equity),
        "wallet_balance": float(initial_equity),
        "risk_usd": float(risk_usd),
        "max_open": int(max_open),
        "margin_mode": "cross",
        "leverage_mode": "max",
        "peak_equity": float(initial_equity),
        "max_drawdown_usd": 0.0,
        "max_drawdown_pct": 0.0,
        "total_fees_usd": 0.0,
        "total_funding_usd": 0.0,
        "liquidated": False,
        "trade_seq": 1,
        "open_positions": [],
        "pending_orders": [],
        "closed_trades": [],
        "equity_curve": [{"time": ts, "equity": round(float(initial_equity), 2), "wallet": round(float(initial_equity), 2)}],
        "seen_signal_keys": [],
        "skipped_notes": [],
        "btc_macro": {"bias": None, "close": None, "ema": None, "tf": "1d", "ema_period": 20, "bar_time": None},
        "watchlist": [],
        "scan_count": 0,
    }


def _compute_metrics(state: dict[str, Any], live_prices: dict[str, float]) -> dict[str, Any]:
    closed = state["closed_trades"]
    open_pos = state["open_positions"]
    wallet = float(state["wallet_balance"])
    initial = float(state["initial_equity"])

    upnl = 0.0
    used_margin = 0.0
    total_notional = 0.0
    total_mmr = 0.0
    for p in open_pos:
        mark = float(live_prices.get(p["symbol"], p.get("mark_price", p["entry_price"])))
        qty = float(p["base_qty"])
        if p["direction"] == "long":
            p_upnl = (mark - float(p["entry_price"])) * qty
        else:
            p_upnl = (float(p["entry_price"]) - mark) * qty
        p["mark_price"] = round(mark, 6)
        p["unrealized_pnl_usd"] = round(p_upnl, 4)
        p["unrealized_r"] = round(p_upnl / float(p["risk_usd"]), 2) if float(p["risk_usd"]) > 0 else 0.0
        upnl += p_upnl
        used_margin += float(p["initial_margin_usd"])
        total_notional += qty * mark
        total_mmr += qty * mark * float(p.get("mmr", 0.004))

    total_equity = max(0.0, wallet + upnl)
    free_margin = max(0.0, total_equity - used_margin)
    margin_ratio = (total_mmr / total_equity * 100.0) if total_equity > 0 else 100.0

    wins = [t for t in closed if float(t["net_pnl_usd"]) > 0]
    losses = [t for t in closed if float(t["net_pnl_usd"]) < 0]
    total_closed = len(closed)
    gp = sum(float(t["net_pnl_usd"]) for t in wins)
    gl = abs(sum(float(t["net_pnl_usd"]) for t in losses))
    pf = round(gp / gl, 2) if gl > 0 else (None if gp > 0 else 0.0)
    wr = round((len(wins) / total_closed * 100.0) if total_closed else 0.0, 1)
    avg_r = round((sum(float(t["net_r"]) for t in closed) / total_closed) if total_closed else 0.0, 3)

    peak = max(float(state.get("peak_equity", initial)), total_equity)
    dd_usd = max(0.0, peak - total_equity)
    dd_pct = (dd_usd / peak * 100.0) if peak > 0 else 0.0
    state["peak_equity"] = round(peak, 4)
    state["max_drawdown_usd"] = round(max(float(state.get("max_drawdown_usd", 0.0)), dd_usd), 4)
    state["max_drawdown_pct"] = round(max(float(state.get("max_drawdown_pct", 0.0)), dd_pct), 2)

    net_usd = total_equity - initial
    net_pct = (net_usd / initial * 100.0) if initial > 0 else 0.0
    return {
        "initial_equity": round(initial, 2),
        "wallet_balance": round(wallet, 2),
        "unrealized_pnl_usd": round(upnl, 2),
        "total_equity": round(total_equity, 2),
        "net_usd": round(net_usd, 2),
        "net_pct": round(net_pct, 2),
        "used_margin_usd": round(used_margin, 2),
        "free_margin_usd": round(free_margin, 2),
        "total_notional_usd": round(total_notional, 2),
        "effective_leverage": round(total_notional / total_equity, 2) if total_equity > 0 else 0.0,
        "margin_ratio_pct": round(margin_ratio, 2),
        "open_count": len(open_pos),
        "pending_count": len(state["pending_orders"]),
        "closed_count": total_closed,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": wr,
        "profit_factor": pf,
        "expectancy_r": avg_r,
        "max_drawdown_usd": round(float(state["max_drawdown_usd"]), 2),
        "max_drawdown_pct": round(float(state["max_drawdown_pct"]), 1),
        "total_fees_usd": round(float(state.get("total_fees_usd", 0.0)), 3),
        "total_funding_usd": round(float(state.get("total_funding_usd", 0.0)), 3),
        "liquidated": bool(state.get("liquidated", False)),
    }


def _close_paper_position(
    state: dict[str, Any],
    pos: dict[str, Any],
    exit_time: int,
    raw_exit_price: float,
    exit_reason: str,
    config: StrategyConfig,
) -> dict[str, Any]:
    slip = config.execution.slippage_bps / 10_000.0
    exit_fee_rate = config.execution.exit_fee_bps / 10_000.0

    if exit_reason in ("SL", "TIMEOUT", "LIQUIDATED"):
        exit_price = raw_exit_price * (1.0 - slip) if pos["direction"] == "long" else raw_exit_price * (1.0 + slip)
    else:
        exit_price = raw_exit_price

    qty = float(pos["base_qty"])
    entry_price = float(pos["entry_price"])
    gross_pnl = (exit_price - entry_price) * qty if pos["direction"] == "long" else (entry_price - exit_price) * qty
    exit_fee_usd = abs(exit_price * qty) * exit_fee_rate
    entry_fee_usd = float(pos["entry_fee_usd"])
    funding_usd = float(pos.get("funding_usd", 0.0))

    # entry_fee and funding were already debited from wallet_balance incrementally; only apply gross_pnl - exit_fee now
    state["wallet_balance"] = max(0.0, float(state["wallet_balance"]) + gross_pnl - exit_fee_usd)
    state["total_fees_usd"] = float(state.get("total_fees_usd", 0.0)) + exit_fee_usd

    net_pnl = gross_pnl - entry_fee_usd - exit_fee_usd - funding_usd
    risk_usd = float(pos["risk_usd"])
    net_r = (net_pnl / risk_usd) if risk_usd > 0 else 0.0

    closed_rec = {
        **pos,
        "exit_time": int(exit_time),
        "exit_price": round(exit_price, 6),
        "exit_reason": exit_reason,
        "gross_pnl_usd": round(gross_pnl, 4),
        "exit_fee_usd": round(exit_fee_usd, 4),
        "total_fees_usd": round(entry_fee_usd + exit_fee_usd, 4),
        "net_pnl_usd": round(net_pnl, 4),
        "net_r": round(net_r, 3),
        "wallet_after": round(float(state["wallet_balance"]), 2),
    }
    closed_rec.pop("mark_price", None)
    closed_rec.pop("unrealized_pnl_usd", None)
    closed_rec.pop("unrealized_r", None)
    return closed_rec


def process_candles_for_state(
    state: dict[str, Any],
    candles_by_sym: dict[str, dict[str, pd.DataFrame]],
    btc_1d_df: pd.DataFrame | None,
    live_prices: dict[str, float],
    specs_by_sym: dict[str, dict[str, Any]],
    funding_rates_by_sym: dict[str, float],
    config: StrategyConfig,
    now_sec: int,
    max_signal_age_bars: int = 4,
    build_charts: bool = True,
) -> dict[str, Any]:
    """Pure, idempotent tick processor for unit testing and live hourly execution."""
    ltf_sec = TIMEFRAME_SECONDS.get(config.ltf, 3600)
    htf_sec = TIMEFRAME_SECONDS.get(config.htf, 86400)
    entry_fee_rate = config.execution.entry_fee_bps / 10_000.0
    max_open = int(state.get("max_open", DEFAULT_MAX_OPEN))
    risk_usd_cfg = float(state.get("risk_usd", DEFAULT_RISK_USD))
    skipped_notes: list[str] = []

    # Strictly filter to closed candles only
    closed_1h: dict[str, pd.DataFrame] = {}
    closed_1d: dict[str, pd.DataFrame] = {}
    for sym, dmap in candles_by_sym.items():
        if "1h" in dmap and len(dmap["1h"]) > 0:
            c1h = dmap["1h"][dmap["1h"]["time"] + ltf_sec <= now_sec].reset_index(drop=True)
            if len(c1h) > 0:
                closed_1h[sym] = c1h
        if "1d" in dmap and len(dmap["1d"]) > 0:
            c1d = dmap["1d"][dmap["1d"]["time"] + htf_sec <= now_sec].reset_index(drop=True)
            if len(c1d) > 0:
                closed_1d[sym] = c1d

    btc_1d_closed = (
        btc_1d_df[btc_1d_df["time"] + 86400 <= now_sec].reset_index(drop=True)
        if btc_1d_df is not None and len(btc_1d_df) > 0
        else closed_1d.get("BTC/USDT:USDT")
    )
    state["btc_macro"] = get_btc_macro_status(
        btc_1d_closed, config.filters.btc_macro_tf, config.filters.btc_macro_ema_period, now_sec=now_sec
    )

    # Index candles by timestamp for quick chronological replay
    bar_lookup: dict[str, dict[int, dict[str, float]]] = {}
    all_unseen_times: set[int] = set()
    for sym, df in closed_1h.items():
        mp: dict[int, dict[str, float]] = {}
        for row in df.itertuples(index=False):
            t_val = int(row.time)
            mp[t_val] = {
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
            }
        bar_lookup[sym] = mp

    # Collect unseen timestamps for active positions
    for pos in state["open_positions"]:
        last_bt = int(pos.get("last_bar_time", pos["entry_time"]))
        for t_val in bar_lookup.get(pos["symbol"], {}):
            if t_val > last_bt:
                all_unseen_times.add(t_val)

    # PHASE 1: Advance open positions chronologically (funding + Cross-Margin liquidation + SL/TP/Timeout)
    for bt in sorted(all_unseen_times):
        if state.get("liquidated") or not state["open_positions"]:
            break

        # 1a. Apply 8-hour funding at 00:00, 08:00, 16:00 UTC
        if bt % 28800 == 0:
            for pos in state["open_positions"]:
                if bt <= int(pos["entry_time"]) or bt <= int(pos.get("last_funding_time", 0)):
                    continue
                if bt not in bar_lookup.get(pos["symbol"], {}):
                    continue
                rate = float(funding_rates_by_sym.get(pos["symbol"], 0.0001))
                mark_p = bar_lookup[pos["symbol"]][bt]["open"]
                notional = float(pos["base_qty"]) * mark_p
                # Positive rate: longs pay, shorts receive
                fund_cost = notional * rate if pos["direction"] == "long" else -notional * rate
                state["wallet_balance"] = float(state["wallet_balance"]) - fund_cost
                pos["funding_usd"] = round(float(pos.get("funding_usd", 0.0)) + fund_cost, 6)
                pos["last_funding_time"] = bt
                state["total_funding_usd"] = float(state.get("total_funding_usd", 0.0)) + fund_cost

        # 1b. Cross-Margin Maintenance Margin Liquidation Check
        worst_upnl_sum = 0.0
        total_mmr = 0.0
        any_bar = False
        for pos in state["open_positions"]:
            bar = bar_lookup.get(pos["symbol"], {}).get(bt)
            if bar is None:
                mark = float(live_prices.get(pos["symbol"], pos["entry_price"]))
                w_p = mark
            else:
                any_bar = True
                w_p = bar["low"] if pos["direction"] == "long" else bar["high"]
            qty = float(pos["base_qty"])
            w_upnl = (w_p - float(pos["entry_price"])) * qty if pos["direction"] == "long" else (float(pos["entry_price"]) - w_p) * qty
            worst_upnl_sum += w_upnl
            total_mmr += qty * w_p * float(pos.get("mmr", 0.004))

        if any_bar and (float(state["wallet_balance"]) + worst_upnl_sum) <= total_mmr:
            for pos in list(state["open_positions"]):
                bar = bar_lookup.get(pos["symbol"], {}).get(bt)
                liq_px = (bar["low"] if pos["direction"] == "long" else bar["high"]) if bar else float(pos["entry_price"])
                rec = _close_paper_position(state, pos, bt, liq_px, "LIQUIDATED", config)
                state["closed_trades"].append(rec)
            state["open_positions"] = []
            state["wallet_balance"] = 0.0
            state["liquidated"] = True
            skipped_notes.append(f"CROSS-MARGIN LIQUIDATION triggered at {_now_iso(bt)}")
            break

        # 1c. SL-before-TP and timeout check
        still_open: list[dict[str, Any]] = []
        for pos in state["open_positions"]:
            bar = bar_lookup.get(pos["symbol"], {}).get(bt)
            if bar is None or bt <= int(pos.get("last_bar_time", pos["entry_time"])):
                still_open.append(pos)
                continue
            o_t, h_t, l_t, c_t = bar["open"], bar["high"], bar["low"], bar["close"]
            sl_p = float(pos["sl_price"])
            tp_p = float(pos["tp_price"])
            exit_reason: str | None = None
            raw_exit = c_t

            if pos["direction"] == "long":
                if l_t <= sl_p:
                    exit_reason = "SL"
                    raw_exit = min(sl_p, o_t) if o_t < sl_p else sl_p
                elif h_t >= tp_p:
                    exit_reason = "TP"
                    raw_exit = tp_p
            else:
                if h_t >= sl_p:
                    exit_reason = "SL"
                    raw_exit = max(sl_p, o_t) if o_t > sl_p else sl_p
                elif l_t <= tp_p:
                    exit_reason = "TP"
                    raw_exit = tp_p

            bars_held = (bt - int(pos["entry_time"])) // ltf_sec
            if exit_reason is None and bars_held >= config.risk.max_bars_in_trade:
                exit_reason = "TIMEOUT"
                raw_exit = c_t

            pos["last_bar_time"] = bt
            if exit_reason is not None:
                rec = _close_paper_position(state, pos, bt, raw_exit, exit_reason, config)
                state["closed_trades"].append(rec)
            else:
                still_open.append(pos)
        state["open_positions"] = still_open

    # PHASE 2: Process pending limit orders against unseen closed 1H bars
    still_pending: list[dict[str, Any]] = []
    open_syms = {p["symbol"] for p in state["open_positions"]}
    for pend in state["pending_orders"]:
        sym = pend["symbol"]
        sym_bars = bar_lookup.get(sym, {})
        last_chk = int(pend.get("last_checked_time", pend["signal_time"]))
        future_times = sorted(t for t in sym_bars if t > last_chk and t > int(pend["signal_time"]))
        expired = False
        filled = False

        for bt in future_times:
            if bt > int(pend["expire_time"]):
                expired = True
                break
            bar = sym_bars[bt]
            pend["last_checked_time"] = bt
            if state.get("liquidated") or sym in open_syms:
                continue
            entry_p = float(pend["entry_price"])
            touched = (pend["direction"] == "long" and bar["low"] <= entry_p) or (
                pend["direction"] == "short" and bar["high"] >= entry_p
            )
            if not touched:
                continue
            if len(state["open_positions"]) >= max_open:
                skipped_notes.append(f"{sym.split('/')[0]} limit touched @ {entry_p:.4f} skipped (max {max_open} open)")
                expired = True
                break

            fill_price = min(bar["open"], entry_p) if pend["direction"] == "long" else max(bar["open"], entry_p)
            spec = specs_by_sym.get(sym) or _extract_contract_spec(sym, None)
            avail_risk = min(risk_usd_cfg, float(state["wallet_balance"]))
            sized, err = size_mexc_position(fill_price, float(pend["sl_price"]), avail_risk, spec)
            if sized is None:
                skipped_notes.append(f"{sym.split('/')[0]} skipped: {err}")
                expired = True
                break

            used_margin = sum(float(p["initial_margin_usd"]) for p in state["open_positions"])
            free_margin = float(state["wallet_balance"]) - used_margin
            if sized["initial_margin_usd"] > free_margin:
                skipped_notes.append(f"{sym.split('/')[0]} skipped: insufficient margin (${free_margin:.2f} free)")
                expired = True
                break

            entry_fee_usd = sized["notional_usd"] * entry_fee_rate
            state["wallet_balance"] = max(0.0, float(state["wallet_balance"]) - entry_fee_usd)
            state["total_fees_usd"] = float(state.get("total_fees_usd", 0.0)) + entry_fee_usd

            new_pos = {
                "id": int(state["trade_seq"]),
                "symbol": sym,
                "direction": pend["direction"],
                "session": pend["session"],
                "htf_bias": pend["htf_bias"],
                "zone_id": pend["zone_id"],
                "zone_type": pend["zone_type"],
                "zone_top": pend["zone_top"],
                "zone_bottom": pend["zone_bottom"],
                "signal_time": int(pend["signal_time"]),
                "entry_time": bt,
                "last_bar_time": bt,
                "last_funding_time": bt,
                "entry_price": round(fill_price, 6),
                "sl_price": round(float(pend["sl_price"]), 6),
                "tp_price": round(float(pend["tp_price"]), 6),
                "risk_usd": sized["actual_risk_usd"],
                "contracts": sized["contracts"],
                "contract_size": sized["contract_size"],
                "base_qty": sized["base_qty"],
                "notional_usd": sized["notional_usd"],
                "max_leverage": sized["max_leverage"],
                "initial_margin_usd": sized["initial_margin_usd"],
                "mmr": sized["mmr"],
                "entry_fee_usd": round(entry_fee_usd, 4),
                "funding_usd": 0.0,
                "confirmation_kind": pend["confirmation_kind"],
                "sweep_side": pend["sweep_side"],
                "sweep_price": pend.get("sweep_price"),
                "entry_reason": pend["entry_reason"],
                "sl_reason": pend["sl_reason"],
                "tp_reason": pend["tp_reason"],
                "entry_label": pend["entry_label"],
                "sl_anchor_label": pend["sl_anchor_label"],
                "tp_label": pend["tp_label"],
            }
            state["trade_seq"] = int(state["trade_seq"]) + 1
            filled = True

            # Conservative same-bar SL check on fill candle
            sl_hit = (new_pos["direction"] == "long" and bar["low"] <= new_pos["sl_price"]) or (
                new_pos["direction"] == "short" and bar["high"] >= new_pos["sl_price"]
            )
            if sl_hit:
                rec = _close_paper_position(state, new_pos, bt, new_pos["sl_price"], "SL", config)
                state["closed_trades"].append(rec)
            else:
                state["open_positions"].append(new_pos)
                open_syms.add(sym)
            break

        if not filled and not expired:
            if int(pend["expire_time"]) < now_sec - ltf_sec:
                continue
            still_pending.append(pend)
    state["pending_orders"] = still_pending

    # PHASE 3: Detect fresh signals on closed 1H candles (exact backtester parity)
    seen_keys: list[str] = list(state.get("seen_signal_keys", []))
    seen_set = set(seen_keys)
    active_syms = {p["symbol"] for p in state["open_positions"]} | {p["symbol"] for p in state["pending_orders"]}

    if not state.get("liquidated"):
        for sym, ltf_df in closed_1h.items():
            if sym in active_syms:
                continue
            htf_df = closed_1d.get(sym)
            if htf_df is None or len(ltf_df) < 40 or len(htf_df) < 15:
                continue
            c_cfg = config.model_copy(deep=True)
            c_cfg.symbol = sym
            extra = {"BTC_MACRO": btc_1d_closed} if btc_1d_closed is not None else None
            sig = detect_latest_signal(ltf_df, htf_df, c_cfg, extra_tfs=extra, max_age_bars=max_signal_age_bars)
            if sig is None:
                continue
            if int(sig["signal_time"]) < now_sec - (max_signal_age_bars + 1) * ltf_sec:
                continue
            sig_key = f"{sym}:{sig['zone_id']}"
            if sig_key in seen_set:
                continue

            spec = specs_by_sym.get(sym) or _extract_contract_spec(sym, None)
            est_sized, err = size_mexc_position(float(sig["entry_price"]), float(sig["sl_price"]), risk_usd_cfg, spec)
            if est_sized is None:
                skipped_notes.append(f"{sym.split('/')[0]} signal skipped: {err}")
                seen_keys.append(sig_key)
                seen_set.add(sig_key)
                continue

            seen_keys.append(sig_key)
            seen_set.add(sig_key)
            state["pending_orders"].append(
                {
                    "id": f"P-{state['trade_seq']}-{sym.split('/')[0]}",
                    "symbol": sym,
                    "direction": sig["direction"],
                    "session": sig["session"],
                    "htf_bias": sig["htf_bias"],
                    "zone_id": sig["zone_id"],
                    "zone_type": sig["zone_type"],
                    "zone_top": round(float(sig["zone_top"]), 6),
                    "zone_bottom": round(float(sig["zone_bottom"]), 6),
                    "signal_time": int(sig["signal_time"]),
                    "last_checked_time": int(sig["signal_time"]),
                    "expire_time": int(sig["expire_time"]),
                    "entry_price": round(float(sig["entry_price"]), 6),
                    "sl_price": round(float(sig["sl_price"]), 6),
                    "tp_price": round(float(sig["tp_price"]), 6),
                    "est_contracts": est_sized["contracts"],
                    "est_notional_usd": est_sized["notional_usd"],
                    "max_leverage": est_sized["max_leverage"],
                    "est_margin_usd": est_sized["initial_margin_usd"],
                    "confirmation_kind": sig["confirmation_kind"],
                    "sweep_side": sig["sweep_side"],
                    "sweep_price": round(float(sig["sweep_price"]), 6) if sig.get("sweep_price") is not None else None,
                    "entry_reason": sig["entry_reason"],
                    "sl_reason": sig["sl_reason"],
                    "tp_reason": sig["tp_reason"],
                    "entry_label": sig["entry_label"],
                    "sl_anchor_label": sig["sl_anchor_label"],
                    "tp_label": sig["tp_label"],
                }
            )
            active_syms.add(sym)

    state["seen_signal_keys"] = seen_keys[-MAX_SEEN_SIGNALS:]
    state["skipped_notes"] = skipped_notes[-20:]
    state["last_scan_at"] = int(now_sec)
    state["scan_count"] = int(state.get("scan_count", 0)) + 1
    state["watchlist"] = sorted(closed_1h.keys())

    # PHASE 4: Live mark-to-market metrics & equity history
    metrics = _compute_metrics(state, live_prices)
    eq_curve = list(state.get("equity_curve", []))
    eq_pt = {
        "time": int(now_sec),
        "equity": metrics["total_equity"],
        "wallet": metrics["wallet_balance"],
    }
    if eq_curve and int(now_sec) - int(eq_curve[-1]["time"]) < 1800:
        eq_curve[-1] = eq_pt
    else:
        eq_curve.append(eq_pt)
    state["equity_curve"] = eq_curve[-2000:]

    # Build lightweight chart snapshots for dashboard (open + pending + closed + BTC)
    charts: dict[str, Any] = {}
    if build_charts:
        chart_syms = (
            {p["symbol"] for p in state["open_positions"]}
            | {p["symbol"] for p in state["pending_orders"]}
            | {t["symbol"] for t in state["closed_trades"][-20:]}
        )
        if "BTC/USDT:USDT" in closed_1h:
            chart_syms.add("BTC/USDT:USDT")
        for sym in sorted(chart_syms):
            df_c = closed_1h.get(sym)
            if df_c is None or len(df_c) == 0:
                continue
            tail_df = df_c.tail(CHART_BAR_LIMIT).reset_index(drop=True)
            smc = detect_smc(
                tail_df,
                swing_length=config.detector_params.swing_length,
                fvg_mitigation_mode=config.detector_params.fvg_mitigation_mode,
                ob_mitigation_mode=config.detector_params.ob_mitigation_mode,
                min_fvg_pct=config.detector_params.min_fvg_pct,
            )
            active_fvgs = [
                {
                    "direction": f["direction"],
                    "top": round(float(f["top"]), 6),
                    "bottom": round(float(f["bottom"]), 6),
                    "formed_time": int(f["formed_time"]),
                }
                for f in smc["fvgs"]
                if f["mitigated_index"] is None and f["superseded_index"] is None
            ][-12:]
            active_obs = [
                {
                    "direction": o["direction"],
                    "top": round(float(o["top"]), 6),
                    "bottom": round(float(o["bottom"]), 6),
                    "formed_time": int(o["formed_time"]),
                }
                for o in smc["order_blocks"]
                if o["mitigated_index"] is None
            ][-8:]
            charts[sym] = {
                "symbol": sym,
                "timeframe": config.ltf,
                "candles": df_to_candle_dicts(tail_df),
                "fvgs": active_fvgs,
                "obs": active_obs,
            }

    return build_dashboard_payload(state, metrics, charts)


def build_dashboard_payload(
    state: dict[str, Any],
    metrics: dict[str, Any] | None = None,
    charts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if metrics is None:
        metrics = _compute_metrics(state, {})
    return {
        "generated_at": int(time.time()),
        "strategy_name": state.get("strategy_name"),
        "strategy_title": state.get("strategy_title"),
        "margin_mode": state.get("margin_mode", "cross"),
        "leverage_mode": state.get("leverage_mode", "max"),
        "risk_usd": state.get("risk_usd", DEFAULT_RISK_USD),
        "max_open": state.get("max_open", DEFAULT_MAX_OPEN),
        "started_at": state.get("started_at"),
        "last_scan_at": state.get("last_scan_at"),
        "scan_count": state.get("scan_count", 0),
        "btc_macro": state.get("btc_macro", {}),
        "watchlist_count": len(state.get("watchlist", [])),
        "watchlist": state.get("watchlist", []),
        "metrics": metrics,
        "open_positions": state.get("open_positions", []),
        "pending_orders": state.get("pending_orders", []),
        "closed_trades": list(reversed(state.get("closed_trades", []))),
        "equity_curve": state.get("equity_curve", []),
        "skipped_notes": state.get("skipped_notes", []),
        "charts": charts or {},
    }


def _save_outputs(state: dict[str, Any], dashboard: dict[str, Any]) -> None:
    PAPER_DIR.mkdir(parents=True, exist_ok=True)
    DASHBOARD_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)

    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    DASHBOARD_JSON_PATH.write_text(json.dumps(dashboard), encoding="utf-8")

    # Trades CSV
    fieldnames = [
        "id", "symbol", "direction", "signal_time", "entry_time", "exit_time",
        "entry_price", "sl_price", "tp_price", "exit_price", "exit_reason",
        "contracts", "base_qty", "notional_usd", "max_leverage", "initial_margin_usd",
        "risk_usd", "gross_pnl_usd", "total_fees_usd", "funding_usd",
        "net_pnl_usd", "net_r", "wallet_after", "entry_reason", "sl_reason",
    ]
    with TRADES_CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for t in state.get("closed_trades", []):
            w.writerow({k: t.get(k, "") for k in fieldnames})

    # Equity CSV
    with EQUITY_CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["time", "utc", "wallet", "equity"])
        w.writeheader()
        for pt in state.get("equity_curve", []):
            w.writerow({
                "time": pt["time"],
                "utc": _now_iso(int(pt["time"])),
                "wallet": pt["wallet"],
                "equity": pt["equity"],
            })


def load_paper_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return create_initial_state()


def load_dashboard_payload() -> dict[str, Any]:
    if DASHBOARD_JSON_PATH.exists():
        return json.loads(DASHBOARD_JSON_PATH.read_text(encoding="utf-8"))
    return build_dashboard_payload(load_paper_state())


def reset_paper_state(
    initial_equity: float = DEFAULT_INITIAL_EQUITY,
    risk_usd: float = DEFAULT_RISK_USD,
    max_open: int = DEFAULT_MAX_OPEN,
) -> dict[str, Any]:
    st = create_initial_state(initial_equity=initial_equity, risk_usd=risk_usd, max_open=max_open)
    dash = build_dashboard_payload(st)
    _save_outputs(st, dash)
    return dash


def _fetch_sym_pair(
    symbol: str,
    markets: dict[str, Any],
    markets_by_id: dict[str, Any],
) -> tuple[str, dict[str, pd.DataFrame] | None, str | None]:
    ex = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    ex.markets = markets
    ex.markets_by_id = markets_by_id
    ex.symbols = sorted(markets.keys())
    ex.currencies_by_id = {}
    ex.currencies = {}
    now_ms = int(time.time() * 1000)
    try:
        out: dict[str, pd.DataFrame] = {}
        for tf, lim in (("1d", 120), ("1h", 240)):
            tf_ms = TIMEFRAME_SECONDS[tf] * 1000
            since_ms = now_ms - (lim + 5) * tf_ms
            rows: list[list[float]] = []
            last_exc: Exception | None = None
            for attempt in range(4):
                try:
                    rows = ex.fetch_ohlcv(symbol, timeframe=tf, since=since_ms, limit=lim)
                    if rows:
                        break
                except Exception as exc:
                    last_exc = exc
                    time.sleep(1.0 * (attempt + 1))
            if not rows:
                return symbol, None, f"{tf}: {last_exc or 'empty'}"
            out[tf] = clean_ohlcv_df(pd.DataFrame(rows, columns=OHLCV_COLUMNS)).tail(lim).reset_index(drop=True)
        return symbol, out, None
    except Exception as exc:
        return symbol, None, str(exc)


def run_live_paper_scan(
    top_n: int = DEFAULT_TOP_N,
    strategy_path: str | Path = DEFAULT_STRATEGY_PATH,
    max_open: int = DEFAULT_MAX_OPEN,
    workers: int = 2,
) -> dict[str, Any]:
    """Fetch live public MEXC data, advance paper state, and write dashboard files."""
    cfg = StrategyConfig.model_validate_json(Path(strategy_path).read_text(encoding="utf-8"))
    state = load_paper_state()
    state["strategy_name"] = cfg.name
    state["strategy_title"] = cfg.title
    state["max_open"] = int(max_open)
    state["risk_usd"] = float(cfg.risk.fixed_risk_usd if cfg.risk.fixed_risk_usd > 0 else DEFAULT_RISK_USD)

    master = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    markets = master.load_markets()
    swap_symbols = [
        sym
        for sym, m in markets.items()
        if m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("active", True)
    ]
    tickers = master.fetch_tickers(swap_symbols) if len(swap_symbols) <= 300 else master.fetch_tickers()

    ranked = [
        (sym, _ticker_quote_volume(tickers[sym]))
        for sym in swap_symbols
        if _is_crypto_symbol(sym) and sym in tickers
    ]
    ranked.sort(key=lambda x: x[1], reverse=True)
    watchlist = [s for s, _ in ranked[:top_n]]
    if "BTC/USDT:USDT" not in watchlist and "BTC/USDT:USDT" in markets:
        watchlist.insert(0, "BTC/USDT:USDT")

    # Always include coins with active open positions or pending orders even if volume drops
    for p in state["open_positions"]:
        if p["symbol"] not in watchlist and p["symbol"] in markets:
            watchlist.append(p["symbol"])
    for p in state["pending_orders"]:
        if p["symbol"] not in watchlist and p["symbol"] in markets:
            watchlist.append(p["symbol"])

    live_prices: dict[str, float] = {}
    specs_by_sym: dict[str, dict[str, Any]] = {}
    for sym in watchlist:
        tk = tickers.get(sym) or {}
        if tk.get("last") is not None:
            live_prices[sym] = float(tk["last"])
        specs_by_sym[sym] = _extract_contract_spec(sym, markets.get(sym))

    # Fetch real live funding rates for open positions (graceful fallback)
    funding_rates: dict[str, float] = {}
    open_syms = {p["symbol"] for p in state["open_positions"]}
    if open_syms:
        try:
            all_fr = master.fetch_funding_rates(list(open_syms))
            for sym, fr_obj in (all_fr or {}).items():
                val = fr_obj.get("fundingRate")
                if val is not None:
                    funding_rates[sym] = float(val)
        except Exception:
            for sym in open_syms:
                try:
                    fr_obj = master.fetch_funding_rate(sym)
                    if fr_obj and fr_obj.get("fundingRate") is not None:
                        funding_rates[sym] = float(fr_obj["fundingRate"])
                except Exception:
                    funding_rates[sym] = 0.0001

    candles_by_sym: dict[str, dict[str, pd.DataFrame]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_fetch_sym_pair, sym, markets, master.markets_by_id) for sym in watchlist]
        for fut in as_completed(futs):
            sym, data, _ = fut.result()
            if data is not None:
                candles_by_sym[sym] = data
                if sym not in live_prices and len(data["1h"]) > 0:
                    live_prices[sym] = float(data["1h"]["close"].iloc[-1])

    btc_1d_df = candles_by_sym.get("BTC/USDT:USDT", {}).get("1d")
    now_sec = int(time.time())
    dashboard = process_candles_for_state(
        state=state,
        candles_by_sym=candles_by_sym,
        btc_1d_df=btc_1d_df,
        live_prices=live_prices,
        specs_by_sym=specs_by_sym,
        funding_rates_by_sym=funding_rates,
        config=cfg,
        now_sec=now_sec,
        max_signal_age_bars=4,
        build_charts=True,
    )
    _save_outputs(state, dashboard)
    return dashboard
