"""Strictly causal, non-repainting ICT / Smart Money Concepts detection engine.

Every emitted structure carries both:
  - formed_index / formed_time: exact candle where the pattern originated
  - confirmed_index / confirmed_time: exact candle where the pattern becomes knowable
    using only candles [0 .. confirmed_index] (zero lookahead).

Prefix invariance guarantee:
  slice_smc_at_bar(detect_smc(df), T) == detect_smc(df.iloc[:T + 1])
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Literal

import numpy as np
import pandas as pd

MitigationMode = Literal["touch", "ce", "full"]


def classify_session_utc(timestamp_sec: int) -> str:
    """Classify a UTC unix-second timestamp into ICT killzone/session buckets."""
    hour = datetime.fromtimestamp(int(timestamp_sec), tz=timezone.utc).hour
    if 0 <= hour < 4:
        return "asia"
    if 7 <= hour < 10:
        return "london"
    if 12 <= hour < 15:
        return "ny_am"
    if 18 <= hour < 20:
        return "ny_pm"
    return "off_session"


@dataclass
class _SwingInternal:
    id: str
    kind: Literal["high", "low"]
    price: float
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int
    broken: bool = False
    pool_broken: bool = False
    swept: bool = False

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "price": self.price,
            "formed_index": self.formed_index,
            "formed_time": self.formed_time,
            "confirmed_index": self.confirmed_index,
            "confirmed_time": self.confirmed_time,
        }


@dataclass
class _RunState:
    start_index: int
    open_price: float
    length: int
    extreme: float
    consumed: bool = False


@dataclass
class FVG:
    id: str
    direction: Literal["bullish", "bearish"]
    top: float
    bottom: float
    ce: float
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int
    mitigated_index: int | None = None
    mitigated_time: int | None = None
    superseded_index: int | None = None
    superseded_time: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OrderBlock:
    id: str
    direction: Literal["bullish", "bearish"]
    top: float
    bottom: float
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int
    volume: float
    volume_strength: float
    trigger: Literal["BOS", "CHoCH"]
    mitigated_index: int | None = None
    mitigated_time: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StructureEvent:
    id: str
    kind: Literal["BOS", "CHoCH", "CISD"]
    direction: Literal["bullish", "bearish"]
    level: float
    swing_index: int
    swing_time: int
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LiquiditySweep:
    id: str
    direction: Literal["bullish", "bearish"]
    side: Literal["SSL", "BSL"]
    level: float
    swing_index: int
    swing_time: int
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CRTSweep:
    id: str
    direction: Literal["bullish", "bearish"]
    side: Literal["CRT_LOW", "CRT_HIGH"]
    level: float
    extreme: float
    formed_index: int
    formed_time: int
    confirmed_index: int
    confirmed_time: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_zone_mitigated(
    direction: str,
    top: float,
    bottom: float,
    ce: float,
    bar_high: float,
    bar_low: float,
    mode: MitigationMode,
) -> bool:
    if direction == "bullish":
        if mode == "touch":
            return bar_low <= top
        if mode == "ce":
            return bar_low <= ce
        return bar_low <= bottom
    else:
        if mode == "touch":
            return bar_high >= bottom
        if mode == "ce":
            return bar_high >= ce
        return bar_high >= top


def detect_smc(
    df: pd.DataFrame,
    swing_length: int = 5,
    merge_consecutive_fvg: bool = False,
    fvg_mitigation_mode: MitigationMode = "ce",
    ob_mitigation_mode: MitigationMode = "touch",
    min_fvg_pct: float = 0.0,
) -> dict[str, Any]:
    """Run single-pass strictly causal ICT/SMC detection over an ascending OHLCV DataFrame."""
    swing_length = max(1, int(swing_length))
    n = len(df)
    if n == 0:
        return {
            "swings": [],
            "fvgs": [],
            "order_blocks": [],
            "structures": [],
            "liquidity_sweeps": [],
            "crt_sweeps": [],
            "sessions": [],
        }

    times = df["time"].to_numpy(dtype=np.int64)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    volumes = df["volume"].to_numpy(dtype=np.float64)

    swings_out: list[dict[str, Any]] = []
    fvgs: list[FVG] = []
    order_blocks: list[OrderBlock] = []
    structures: list[StructureEvent] = []
    sweeps: list[LiquiditySweep] = []
    crt_sweeps: list[CRTSweep] = []
    sessions: list[str] = []

    active_high_pools: list[_SwingInternal] = []
    active_low_pools: list[_SwingInternal] = []
    last_swing_high: _SwingInternal | None = None
    last_swing_low: _SwingInternal | None = None

    trend = 0  # 0=unknown, 1=bullish, -1=bearish

    # Consecutive candle run trackers for CISD
    cur_bull_run: _RunState | None = None
    cur_bear_run: _RunState | None = None
    last_bull_run: _RunState | None = None
    last_bear_run: _RunState | None = None
    last_ssl_sweep_index = -10_000
    last_bsl_sweep_index = -10_000

    # Counters for deterministic IDs (prefix-invariant)
    swing_seq = 0
    fvg_seq = 0
    ob_seq = 0
    struct_seq = 0
    sweep_seq = 0
    crt_seq = 0

    for t in range(n):
        ts = int(times[t])
        o_t = float(opens[t])
        h_t = float(highs[t])
        l_t = float(lows[t])
        c_t = float(closes[t])

        # 1. Killzone / Session classification
        sessions.append(classify_session_utc(ts))

        # 1b. Causal single-candle CRT sweeps (prior candle high/low swept and closed back inside)
        if t >= 1:
            prev_h = float(highs[t - 1])
            prev_l = float(lows[t - 1])
            if h_t > prev_h and c_t <= prev_h:
                crt_sweeps.append(
                    CRTSweep(
                        id=f"crt_{crt_seq}",
                        direction="bearish",
                        side="CRT_HIGH",
                        level=prev_h,
                        extreme=h_t,
                        formed_index=t,
                        formed_time=ts,
                        confirmed_index=t,
                        confirmed_time=ts,
                    )
                )
                crt_seq += 1
            if l_t < prev_l and c_t >= prev_l:
                crt_sweeps.append(
                    CRTSweep(
                        id=f"crt_{crt_seq}",
                        direction="bullish",
                        side="CRT_LOW",
                        level=prev_l,
                        extreme=l_t,
                        formed_index=t,
                        formed_time=ts,
                        confirmed_index=t,
                        confirmed_time=ts,
                    )
                )
                crt_seq += 1

        # 2. Causal Swing confirmation at bar t for candidate s = t - swing_length
        if t >= 2 * swing_length:
            s = t - swing_length
            s_ts = int(times[s])
            s_h = float(highs[s])
            s_l = float(lows[s])

            is_high = True
            for j in range(s - swing_length, s):
                if float(highs[j]) > s_h:
                    is_high = False
                    break
            if is_high:
                for j in range(s + 1, t + 1):
                    if float(highs[j]) >= s_h:
                        is_high = False
                        break

            if is_high:
                sw = _SwingInternal(
                    id=f"sw_{swing_seq}",
                    kind="high",
                    price=s_h,
                    formed_index=s,
                    formed_time=s_ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
                swing_seq += 1
                swings_out.append(sw.to_public())
                last_swing_high = sw
                active_high_pools.append(sw)
                if len(active_high_pools) > 20:
                    active_high_pools = active_high_pools[-20:]

            is_low = True
            for j in range(s - swing_length, s):
                if float(lows[j]) < s_l:
                    is_low = False
                    break
            if is_low:
                for j in range(s + 1, t + 1):
                    if float(lows[j]) <= s_l:
                        is_low = False
                        break

            if is_low:
                sw = _SwingInternal(
                    id=f"sw_{swing_seq}",
                    kind="low",
                    price=s_l,
                    formed_index=s,
                    formed_time=s_ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
                swing_seq += 1
                swings_out.append(sw.to_public())
                last_swing_low = sw
                active_low_pools.append(sw)
                if len(active_low_pools) > 20:
                    active_low_pools = active_low_pools[-20:]

        # 3. Liquidity Sweeps (only pools confirmed strictly before bar t)
        swept_high_candidate: _SwingInternal | None = None
        for p in active_high_pools:
            if p.swept or p.pool_broken or p.confirmed_index >= t:
                continue
            if h_t > p.price and c_t <= p.price:
                p.swept = True
                if swept_high_candidate is None or p.price > swept_high_candidate.price:
                    swept_high_candidate = p
            elif c_t > p.price:
                p.pool_broken = True

        if swept_high_candidate is not None:
            sweeps.append(
                LiquiditySweep(
                    id=f"liq_{sweep_seq}",
                    direction="bearish",
                    side="BSL",
                    level=swept_high_candidate.price,
                    swing_index=swept_high_candidate.formed_index,
                    swing_time=swept_high_candidate.formed_time,
                    formed_index=t,
                    formed_time=ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
            )
            sweep_seq += 1
            last_bsl_sweep_index = t

        swept_low_candidate: _SwingInternal | None = None
        for p in active_low_pools:
            if p.swept or p.pool_broken or p.confirmed_index >= t:
                continue
            if l_t < p.price and c_t >= p.price:
                p.swept = True
                if swept_low_candidate is None or p.price < swept_low_candidate.price:
                    swept_low_candidate = p
            elif c_t < p.price:
                p.pool_broken = True

        if swept_low_candidate is not None:
            sweeps.append(
                LiquiditySweep(
                    id=f"liq_{sweep_seq}",
                    direction="bullish",
                    side="SSL",
                    level=swept_low_candidate.price,
                    swing_index=swept_low_candidate.formed_index,
                    swing_time=swept_low_candidate.formed_time,
                    formed_index=t,
                    formed_time=ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
            )
            sweep_seq += 1
            last_ssl_sweep_index = t

        # 4. BOS / CHoCH & Order Block confirmation
        if last_swing_high is not None and not last_swing_high.broken and c_t > last_swing_high.price:
            kind: Literal["BOS", "CHoCH"] = "CHoCH" if trend == -1 else "BOS"
            trend = 1
            last_swing_high.broken = True

            structures.append(
                StructureEvent(
                    id=f"st_{struct_seq}",
                    kind=kind,
                    direction="bullish",
                    level=last_swing_high.price,
                    swing_index=last_swing_high.formed_index,
                    swing_time=last_swing_high.formed_time,
                    formed_index=t,
                    formed_time=ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
            )
            struct_seq += 1

            # Locate Bullish Order Block: last down-close candle near the swing low origin
            start = max(last_swing_high.formed_index, t - 50)
            if start < t:
                low_slice = lows[start:t]
                k_low = start + int(np.argmin(low_slice))
                ob_idx: int | None = None
                for k in range(t - 1, k_low - 1, -1):
                    if closes[k] < opens[k]:
                        ob_idx = k
                        break
                if ob_idx is None:
                    back_start = max(start, k_low - 3)
                    for k in range(k_low, back_start - 1, -1):
                        if closes[k] < opens[k]:
                            ob_idx = k
                            break
                if ob_idx is None:
                    ob_idx = k_low

                vol_window = volumes[max(0, ob_idx - 20) : ob_idx + 1]
                mean_vol = float(np.mean(vol_window)) if len(vol_window) > 0 else 0.0
                ob_vol = float(volumes[ob_idx])
                vol_strength = round(ob_vol / mean_vol, 2) if mean_vol > 0.0 else 1.0

                order_blocks.append(
                    OrderBlock(
                        id=f"ob_{ob_seq}",
                        direction="bullish",
                        top=float(highs[ob_idx]),
                        bottom=float(lows[ob_idx]),
                        formed_index=ob_idx,
                        formed_time=int(times[ob_idx]),
                        confirmed_index=t,
                        confirmed_time=ts,
                        volume=ob_vol,
                        volume_strength=vol_strength,
                        trigger=kind,
                    )
                )
                ob_seq += 1

        if last_swing_low is not None and not last_swing_low.broken and c_t < last_swing_low.price:
            kind_b: Literal["BOS", "CHoCH"] = "CHoCH" if trend == 1 else "BOS"
            trend = -1
            last_swing_low.broken = True

            structures.append(
                StructureEvent(
                    id=f"st_{struct_seq}",
                    kind=kind_b,
                    direction="bearish",
                    level=last_swing_low.price,
                    swing_index=last_swing_low.formed_index,
                    swing_time=last_swing_low.formed_time,
                    formed_index=t,
                    formed_time=ts,
                    confirmed_index=t,
                    confirmed_time=ts,
                )
            )
            struct_seq += 1

            # Locate Bearish Order Block: last up-close candle near the swing high origin
            start = max(last_swing_low.formed_index, t - 50)
            if start < t:
                high_slice = highs[start:t]
                k_high = start + int(np.argmax(high_slice))
                ob_idx_b: int | None = None
                for k in range(t - 1, k_high - 1, -1):
                    if closes[k] > opens[k]:
                        ob_idx_b = k
                        break
                if ob_idx_b is None:
                    back_start = max(start, k_high - 3)
                    for k in range(k_high, back_start - 1, -1):
                        if closes[k] > opens[k]:
                            ob_idx_b = k
                            break
                if ob_idx_b is None:
                    ob_idx_b = k_high

                vol_window = volumes[max(0, ob_idx_b - 20) : ob_idx_b + 1]
                mean_vol = float(np.mean(vol_window)) if len(vol_window) > 0 else 0.0
                ob_vol = float(volumes[ob_idx_b])
                vol_strength = round(ob_vol / mean_vol, 2) if mean_vol > 0.0 else 1.0

                order_blocks.append(
                    OrderBlock(
                        id=f"ob_{ob_seq}",
                        direction="bearish",
                        top=float(highs[ob_idx_b]),
                        bottom=float(lows[ob_idx_b]),
                        formed_index=ob_idx_b,
                        formed_time=int(times[ob_idx_b]),
                        confirmed_index=t,
                        confirmed_time=ts,
                        volume=ob_vol,
                        volume_strength=vol_strength,
                        trigger=kind_b,
                    )
                )
                ob_seq += 1

        # 5. CISD (Change in State of Delivery) using consecutive delivery runs
        if c_t < o_t:
            if cur_bear_run is None:
                cur_bear_run = _RunState(start_index=t, open_price=o_t, length=1, extreme=l_t)
            else:
                cur_bear_run.length += 1
                cur_bear_run.extreme = min(cur_bear_run.extreme, l_t)
            last_bear_run = cur_bear_run
            cur_bull_run = None
        elif c_t > o_t:
            if cur_bull_run is None:
                cur_bull_run = _RunState(start_index=t, open_price=o_t, length=1, extreme=h_t)
            else:
                cur_bull_run.length += 1
                cur_bull_run.extreme = max(cur_bull_run.extreme, h_t)
            last_bull_run = cur_bull_run
            cur_bear_run = None

            if last_bear_run is not None and not last_bear_run.consumed:
                qualifies_len = last_bear_run.length >= 2 or (t - last_ssl_sweep_index <= 6)
                if qualifies_len and c_t > last_bear_run.open_price:
                    local_min = float(np.min(lows[max(0, t - swing_length) : t + 1]))
                    if last_bear_run.extreme <= local_min * 1.0001:
                        last_bear_run.consumed = True
                        structures.append(
                            StructureEvent(
                                id=f"st_{struct_seq}",
                                kind="CISD",
                                direction="bullish",
                                level=last_bear_run.open_price,
                                swing_index=last_bear_run.start_index,
                                swing_time=int(times[last_bear_run.start_index]),
                                formed_index=t,
                                formed_time=ts,
                                confirmed_index=t,
                                confirmed_time=ts,
                            )
                        )
                        struct_seq += 1

        if c_t < o_t and last_bull_run is not None and not last_bull_run.consumed:
            qualifies_len = last_bull_run.length >= 2 or (t - last_bsl_sweep_index <= 6)
            if qualifies_len and c_t < last_bull_run.open_price:
                local_max = float(np.max(highs[max(0, t - swing_length) : t + 1]))
                if last_bull_run.extreme >= local_max * 0.9999:
                    last_bull_run.consumed = True
                    structures.append(
                        StructureEvent(
                            id=f"st_{struct_seq}",
                            kind="CISD",
                            direction="bearish",
                            level=last_bull_run.open_price,
                            swing_index=last_bull_run.start_index,
                            swing_time=int(times[last_bull_run.start_index]),
                            formed_index=t,
                            formed_time=ts,
                            confirmed_index=t,
                            confirmed_time=ts,
                        )
                    )
                    struct_seq += 1

        # 6. Causal Mitigation of previously confirmed FVGs & Order Blocks
        for fvg in fvgs:
            if fvg.confirmed_index >= t or fvg.mitigated_index is not None or fvg.superseded_index is not None:
                continue
            if _is_zone_mitigated(fvg.direction, fvg.top, fvg.bottom, fvg.ce, h_t, l_t, fvg_mitigation_mode):
                fvg.mitigated_index = t
                fvg.mitigated_time = ts

        for ob in order_blocks:
            if ob.confirmed_index >= t or ob.mitigated_index is not None:
                continue
            ob_ce = (ob.top + ob.bottom) / 2.0
            if _is_zone_mitigated(ob.direction, ob.top, ob.bottom, ob_ce, h_t, l_t, ob_mitigation_mode):
                ob.mitigated_index = t
                ob.mitigated_time = ts

        # 7. Fair Value Gap (FVG) detection at bar t >= 2
        if t >= 2:
            prev2_high = float(highs[t - 2])
            prev2_low = float(lows[t - 2])
            mid_close = float(closes[t - 1])
            new_fvg: FVG | None = None

            if prev2_high < l_t:
                gap_pct = (l_t - prev2_high) / mid_close if mid_close > 0 else 0.0
                if gap_pct >= min_fvg_pct:
                    bottom = prev2_high
                    top = l_t
                    new_fvg = FVG(
                        id=f"fvg_{fvg_seq}",
                        direction="bullish",
                        top=top,
                        bottom=bottom,
                        ce=(top + bottom) / 2.0,
                        formed_index=t - 1,
                        formed_time=int(times[t - 1]),
                        confirmed_index=t,
                        confirmed_time=ts,
                    )
            elif prev2_low > h_t:
                gap_pct = (prev2_low - h_t) / mid_close if mid_close > 0 else 0.0
                if gap_pct >= min_fvg_pct:
                    top = prev2_low
                    bottom = h_t
                    new_fvg = FVG(
                        id=f"fvg_{fvg_seq}",
                        direction="bearish",
                        top=top,
                        bottom=bottom,
                        ce=(top + bottom) / 2.0,
                        formed_index=t - 1,
                        formed_time=int(times[t - 1]),
                        confirmed_index=t,
                        confirmed_time=ts,
                    )

            if new_fvg is not None:
                if merge_consecutive_fvg and fvgs:
                    prev_fvg = fvgs[-1]
                    if (
                        prev_fvg.confirmed_index == t - 1
                        and prev_fvg.direction == new_fvg.direction
                        and prev_fvg.mitigated_index is None
                        and prev_fvg.superseded_index is None
                    ):
                        prev_fvg.superseded_index = t
                        prev_fvg.superseded_time = ts
                        merged_top = max(prev_fvg.top, new_fvg.top)
                        merged_bottom = min(prev_fvg.bottom, new_fvg.bottom)
                        new_fvg = FVG(
                            id=f"fvg_{fvg_seq}",
                            direction=new_fvg.direction,
                            top=merged_top,
                            bottom=merged_bottom,
                            ce=(merged_top + merged_bottom) / 2.0,
                            formed_index=prev_fvg.formed_index,
                            formed_time=prev_fvg.formed_time,
                            confirmed_index=t,
                            confirmed_time=ts,
                        )
                fvgs.append(new_fvg)
                fvg_seq += 1

    return {
        "swings": swings_out,
        "fvgs": [f.to_dict() for f in fvgs],
        "order_blocks": [o.to_dict() for o in order_blocks],
        "structures": [s.to_dict() for s in structures],
        "liquidity_sweeps": [l.to_dict() for l in sweeps],
        "crt_sweeps": [c.to_dict() for c in crt_sweeps],
        "sessions": sessions,
    }


def slice_smc_at_bar(result: dict[str, Any], bar_index: int) -> dict[str, Any]:
    """Return the exact SMC state knowable at ``bar_index`` (proving zero repainting)."""
    swings = [dict(s) for s in result["swings"] if s["confirmed_index"] <= bar_index]
    structures = [dict(s) for s in result["structures"] if s["confirmed_index"] <= bar_index]
    sweeps = [dict(l) for l in result["liquidity_sweeps"] if l["confirmed_index"] <= bar_index]
    crt_sweeps = [dict(c) for c in result.get("crt_sweeps", []) if c["confirmed_index"] <= bar_index]

    fvgs: list[dict[str, Any]] = []
    for f in result["fvgs"]:
        if f["confirmed_index"] > bar_index:
            continue
        item = dict(f)
        if item["mitigated_index"] is not None and item["mitigated_index"] > bar_index:
            item["mitigated_index"] = None
            item["mitigated_time"] = None
        if item["superseded_index"] is not None and item["superseded_index"] > bar_index:
            item["superseded_index"] = None
            item["superseded_time"] = None
        fvgs.append(item)

    obs: list[dict[str, Any]] = []
    for o in result["order_blocks"]:
        if o["confirmed_index"] > bar_index:
            continue
        item = dict(o)
        if item["mitigated_index"] is not None and item["mitigated_index"] > bar_index:
            item["mitigated_index"] = None
            item["mitigated_time"] = None
        obs.append(item)

    return {
        "swings": swings,
        "fvgs": fvgs,
        "order_blocks": obs,
        "structures": structures,
        "liquidity_sweeps": sweeps,
        "crt_sweeps": crt_sweeps,
        "sessions": list(result["sessions"][: bar_index + 1]),
    }
