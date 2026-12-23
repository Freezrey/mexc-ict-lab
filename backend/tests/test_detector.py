"""Unit tests and strict anti-lookahead verification for backend.smc.detector."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backend.smc.detector import classify_session_utc, detect_smc, slice_smc_at_bar


def _make_df(rows: list[tuple[float, float, float, float, float]], start_ts: int = 1704067200, step: int = 300) -> pd.DataFrame:
    data = []
    for i, (o, h, l, c, v) in enumerate(rows):
        data.append(
            {
                "time": start_ts + i * step,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": float(v),
            }
        )
    return pd.DataFrame(data)


def _generate_realistic_df(n: int = 260, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start_ts = int(datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    price = 100.0
    rows = []
    for i in range(n):
        # Mix trends, sharp displacements (FVGs), and reversals (CHoCH / sweeps / CISD)
        regime = np.sin(i / 14.0) * 1.4
        shock = rng.normal(regime * 0.45, 1.3)
        if i % 29 == 0:
            shock += 4.2
        elif i % 37 == 0:
            shock -= 4.5
        o = price
        c = max(10.0, o + shock)
        wick_up = abs(rng.normal(0.6, 0.5))
        wick_dn = abs(rng.normal(0.6, 0.5))
        h = max(o, c) + wick_up
        l = max(5.0, min(o, c) - wick_dn)
        v = float(max(10.0, rng.lognormal(4.8, 0.6)))
        rows.append((o, h, l, c, v))
        price = c
    return _make_df(rows, start_ts=start_ts, step=300)


def test_anti_lookahead_prefix_invariance_unmerged():
    df = _generate_realistic_df(260, seed=7)
    full = detect_smc(
        df,
        swing_length=4,
        merge_consecutive_fvg=False,
        fvg_mitigation_mode="ce",
        ob_mitigation_mode="touch",
    )

    # Sanity check: synthetic series produces rich structure across every detector type
    assert len(full["swings"]) > 10
    assert len(full["fvgs"]) > 15
    assert len(full["order_blocks"]) > 3
    assert len(full["structures"]) > 5
    assert len(full["liquidity_sweeps"]) > 1

    for t in range(15, len(df), 7):
        truncated = detect_smc(
            df.iloc[: t + 1].reset_index(drop=True),
            swing_length=4,
            merge_consecutive_fvg=False,
            fvg_mitigation_mode="ce",
            ob_mitigation_mode="touch",
        )
        sliced = slice_smc_at_bar(full, t)
        assert sliced == truncated, f"Lookahead detected at bar t={t}"


def test_anti_lookahead_prefix_invariance_merged_fvg():
    df = _generate_realistic_df(240, seed=19)
    full = detect_smc(
        df,
        swing_length=3,
        merge_consecutive_fvg=True,
        fvg_mitigation_mode="touch",
        ob_mitigation_mode="ce",
    )

    superseded = [f for f in full["fvgs"] if f["superseded_index"] is not None]
    assert len(superseded) > 0, "Expected consecutive FVGs to trigger causal superseding merge"

    for t in range(12, len(df), 6):
        truncated = detect_smc(
            df.iloc[: t + 1].reset_index(drop=True),
            swing_length=3,
            merge_consecutive_fvg=True,
            fvg_mitigation_mode="touch",
            ob_mitigation_mode="ce",
        )
        sliced = slice_smc_at_bar(full, t)
        assert sliced == truncated, f"Lookahead detected with merged FVGs at bar t={t}"


def test_bullish_and_bearish_fvg_and_ce_mitigation():
    # Bullish FVG: bar0 high=102 < bar2 low=105 -> zone [102, 105], CE=103.5
    # Bar3 dips to 104 (does NOT touch CE=103.5), bar4 dips to 103.2 (mitigates CE!)
    rows = [
        (100, 102, 99, 101, 100),   # 0
        (101, 107, 101, 106, 200),  # 1 displacement
        (106, 108, 105, 107, 150),  # 2 confirms bullish FVG [102, 105]
        (107, 107, 104, 106, 110),  # 3 shallow tap > CE
        (106, 106, 103.2, 105, 120),  # 4 hits CE=103.5 -> mitigates!
    ]
    df = _make_df(rows)
    res = detect_smc(df, swing_length=2, fvg_mitigation_mode="ce")
    bull_fvgs = [f for f in res["fvgs"] if f["direction"] == "bullish"]
    assert len(bull_fvgs) == 1
    fvg = bull_fvgs[0]
    assert fvg["formed_index"] == 1
    assert fvg["confirmed_index"] == 2
    assert fvg["bottom"] == 102.0
    assert fvg["top"] == 105.0
    assert fvg["ce"] == 103.5
    assert fvg["mitigated_index"] == 4

    # Bearish FVG: bar0 low=100 > bar2 high=96 -> zone [96, 100], CE=98
    rows_bear = [
        (102, 103, 100, 101, 100),  # 0
        (101, 101, 94, 95, 220),    # 1
        (95, 96, 93, 94, 160),      # 2 confirms bearish FVG [96, 100]
        (94, 98.1, 94, 97, 100),    # 3 hits CE=98 -> mitigates
    ]
    res_b = detect_smc(_make_df(rows_bear), swing_length=2, fvg_mitigation_mode="ce")
    bear_fvgs = [f for f in res_b["fvgs"] if f["direction"] == "bearish"]
    assert len(bear_fvgs) == 1
    assert bear_fvgs[0]["mitigated_index"] == 3


def test_bsl_sweep_vs_body_break():
    # Swing high at index 2 (price=110), confirmed at index 4 (swing_length=2).
    # Bar 5 wicks to 112 and closes at 109 -> BSL sweep (bearish direction).
    rows = [
        (100, 104, 99, 103, 100),   # 0
        (103, 106, 102, 105, 100),  # 1
        (105, 110, 104, 106, 150),  # 2 swing high = 110
        (106, 108, 103, 104, 100),  # 3
        (104, 107, 102, 105, 100),  # 4 confirms swing high at 110
        (105, 112, 104, 109, 250),  # 5 wicks above 110, closes below -> BSL sweep!
    ]
    res = detect_smc(_make_df(rows), swing_length=2)
    bsl = [s for s in res["liquidity_sweeps"] if s["side"] == "BSL"]
    assert len(bsl) == 1
    assert bsl[0]["direction"] == "bearish"
    assert bsl[0]["level"] == 110.0
    assert bsl[0]["swing_index"] == 2
    assert bsl[0]["confirmed_index"] == 5

    # If bar 5 closes above 110 instead, it is a BOS (not a sweep)
    rows_bos = list(rows)
    rows_bos[5] = (105, 113, 104, 112, 250)
    res_bos = detect_smc(_make_df(rows_bos), swing_length=2)
    assert len([s for s in res_bos["liquidity_sweeps"] if s["side"] == "BSL"]) == 0
    bos = [st for st in res_bos["structures"] if st["kind"] in ("BOS", "CHoCH") and st["direction"] == "bullish"]
    assert len(bos) == 1
    assert bos[0]["confirmed_index"] == 5


def test_bos_creates_order_block_with_volume_strength():
    rows = [
        (100, 104, 99, 103, 100),   # 0
        (103, 106, 102, 105, 100),  # 1
        (105, 110, 104, 106, 100),  # 2 swing high = 110
        (106, 107, 100, 101, 100),  # 3 down candle
        (101, 102, 96, 97, 300),    # 4 heavy down-close candle (OB candidate)
        (97, 108, 97, 107, 120),    # 5 rally
        (107, 114, 106, 113, 150),  # 6 closes above 110 -> BOS + bullish OB
    ]
    res = detect_smc(_make_df(rows), swing_length=2)
    bull_obs = [o for o in res["order_blocks"] if o["direction"] == "bullish"]
    assert len(bull_obs) == 1
    ob = bull_obs[0]
    assert ob["formed_index"] == 4
    assert ob["confirmed_index"] == 6
    assert ob["top"] == 102.0
    assert ob["bottom"] == 96.0
    assert ob["volume_strength"] > 1.5
    assert ob["trigger"] == "BOS"


def test_cisd_detection():
    # Two consecutive bearish candles starting at index 2 (open=106), then bullish close above 106
    rows = [
        (100, 103, 99, 102, 100),   # 0
        (102, 107, 101, 106, 100),  # 1
        (106, 106, 101, 102, 100),  # 2 bear run start (open=106)
        (102, 103, 98, 99, 100),    # 3 bear run len=2, low=98
        (99, 108, 99, 107.5, 220),  # 4 bull close above 106 -> Bullish CISD!
    ]
    res = detect_smc(_make_df(rows), swing_length=2)
    cisds = [s for s in res["structures"] if s["kind"] == "CISD" and s["direction"] == "bullish"]
    assert len(cisds) == 1
    assert cisds[0]["level"] == 106.0
    assert cisds[0]["swing_index"] == 2
    assert cisds[0]["confirmed_index"] == 4


def test_killzone_utc_classification():
    def ts(hour: int) -> int:
        return int(datetime(2025, 6, 1, hour, 30, tzinfo=timezone.utc).timestamp())

    assert classify_session_utc(ts(0)) == "asia"
    assert classify_session_utc(ts(3)) == "asia"
    assert classify_session_utc(ts(5)) == "off_session"
    assert classify_session_utc(ts(7)) == "london"
    assert classify_session_utc(ts(9)) == "london"
    assert classify_session_utc(ts(11)) == "off_session"
    assert classify_session_utc(ts(12)) == "ny_am"
    assert classify_session_utc(ts(14)) == "ny_am"
    assert classify_session_utc(ts(16)) == "off_session"
    assert classify_session_utc(ts(18)) == "ny_pm"
    assert classify_session_utc(ts(19)) == "ny_pm"
    assert classify_session_utc(ts(21)) == "off_session"


def test_crt_single_candle_sweep():
    rows = [
        (100, 105, 99, 103, 100),   # 0: high=105, low=99
        (103, 107, 100, 104, 150),  # 1: sweeps high=105, closes <= 105 -> CRT_HIGH (bearish)
        (104, 106, 98, 101, 150),   # 2: sweeps low=100, closes >= 100 -> CRT_LOW (bullish)
    ]
    res = detect_smc(_make_df(rows), swing_length=2)
    crts = res["crt_sweeps"]
    assert len(crts) == 2
    assert crts[0]["side"] == "CRT_HIGH"
    assert crts[0]["direction"] == "bearish"
    assert crts[0]["level"] == 105.0
    assert crts[0]["extreme"] == 107.0
    assert crts[0]["confirmed_index"] == 1
    assert crts[1]["side"] == "CRT_LOW"
    assert crts[1]["direction"] == "bullish"
    assert crts[1]["level"] == 100.0
    assert crts[1]["extreme"] == 98.0
    assert crts[1]["confirmed_index"] == 2

