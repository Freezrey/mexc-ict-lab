"""Unit tests for the MEXC Cross-Margin Paper Trading Simulator."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend.backtest.engine import detect_latest_signal, run_backtest
from backend.backtest.schema import StrategyConfig
from backend.paper.mexc_simulator import (
    _extract_contract_spec,
    create_initial_state,
    process_candles_for_state,
    size_mexc_position,
)


def _synth_1h_df(n: int = 120, start_ts: int | None = None, base: float = 100.0) -> pd.DataFrame:
    if start_ts is None:
        start_ts = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp())
    rows = []
    p = base
    for i in range(n):
        o = p
        c = p + 0.1
        rows.append(
            {
                "time": start_ts + i * 3600,
                "open": o,
                "high": c + 0.2,
                "low": o - 0.2,
                "close": c,
                "volume": 1000.0,
            }
        )
        p = c
    return pd.DataFrame(rows)


def _base_cfg() -> StrategyConfig:
    return StrategyConfig(
        name="paper_test",
        title="Paper Test",
        symbol="BTC/USDT:USDT",
        ltf="1h",
        htf="1d",
        direction="both",
        risk={
            "sl_mode": "swing_or_zone",
            "sl_buffer_pct": 0.001,
            "tp_mode": "fixed_rr",
            "rr_ratio": 4.5,
            "min_sl_pct": 0.008,
            "max_bars_in_trade": 48,
            "risk_per_trade_pct": 2.0,
            "fixed_risk_usd": 1.0,
            "initial_equity": 50.0,
        },
        execution={"entry_fee_bps": 2.0, "exit_fee_bps": 5.0, "slippage_bps": 2.0},
    )


def test_size_mexc_position_1usd_sl_and_min_lot_guard():
    spec = {
        "symbol": "BTC/USDT:USDT",
        "contract_size": 0.0001,
        "max_leverage": 100.0,
        "mmr": 0.004,
        "min_contracts": 1.0,
        "amount_step": 1.0,
    }
    sized, err = size_mexc_position(entry_price=100000.0, sl_price=99000.0, risk_usd=1.0, spec=spec)
    assert err is None and sized is not None
    # $1 risk / $1000 SL dist = 0.001 BTC = 10 contracts of 0.0001
    assert sized["contracts"] == 10.0
    assert abs(sized["actual_risk_usd"] - 1.0) < 1e-6
    assert abs(sized["notional_usd"] - 100.0) < 1e-6
    assert abs(sized["initial_margin_usd"] - 1.0) < 1e-6  # 100x leverage

    # Huge min lot forces way more than $1.35 risk -> skipped cleanly
    big_spec = {**spec, "contract_size": 0.1, "min_contracts": 1.0, "amount_step": 1.0}
    sized2, err2 = size_mexc_position(entry_price=100000.0, sl_price=99000.0, risk_usd=1.0, spec=big_spec)
    assert sized2 is None and err2 is not None and "min lot" in err2


def test_funding_debit_and_strict_idempotency():
    t0 = int(datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc).timestamp())
    df_1h = _synth_1h_df(20, start_ts=t0, base=100.0)
    # Position opens at t0+1h, held past t0+8h (funding timestamp 08:00 UTC) and t0+16h
    st = create_initial_state(50.0, 1.0, 3, now_sec=t0)
    st["open_positions"].append(
        {
            "id": 1,
            "symbol": "ETH/USDT:USDT",
            "direction": "long",
            "session": "asia",
            "htf_bias": None,
            "zone_id": "z1",
            "zone_type": "FVG",
            "zone_top": 100.5,
            "zone_bottom": 99.5,
            "signal_time": t0,
            "entry_time": t0 + 3600,
            "last_bar_time": t0 + 3600,
            "last_funding_time": t0 + 3600,
            "entry_price": 100.0,
            "sl_price": 90.0,
            "tp_price": 150.0,
            "risk_usd": 1.0,
            "contracts": 10.0,
            "contract_size": 0.1,
            "base_qty": 1.0,
            "notional_usd": 100.0,
            "max_leverage": 50.0,
            "initial_margin_usd": 2.0,
            "mmr": 0.004,
            "entry_fee_usd": 0.02,
            "funding_usd": 0.0,
            "confirmation_kind": "CHoCH",
            "sweep_side": "SSL",
            "entry_reason": "test",
            "sl_reason": "test",
            "tp_reason": "test",
            "entry_label": "FVG CE",
            "sl_anchor_label": "SL",
            "tp_label": "4.5R",
        }
    )
    now_sec = t0 + 20 * 3600
    spec = _extract_contract_spec("ETH/USDT:USDT", None)
    cfg = _base_cfg()

    dash1 = process_candles_for_state(
        st,
        {"ETH/USDT:USDT": {"1h": df_1h}},
        None,
        {"ETH/USDT:USDT": 102.0},
        {"ETH/USDT:USDT": spec},
        {"ETH/USDT:USDT": 0.001},  # 10 bps per 8h -> clearly visible
        cfg,
        now_sec=now_sec,
        build_charts=False,
    )
    fund1 = dash1["metrics"]["total_funding_usd"]
    bal1 = dash1["metrics"]["wallet_balance"]
    assert fund1 > 0.15, f"Expected 2 funding events charged, got {fund1}"

    # Re-run on exact same candles -> zero duplicate funding charges
    dash2 = process_candles_for_state(
        st,
        {"ETH/USDT:USDT": {"1h": df_1h}},
        None,
        {"ETH/USDT:USDT": 102.0},
        {"ETH/USDT:USDT": spec},
        {"ETH/USDT:USDT": 0.001},
        cfg,
        now_sec=now_sec,
        build_charts=False,
    )
    assert dash2["metrics"]["total_funding_usd"] == fund1
    assert dash2["metrics"]["wallet_balance"] == bal1


def test_cross_margin_liquidation_on_crash():
    t0 = int(datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc).timestamp())
    df_1h = _synth_1h_df(6, start_ts=t0, base=100.0)
    # Bar 3 crashes price from $100 to $40 on a $100 long (uPnL = -$60 wipes $50 Cross wallet!)
    df_1h.loc[3, ["open", "high", "low", "close"]] = [100.0, 100.0, 40.0, 45.0]
    st = create_initial_state(50.0, 1.0, 3, now_sec=t0)
    st["open_positions"].append(
        {
            "id": 1,
            "symbol": "SOL/USDT:USDT",
            "direction": "long",
            "session": "asia",
            "htf_bias": None,
            "zone_id": "z2",
            "zone_type": "FVG",
            "zone_top": 100.0,
            "zone_bottom": 99.0,
            "signal_time": t0,
            "entry_time": t0 + 3600,
            "last_bar_time": t0 + 3600,
            "last_funding_time": t0 + 3600,
            "entry_price": 100.0,
            "sl_price": 20.0,  # absurdly wide SL so liquidation triggers first
            "tp_price": 200.0,
            "risk_usd": 1.0,
            "contracts": 1.0,
            "contract_size": 1.0,
            "base_qty": 1.0,
            "notional_usd": 100.0,
            "max_leverage": 100.0,
            "initial_margin_usd": 1.0,
            "mmr": 0.004,
            "entry_fee_usd": 0.02,
            "funding_usd": 0.0,
            "confirmation_kind": "CHoCH",
            "sweep_side": "SSL",
            "entry_reason": "test",
            "sl_reason": "test",
            "tp_reason": "test",
            "entry_label": "FVG CE",
            "sl_anchor_label": "SL",
            "tp_label": "4.5R",
        }
    )
    dash = process_candles_for_state(
        st,
        {"SOL/USDT:USDT": {"1h": df_1h}},
        None,
        {"SOL/USDT:USDT": 45.0},
        {"SOL/USDT:USDT": _extract_contract_spec("SOL/USDT:USDT", None)},
        {"SOL/USDT:USDT": 0.0},
        _base_cfg(),
        now_sec=t0 + 10 * 3600,
        build_charts=False,
    )
    assert dash["metrics"]["liquidated"] is True
    assert dash["metrics"]["wallet_balance"] == 0.0
    assert dash["open_positions"] == []
    assert dash["closed_trades"][0]["exit_reason"] == "LIQUIDATED"


def test_detect_latest_signal_parity_with_backtester():
    rng = np.random.default_rng(123)
    start_ts = int(datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    price = 50000.0
    rows = []
    for i in range(260):
        move = rng.normal(np.sin(i / 10.0) * 180.0, 260.0)
        o = price
        c = max(1000.0, o + move)
        h = max(o, c) + abs(rng.normal(120.0, 80.0))
        l = max(500.0, min(o, c) - abs(rng.normal(120.0, 80.0)))
        rows.append({"time": start_ts + i * 3600, "open": o, "high": h, "low": l, "close": c, "volume": 500.0})
        price = c
    df = pd.DataFrame(rows)
    cfg = _base_cfg()
    cfg.filters.use_htf_bias = False
    cfg.filters.require_liquidity_sweep = False
    cfg.filters.killzones = ["asia", "london", "ny_am", "ny_pm", "off_session"]
    cfg.filters.confirmation_types = ["BOS", "CHoCH", "CISD"]
    cfg.detector_params.swing_length = 3
    cfg.risk.min_sl_pct = 0.0

    captured: list[dict] = []
    run_backtest(df, None, cfg, _capture_pending=captured)
    assert len(captured) >= 1, "Expected >=1 captured signal"
    last_sig = captured[-1]
    cut_df = df.iloc[: last_sig["signal_index"] + 1].reset_index(drop=True)
    detected = detect_latest_signal(cut_df, None, cfg, max_age_bars=1)
    assert detected is not None
    assert detected["zone_id"] == last_sig["zone_id"]
    assert detected["entry_price"] == last_sig["entry_price"]


def test_detect_latest_signal_not_blocked_by_ghost_historical_trade():
    rng = np.random.default_rng(123)
    start_ts = int(datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    price = 50000.0
    rows = []
    for i in range(260):
        move = rng.normal(np.sin(i / 10.0) * 180.0, 260.0)
        o = price
        c = max(1000.0, o + move)
        h = max(o, c) + abs(rng.normal(120.0, 80.0))
        l = max(500.0, min(o, c) - abs(rng.normal(120.0, 80.0)))
        rows.append({"time": start_ts + i * 3600, "open": o, "high": h, "low": l, "close": c, "volume": 500.0})
        price = c
    df = pd.DataFrame(rows)
    cfg = _base_cfg()
    cfg.filters.use_htf_bias = False
    cfg.filters.require_liquidity_sweep = False
    cfg.filters.killzones = ["asia", "london", "ny_am", "ny_pm", "off_session"]
    cfg.filters.confirmation_types = ["BOS", "CHoCH", "CISD"]
    cfg.detector_params.swing_length = 3
    cfg.risk.min_sl_pct = 0.0
    cfg.risk.rr_ratio = 20.0  # force early simulated trades to stay open for a long time
    cfg.risk.max_bars_in_trade = 168

    cap_ghost: list[dict] = []
    run_backtest(df, None, cfg, _capture_pending=cap_ghost, _ignore_open_for_signals=False)
    cap_clean: list[dict] = []
    run_backtest(df, None, cfg, _capture_pending=cap_clean, _ignore_open_for_signals=True)
    assert len(cap_clean) > len(cap_ghost), "Expected _ignore_open_for_signals to reveal blocked signals"

    # Find a signal present only when ghost open positions are ignored
    ghost_ids = {s["zone_id"] for s in cap_ghost}
    unblocked = [s for s in cap_clean if s["zone_id"] not in ghost_ids]
    target = unblocked[-1]
    cut_df = df.iloc[: target["signal_index"] + 1].reset_index(drop=True)
    det = detect_latest_signal(cut_df, None, cfg, max_age_bars=1)
    assert det is not None and det["zone_id"] == target["zone_id"]
