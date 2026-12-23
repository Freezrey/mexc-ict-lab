"""Unit and anti-lookahead tests for the bar-by-bar backtester."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend.backtest.engine import run_backtest
from backend.backtest.schema import StrategyConfig


def _generate_backtest_df(n: int = 360, seed: int = 123) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start_ts = int(datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    price = 50000.0
    rows = []
    for i in range(n):
        wave = np.sin(i / 12.0) * 180.0
        move = rng.normal(wave * 0.6, 220.0)
        if i % 23 == 0:
            move += 520.0
        elif i % 31 == 0:
            move -= 540.0
        o = price
        c = max(1000.0, o + move)
        h = max(o, c) + abs(rng.normal(120.0, 90.0))
        l = max(500.0, min(o, c) - abs(rng.normal(120.0, 90.0)))
        v = float(max(50.0, rng.lognormal(5.0, 0.5)))
        rows.append(
            {
                "time": start_ts + i * 300,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": v,
            }
        )
        price = c
    return pd.DataFrame(rows)


def _base_config() -> StrategyConfig:
    return StrategyConfig(
        name="test_strat",
        title="Test Strategy",
        symbol="BTC/USDT:USDT",
        ltf="5m",
        htf="1h",
        direction="both",
        detector_params={
            "swing_length": 3,
            "htf_swing_length": 3,
            "merge_consecutive_fvg": False,
            "fvg_mitigation_mode": "ce",
            "ob_mitigation_mode": "touch",
            "min_fvg_pct": 0.0,
        },
        filters={
            "use_htf_bias": False,
            "killzones": ["asia", "london", "ny_am", "ny_pm", "off_session"],
            "require_liquidity_sweep": False,
            "sweep_lookback_bars": 20,
            "confirmation_types": ["BOS", "CHoCH", "CISD"],
            "confirmation_lookback_bars": 15,
        },
        entry={
            "array_types": ["FVG", "OB"],
            "entry_level": "edge",
            "max_wait_bars": 12,
            "allow_multiple_open": False,
        },
        risk={
            "sl_mode": "zone",
            "sl_buffer_pct": 0.0005,
            "tp_mode": "fixed_rr",
            "rr_ratio": 2.0,
            "opposing_liquidity_min_rr": 1.2,
            "max_bars_in_trade": 48,
            "risk_per_trade_pct": 1.0,
            "initial_equity": 10000.0,
        },
        execution={
            "entry_fee_bps": 2.0,
            "exit_fee_bps": 5.0,
            "slippage_bps": 2.0,
        },
    )


def test_backtest_anti_lookahead():
    df = _generate_backtest_df(320, seed=123)
    cfg = _base_config()

    full_res = run_backtest(df, None, cfg)
    assert full_res.metrics.total_trades >= 2, "Expected at least 2 trades on synthetic series"

    for cut in (120, 180, 240):
        trunc_res = run_backtest(df.iloc[: cut + 1].reset_index(drop=True), None, cfg)
        full_closed_by_cut = [
            t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
        ]
        trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
        assert trunc_closed == full_closed_by_cut, f"Backtest lookahead mismatch at bar {cut}"


def test_fees_and_slippage_reduce_returns():
    df = _generate_backtest_df(320, seed=123)
    cfg_free = _base_config()
    cfg_free.execution.entry_fee_bps = 0.0
    cfg_free.execution.exit_fee_bps = 0.0
    cfg_free.execution.slippage_bps = 0.0

    cfg_cost = _base_config()
    cfg_cost.execution.entry_fee_bps = 4.0
    cfg_cost.execution.exit_fee_bps = 6.0
    cfg_cost.execution.slippage_bps = 3.0

    res_free = run_backtest(df, None, cfg_free)
    res_cost = run_backtest(df, None, cfg_cost)

    assert res_free.metrics.total_trades > 0
    assert res_free.metrics.total_fees_usd == 0.0
    assert res_cost.metrics.total_fees_usd > 0.0
    assert res_cost.metrics.final_equity < res_free.metrics.final_equity


def test_session_breakdown_sums_to_total_trades():
    df = _generate_backtest_df(320, seed=123)
    res = run_backtest(df, None, _base_config())
    assert sum(s.trades for s in res.session_breakdown) == res.metrics.total_trades
    assert len(res.session_breakdown) == 5


def test_opposing_liquidity_tp_mode():
    df = _generate_backtest_df(320, seed=123)
    cfg = _base_config()
    cfg.risk.tp_mode = "opposing_liquidity"
    res = run_backtest(df, None, cfg)
    assert res.bars_tested == len(df)
    assert len(res.equity_curve) == len(df)
    for t in res.trades:
        if t.direction == "long":
            assert t.tp_price > t.entry_price > t.sl_price
        else:
            assert t.tp_price < t.entry_price < t.sl_price


def test_market_on_confirm_crt_anti_lookahead():
    df = _generate_backtest_df(320, seed=123)
    cfg = _base_config()
    cfg.filters.use_htf_bias = False
    cfg.filters.require_liquidity_sweep = True
    cfg.filters.sweep_type = "crt"
    cfg.filters.sweep_lookback_bars = 6
    cfg.filters.confirmation_types = ["CISD", "CHoCH"]
    cfg.filters.confirmation_lookback_bars = 6
    cfg.filters.require_ltf_zone_tap = True
    cfg.filters.ltf_zone_tap_lookback_bars = 24
    cfg.entry.entry_mode = "market_on_confirm"
    cfg.risk.rr_ratio = 3.0

    full_res = run_backtest(df, None, cfg)
    assert full_res.metrics.total_trades >= 1, "Expected >=1 market_on_confirm CRT trade"

    for cut in (140, 220):
        trunc_res = run_backtest(df.iloc[: cut + 1].reset_index(drop=True), None, cfg)
        full_closed = [
            t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
        ]
        trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
        assert trunc_closed == full_closed, f"Lookahead mismatch in market_on_confirm at bar {cut}"


def _resample_ohlcv(df: pd.DataFrame, step_bars: int) -> pd.DataFrame:
    rows = []
    for start in range(0, len(df), step_bars):
        chunk = df.iloc[start : start + step_bars]
        if chunk.empty:
            continue
        rows.append(
            {
                "time": int(chunk["time"].iloc[0]),
                "open": float(chunk["open"].iloc[0]),
                "high": float(chunk["high"].max()),
                "low": float(chunk["low"].min()),
                "close": float(chunk["close"].iloc[-1]),
                "volume": float(chunk["volume"].sum()),
            }
        )
    return pd.DataFrame(rows)


def test_multi_tf_6tf_10r_anti_lookahead():
    ltf_5m = _generate_backtest_df(600, seed=99)
    extra_tfs = {
        "15m": _resample_ohlcv(ltf_5m, 3),
        "30m": _resample_ohlcv(ltf_5m, 6),
        "4h": _resample_ohlcv(ltf_5m, 48),
        "1d": _resample_ohlcv(ltf_5m, 144),
        "1w": _resample_ohlcv(ltf_5m, 200),
    }

    cfg = _base_config()
    cfg.ltf = "5m"
    cfg.htf = "4h"
    cfg.htf_timeframes = ["1w", "1d", "4h"]
    cfg.ltf_confirm_timeframes = ["30m", "15m"]
    cfg.filters.use_htf_bias = True
    cfg.filters.htf_bias_mode = "structure"
    cfg.filters.htf_min_aligned = 1
    cfg.filters.ltf_confirm_mode = "shift_or_zone"
    cfg.filters.ltf_confirm_lookback_bars = 24
    cfg.filters.ltf_min_aligned = 1
    cfg.risk.rr_ratio = 10.0
    cfg.risk.min_sl_pct = 0.001
    cfg.risk.max_bars_in_trade = 1000

    full_res = run_backtest(ltf_5m, extra_tfs["4h"], cfg, extra_tfs=extra_tfs)
    for cut in (250, 420):
        trunc_res = run_backtest(
            ltf_5m.iloc[: cut + 1].reset_index(drop=True),
            extra_tfs["4h"],
            cfg,
            extra_tfs=extra_tfs,
        )
        full_closed = [
            t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
        ]
        trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
        assert trunc_closed == full_closed, f"Multi-TF 10R lookahead mismatch at bar {cut}"


def test_sd_projection_tp_anti_lookahead():
    df = _generate_backtest_df(320, seed=123)
    cfg = _base_config()
    cfg.risk.tp_mode = "sd_projection"
    cfg.risk.sd_level = 4.0
    cfg.risk.sd_lookback_bars = 24
    cfg.risk.sd_min_rr = 1.5

    full_res = run_backtest(df, None, cfg)
    assert full_res.metrics.total_trades >= 2
    sd_trades = [t for t in full_res.trades if t.sd_anchor_0 is not None and t.sd_anchor_1 is not None]
    assert len(sd_trades) >= 1, "Expected at least one trade with SD anchors recorded"
    for t in sd_trades:
        assert t.sd_level == 4.0
        assert t.entry_reason
        assert t.sl_reason
        assert t.tp_reason
        assert "SD" in t.tp_label
        if t.direction == "short":
            assert t.sd_anchor_1 > t.sd_anchor_0
            assert t.tp_price < t.entry_price < t.sl_price
        else:
            assert t.sd_anchor_0 > t.sd_anchor_1
            assert t.tp_price > t.entry_price > t.sl_price

    for cut in (140, 220):
        trunc_res = run_backtest(df.iloc[: cut + 1].reset_index(drop=True), None, cfg)
        full_closed = [
            t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
        ]
        trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
        assert trunc_closed == full_closed, f"SD projection lookahead mismatch at bar {cut}"


def test_fixed_risk_usd_50_account():
    df = _generate_backtest_df(360, seed=123)
    cfg = _base_config()
    cfg.risk.initial_equity = 50.0
    cfg.risk.fixed_risk_usd = 1.0
    cfg.risk.risk_per_trade_pct = 2.0

    res = run_backtest(df, None, cfg)
    assert res.metrics.total_trades >= 2
    expected_equity = 50.0
    for t in res.trades:
        # Each trade risks exactly $1.00 (unless remaining equity < $1.00)
        assert abs(t.pnl_usd - round(t.net_r * 1.0, 4)) <= 0.002, (
            f"Trade {t.id} pnl_usd={t.pnl_usd} does not match fixed $1 risk net_r={t.net_r}"
        )
        expected_equity += t.pnl_usd
    assert abs(res.metrics.final_equity - round(expected_equity, 2)) <= 0.05


def test_all_new_filters_anti_lookahead():
    ltf_df = _generate_backtest_df(600, seed=77)
    htf_df = _resample_ohlcv(ltf_df, 12)
    btc_df = _resample_ohlcv(_generate_backtest_df(600, seed=88), 48)
    # Shift btc_df timestamps to align with ltf_df start
    btc_df["time"] = int(ltf_df["time"].iloc[0]) + (
        np.arange(len(btc_df), dtype=np.int64) * 14400
    )

    cfg = _base_config()
    cfg.filters.require_premium_discount = True
    cfg.filters.min_displacement_body_ratio = 0.45
    cfg.filters.min_displacement_atr_mult = 0.6
    cfg.filters.min_adx = 12.0
    cfg.filters.require_ema_alignment = True
    cfg.filters.ema_fast_period = 10
    cfg.filters.ema_slow_period = 25
    cfg.filters.require_btc_macro_filter = True
    cfg.filters.btc_macro_tf = "4h"
    cfg.filters.btc_macro_ema_period = 5
    cfg.filters.min_sweep_vol_ratio = 0.5
    cfg.risk.initial_equity = 50.0
    cfg.risk.fixed_risk_usd = 1.0

    full_res = run_backtest(ltf_df, htf_df, cfg, extra_tfs={"BTC_MACRO": btc_df})
    for cut in (220, 380, 500):
        trunc_res = run_backtest(
            ltf_df.iloc[: cut + 1].reset_index(drop=True),
            htf_df,
            cfg,
            extra_tfs={"BTC_MACRO": btc_df},
        )
        full_closed = [
            t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
        ]
        trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
        assert trunc_closed == full_closed, f"New filters lookahead mismatch at bar {cut}"


def test_new_filters_actually_filter_trades():
    df = _generate_backtest_df(500, seed=123)
    base_res = run_backtest(df, None, _base_config())
    assert base_res.metrics.total_trades >= 2

    cfg_pd = _base_config()
    cfg_pd.filters.require_premium_discount = True
    pd_res = run_backtest(df, None, cfg_pd)
    assert pd_res.metrics.total_trades <= base_res.metrics.total_trades

    cfg_disp = _base_config()
    cfg_disp.filters.min_displacement_body_ratio = 0.85
    disp_res = run_backtest(df, None, cfg_disp)
    assert disp_res.metrics.total_trades < base_res.metrics.total_trades

    cfg_adx = _base_config()
    cfg_adx.filters.min_adx = 45.0
    adx_res = run_backtest(df, None, cfg_adx)
    assert adx_res.metrics.total_trades < base_res.metrics.total_trades

    cfg_ote = _base_config()
    cfg_ote.filters.require_ote = True
    ote_res = run_backtest(df, None, cfg_ote)
    assert ote_res.metrics.total_trades <= base_res.metrics.total_trades


def test_be_trail_and_partial_tp_anti_lookahead():
    df = _generate_backtest_df(500, seed=123)
    for use_swings in (False, True):
        cfg = _base_config()
        cfg.risk.tp_mode = "sd_projection"
        cfg.risk.sd_level = 4.0
        cfg.risk.breakeven_trigger_r = 1.5
        cfg.risk.breakeven_offset_r = 0.1
        cfg.risk.trail_activation_r = 2.0
        cfg.risk.trail_distance_r = 1.2
        cfg.risk.trail_use_swings = use_swings
        cfg.risk.partial_tp_r = 2.0
        cfg.risk.partial_tp_pct = 0.5
        cfg.risk.partial_move_sl_to_be = True

        full_res = run_backtest(df, None, cfg)
        assert full_res.metrics.total_trades >= 2
        for cut in (180, 300, 420):
            trunc_res = run_backtest(df.iloc[: cut + 1].reset_index(drop=True), None, cfg)
            full_closed = [
                t for t in full_res.trades if t.exit_index <= cut and t.exit_reason != "END_OF_DATA"
            ]
            trunc_closed = [t for t in trunc_res.trades if t.exit_reason != "END_OF_DATA"]
            assert trunc_closed == full_closed, (
                f"BE/trail/partial lookahead mismatch (use_swings={use_swings}) at bar {cut}"
            )


def test_partial_tp_and_be_math():
    df = _generate_backtest_df(500, seed=123)
    cfg_raw = _base_config()
    cfg_raw.risk.rr_ratio = 6.0
    cfg_raw.risk.initial_equity = 50.0
    cfg_raw.risk.fixed_risk_usd = 1.0

    cfg_part = cfg_raw.model_copy(deep=True)
    cfg_part.risk.partial_tp_r = 2.0
    cfg_part.risk.partial_tp_pct = 0.5
    cfg_part.risk.partial_move_sl_to_be = True
    cfg_part.risk.breakeven_offset_r = 0.1

    raw_res = run_backtest(df, None, cfg_raw)
    part_res = run_backtest(df, None, cfg_part)
    assert raw_res.metrics.total_trades >= 1
    assert part_res.metrics.total_trades >= 1
    # Verify pnl_usd matches net_r * $1 risk consistently on partial+runner trades
    for t in part_res.trades:
        assert abs(t.pnl_usd - round(t.net_r * 1.0, 4)) <= 0.002



