"""Strict bar-by-bar ICT/SMC strategy backtester with zero lookahead bias."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from backend.backtest.schema import (
    BacktestMetrics,
    BacktestResult,
    EquityPoint,
    SessionStats,
    StrategyConfig,
    TradeRecord,
)
from backend.data.mexc_loader import TIMEFRAME_SECONDS
from backend.smc.detector import detect_smc

SESSION_ORDER = ["asia", "london", "ny_am", "ny_pm", "off_session"]


@dataclass
class _PendingOrder:
    direction: Literal["long", "short"]
    signal_index: int
    signal_time: int
    expire_index: int
    session: str
    htf_bias: str | None
    zone_id: str
    zone_type: Literal["FVG", "OB", "CRT"]
    zone_top: float
    zone_bottom: float
    entry_price: float
    sl_price: float
    tp_price: float
    confirmation_kind: str
    sweep_side: str | None
    sd_anchor_0: float | None = None
    sd_anchor_1: float | None = None
    sd_level: float | None = None
    entry_reason: str = ""
    sl_reason: str = ""
    tp_reason: str = ""
    entry_label: str = ""
    sl_anchor_label: str = ""
    tp_label: str = ""
    sweep_index: int | None = None
    sweep_price: float | None = None
    peak_favorable_price: float = 0.0
    partial_taken: bool = False
    partial_gross_pnl: float = 0.0
    partial_fees_usd: float = 0.0


@dataclass
class _OpenPosition:
    id: int
    direction: Literal["long", "short"]
    signal_index: int
    signal_time: int
    entry_index: int
    entry_time: int
    session: str
    htf_bias: str | None
    zone_id: str
    zone_type: Literal["FVG", "OB", "CRT"]
    zone_top: float
    zone_bottom: float
    entry_price: float
    sl_price: float
    tp_price: float
    risk_per_unit: float
    qty: float
    risk_usd: float
    entry_fee_usd: float
    confirmation_kind: str
    sweep_side: str | None
    sd_anchor_0: float | None = None
    sd_anchor_1: float | None = None
    sd_level: float | None = None
    entry_reason: str = ""
    sl_reason: str = ""
    tp_reason: str = ""
    entry_label: str = ""
    sl_anchor_label: str = ""
    tp_label: str = ""
    sweep_index: int | None = None
    sweep_price: float | None = None
    peak_favorable_price: float = 0.0
    partial_taken: bool = False
    partial_gross_pnl: float = 0.0
    partial_fees_usd: float = 0.0


def _compute_risk_usd(equity: float, config: StrategyConfig) -> float:
    """Return dollar risk for a new trade (fixed USD if configured, else % of equity)."""
    if equity <= 0.0:
        return 0.0
    if config.risk.fixed_risk_usd > 0.0:
        return min(config.risk.fixed_risk_usd, equity)
    return equity * (config.risk.risk_per_trade_pct / 100.0)


def _compute_ema(values: np.ndarray, period: int) -> np.ndarray:
    """Strictly causal exponential moving average."""
    n = len(values)
    out = np.zeros(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = float(values[0])
    for i in range(1, n):
        out[i] = alpha * float(values[i]) + (1.0 - alpha) * out[i - 1]
    return out


def _compute_atr(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    period: int = 14,
) -> np.ndarray:
    """Strictly causal Wilder ATR."""
    n = len(closes)
    atr = np.zeros(n, dtype=np.float64)
    if n == 0 or period < 1:
        return atr
    tr = np.zeros(n, dtype=np.float64)
    tr[0] = max(0.0, float(highs[0] - lows[0]))
    for i in range(1, n):
        hl = float(highs[i] - lows[i])
        hc = abs(float(highs[i] - closes[i - 1]))
        lc = abs(float(lows[i] - closes[i - 1]))
        tr[i] = max(hl, hc, lc)
    if n >= period:
        atr[period - 1] = float(np.mean(tr[:period]))
        for i in range(period, n):
            atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
    return atr


def _compute_adx(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    period: int = 14,
) -> np.ndarray:
    """Strictly causal Wilder ADX (0.0 before warmup completes at 2*period-1)."""
    n = len(closes)
    adx = np.zeros(n, dtype=np.float64)
    if n <= 2 * period or period < 2:
        return adx

    tr = np.zeros(n, dtype=np.float64)
    plus_dm = np.zeros(n, dtype=np.float64)
    minus_dm = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        up_move = float(highs[i] - highs[i - 1])
        down_move = float(lows[i - 1] - lows[i])
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        hl = float(highs[i] - lows[i])
        hc = abs(float(highs[i] - closes[i - 1]))
        lc = abs(float(lows[i] - closes[i - 1]))
        tr[i] = max(hl, hc, lc)

    sm_tr = float(np.sum(tr[1 : period + 1]))
    sm_plus = float(np.sum(plus_dm[1 : period + 1]))
    sm_minus = float(np.sum(minus_dm[1 : period + 1]))

    dx = np.zeros(n, dtype=np.float64)
    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - (sm_tr / period) + tr[i]
            sm_plus = sm_plus - (sm_plus / period) + plus_dm[i]
            sm_minus = sm_minus - (sm_minus / period) + minus_dm[i]
        if sm_tr > 0.0:
            pdi = 100.0 * (sm_plus / sm_tr)
            mdi = 100.0 * (sm_minus / sm_tr)
            denom = pdi + mdi
            dx[i] = 100.0 * abs(pdi - mdi) / denom if denom > 0.0 else 0.0

    start_adx = 2 * period - 1
    adx[start_adx] = float(np.mean(dx[period : start_adx + 1]))
    for i in range(start_adx + 1, n):
        adx[i] = (adx[i - 1] * (period - 1) + dx[i]) / period
    return adx


def _compute_trailing_vol_mean(volumes: np.ndarray, window: int = 20) -> np.ndarray:
    """Strictly causal trailing mean volume excluding current bar i."""
    n = len(volumes)
    out = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        s = max(0, i - window)
        out[i] = float(np.mean(volumes[s:i]))
    return out


def _build_btc_macro_events(
    btc_df: pd.DataFrame | None,
    btc_tf: str,
    ema_period: int,
) -> list[tuple[int, str]]:
    """Return sorted ``(visible_close_time, bias)`` events from BTC close vs EMA."""
    if btc_df is None or len(btc_df) < ema_period:
        return []
    tf_sec = TIMEFRAME_SECONDS.get(btc_tf, 14400)
    btc_times = btc_df["time"].to_numpy(dtype=np.int64)
    btc_closes = btc_df["close"].to_numpy(dtype=np.float64)
    ema = _compute_ema(btc_closes, ema_period)
    events: list[tuple[int, str]] = []
    for i in range(ema_period - 1, len(btc_closes)):
        vis_time = int(btc_times[i]) + tf_sec
        bias = "bullish" if float(btc_closes[i]) > float(ema[i]) else "bearish"
        events.append((vis_time, bias))
    events.sort(key=lambda x: x[0])
    return events


def _fmt_p(p: float) -> str:
    if p >= 1000:
        return f"{p:.1f}"
    if p >= 10:
        return f"{p:.2f}"
    return f"{p:.4f}"


def _build_tp_reason(
    tp_mode: str,
    tp_price: float,
    entry_price: float,
    risk_per_unit: float,
    rr_ratio: float,
    sd_level: float | None,
    sd_a0: float | None,
    sd_a1: float | None,
) -> tuple[str, str]:
    planned_rr = abs(tp_price - entry_price) / risk_per_unit if risk_per_unit > 0 else rr_ratio
    if tp_mode == "sd_projection" and sd_a0 is not None and sd_a1 is not None and sd_level is not None:
        return (
            f"-{sd_level:g} SD",
            f"-{sd_level:g} SD projection from leg (0={_fmt_p(sd_a0)}, 1={_fmt_p(sd_a1)}) -> {planned_rr:.1f}R",
        )
    if tp_mode == "opposing_liquidity":
        return (
            f"Opp Liq {planned_rr:.1f}R",
            f"Opposing swing liquidity @ {_fmt_p(tp_price)} ({planned_rr:.1f}R)",
        )
    return (
        f"{rr_ratio:g}R",
        f"Fixed {rr_ratio:g}R target ({rr_ratio:g}x stop distance)",
    )


def _build_htf_bias_events(
    htf_df: pd.DataFrame | None,
    htf_tf: str,
    swing_length: int,
) -> list[tuple[int, str]]:
    """Return sorted ``(visible_close_time, direction)`` events from HTF BOS/CHoCH."""
    if htf_df is None or len(htf_df) == 0:
        return []
    htf_sec = TIMEFRAME_SECONDS.get(htf_tf, 3600)
    smc = detect_smc(htf_df, swing_length=swing_length)
    events: list[tuple[int, str]] = []
    for st in smc["structures"]:
        if st["kind"] in ("BOS", "CHoCH"):
            # An HTF candle opening at confirmed_time only closes at confirmed_time + htf_sec
            visible_time = int(st["confirmed_time"]) + htf_sec
            events.append((visible_time, str(st["direction"])))
    events.sort(key=lambda x: x[0])
    return events


def _build_htf_fvgs(
    htf_df: pd.DataFrame | None,
    htf_tf: str,
    swing_length: int,
) -> list[dict[str, Any]]:
    """Return HTF FVGs annotated with causal visibility and full-fill invalidation times."""
    if htf_df is None or len(htf_df) == 0:
        return []
    htf_sec = TIMEFRAME_SECONDS.get(htf_tf, 3600)
    smc = detect_smc(htf_df, swing_length=swing_length, fvg_mitigation_mode="full")
    out: list[dict[str, Any]] = []
    for f in smc["fvgs"]:
        out.append(
            {
                "id": f["id"],
                "direction": str(f["direction"]),
                "top": float(f["top"]),
                "bottom": float(f["bottom"]),
                "visible_time": int(f["confirmed_time"]) + htf_sec,
                "invalidated_time": (
                    int(f["mitigated_time"]) + htf_sec if f["mitigated_time"] is not None else None
                ),
            }
        )
    return out


def _close_position(
    pos: _OpenPosition,
    exit_index: int,
    exit_time: int,
    raw_exit_price: float,
    exit_reason: Literal["TP", "SL", "TIMEOUT", "END_OF_DATA"],
    config: StrategyConfig,
    equity: float,
) -> tuple[TradeRecord, float]:
    slip = config.execution.slippage_bps / 10_000.0
    exit_fee_rate = config.execution.exit_fee_bps / 10_000.0

    # Apply adverse slippage on market/stop exits; limit TP fills at target price
    if exit_reason in ("SL", "TIMEOUT", "END_OF_DATA"):
        if pos.direction == "long":
            exit_price = raw_exit_price * (1.0 - slip)
        else:
            exit_price = raw_exit_price * (1.0 + slip)
    else:
        exit_price = raw_exit_price

    if pos.direction == "long":
        gross_pnl = (exit_price - pos.entry_price) * pos.qty + pos.partial_gross_pnl
    else:
        gross_pnl = (pos.entry_price - exit_price) * pos.qty + pos.partial_gross_pnl

    exit_fee_usd = abs(exit_price * pos.qty) * exit_fee_rate
    total_fees_usd = pos.entry_fee_usd + pos.partial_fees_usd + exit_fee_usd
    pnl_usd = gross_pnl - total_fees_usd

    gross_r = gross_pnl / pos.risk_usd if pos.risk_usd > 0 else 0.0
    net_r = pnl_usd / pos.risk_usd if pos.risk_usd > 0 else 0.0
    new_equity = equity + pnl_usd

    trade = TradeRecord(
        id=pos.id,
        direction=pos.direction,
        session=pos.session,
        htf_bias=pos.htf_bias,
        zone_id=pos.zone_id,
        zone_type=pos.zone_type,
        zone_top=pos.zone_top,
        zone_bottom=pos.zone_bottom,
        signal_index=pos.signal_index,
        signal_time=pos.signal_time,
        entry_index=pos.entry_index,
        entry_time=pos.entry_time,
        exit_index=exit_index,
        exit_time=exit_time,
        entry_price=round(pos.entry_price, 6),
        sl_price=round(pos.sl_price, 6),
        tp_price=round(pos.tp_price, 6),
        exit_price=round(exit_price, 6),
        exit_reason=exit_reason,
        gross_r=round(gross_r, 4),
        net_r=round(net_r, 4),
        pnl_usd=round(pnl_usd, 4),
        fees_usd=round(total_fees_usd, 4),
        equity_after=round(new_equity, 4),
        confirmation_kind=pos.confirmation_kind,
        sweep_side=pos.sweep_side,
        sd_anchor_0=round(pos.sd_anchor_0, 6) if pos.sd_anchor_0 is not None else None,
        sd_anchor_1=round(pos.sd_anchor_1, 6) if pos.sd_anchor_1 is not None else None,
        sd_level=pos.sd_level,
        entry_reason=pos.entry_reason,
        sl_reason=pos.sl_reason,
        tp_reason=pos.tp_reason,
        entry_label=pos.entry_label,
        sl_anchor_label=pos.sl_anchor_label,
        tp_label=pos.tp_label,
        sweep_index=pos.sweep_index,
        sweep_price=round(pos.sweep_price, 6) if pos.sweep_price is not None else None,
    )
    return trade, new_equity


def _compute_opposing_tp(
    direction: Literal["long", "short"],
    entry_price: float,
    risk_per_unit: float,
    bar_index: int,
    swings: list[dict[str, Any]],
    min_rr: float,
    fallback_rr: float,
) -> float:
    min_dist = risk_per_unit * min_rr
    candidates: list[float] = []
    for sw in swings:
        if sw["confirmed_index"] > bar_index:
            break
        if direction == "long" and sw["kind"] == "high":
            if sw["price"] >= entry_price + min_dist:
                candidates.append(float(sw["price"]))
        elif direction == "short" and sw["kind"] == "low":
            if sw["price"] <= entry_price - min_dist:
                candidates.append(float(sw["price"]))

    if candidates:
        return min(candidates) if direction == "long" else max(candidates)
    return entry_price + risk_per_unit * fallback_rr if direction == "long" else entry_price - risk_per_unit * fallback_rr


def _compute_sd_tp(
    direction: Literal["long", "short"],
    entry_price: float,
    risk_per_unit: float,
    bar_index: int,
    highs: np.ndarray,
    lows: np.ndarray,
    swings: list[dict[str, Any]],
    sd_level: float,
    sd_lookback_bars: int,
    sd_min_rr: float,
    fallback_rr: float,
) -> tuple[float, float | None, float | None]:
    """Compute causal manipulation-leg standard deviation projection TP.

    Short: anchor_1 = sweep high peak, anchor_0 = prior swing low origin,
           TP = anchor_0 - sd_level * (anchor_1 - anchor_0).
    Long:  anchor_1 = sweep low trough, anchor_0 = prior swing high origin,
           TP = anchor_0 + sd_level * (anchor_0 - anchor_1).
    """
    w_start = max(0, bar_index - sd_lookback_bars)
    if direction == "short":
        idx_1 = w_start + int(np.argmax(highs[w_start : bar_index + 1]))
        anchor_1 = float(highs[idx_1])
        origin_candidates = [
            sw
            for sw in swings
            if sw["kind"] == "low"
            and sw["confirmed_index"] <= bar_index
            and sw["formed_index"] < idx_1
            and (idx_1 - sw["formed_index"]) <= sd_lookback_bars * 2
        ]
        if origin_candidates:
            origin_candidates.sort(key=lambda s: s["formed_index"], reverse=True)
            anchor_0 = float(origin_candidates[0]["price"])
        elif idx_1 > 0:
            lb0 = max(0, idx_1 - sd_lookback_bars)
            anchor_0 = float(np.min(lows[lb0:idx_1]))
        else:
            return entry_price - risk_per_unit * fallback_rr, None, None

        leg = anchor_1 - anchor_0
        if leg <= 0:
            return entry_price - risk_per_unit * fallback_rr, None, None
        raw_tp = anchor_0 - sd_level * leg
        max_tp = entry_price - risk_per_unit * sd_min_rr
        return min(raw_tp, max_tp), anchor_0, anchor_1
    else:
        idx_1 = w_start + int(np.argmin(lows[w_start : bar_index + 1]))
        anchor_1 = float(lows[idx_1])
        origin_candidates = [
            sw
            for sw in swings
            if sw["kind"] == "high"
            and sw["confirmed_index"] <= bar_index
            and sw["formed_index"] < idx_1
            and (idx_1 - sw["formed_index"]) <= sd_lookback_bars * 2
        ]
        if origin_candidates:
            origin_candidates.sort(key=lambda s: s["formed_index"], reverse=True)
            anchor_0 = float(origin_candidates[0]["price"])
        elif idx_1 > 0:
            lb0 = max(0, idx_1 - sd_lookback_bars)
            anchor_0 = float(np.max(highs[lb0:idx_1]))
        else:
            return entry_price + risk_per_unit * fallback_rr, None, None

        leg = anchor_0 - anchor_1
        if leg <= 0:
            return entry_price + risk_per_unit * fallback_rr, None, None
        raw_tp = anchor_0 + sd_level * leg
        min_tp = entry_price + risk_per_unit * sd_min_rr
        return max(raw_tp, min_tp), anchor_0, anchor_1


def _aggregate_metrics(
    trades: list[TradeRecord],
    equity_curve: list[EquityPoint],
    initial_equity: float,
) -> tuple[BacktestMetrics, list[SessionStats]]:
    total = len(trades)
    wins = [t for t in trades if t.net_r > 0]
    losses = [t for t in trades if t.net_r < 0]
    breakevens = total - len(wins) - len(losses)

    win_rate = (len(wins) / total * 100.0) if total > 0 else 0.0
    gross_profit = sum(t.pnl_usd for t in wins)
    gross_loss = abs(sum(t.pnl_usd for t in losses))
    profit_factor: float | None
    if gross_loss > 0:
        profit_factor = round(gross_profit / gross_loss, 3)
    elif gross_profit > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    expectancy_r = (sum(t.net_r for t in trades) / total) if total > 0 else 0.0
    avg_win_r = (sum(t.net_r for t in wins) / len(wins)) if wins else 0.0
    avg_loss_r = (sum(t.net_r for t in losses) / len(losses)) if losses else 0.0
    max_dd = max((p.drawdown_pct for p in equity_curve), default=0.0)
    final_equity = equity_curve[-1].equity if equity_curve else initial_equity
    total_return_pct = ((final_equity - initial_equity) / initial_equity * 100.0) if initial_equity > 0 else 0.0
    total_fees = sum(t.fees_usd for t in trades)

    metrics = BacktestMetrics(
        total_trades=total,
        wins=len(wins),
        losses=len(losses),
        breakevens=breakevens,
        win_rate=round(win_rate, 2),
        profit_factor=profit_factor,
        expectancy_r=round(expectancy_r, 4),
        avg_win_r=round(avg_win_r, 4),
        avg_loss_r=round(avg_loss_r, 4),
        max_drawdown_pct=round(max_dd, 2),
        total_return_pct=round(total_return_pct, 2),
        final_equity=round(final_equity, 2),
        total_fees_usd=round(total_fees, 2),
    )

    session_stats: list[SessionStats] = []
    for sess in SESSION_ORDER:
        st = [t for t in trades if t.session == sess]
        s_total = len(st)
        s_wins = sum(1 for t in st if t.net_r > 0)
        s_losses = sum(1 for t in st if t.net_r < 0)
        s_net_r = sum(t.net_r for t in st)
        s_pnl = sum(t.pnl_usd for t in st)
        session_stats.append(
            SessionStats(
                session=sess,
                trades=s_total,
                wins=s_wins,
                losses=s_losses,
                win_rate=round((s_wins / s_total * 100.0) if s_total > 0 else 0.0, 2),
                net_r=round(s_net_r, 3),
                expectancy_r=round((s_net_r / s_total) if s_total > 0 else 0.0, 4),
                pnl_usd=round(s_pnl, 2),
            )
        )

    return metrics, session_stats


def _build_tf_tracker(
    tf: str,
    tf_df: pd.DataFrame | None,
    swing_length: int,
) -> dict[str, Any] | None:
    """Create a strictly causal state tracker for a higher or confirmation timeframe."""
    if tf_df is None or len(tf_df) == 0:
        return None
    tf_sec = TIMEFRAME_SECONDS.get(tf, 3600)
    smc = detect_smc(tf_df, swing_length=swing_length, fvg_mitigation_mode="full")

    bias_events: list[tuple[int, str]] = []
    shift_events: list[tuple[int, str]] = []
    for st in smc["structures"]:
        vis = int(st["confirmed_time"]) + tf_sec
        d = str(st["direction"])
        if st["kind"] in ("BOS", "CHoCH"):
            bias_events.append((vis, d))
        shift_events.append((vis, d))
    bias_events.sort(key=lambda x: x[0])
    shift_events.sort(key=lambda x: x[0])

    fvgs: list[dict[str, Any]] = []
    for f in smc["fvgs"]:
        fvgs.append(
            {
                "direction": str(f["direction"]),
                "top": float(f["top"]),
                "bottom": float(f["bottom"]),
                "visible_time": int(f["confirmed_time"]) + tf_sec,
                "invalidated_time": (
                    int(f["mitigated_time"]) + tf_sec if f["mitigated_time"] is not None else None
                ),
            }
        )

    return {
        "tf": tf,
        "bias_events": bias_events,
        "bias_ptr": 0,
        "current_bias": None,
        "shift_events": shift_events,
        "shift_ptr": 0,
        "last_shift_time": {"bullish": -1, "bearish": -1},
        "fvgs": fvgs,
        "last_fvg_tap_bar": {"bullish": -10_000, "bearish": -10_000},
    }


def _advance_tf_tracker(
    tracker: dict[str, Any],
    bar_idx: int,
    ts: int,
    ltf_close_time: int,
    h_t: float,
    l_t: float,
    check_fvgs: bool,
) -> None:
    b_ev = tracker["bias_events"]
    b_ptr = tracker["bias_ptr"]
    while b_ptr < len(b_ev) and b_ev[b_ptr][0] <= ltf_close_time:
        tracker["current_bias"] = b_ev[b_ptr][1]
        b_ptr += 1
    tracker["bias_ptr"] = b_ptr

    s_ev = tracker["shift_events"]
    s_ptr = tracker["shift_ptr"]
    while s_ptr < len(s_ev) and s_ev[s_ptr][0] <= ltf_close_time:
        tracker["last_shift_time"][s_ev[s_ptr][1]] = s_ev[s_ptr][0]
        s_ptr += 1
    tracker["shift_ptr"] = s_ptr

    if check_fvgs:
        for hf in tracker["fvgs"]:
            if hf["visible_time"] > ltf_close_time:
                continue
            if hf["invalidated_time"] is not None and ts >= hf["invalidated_time"]:
                continue
            if h_t >= hf["bottom"] and l_t <= hf["top"]:
                tracker["last_fvg_tap_bar"][hf["direction"]] = bar_idx


def get_btc_macro_status(
    btc_df: pd.DataFrame | None,
    btc_tf: str = "1d",
    ema_period: int = 20,
    now_sec: int | None = None,
) -> dict[str, Any]:
    """Return latest closed BTC macro trend status relative to EMA(ema_period)."""
    if btc_df is None or len(btc_df) < ema_period:
        return {"bias": None, "close": None, "ema": None, "tf": btc_tf, "ema_period": ema_period, "bar_time": None}
    tf_sec = TIMEFRAME_SECONDS.get(btc_tf, 86400)
    df = btc_df
    if now_sec is not None:
        df = btc_df[btc_df["time"] + tf_sec <= now_sec].reset_index(drop=True)
    if len(df) < ema_period:
        return {"bias": None, "close": None, "ema": None, "tf": btc_tf, "ema_period": ema_period, "bar_time": None}
    closes = df["close"].to_numpy(dtype=np.float64)
    ema = _compute_ema(closes, ema_period)
    last_close = float(closes[-1])
    last_ema = float(ema[-1])
    last_time = int(df["time"].iloc[-1])
    return {
        "bias": "bullish" if last_close > last_ema else "bearish",
        "close": round(last_close, 2),
        "ema": round(last_ema, 2),
        "tf": btc_tf,
        "ema_period": ema_period,
        "bar_time": last_time,
    }


def run_backtest(
    ltf_df: pd.DataFrame,
    htf_df: pd.DataFrame | None,
    config: StrategyConfig,
    extra_tfs: dict[str, pd.DataFrame] | None = None,
    _capture_pending: list[dict[str, Any]] | None = None,
    _ignore_open_for_signals: bool = False,
) -> BacktestResult:
    """Execute a strict bar-by-bar simulation with zero future-bar reads."""
    n = len(ltf_df)
    initial_equity = config.risk.initial_equity
    if n == 0:
        metrics, sess = _aggregate_metrics([], [], initial_equity)
        return BacktestResult(
            strategy_name=config.name,
            strategy_title=config.title,
            symbol=config.symbol,
            ltf=config.ltf,
            htf=config.htf,
            bars_tested=0,
            from_time=None,
            to_time=None,
            config=config,
            metrics=metrics,
            session_breakdown=sess,
            equity_curve=[],
            trades=[],
        )

    dp = config.detector_params
    smc = detect_smc(
        ltf_df,
        swing_length=dp.swing_length,
        merge_consecutive_fvg=dp.merge_consecutive_fvg,
        fvg_mitigation_mode=dp.fvg_mitigation_mode,
        ob_mitigation_mode=dp.ob_mitigation_mode,
        min_fvg_pct=dp.min_fvg_pct,
    )

    times = ltf_df["time"].to_numpy(dtype=np.int64)
    opens = ltf_df["open"].to_numpy(dtype=np.float64)
    highs = ltf_df["high"].to_numpy(dtype=np.float64)
    lows = ltf_df["low"].to_numpy(dtype=np.float64)
    closes = ltf_df["close"].to_numpy(dtype=np.float64)
    volumes = (
        ltf_df["volume"].to_numpy(dtype=np.float64)
        if "volume" in ltf_df.columns
        else np.zeros(n, dtype=np.float64)
    )
    sessions: list[str] = smc["sessions"]

    flt = config.filters
    disp_filter_on = flt.min_displacement_body_ratio > 0.0 or flt.min_displacement_atr_mult > 0.0
    atr14 = _compute_atr(highs, lows, closes, 14) if flt.min_displacement_atr_mult > 0.0 else None
    adx14 = _compute_adx(highs, lows, closes, 14) if flt.min_adx > 0.0 else None
    ema_fast = _compute_ema(closes, flt.ema_fast_period) if flt.require_ema_alignment else None
    ema_slow = _compute_ema(closes, flt.ema_slow_period) if flt.require_ema_alignment else None
    vol_ma20 = _compute_trailing_vol_mean(volumes, 20) if flt.min_sweep_vol_ratio > 0.0 else None

    ltf_sec = TIMEFRAME_SECONDS.get(config.ltf, 300)
    tf_lookup: dict[str, pd.DataFrame] = {}
    if extra_tfs:
        tf_lookup.update(extra_tfs)
    if htf_df is not None and len(htf_df) > 0 and config.htf not in tf_lookup:
        tf_lookup[config.htf] = htf_df

    # Multi-HTF trackers (e.g. ["1w", "1d", "4h"], fallback to [config.htf])
    htf_list = (
        list(config.htf_timeframes)
        if config.htf_timeframes
        else ([config.htf] if config.filters.use_htf_bias else [])
    )
    htf_trackers: list[dict[str, Any]] = []
    if config.filters.use_htf_bias:
        for tf in htf_list:
            df_tf = tf_lookup.get(tf)
            tr_obj = _build_tf_tracker(tf, df_tf, dp.htf_swing_length)
            if tr_obj is not None:
                htf_trackers.append(tr_obj)

    # Multi-LTF confirmation trackers (e.g. ["30m", "15m"] prior to 5m execution)
    ltf_confirm_trackers: list[dict[str, Any]] = []
    for tf in config.ltf_confirm_timeframes:
        df_tf = tf_lookup.get(tf)
        tr_obj = _build_tf_tracker(tf, df_tf, dp.swing_length)
        if tr_obj is not None:
            ltf_confirm_trackers.append(tr_obj)

    check_htf_fvgs = config.filters.htf_bias_mode in ("fvg_tap", "structure_or_fvg_tap")
    check_ltf_fvgs = config.filters.ltf_confirm_mode == "shift_or_zone"

    btc_macro_events: list[tuple[int, str]] = []
    btc_macro_ptr = 0
    btc_macro_bias: str | None = None
    if flt.require_btc_macro_filter:
        btc_df = tf_lookup.get("BTC_MACRO")
        if btc_df is None and config.symbol == "BTC/USDT:USDT":
            btc_df = tf_lookup.get(flt.btc_macro_tf)
        btc_macro_events = _build_btc_macro_events(btc_df, flt.btc_macro_tf, flt.btc_macro_ema_period)

    def _sl_pct_ok(entry_p: float, risk_u: float) -> bool:
        if entry_p <= 0 or risk_u <= 0:
            return False
        pct = risk_u / entry_p
        if config.risk.min_sl_pct > 0 and pct < config.risk.min_sl_pct:
            return False
        if config.risk.max_sl_pct > 0 and pct > config.risk.max_sl_pct:
            return False
        return True

    def _displacement_ok(disp_idx: int) -> bool:
        if disp_idx < 0 or disp_idx >= n:
            return False
        rng = float(highs[disp_idx] - lows[disp_idx])
        body = abs(float(closes[disp_idx] - opens[disp_idx]))
        if flt.min_displacement_body_ratio > 0.0:
            if rng <= 0.0 or (body / rng) < flt.min_displacement_body_ratio:
                return False
        if flt.min_displacement_atr_mult > 0.0:
            if atr14 is None or disp_idx < 15 or atr14[disp_idx - 1] <= 0.0:
                return False
            if body < flt.min_displacement_atr_mult * float(atr14[disp_idx - 1]):
                return False
        return True

    sw_ptr = 0
    last_sw_high: float | None = None
    last_sw_low: float | None = None

    def _pd_zone_ok(sig_dir_str: str, px: float) -> bool:
        if not (flt.require_premium_discount or flt.require_ote):
            return True
        if last_sw_high is None or last_sw_low is None or last_sw_high <= last_sw_low:
            return False
        rng = last_sw_high - last_sw_low
        if flt.require_ote:
            if sig_dir_str == "bullish":
                return (last_sw_low + 0.21 * rng) <= px <= (last_sw_low + 0.38 * rng)
            return (last_sw_high - 0.38 * rng) <= px <= (last_sw_high - 0.21 * rng)
        eq = (last_sw_high + last_sw_low) / 2.0
        return px <= eq if sig_dir_str == "bullish" else px >= eq

    # Pre-index confirmed SMC events (only read when confirmed_index <= t)
    swings: list[dict[str, Any]] = smc["swings"]
    sweeps: list[dict[str, Any]] = smc["liquidity_sweeps"]
    crt_sweeps: list[dict[str, Any]] = smc.get("crt_sweeps", [])
    structures: list[dict[str, Any]] = smc["structures"]
    fvgs: list[dict[str, Any]] = smc["fvgs"]
    order_blocks: list[dict[str, Any]] = smc["order_blocks"]

    equity = initial_equity
    peak_equity = initial_equity
    trades: list[TradeRecord] = []
    equity_curve: list[EquityPoint] = []
    used_zone_ids: set[str] = set()
    pending: _PendingOrder | None = None
    open_pos: _OpenPosition | None = None
    trade_seq = 1

    entry_fee_rate = config.execution.entry_fee_bps / 10_000.0
    allowed_directions: list[Literal["bullish", "bearish"]]
    if config.direction == "long":
        allowed_directions = ["bullish"]
    elif config.direction == "short":
        allowed_directions = ["bearish"]
    else:
        allowed_directions = ["bullish", "bearish"]

    for t in range(n):
        ts = int(times[t])
        o_t = float(opens[t])
        h_t = float(highs[t])
        l_t = float(lows[t])
        c_t = float(closes[t])

        # Advance all causal HTF and LTF-confirm trackers (only bars closed by ltf_close_time)
        ltf_close_time = ts + ltf_sec
        for tr_obj in htf_trackers:
            _advance_tf_tracker(tr_obj, t, ts, ltf_close_time, h_t, l_t, check_htf_fvgs)
        for tr_obj in ltf_confirm_trackers:
            _advance_tf_tracker(tr_obj, t, ts, ltf_close_time, h_t, l_t, check_ltf_fvgs)
        if flt.require_btc_macro_filter:
            while btc_macro_ptr < len(btc_macro_events) and btc_macro_events[btc_macro_ptr][0] <= ltf_close_time:
                btc_macro_bias = btc_macro_events[btc_macro_ptr][1]
                btc_macro_ptr += 1
        while sw_ptr < len(swings) and swings[sw_ptr]["confirmed_index"] <= t:
            if swings[sw_ptr]["kind"] == "high":
                last_sw_high = float(swings[sw_ptr]["price"])
            else:
                last_sw_low = float(swings[sw_ptr]["price"])
            sw_ptr += 1

        # 1. Manage open position (conservative intrabar: check SL before TP)
        if open_pos is not None:
            exit_reason: Literal["TP", "SL", "TIMEOUT", "END_OF_DATA"] | None = None
            raw_exit = c_t
            exit_fee_rate = config.execution.exit_fee_bps / 10_000.0

            if open_pos.direction == "long":
                if l_t <= open_pos.sl_price:
                    exit_reason = "SL"
                    raw_exit = min(open_pos.sl_price, o_t) if o_t < open_pos.sl_price else open_pos.sl_price
                else:
                    if config.risk.partial_tp_r > 0.0 and not open_pos.partial_taken:
                        p_px = open_pos.entry_price + config.risk.partial_tp_r * open_pos.risk_per_unit
                        if h_t >= p_px:
                            close_qty = open_pos.qty * config.risk.partial_tp_pct
                            open_pos.partial_gross_pnl += (p_px - open_pos.entry_price) * close_qty
                            open_pos.partial_fees_usd += abs(p_px * close_qty) * exit_fee_rate
                            open_pos.qty -= close_qty
                            open_pos.partial_taken = True
                    if h_t >= open_pos.tp_price:
                        exit_reason = "TP"
                        raw_exit = open_pos.tp_price
            else:
                if h_t >= open_pos.sl_price:
                    exit_reason = "SL"
                    raw_exit = max(open_pos.sl_price, o_t) if o_t > open_pos.sl_price else open_pos.sl_price
                else:
                    if config.risk.partial_tp_r > 0.0 and not open_pos.partial_taken:
                        p_px = open_pos.entry_price - config.risk.partial_tp_r * open_pos.risk_per_unit
                        if l_t <= p_px:
                            close_qty = open_pos.qty * config.risk.partial_tp_pct
                            open_pos.partial_gross_pnl += (open_pos.entry_price - p_px) * close_qty
                            open_pos.partial_fees_usd += abs(p_px * close_qty) * exit_fee_rate
                            open_pos.qty -= close_qty
                            open_pos.partial_taken = True
                    if l_t <= open_pos.tp_price:
                        exit_reason = "TP"
                        raw_exit = open_pos.tp_price

            if exit_reason is None and (t - open_pos.entry_index) >= config.risk.max_bars_in_trade:
                exit_reason = "TIMEOUT"
                raw_exit = c_t

            if exit_reason is not None:
                rec, equity = _close_position(open_pos, t, ts, raw_exit, exit_reason, config, equity)
                trades.append(rec)
                open_pos = None
            elif open_pos.risk_per_unit > 0.0:
                # Causal end-of-bar stop tightening (applies strictly from bar t+1 onward)
                if open_pos.direction == "long":
                    open_pos.peak_favorable_price = max(open_pos.peak_favorable_price, h_t)
                    peak_r = (open_pos.peak_favorable_price - open_pos.entry_price) / open_pos.risk_per_unit
                    if (config.risk.breakeven_trigger_r > 0.0 and peak_r >= config.risk.breakeven_trigger_r) or (
                        open_pos.partial_taken and config.risk.partial_move_sl_to_be
                    ):
                        be_sl = open_pos.entry_price + config.risk.breakeven_offset_r * open_pos.risk_per_unit
                        open_pos.sl_price = max(open_pos.sl_price, be_sl)
                    if config.risk.trail_activation_r > 0.0 and peak_r >= config.risk.trail_activation_r:
                        if config.risk.trail_use_swings:
                            for sw in reversed(swings):
                                if sw["confirmed_index"] > t:
                                    continue
                                if sw["formed_index"] < open_pos.entry_index:
                                    break
                                if sw["kind"] == "low":
                                    cand_sl = float(sw["price"]) * (1.0 - config.risk.sl_buffer_pct)
                                    open_pos.sl_price = max(open_pos.sl_price, cand_sl)
                                    break
                        else:
                            cand_sl = open_pos.peak_favorable_price - config.risk.trail_distance_r * open_pos.risk_per_unit
                            open_pos.sl_price = max(open_pos.sl_price, cand_sl)
                else:
                    open_pos.peak_favorable_price = min(open_pos.peak_favorable_price, l_t)
                    peak_r = (open_pos.entry_price - open_pos.peak_favorable_price) / open_pos.risk_per_unit
                    if (config.risk.breakeven_trigger_r > 0.0 and peak_r >= config.risk.breakeven_trigger_r) or (
                        open_pos.partial_taken and config.risk.partial_move_sl_to_be
                    ):
                        be_sl = open_pos.entry_price - config.risk.breakeven_offset_r * open_pos.risk_per_unit
                        open_pos.sl_price = min(open_pos.sl_price, be_sl)
                    if config.risk.trail_activation_r > 0.0 and peak_r >= config.risk.trail_activation_r:
                        if config.risk.trail_use_swings:
                            for sw in reversed(swings):
                                if sw["confirmed_index"] > t:
                                    continue
                                if sw["formed_index"] < open_pos.entry_index:
                                    break
                                if sw["kind"] == "high":
                                    cand_sl = float(sw["price"]) * (1.0 + config.risk.sl_buffer_pct)
                                    open_pos.sl_price = min(open_pos.sl_price, cand_sl)
                                    break
                        else:
                            cand_sl = open_pos.peak_favorable_price + config.risk.trail_distance_r * open_pos.risk_per_unit
                            open_pos.sl_price = min(open_pos.sl_price, cand_sl)

        # 2. Manage pending limit entry order
        if pending is not None and open_pos is None:
            if t > pending.expire_index:
                pending = None
            else:
                filled = False
                fill_price = pending.entry_price
                if pending.direction == "long":
                    if l_t <= pending.entry_price:
                        filled = True
                        fill_price = min(o_t, pending.entry_price)
                else:
                    if h_t >= pending.entry_price:
                        filled = True
                        fill_price = max(o_t, pending.entry_price)

                if filled:
                    risk_per_unit = abs(fill_price - pending.sl_price)
                    risk_usd = _compute_risk_usd(equity, config)
                    if risk_per_unit <= 0 or risk_usd <= 0.0:
                        pending = None
                    else:
                        qty = risk_usd / risk_per_unit
                        entry_fee_usd = abs(fill_price * qty) * entry_fee_rate
                        open_pos = _OpenPosition(
                            id=trade_seq,
                            direction=pending.direction,
                            signal_index=pending.signal_index,
                            signal_time=pending.signal_time,
                            entry_index=t,
                            entry_time=ts,
                            session=pending.session,
                            htf_bias=pending.htf_bias,
                            zone_id=pending.zone_id,
                            zone_type=pending.zone_type,
                            zone_top=pending.zone_top,
                            zone_bottom=pending.zone_bottom,
                            entry_price=fill_price,
                            sl_price=pending.sl_price,
                            tp_price=pending.tp_price,
                            risk_per_unit=risk_per_unit,
                            qty=qty,
                            risk_usd=risk_usd,
                            entry_fee_usd=entry_fee_usd,
                            confirmation_kind=pending.confirmation_kind,
                            sweep_side=pending.sweep_side,
                            sd_anchor_0=pending.sd_anchor_0,
                            sd_anchor_1=pending.sd_anchor_1,
                            sd_level=pending.sd_level,
                            entry_reason=pending.entry_reason,
                            sl_reason=pending.sl_reason,
                            tp_reason=pending.tp_reason,
                            entry_label=pending.entry_label,
                            sl_anchor_label=pending.sl_anchor_label,
                            tp_label=pending.tp_label,
                            sweep_index=pending.sweep_index,
                            sweep_price=pending.sweep_price,
                            peak_favorable_price=fill_price,
                        )
                        trade_seq += 1
                        pending = None

                        # Conservative same-bar SL check on fill candle
                        sl_hit_fill = (
                            (open_pos.direction == "long" and l_t <= open_pos.sl_price)
                            or (open_pos.direction == "short" and h_t >= open_pos.sl_price)
                        )
                        if sl_hit_fill:
                            rec, equity = _close_position(
                                open_pos, t, ts, open_pos.sl_price, "SL", config, equity
                            )
                            trades.append(rec)
                            open_pos = None

        # 3. Record equity curve point
        peak_equity = max(peak_equity, equity)
        dd_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        equity_curve.append(
            EquityPoint(time=ts, index=t, equity=round(equity, 2), drawdown_pct=round(dd_pct, 2))
        )

        # 4. Evaluate new entry signals on bar t close
        if open_pos is not None or pending is not None or equity <= 0.0:
            continue
        if sessions[t] not in config.filters.killzones:
            continue
        if adx14 is not None and float(adx14[t]) < flt.min_adx:
            continue

        for sig_dir in allowed_directions:
            if flt.require_btc_macro_filter and btc_macro_bias != sig_dir:
                continue
            if ema_fast is not None and ema_slow is not None:
                if t < flt.ema_slow_period:
                    continue
                if sig_dir == "bullish" and float(ema_fast[t]) <= float(ema_slow[t]):
                    continue
                if sig_dir == "bearish" and float(ema_fast[t]) >= float(ema_slow[t]):
                    continue
            aligned_htf_tfs: list[str] = []
            if config.filters.use_htf_bias and htf_trackers:
                mode = config.filters.htf_bias_mode
                for tr_obj in htf_trackers:
                    struct_ok = tr_obj["current_bias"] == sig_dir
                    fvg_tap_ok = (t - tr_obj["last_fvg_tap_bar"][sig_dir]) <= config.filters.htf_fvg_tap_lookback_bars
                    if mode == "structure":
                        ok = struct_ok
                    elif mode == "fvg_tap":
                        ok = fvg_tap_ok
                    else:
                        ok = struct_ok or fvg_tap_ok
                    if ok:
                        aligned_htf_tfs.append(tr_obj["tf"])
                req_htf = config.filters.htf_min_aligned if config.filters.htf_min_aligned > 0 else len(htf_trackers)
                if len(aligned_htf_tfs) < req_htf:
                    continue

            aligned_ltf_tfs: list[str] = []
            if ltf_confirm_trackers:
                lmode = config.filters.ltf_confirm_mode
                lb_sec = config.filters.ltf_confirm_lookback_bars * ltf_sec
                for tr_obj in ltf_confirm_trackers:
                    struct_ok = tr_obj["current_bias"] == sig_dir
                    last_sh = tr_obj["last_shift_time"][sig_dir]
                    shift_ok = last_sh >= 0 and (ltf_close_time - last_sh) <= lb_sec
                    zone_ok = (t - tr_obj["last_fvg_tap_bar"][sig_dir]) <= config.filters.ltf_confirm_lookback_bars
                    if lmode == "structure":
                        ok = struct_ok
                    elif lmode == "recent_shift":
                        ok = shift_ok
                    else:
                        ok = struct_ok or shift_ok or zone_ok
                    if ok:
                        aligned_ltf_tfs.append(tr_obj["tf"])
                req_ltf = config.filters.ltf_min_aligned if config.filters.ltf_min_aligned > 0 else len(ltf_confirm_trackers)
                if len(aligned_ltf_tfs) < req_ltf:
                    continue

            if aligned_htf_tfs or aligned_ltf_tfs:
                htf_part = "+".join(aligned_htf_tfs) if aligned_htf_tfs else "none"
                ltf_part = f"|{'+'.join(aligned_ltf_tfs)}" if aligned_ltf_tfs else ""
                bias_label: str | None = f"{htf_part}{ltf_part}:{sig_dir}"
            else:
                bias_label = None

            # Recent liquidity sweep (swing, single-candle CRT, or any)
            matched_sweep: dict[str, Any] | None = None
            sweep_min_idx = t - config.filters.sweep_lookback_bars
            sweep_candidates: list[dict[str, Any]] = []
            if config.filters.sweep_type in ("swing", "any"):
                for sw in reversed(sweeps):
                    if sw["confirmed_index"] > t:
                        continue
                    if sw["confirmed_index"] < sweep_min_idx:
                        break
                    if sw["direction"] == sig_dir:
                        sweep_candidates.append(sw)
                        break
            if config.filters.sweep_type in ("crt", "any"):
                for cs in reversed(crt_sweeps):
                    if cs["confirmed_index"] > t:
                        continue
                    if cs["confirmed_index"] < sweep_min_idx:
                        break
                    if cs["direction"] == sig_dir:
                        sweep_candidates.append(cs)
                        break
            if sweep_candidates:
                sweep_candidates.sort(key=lambda s: s["confirmed_index"], reverse=True)
                matched_sweep = sweep_candidates[0]

            if config.filters.require_liquidity_sweep and matched_sweep is None:
                continue
            if vol_ma20 is not None and matched_sweep is not None:
                sw_vol_i = int(matched_sweep["formed_index"])
                if vol_ma20[sw_vol_i] <= 0.0 or volumes[sw_vol_i] < flt.min_sweep_vol_ratio * vol_ma20[sw_vol_i]:
                    continue

            # Branch A: market_on_confirm (enter at bar t close on confirmation bar)
            if config.entry.entry_mode == "market_on_confirm":
                conf_min_idx = max(
                    t - config.filters.confirmation_lookback_bars,
                    matched_sweep["confirmed_index"] if matched_sweep is not None else 0,
                )
                matched_conf: dict[str, Any] | None = None
                for st in reversed(structures):
                    if st["confirmed_index"] > t:
                        continue
                    if st["confirmed_index"] < t:
                        break
                    if (
                        st["confirmed_index"] >= conf_min_idx
                        and st["direction"] == sig_dir
                        and st["kind"] in config.filters.confirmation_types
                    ):
                        matched_conf = st
                        break

                if matched_conf is None:
                    continue
                if disp_filter_on and not _displacement_ok(t):
                    continue

                sig_key = f"mkt_{matched_conf['id']}"
                if sig_key in used_zone_ids:
                    continue

                # Check optional LTF FVG/OB tap before/during confirmation
                tapped_zone: tuple[Literal["FVG", "OB"], dict[str, Any]] | None = None
                zone_min_formed = t - config.filters.ltf_zone_tap_lookback_bars
                tap_check_start = (
                    max(0, matched_sweep["confirmed_index"] - 2)
                    if matched_sweep is not None
                    else max(0, t - config.filters.confirmation_lookback_bars)
                )

                zone_pools: list[tuple[Literal["FVG", "OB"], list[dict[str, Any]]]] = []
                if "FVG" in config.entry.array_types:
                    zone_pools.append(("FVG", fvgs))
                if "OB" in config.entry.array_types:
                    zone_pools.append(("OB", order_blocks))

                for zt, pool in zone_pools:
                    for z in reversed(pool):
                        if z["confirmed_index"] >= t:
                            continue
                        if z["formed_index"] < zone_min_formed:
                            break
                        if z["direction"] != sig_dir:
                            continue
                        if zt == "FVG" and z.get("superseded_index") is not None and z["superseded_index"] < t:
                            continue
                        w_start = max(int(z["confirmed_index"]), tap_check_start)
                        if w_start > t:
                            continue
                        touched = False
                        for k in range(w_start, t + 1):
                            if sig_dir == "bearish" and float(highs[k]) >= float(z["bottom"]) and float(lows[k]) <= float(z["top"]):
                                touched = True
                                break
                            if sig_dir == "bullish" and float(lows[k]) <= float(z["top"]) and float(highs[k]) >= float(z["bottom"]):
                                touched = True
                                break
                        if touched:
                            if tapped_zone is None or int(z["confirmed_index"]) > int(tapped_zone[1]["confirmed_index"]):
                                tapped_zone = (zt, z)
                            break

                if config.filters.require_ltf_zone_tap and tapped_zone is None:
                    continue

                slip = config.execution.slippage_bps / 10_000.0
                trade_dir: Literal["long", "short"] = "long" if sig_dir == "bullish" else "short"
                s_idx = (
                    int(matched_sweep["formed_index"])
                    if matched_sweep is not None
                    else max(0, t - config.filters.confirmation_lookback_bars)
                )

                sd_a0: float | None = None
                sd_a1: float | None = None
                sd_lvl: float | None = None
                if trade_dir == "long":
                    entry_price = c_t * (1.0 + slip)
                    sl_anchor = float(np.min(lows[s_idx : t + 1]))
                    if tapped_zone is not None:
                        sl_anchor = min(sl_anchor, float(tapped_zone[1]["bottom"]))
                    sl_price = sl_anchor * (1.0 - config.risk.sl_buffer_pct)
                    risk_per_unit = entry_price - sl_price
                    if not _sl_pct_ok(entry_price, risk_per_unit):
                        continue
                    if config.risk.tp_mode == "opposing_liquidity":
                        tp_price = _compute_opposing_tp(
                            "long",
                            entry_price,
                            risk_per_unit,
                            t,
                            swings,
                            config.risk.opposing_liquidity_min_rr,
                            config.risk.rr_ratio,
                        )
                    elif config.risk.tp_mode == "sd_projection":
                        tp_price, sd_a0, sd_a1 = _compute_sd_tp(
                            "long",
                            entry_price,
                            risk_per_unit,
                            t,
                            highs,
                            lows,
                            swings,
                            config.risk.sd_level,
                            config.risk.sd_lookback_bars,
                            config.risk.sd_min_rr,
                            config.risk.rr_ratio,
                        )
                        sd_lvl = config.risk.sd_level if sd_a0 is not None else None
                    else:
                        tp_price = entry_price + risk_per_unit * config.risk.rr_ratio
                else:
                    entry_price = c_t * (1.0 - slip)
                    sl_anchor = float(np.max(highs[s_idx : t + 1]))
                    if tapped_zone is not None:
                        sl_anchor = max(sl_anchor, float(tapped_zone[1]["top"]))
                    sl_price = sl_anchor * (1.0 + config.risk.sl_buffer_pct)
                    risk_per_unit = sl_price - entry_price
                    if not _sl_pct_ok(entry_price, risk_per_unit):
                        continue
                    if config.risk.tp_mode == "opposing_liquidity":
                        tp_price = _compute_opposing_tp(
                            "short",
                            entry_price,
                            risk_per_unit,
                            t,
                            swings,
                            config.risk.opposing_liquidity_min_rr,
                            config.risk.rr_ratio,
                        )
                    elif config.risk.tp_mode == "sd_projection":
                        tp_price, sd_a0, sd_a1 = _compute_sd_tp(
                            "short",
                            entry_price,
                            risk_per_unit,
                            t,
                            highs,
                            lows,
                            swings,
                            config.risk.sd_level,
                            config.risk.sd_lookback_bars,
                            config.risk.sd_min_rr,
                            config.risk.rr_ratio,
                        )
                        sd_lvl = config.risk.sd_level if sd_a0 is not None else None
                    else:
                        tp_price = entry_price - risk_per_unit * config.risk.rr_ratio

                if not _pd_zone_ok(sig_dir, entry_price):
                    continue
                risk_usd = _compute_risk_usd(equity, config)
                if risk_usd <= 0.0:
                    continue
                used_zone_ids.add(sig_key)
                qty = risk_usd / risk_per_unit
                entry_fee_usd = abs(entry_price * qty) * entry_fee_rate
                z_type_out: Literal["FVG", "OB", "CRT"] = tapped_zone[0] if tapped_zone is not None else "CRT"
                z_id_out = str(tapped_zone[1]["id"]) if tapped_zone is not None else (
                    str(matched_sweep["id"]) if matched_sweep is not None else sig_key
                )
                z_top_out = float(tapped_zone[1]["top"]) if tapped_zone is not None else float(highs[s_idx])
                z_bot_out = float(tapped_zone[1]["bottom"]) if tapped_zone is not None else float(lows[s_idx])

                buf_pct = config.risk.sl_buffer_pct * 100.0
                sw_idx = int(matched_sweep["formed_index"]) if matched_sweep is not None else None
                sw_px = (
                    float(lows[sw_idx] if trade_dir == "long" else highs[sw_idx])
                    if sw_idx is not None
                    else None
                )
                zone_edge_px = z_bot_out if trade_dir == "long" else z_top_out
                if trade_dir == "long":
                    if tapped_zone is not None and abs(sl_anchor - z_bot_out) <= 1e-9:
                        sl_anchor_label = f"{z_type_out} Low -{buf_pct:.2f}%"
                        sl_reason = f"Below {z_type_out} bottom ({_fmt_p(sl_anchor)}) - {buf_pct:.2f}% buffer"
                    else:
                        sl_anchor_label = f"Sweep Low -{buf_pct:.2f}%"
                        sl_reason = f"Below swept low ({_fmt_p(sl_anchor)}) - {buf_pct:.2f}% buffer"
                        if tapped_zone is not None:
                            sl_reason += f" (wider than {z_type_out} low {_fmt_p(zone_edge_px)})"
                else:
                    if tapped_zone is not None and abs(sl_anchor - z_top_out) <= 1e-9:
                        sl_anchor_label = f"{z_type_out} High +{buf_pct:.2f}%"
                        sl_reason = f"Above {z_type_out} top ({_fmt_p(sl_anchor)}) + {buf_pct:.2f}% buffer"
                    else:
                        sl_anchor_label = f"Sweep High +{buf_pct:.2f}%"
                        sl_reason = f"Above swept high ({_fmt_p(sl_anchor)}) + {buf_pct:.2f}% buffer"
                        if tapped_zone is not None:
                            sl_reason += f" (wider than {z_type_out} high {_fmt_p(zone_edge_px)})"

                entry_parts: list[str] = []
                if bias_label:
                    entry_parts.append(f"HTF {bias_label}")
                if matched_sweep is not None:
                    entry_parts.append(f"{matched_sweep['side']} sweep @ {_fmt_p(float(matched_sweep['level']))}")
                entry_parts.append(f"{matched_conf['kind']} confirm")
                if tapped_zone is not None:
                    entry_parts.append(f"Market close after {z_type_out} tap ({_fmt_p(z_bot_out)}-{_fmt_p(z_top_out)})")
                    entry_label = f"{matched_conf['kind']} MKT ({z_type_out})"
                else:
                    entry_parts.append("Market close on confirm")
                    entry_label = f"{matched_conf['kind']} MKT"
                entry_reason = " -> ".join(entry_parts)
                tp_label, tp_reason = _build_tp_reason(
                    config.risk.tp_mode,
                    tp_price,
                    entry_price,
                    risk_per_unit,
                    config.risk.rr_ratio,
                    sd_lvl,
                    sd_a0,
                    sd_a1,
                )

                open_pos = _OpenPosition(
                    id=trade_seq,
                    direction=trade_dir,
                    signal_index=t,
                    signal_time=ts,
                    entry_index=t,
                    entry_time=ts,
                    session=sessions[t],
                    htf_bias=bias_label,
                    zone_id=z_id_out,
                    zone_type=z_type_out,
                    zone_top=z_top_out,
                    zone_bottom=z_bot_out,
                    entry_price=entry_price,
                    sl_price=sl_price,
                    tp_price=tp_price,
                    risk_per_unit=risk_per_unit,
                    qty=qty,
                    risk_usd=risk_usd,
                    entry_fee_usd=entry_fee_usd,
                    confirmation_kind=matched_conf["kind"],
                    sweep_side=matched_sweep["side"] if matched_sweep is not None else None,
                    sd_anchor_0=sd_a0,
                    sd_anchor_1=sd_a1,
                    sd_level=sd_lvl,
                    entry_reason=entry_reason,
                    sl_reason=sl_reason,
                    tp_reason=tp_reason,
                    entry_label=entry_label,
                    sl_anchor_label=sl_anchor_label,
                    tp_label=tp_label,
                    sweep_index=sw_idx,
                    sweep_price=sw_px,
                    peak_favorable_price=entry_price,
                )
                trade_seq += 1
                break

            # Branch B: limit_retrace (existing default behavior)
            # Recent structure confirmation (BOS / CHoCH / CISD)
            conf_min_idx = t - config.filters.confirmation_lookback_bars
            if matched_sweep is not None:
                conf_min_idx = max(conf_min_idx, matched_sweep["confirmed_index"])

            matched_conf = None
            for st in reversed(structures):
                if st["confirmed_index"] > t:
                    continue
                if st["confirmed_index"] < conf_min_idx:
                    break
                if st["direction"] == sig_dir and st["kind"] in config.filters.confirmation_types:
                    matched_conf = st
                    break

            if matched_conf is None:
                continue

            # Find freshest unmitigated (as of bar t) entry array (FVG / OB)
            zone_min_formed = (
                matched_sweep["formed_index"] if matched_sweep is not None else t - config.filters.confirmation_lookback_bars
            )
            best_zone: tuple[Literal["FVG", "OB"], dict[str, Any]] | None = None

            candidates: list[tuple[Literal["FVG", "OB"], dict[str, Any]]] = []
            if "FVG" in config.entry.array_types:
                for f in reversed(fvgs):
                    if f["confirmed_index"] > t:
                        continue
                    if f["formed_index"] < zone_min_formed:
                        break
                    if f["direction"] != sig_dir:
                        continue
                    if f["id"] in used_zone_ids:
                        continue
                    # Causal check: must not be mitigated or superseded as of bar t
                    if f["mitigated_index"] is not None and f["mitigated_index"] <= t:
                        continue
                    if f["superseded_index"] is not None and f["superseded_index"] <= t:
                        continue
                    if disp_filter_on and not _displacement_ok(int(f["formed_index"])):
                        continue
                    candidates.append(("FVG", f))

            if "OB" in config.entry.array_types:
                for o in reversed(order_blocks):
                    if o["confirmed_index"] > t:
                        continue
                    if o["formed_index"] < zone_min_formed:
                        break
                    if o["direction"] != sig_dir:
                        continue
                    if o["id"] in used_zone_ids:
                        continue
                    if o["mitigated_index"] is not None and o["mitigated_index"] <= t:
                        continue
                    if disp_filter_on and not _displacement_ok(int(matched_conf["confirmed_index"])):
                        continue
                    candidates.append(("OB", o))

            if not candidates:
                continue

            # Prefer most recently confirmed zone
            candidates.sort(key=lambda item: (item[1]["confirmed_index"], item[1]["formed_index"]), reverse=True)
            best_zone = candidates[0]
            zone_type, z = best_zone
            z_top = float(z["top"])
            z_bottom = float(z["bottom"])
            z_ce = (z_top + z_bottom) / 2.0

            sd_a0_l: float | None = None
            sd_a1_l: float | None = None
            sd_lvl_l: float | None = None
            trade_dir = "long" if sig_dir == "bullish" else "short"
            if trade_dir == "long":
                entry_price = z_top if config.entry.entry_level == "edge" else z_ce
                # Must be waiting for retrace (close at or above entry)
                if c_t < entry_price:
                    continue
                sl_anchor = z_bottom
                if config.risk.sl_mode == "swing_or_zone" and matched_sweep is not None:
                    sweep_low = float(lows[matched_sweep["formed_index"]])
                    sl_anchor = min(sl_anchor, sweep_low)
                sl_price = sl_anchor * (1.0 - config.risk.sl_buffer_pct)
                risk_per_unit = entry_price - sl_price
                if not _sl_pct_ok(entry_price, risk_per_unit):
                    continue
                if config.risk.tp_mode == "opposing_liquidity":
                    tp_price = _compute_opposing_tp(
                        "long",
                        entry_price,
                        risk_per_unit,
                        t,
                        swings,
                        config.risk.opposing_liquidity_min_rr,
                        config.risk.rr_ratio,
                    )
                elif config.risk.tp_mode == "sd_projection":
                    tp_price, sd_a0_l, sd_a1_l = _compute_sd_tp(
                        "long",
                        entry_price,
                        risk_per_unit,
                        t,
                        highs,
                        lows,
                        swings,
                        config.risk.sd_level,
                        config.risk.sd_lookback_bars,
                        config.risk.sd_min_rr,
                        config.risk.rr_ratio,
                    )
                    sd_lvl_l = config.risk.sd_level if sd_a0_l is not None else None
                else:
                    tp_price = entry_price + risk_per_unit * config.risk.rr_ratio
            else:
                entry_price = z_bottom if config.entry.entry_level == "edge" else z_ce
                if c_t > entry_price:
                    continue
                sl_anchor = z_top
                if config.risk.sl_mode == "swing_or_zone" and matched_sweep is not None:
                    sweep_high = float(highs[matched_sweep["formed_index"]])
                    sl_anchor = max(sl_anchor, sweep_high)
                sl_price = sl_anchor * (1.0 + config.risk.sl_buffer_pct)
                risk_per_unit = sl_price - entry_price
                if not _sl_pct_ok(entry_price, risk_per_unit):
                    continue
                if config.risk.tp_mode == "opposing_liquidity":
                    tp_price = _compute_opposing_tp(
                        "short",
                        entry_price,
                        risk_per_unit,
                        t,
                        swings,
                        config.risk.opposing_liquidity_min_rr,
                        config.risk.rr_ratio,
                    )
                elif config.risk.tp_mode == "sd_projection":
                    tp_price, sd_a0_l, sd_a1_l = _compute_sd_tp(
                        "short",
                        entry_price,
                        risk_per_unit,
                        t,
                        highs,
                        lows,
                        swings,
                        config.risk.sd_level,
                        config.risk.sd_lookback_bars,
                        config.risk.sd_min_rr,
                        config.risk.rr_ratio,
                    )
                    sd_lvl_l = config.risk.sd_level if sd_a0_l is not None else None
                else:
                    tp_price = entry_price - risk_per_unit * config.risk.rr_ratio

            if not _pd_zone_ok(sig_dir, entry_price):
                continue

            buf_pct_l = config.risk.sl_buffer_pct * 100.0
            sw_idx_l = int(matched_sweep["formed_index"]) if matched_sweep is not None else None
            sw_px_l = (
                float(lows[sw_idx_l] if trade_dir == "long" else highs[sw_idx_l])
                if sw_idx_l is not None
                else None
            )
            lvl_txt = "50% CE" if config.entry.entry_level == "ce" else "edge"
            entry_label_l = f"{zone_type} {lvl_txt}"
            entry_parts_l: list[str] = []
            if bias_label:
                entry_parts_l.append(f"HTF {bias_label}")
            if matched_sweep is not None:
                entry_parts_l.append(f"{matched_sweep['side']} sweep @ {_fmt_p(float(matched_sweep['level']))}")
            entry_parts_l.append(f"{matched_conf['kind']} confirm")
            entry_parts_l.append(f"Limit fill at {lvl_txt} of {zone_type} ({_fmt_p(z_bottom)}-{_fmt_p(z_top)})")
            entry_reason_l = " -> ".join(entry_parts_l)

            if trade_dir == "long":
                used_sweep_sl = config.risk.sl_mode == "swing_or_zone" and matched_sweep is not None and sw_px_l is not None and sw_px_l < z_bottom
                if used_sweep_sl:
                    sl_anchor_label_l = f"Sweep Low -{buf_pct_l:.2f}%"
                    sl_reason_l = f"Below swept low ({_fmt_p(sl_anchor)}) - {buf_pct_l:.2f}% buffer (wider than {zone_type} low {_fmt_p(z_bottom)})"
                else:
                    sl_anchor_label_l = f"{zone_type} Low -{buf_pct_l:.2f}%"
                    sl_reason_l = f"Below {zone_type} bottom ({_fmt_p(sl_anchor)}) - {buf_pct_l:.2f}% buffer"
            else:
                used_sweep_sl = config.risk.sl_mode == "swing_or_zone" and matched_sweep is not None and sw_px_l is not None and sw_px_l > z_top
                if used_sweep_sl:
                    sl_anchor_label_l = f"Sweep High +{buf_pct_l:.2f}%"
                    sl_reason_l = f"Above swept high ({_fmt_p(sl_anchor)}) + {buf_pct_l:.2f}% buffer (wider than {zone_type} high {_fmt_p(z_top)})"
                else:
                    sl_anchor_label_l = f"{zone_type} High +{buf_pct_l:.2f}%"
                    sl_reason_l = f"Above {zone_type} top ({_fmt_p(sl_anchor)}) + {buf_pct_l:.2f}% buffer"

            tp_label_l, tp_reason_l = _build_tp_reason(
                config.risk.tp_mode,
                tp_price,
                entry_price,
                risk_per_unit,
                config.risk.rr_ratio,
                sd_lvl_l,
                sd_a0_l,
                sd_a1_l,
            )

            used_zone_ids.add(z["id"])
            pending = _PendingOrder(
                direction=trade_dir,
                signal_index=t,
                signal_time=ts,
                expire_index=t + config.entry.max_wait_bars,
                session=sessions[t],
                htf_bias=bias_label,
                zone_id=z["id"],
                zone_type=zone_type,
                zone_top=z_top,
                zone_bottom=z_bottom,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                confirmation_kind=matched_conf["kind"],
                sweep_side=matched_sweep["side"] if matched_sweep is not None else None,
                sd_anchor_0=sd_a0_l,
                sd_anchor_1=sd_a1_l,
                sd_level=sd_lvl_l,
                entry_reason=entry_reason_l,
                sl_reason=sl_reason_l,
                tp_reason=tp_reason_l,
                entry_label=entry_label_l,
                sl_anchor_label=sl_anchor_label_l,
                tp_label=tp_label_l,
                sweep_index=sw_idx_l,
                sweep_price=sw_px_l,
            )
            if _capture_pending is not None:
                _capture_pending.append(
                    {
                        "signal_index": t,
                        "signal_time": ts,
                        "expire_index": pending.expire_index,
                        "expire_time": ts + config.entry.max_wait_bars * ltf_sec,
                        "direction": trade_dir,
                        "session": sessions[t],
                        "htf_bias": bias_label,
                        "zone_id": str(z["id"]),
                        "zone_type": zone_type,
                        "zone_top": z_top,
                        "zone_bottom": z_bottom,
                        "entry_price": float(entry_price),
                        "sl_price": float(sl_price),
                        "tp_price": float(tp_price),
                        "confirmation_kind": str(matched_conf["kind"]),
                        "sweep_side": matched_sweep["side"] if matched_sweep is not None else None,
                        "sweep_index": sw_idx_l,
                        "sweep_price": float(sw_px_l) if sw_px_l is not None else None,
                        "entry_reason": entry_reason_l,
                        "sl_reason": sl_reason_l,
                        "tp_reason": tp_reason_l,
                        "entry_label": entry_label_l,
                        "sl_anchor_label": sl_anchor_label_l,
                        "tp_label": tp_label_l,
                    }
                )
            if _ignore_open_for_signals:
                pending = None
            break

    # Mark any open trade remaining at end of data
    if open_pos is not None:
        last_idx = n - 1
        rec, equity = _close_position(
            open_pos, last_idx, int(times[last_idx]), float(closes[last_idx]), "END_OF_DATA", config, equity
        )
        trades.append(rec)
        peak_equity = max(peak_equity, equity)
        dd_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        equity_curve[-1] = EquityPoint(
            time=int(times[last_idx]),
            index=last_idx,
            equity=round(equity, 2),
            drawdown_pct=round(dd_pct, 2),
        )

    metrics, session_stats = _aggregate_metrics(trades, equity_curve, initial_equity)
    return BacktestResult(
        strategy_name=config.name,
        strategy_title=config.title,
        symbol=config.symbol,
        ltf=config.ltf,
        htf=config.htf,
        bars_tested=n,
        from_time=int(times[0]),
        to_time=int(times[-1]),
        config=config,
        metrics=metrics,
        session_breakdown=session_stats,
        equity_curve=equity_curve,
        trades=trades,
    )


def detect_latest_signal(
    ltf_df: pd.DataFrame,
    htf_df: pd.DataFrame | None,
    config: StrategyConfig,
    extra_tfs: dict[str, pd.DataFrame] | None = None,
    max_age_bars: int = 4,
) -> dict[str, Any] | None:
    """Return the most recent unfilled limit signal using the exact backtester rules."""
    n = len(ltf_df)
    if n < 30:
        return None
    captured: list[dict[str, Any]] = []
    run_backtest(
        ltf_df,
        htf_df,
        config,
        extra_tfs=extra_tfs,
        _capture_pending=captured,
        _ignore_open_for_signals=True,
    )
    if not captured:
        return None
    min_idx = max(0, n - max_age_bars)
    for sig in reversed(captured):
        sig_idx = int(sig["signal_index"])
        if sig_idx < min_idx:
            break
        # Ensure subsequent closed bars haven't already filled or invalidated it
        direction = sig["direction"]
        entry_p = float(sig["entry_price"])
        already_touched = False
        for k in range(sig_idx + 1, n):
            if direction == "long" and float(ltf_df["low"].iloc[k]) <= entry_p:
                already_touched = True
                break
            if direction == "short" and float(ltf_df["high"].iloc[k]) >= entry_p:
                already_touched = True
                break
        if not already_touched:
            return sig
    return None
