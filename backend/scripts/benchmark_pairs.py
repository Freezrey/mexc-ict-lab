"""Reusable multi-pair high-R:R ICT/SMC benchmark harness with IS/OOS splits."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.backtest.engine import run_backtest
from backend.backtest.schema import StrategyConfig
from backend.data.mexc_loader import load_ohlcv

DEFAULT_PAIRS = [
    "BTC/USDT:USDT",
    "ETH/USDT:USDT",
    "SOL/USDT:USDT",
    "SUI/USDT:USDT",
    "XRP/USDT:USDT",
    "DOGE/USDT:USDT",
]

ALL_SESSIONS = ["asia", "london", "ny_am", "ny_pm", "off_session"]
KZ_SESSIONS = ["london", "ny_am", "ny_pm"]
COMMON_EXEC = {"entry_fee_bps": 2.0, "exit_fee_bps": 5.0, "slippage_bps": 2.0}


def build_15m_suite() -> list[StrategyConfig]:
    """Return the 4 researched high-R:R 15m/4h ICT/SMC candidate models."""
    return [
        StrategyConfig(
            name="ict_2022_ce_sniper",
            title="ICT 2022 Model + 50% CE FVG/OB Sniper (KZ 4.5R)",
            description="4H structure bias + London/NY swing sweep + 15m CHoCH/CISD + 50% CE FVG/OB limit entry with tight zone SL and 4.5R target.",
            symbol="BTC/USDT:USDT",
            ltf="15m",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "full",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.0015,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": KZ_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 20,
                "confirmation_types": ["CHoCH", "CISD"],
                "confirmation_lookback_bars": 15,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 16,
                "allow_multiple_open": False,
            },
            risk={
                "sl_mode": "zone",
                "sl_buffer_pct": 0.001,
                "tp_mode": "fixed_rr",
                "rr_ratio": 4.5,
                "opposing_liquidity_min_rr": 3.0,
                "max_bars_in_trade": 144,
                "risk_per_trade_pct": 1.0,
                "initial_equity": 10000.0,
            },
            execution=COMMON_EXEC,
        ),
        StrategyConfig(
            name="ict_turtle_soup_kz",
            title="ICT PO3 Judas Swing / Turtle Soup (KZ 4.5R)",
            description="4H structure bias + London/NY swing sweep + immediate market entry on 15m CISD/CHoCH reclaim, SL beyond sweep wick, 4.5R target.",
            symbol="BTC/USDT:USDT",
            ltf="15m",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "ce",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.0,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": KZ_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 12,
                "confirmation_types": ["CISD", "CHoCH"],
                "confirmation_lookback_bars": 8,
                "require_ltf_zone_tap": False,
            },
            entry={
                "entry_mode": "market_on_confirm",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 10,
                "allow_multiple_open": False,
            },
            risk={
                "sl_mode": "swing_or_zone",
                "sl_buffer_pct": 0.001,
                "tp_mode": "fixed_rr",
                "rr_ratio": 4.5,
                "opposing_liquidity_min_rr": 3.0,
                "max_bars_in_trade": 144,
                "risk_per_trade_pct": 1.0,
                "initial_equity": 10000.0,
            },
            execution=COMMON_EXEC,
        ),
        StrategyConfig(
            name="htf_trend_ce_fvg_sniper",
            title="4H Trend + 15m BOS/CHoCH + 50% CE FVG Sniper (5.0R)",
            description="24/7 crypto continuation: 4H BOS/CHoCH bias + 15m BOS/CHoCH + 50% CE FVG limit entry (>=0.20% gap), zone SL, 5.0R target.",
            symbol="BTC/USDT:USDT",
            ltf="15m",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "full",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.002,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": False,
                "sweep_type": "swing",
                "sweep_lookback_bars": 12,
                "confirmation_types": ["BOS", "CHoCH"],
                "confirmation_lookback_bars": 12,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG"],
                "entry_level": "ce",
                "max_wait_bars": 20,
                "allow_multiple_open": False,
            },
            risk={
                "sl_mode": "zone",
                "sl_buffer_pct": 0.0015,
                "tp_mode": "fixed_rr",
                "rr_ratio": 5.0,
                "opposing_liquidity_min_rr": 3.5,
                "max_bars_in_trade": 160,
                "risk_per_trade_pct": 1.0,
                "initial_equity": 10000.0,
            },
            execution=COMMON_EXEC,
        ),
        StrategyConfig(
            name="htf_fvg_crt_sniper",
            title="4H FVG/Structure + CRT Sweep + 50% CE FVG/OB (4.5R)",
            description="24/7 crypto: 4H structure or unmitigated FVG tap + single-candle CRT sweep + 15m CHoCH/CISD + 50% CE FVG/OB limit entry, 4.5R target.",
            symbol="BTC/USDT:USDT",
            ltf="15m",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "full",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.0015,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure_or_fvg_tap",
                "htf_fvg_tap_lookback_bars": 24,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "crt",
                "sweep_lookback_bars": 8,
                "confirmation_types": ["CHoCH", "CISD"],
                "confirmation_lookback_bars": 10,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 16,
                "allow_multiple_open": False,
            },
            risk={
                "sl_mode": "swing_or_zone",
                "sl_buffer_pct": 0.001,
                "tp_mode": "fixed_rr",
                "rr_ratio": 4.5,
                "opposing_liquidity_min_rr": 3.0,
                "max_bars_in_trade": 144,
                "risk_per_trade_pct": 1.0,
                "initial_equity": 10000.0,
            },
            execution=COMMON_EXEC,
        ),
    ]


def build_1h_suite() -> list[StrategyConfig]:
    """Return 6 clean high-R:R 1h swing ICT/SMC candidate models (~83 days / pair)."""
    base_risk = {
        "sl_buffer_pct": 0.001,
        "tp_mode": "fixed_rr",
        "opposing_liquidity_min_rr": 3.0,
        "max_bars_in_trade": 168,
        "risk_per_trade_pct": 1.0,
        "initial_equity": 10000.0,
    }
    return [
        # 1. ict_2022_1h_4h_swing
        StrategyConfig(
            name="ict_2022_1h_4h_swing",
            title="ICT 2022 Swing (1H / 4H, 4.0R)",
            description="24/7 crypto 1H swing model: 4H BOS/CHoCH bias + 1H swing liquidity sweep + CHoCH/CISD + FVG/OB edge retrace, structural SL, 4.0R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "ce",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.001,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 18,
                "confirmation_types": ["CHoCH", "CISD"],
                "confirmation_lookback_bars": 12,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 16,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone", "rr_ratio": 4.0},
            execution=COMMON_EXEC,
        ),
        # 2. ict_2022_1h_1d_ce
        StrategyConfig(
            name="ict_2022_1h_1d_ce",
            title="ICT 2022 CE Sniper (1H / 1D, 4.5R)",
            description="24/7 crypto: 1D BOS/CHoCH bias + 1H swing liquidity sweep + CHoCH/CISD/BOS + 50% CE FVG/OB limit entry, structural SL, 4.5R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="1d",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "full",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.002,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 18,
                "confirmation_types": ["CHoCH", "CISD", "BOS"],
                "confirmation_lookback_bars": 12,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 18,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone", "rr_ratio": 4.5},
            execution=COMMON_EXEC,
        ),
        # 3. ict_turtle_soup_1h_4h
        StrategyConfig(
            name="ict_turtle_soup_1h_4h",
            title="ICT Turtle Soup Reclaim (1H / 4H, 4.0R)",
            description="24/7 crypto: 4H structure bias + 1H swing sweep + immediate market entry on CISD/CHoCH reclaim, SL beyond sweep wick, 4.0R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "ce",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.0,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 14,
                "confirmation_types": ["CISD", "CHoCH"],
                "confirmation_lookback_bars": 10,
                "require_ltf_zone_tap": False,
            },
            entry={
                "entry_mode": "market_on_confirm",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 10,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone", "rr_ratio": 4.0},
            execution=COMMON_EXEC,
        ),
        # 4. ict_crt_htf_fvg_1h_4h
        StrategyConfig(
            name="ict_crt_htf_fvg_1h_4h",
            title="CRT + 4H FVG Tap (1H / 4H, 4.0R)",
            description="24/7 crypto: 4H unmitigated FVG tap + 1H single-candle CRT sweep + LTF FVG/OB tap + market entry on CISD/CHoCH, 4.0R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 3,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "ce",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.001,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "fvg_tap",
                "htf_fvg_tap_lookback_bars": 20,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "crt",
                "sweep_lookback_bars": 6,
                "confirmation_types": ["CISD", "CHoCH"],
                "confirmation_lookback_bars": 8,
                "require_ltf_zone_tap": True,
                "ltf_zone_tap_lookback_bars": 24,
            },
            entry={
                "entry_mode": "market_on_confirm",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 10,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone", "rr_ratio": 4.0},
            execution=COMMON_EXEC,
        ),
        # 5. ict_ob_fvg_trend_1h_1d
        StrategyConfig(
            name="ict_ob_fvg_trend_1h_1d",
            title="1D Trend OB/FVG Continuation (1H / 1D, 4.5R)",
            description="24/7 crypto: 1D BOS/CHoCH bias + 1H BOS/CHoCH + OB/FVG edge limit entry (>=0.20% gap), zone SL, 4.5R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="1d",
            direction="both",
            detector_params={
                "swing_length": 4,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "full",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.002,
            },
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": False,
                "sweep_type": "swing",
                "sweep_lookback_bars": 12,
                "confirmation_types": ["BOS", "CHoCH"],
                "confirmation_lookback_bars": 12,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["OB", "FVG"],
                "entry_level": "edge",
                "max_wait_bars": 18,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "zone", "rr_ratio": 4.5},
            execution=COMMON_EXEC,
        ),
        # 6. ict_sweep_reversal_1h (standalone, no HTF bias lag)
        StrategyConfig(
            name="ict_sweep_reversal_1h",
            title="1H Standalone Sweep Reversal (4.0R)",
            description="Pure 1H post-sweep reversal without HTF trend lag: swing sweep (N=5) + CHoCH/CISD + FVG/OB edge retrace, structural SL, 4.0R target.",
            symbol="BTC/USDT:USDT",
            ltf="1h",
            htf="4h",
            direction="both",
            detector_params={
                "swing_length": 5,
                "htf_swing_length": 3,
                "merge_consecutive_fvg": False,
                "fvg_mitigation_mode": "ce",
                "ob_mitigation_mode": "touch",
                "min_fvg_pct": 0.001,
            },
            filters={
                "use_htf_bias": False,
                "htf_bias_mode": "structure",
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 16,
                "confirmation_types": ["CHoCH", "CISD"],
                "confirmation_lookback_bars": 12,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 16,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone", "rr_ratio": 4.0},
            execution=COMMON_EXEC,
        ),
    ]


def build_6tf10r_suite() -> list[StrategyConfig]:
    """Return 6 clean 10R 6-TF models (1w/1d/4h HTF + 30m/15m confirm -> 5m execution)."""
    base_risk = {
        "sl_buffer_pct": 0.0005,
        "tp_mode": "fixed_rr",
        "rr_ratio": 10.0,
        "opposing_liquidity_min_rr": 6.0,
        "max_bars_in_trade": 1440,  # 5 days on 5m
        "min_sl_pct": 0.0025,
        "max_sl_pct": 0.015,
        "risk_per_trade_pct": 1.0,
        "initial_equity": 10000.0,
    }
    base_dp = {
        "swing_length": 4,
        "htf_swing_length": 3,
        "merge_consecutive_fvg": False,
        "fvg_mitigation_mode": "full",
        "ob_mitigation_mode": "touch",
        "min_fvg_pct": 0.001,
    }
    return [
        # 1. mtf6_10r_ce_3of3
        StrategyConfig(
            name="mtf6_10r_ce_3of3",
            title="6-TF 10R CE Sniper (3/3 HTF · 2/2 LTF)",
            description="Strict 1w+1d+4h (3/3 structure) + 30m+15m (2/2 structure) + 5m swing sweep + CHoCH/CISD/BOS + 50% CE FVG/OB limit, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params=base_dp,
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "htf_min_aligned": 3,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 24,
                "confirmation_types": ["CHoCH", "CISD", "BOS"],
                "confirmation_lookback_bars": 18,
                "ltf_confirm_mode": "structure",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 24,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone"},
            execution=COMMON_EXEC,
        ),
        # 2. mtf6_10r_ce_2of3
        StrategyConfig(
            name="mtf6_10r_ce_2of3",
            title="6-TF 10R CE Sniper (2/3 HTF · 2/2 LTF shift/zone)",
            description="1w+1d+4h (2/3 structure) + 30m+15m (2/2 shift_or_zone) + 5m swing sweep + CHoCH/CISD/BOS + 50% CE FVG/OB limit, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params=base_dp,
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "htf_min_aligned": 2,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 24,
                "confirmation_types": ["CHoCH", "CISD", "BOS"],
                "confirmation_lookback_bars": 18,
                "ltf_confirm_mode": "shift_or_zone",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 24,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone"},
            execution=COMMON_EXEC,
        ),
        # 3. mtf6_10r_edge_2of3
        StrategyConfig(
            name="mtf6_10r_edge_2of3",
            title="6-TF 10R Edge Retrace (2/3 HTF · 2/2 LTF)",
            description="1w+1d+4h (2/3 structure) + 30m+15m (2/2 structure) + 5m swing sweep + CHoCH/CISD/BOS + edge FVG/OB limit, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params={**base_dp, "fvg_mitigation_mode": "ce"},
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "htf_min_aligned": 2,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 24,
                "confirmation_types": ["CHoCH", "CISD", "BOS"],
                "confirmation_lookback_bars": 18,
                "ltf_confirm_mode": "structure",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 24,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone"},
            execution=COMMON_EXEC,
        ),
        # 4. mtf6_10r_crt_fvg_2of3
        StrategyConfig(
            name="mtf6_10r_crt_fvg_2of3",
            title="6-TF 10R CRT + HTF FVG Tap (2/3 HTF · 2/2 LTF)",
            description="1w+1d+4h (2/3 structure_or_fvg_tap) + 30m+15m (2/2 shift_or_zone) + 5m CRT sweep + LTF FVG/OB tap + market_on_confirm CISD/CHoCH, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params={**base_dp, "swing_length": 3, "fvg_mitigation_mode": "ce"},
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure_or_fvg_tap",
                "htf_fvg_tap_lookback_bars": 36,
                "htf_min_aligned": 2,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "crt",
                "sweep_lookback_bars": 8,
                "confirmation_types": ["CISD", "CHoCH"],
                "confirmation_lookback_bars": 8,
                "require_ltf_zone_tap": True,
                "ltf_zone_tap_lookback_bars": 36,
                "ltf_confirm_mode": "shift_or_zone",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "market_on_confirm",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 12,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone"},
            execution=COMMON_EXEC,
        ),
        # 5. mtf6_10r_trend_ce_2of3
        StrategyConfig(
            name="mtf6_10r_trend_ce_2of3",
            title="6-TF 10R Trend CE Sniper (2/3 HTF · 2/2 LTF)",
            description="1w+1d+4h (2/3 structure) + 30m+15m (2/2 structure) + 5m BOS/CHoCH (no sweep required) + 50% CE FVG/OB limit, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params=base_dp,
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "htf_min_aligned": 2,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": False,
                "sweep_type": "swing",
                "sweep_lookback_bars": 24,
                "confirmation_types": ["BOS", "CHoCH"],
                "confirmation_lookback_bars": 18,
                "ltf_confirm_mode": "structure",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "ce",
                "max_wait_bars": 24,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "zone"},
            execution=COMMON_EXEC,
        ),
        # 6. mtf6_10r_edge_3of3
        StrategyConfig(
            name="mtf6_10r_edge_3of3",
            title="6-TF 10R Edge Retrace (3/3 HTF · 2/2 LTF shift/zone)",
            description="1w+1d+4h (3/3 structure) + 30m+15m (2/2 shift_or_zone) + 5m swing sweep + CHoCH/CISD/BOS + edge FVG/OB limit, 10R target.",
            symbol="BTC/USDT:USDT",
            ltf="5m",
            htf="4h",
            htf_timeframes=["1w", "1d", "4h"],
            ltf_confirm_timeframes=["30m", "15m"],
            direction="both",
            detector_params={**base_dp, "fvg_mitigation_mode": "ce"},
            filters={
                "use_htf_bias": True,
                "htf_bias_mode": "structure",
                "htf_min_aligned": 3,
                "killzones": ALL_SESSIONS,
                "require_liquidity_sweep": True,
                "sweep_type": "swing",
                "sweep_lookback_bars": 24,
                "confirmation_types": ["CHoCH", "CISD", "BOS"],
                "confirmation_lookback_bars": 18,
                "ltf_confirm_mode": "shift_or_zone",
                "ltf_confirm_lookback_bars": 24,
                "ltf_min_aligned": 2,
            },
            entry={
                "entry_mode": "limit_retrace",
                "array_types": ["FVG", "OB"],
                "entry_level": "edge",
                "max_wait_bars": 24,
                "allow_multiple_open": False,
            },
            risk={**base_risk, "sl_mode": "swing_or_zone"},
            execution=COMMON_EXEC,
        ),
    ]


def aggregate_trades(trades: list[Any], pair_results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(trades)
    wins = [t for t in trades if t.net_r > 0]
    losses = [t for t in trades if t.net_r < 0]
    wr = (len(wins) / total * 100.0) if total else 0.0
    gp = sum(t.net_r for t in wins)
    gl = abs(sum(t.net_r for t in losses))
    pf = (gp / gl) if gl > 0 else (float("inf") if gp > 0 else 0.0)
    exp_r = (sum(t.net_r for t in trades) / total) if total else 0.0
    avg_win_r = (sum(t.net_r for t in wins) / len(wins)) if wins else 0.0
    avg_loss_r = (sum(t.net_r for t in losses) / len(losses)) if losses else 0.0
    total_r = sum(t.net_r for t in trades)
    avg_ret = (
        sum(r["total_return_pct"] for r in pair_results) / len(pair_results)
        if pair_results
        else 0.0
    )
    max_dd = max((r["max_drawdown_pct"] for r in pair_results), default=0.0)
    profitable_pairs = sum(1 for r in pair_results if r["total_return_pct"] > 0)
    return {
        "trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(wr, 2),
        "avg_win_r": round(avg_win_r, 3),
        "avg_loss_r": round(avg_loss_r, 3),
        "profit_factor": round(pf, 3) if pf != float("inf") else None,
        "expectancy_r": round(exp_r, 4),
        "total_r": round(total_r, 2),
        "avg_ret_pct": round(avg_ret, 2),
        "worst_dd_pct": round(max_dd, 2),
        "profitable_pairs": f"{profitable_pairs}/{len(pair_results)}",
    }


def evaluate_strategy(
    cfg: StrategyConfig,
    multi_data: dict[str, dict[str, pd.DataFrame]],
    verbose: bool = True,
) -> dict[str, Any]:
    pair_rows: list[dict[str, Any]] = []
    all_trades: list[Any] = []
    is_trades: list[Any] = []
    oos_trades: list[Any] = []

    for sym, tf_map in multi_data.items():
        ltf_df = tf_map[cfg.ltf]
        htf_df = tf_map.get(cfg.htf)
        pcfg = cfg.model_copy(deep=True)
        pcfg.symbol = sym
        res = run_backtest(ltf_df, htf_df, pcfg, extra_tfs=tf_map)
        m = res.metrics
        mid_idx = len(ltf_df) // 2
        row = {
            "symbol": sym,
            "trades": m.total_trades,
            "wins": m.wins,
            "losses": m.losses,
            "win_rate": m.win_rate,
            "avg_win_r": m.avg_win_r,
            "avg_loss_r": m.avg_loss_r,
            "profit_factor": m.profit_factor,
            "expectancy_r": m.expectancy_r,
            "max_drawdown_pct": m.max_drawdown_pct,
            "total_return_pct": m.total_return_pct,
            "total_fees_usd": m.total_fees_usd,
        }
        pair_rows.append(row)
        all_trades.extend(res.trades)
        for tr in res.trades:
            if tr.entry_index < mid_idx:
                is_trades.append(tr)
            else:
                oos_trades.append(tr)

    agg = aggregate_trades(all_trades, pair_rows)
    is_agg = aggregate_trades(is_trades, [])
    oos_agg = aggregate_trades(oos_trades, [])

    if verbose:
        print(
            f"\n=== {cfg.name} ({cfg.ltf}/{cfg.htf}, tp={cfg.risk.tp_mode}, RR={cfg.risk.rr_ratio}, {cfg.entry.entry_mode}) ==="
        )
        print(
            f"PORTFOLIO: trades={agg['trades']} ({agg['wins']}W/{agg['losses']}L) "
            f"WR={agg['win_rate']}% avgW={agg['avg_win_r']}R avgL={agg['avg_loss_r']}R "
            f"PF={agg['profit_factor']} expR={agg['expectancy_r']:+.4f}R "
            f"totR={agg['total_r']:+.2f}R avgRet={agg['avg_ret_pct']:+.2f}% "
            f"worstDD={agg['worst_dd_pct']}% prof={agg['profitable_pairs']}"
        )
        print(
            f"  1H(IS):  trades={is_agg['trades']} WR={is_agg['win_rate']}% PF={is_agg['profit_factor']} expR={is_agg['expectancy_r']:+.4f}R totR={is_agg['total_r']:+.2f}R"
        )
        print(
            f"  2H(OOS): trades={oos_agg['trades']} WR={oos_agg['win_rate']}% PF={oos_agg['profit_factor']} expR={oos_agg['expectancy_r']:+.4f}R totR={oos_agg['total_r']:+.2f}R"
        )
        print(f"{'PAIR':<16} {'TR':>3} {'WR%':>6} {'avgW':>6} {'avgL':>6} {'PF':>6} {'expR':>8} {'DD%':>6} {'RET%':>7}")
        for r in pair_rows:
            pf_s = "inf" if r["profit_factor"] is None else f"{r['profit_factor']:.2f}"
            print(
                f"{r['symbol']:<16} {r['trades']:>3} {r['win_rate']:>5.1f}% "
                f"{r['avg_win_r']:>+5.2f} {r['avg_loss_r']:>+5.2f} {pf_s:>6} "
                f"{r['expectancy_r']:>+7.3f}R {r['max_drawdown_pct']:>5.2f}% {r['total_return_pct']:>+6.2f}%"
            )

    return {"name": cfg.name, "cfg": cfg, "agg": agg, "is": is_agg, "oos": oos_agg, "pairs": pair_rows}


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark high-R:R ICT/SMC strategies across MEXC perpetual pairs.")
    parser.add_argument("--suite", choices=["15m", "1h", "6tf10r"], default="1h")
    parser.add_argument("--strategy", type=str, default=None, help="Path to a strategy JSON file.")
    parser.add_argument("--pairs", nargs="*", default=DEFAULT_PAIRS)
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--rr-check", action="store_true", help="Run R:R plateau check on the top 2 models.")
    args = parser.parse_args()

    if args.strategy:
        candidates = [StrategyConfig.model_validate_json(Path(args.strategy).read_text(encoding="utf-8"))]
    elif args.suite == "15m":
        candidates = build_15m_suite()
    elif args.suite == "6tf10r":
        candidates = build_6tf10r_suite()
    else:
        candidates = build_1h_suite()

    needed_tfs: dict[str, int] = {}
    for c in candidates:
        needed_tfs[c.ltf] = max(needed_tfs.get(c.ltf, 0), args.limit)
        for tf in (c.htf_timeframes if c.htf_timeframes else [c.htf]):
            htf_lim = 120 if tf == "1w" else (200 if tf == "1d" else (700 if tf == "4h" else 1200))
            needed_tfs[tf] = max(needed_tfs.get(tf, 0), htf_lim)
        for tf in c.ltf_confirm_timeframes:
            ltf_lim = 1200 if tf == "30m" else (2000 if tf == "15m" else 6000)
            needed_tfs[tf] = max(needed_tfs.get(tf, 0), ltf_lim)

    multi_data: dict[str, dict[str, pd.DataFrame]] = {}
    for sym in args.pairs:
        tf_map: dict[str, pd.DataFrame] = {}
        parts = []
        for tf, lim in sorted(needed_tfs.items()):
            df, cached = load_ohlcv(sym, tf, limit=lim, refresh=args.refresh)
            tf_map[tf] = df
            parts.append(f"{tf}={len(df)}(c={cached})")
        print(f"Loaded {sym}: {', '.join(parts)}")
        multi_data[sym] = tf_map

    results = [evaluate_strategy(cfg, multi_data, verbose=True) for cfg in candidates]
    if len(results) > 1:
        results.sort(key=lambda r: r["agg"]["expectancy_r"], reverse=True)
        print("\n=== LEADERBOARD (sorted by portfolio expectancy_r) ===")
        for i, r in enumerate(results, 1):
            a = r["agg"]
            print(
                f"{i}. {r['name']:<26} tr={a['trades']:>3} WR={a['win_rate']:>5.1f}% "
                f"avgW={a['avg_win_r']:>4.2f}R avgL={a['avg_loss_r']:>5.2f}R "
                f"PF={str(a['profit_factor']):>5} expR={a['expectancy_r']:>+7.4f}R "
                f"totR={a['total_r']:>+6.2f}R prof={a['profitable_pairs']}"
            )

    if args.rr_check and results:
        print("\n=== R:R ROBUSTNESS PLATEAU CHECK (TOP 2) ===")
        rr_grid = (
            [("fixed_rr", 6.0, 4.0), ("fixed_rr", 8.0, 5.0), ("fixed_rr", 10.0, 6.0), ("fixed_rr", 12.0, 6.0)]
            if args.suite == "6tf10r"
            else [
                ("fixed_rr", 3.5, 3.0),
                ("fixed_rr", 4.0, 3.0),
                ("fixed_rr", 4.5, 3.0),
                ("fixed_rr", 5.0, 3.0),
                ("opposing_liquidity", 4.5, 3.0),
            ]
        )
        for top in results[:2]:
            base_cfg: StrategyConfig = top["cfg"]
            print(f"\n--- Plateau for {base_cfg.name} ---")
            for tp_mode, rr, min_rr in rr_grid:
                variant = base_cfg.model_copy(deep=True)
                variant.name = f"{base_cfg.name}_{tp_mode}_{rr}"
                variant.risk.tp_mode = tp_mode  # type: ignore[assignment]
                variant.risk.rr_ratio = rr
                variant.risk.opposing_liquidity_min_rr = min_rr
                res = evaluate_strategy(variant, multi_data, verbose=False)
                a, i_s, o_s = res["agg"], res["is"], res["oos"]
                print(
                    f"  {tp_mode:<18} RR={rr:<3} | tr={a['trades']:>3} WR={a['win_rate']:>5.1f}% "
                    f"PF={str(a['profit_factor']):>5} expR={a['expectancy_r']:>+7.4f}R totR={a['total_r']:>+6.2f}R "
                    f"IS={i_s['expectancy_r']:>+.3f}R OOS={o_s['expectancy_r']:>+.3f}R prof={a['profitable_pairs']}"
                )


if __name__ == "__main__":
    main()
