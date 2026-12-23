"""Head-to-head 180-day Top-30 test: SD -4.0 + Breakeven / Trailing Stop / Partial TP vs Fixed 4.5R.

All runs use C6 filters (Prem/Disc + Sweep Vol >= 1.3x + BTC 1D EMA-20) + 0.8% min SL floor,
$50 start, $1 fixed SL risk, max 3 open, 50 tie-break shuffles, realistic 8h funding (L:+1bp / S:-0.5bp).
"""

from __future__ import annotations

import pickle
import random
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.backtest.schema import StrategyConfig
from backend.scripts.check_funding_impact import DEFAULT_CACHE, _funding_cost_usd
from backend.scripts.test_filters_50usd import collect_trades


def _sim(
    trades_with_sym: list[tuple[str, Any]],
    max_concurrent: int = 3,
    start_usd: float = 50.0,
    risk_usd: float = 1.0,
    long_bps: float = 1.0,
    short_bps: float = -0.5,
    n_seeds: int = 50,
) -> dict[str, Any]:
    ends: list[float] = []
    dds: list[float] = []
    wds: list[float] = []
    pfs: list[float] = []
    wrs: list[float] = []
    months_all: dict[str, list[float]] = defaultdict(list)
    win_runs = 0
    busts = 0

    for seed in range(n_seeds):
        rng = random.Random(seed)
        tagged = [(t.entry_time, rng.random(), (s, t)) for s, t in trades_with_sym]
        tagged.sort(key=lambda x: (x[0], x[1]))
        ordered = [x[2] for x in tagged]

        equity = start_usd
        peak = start_usd
        max_dd = 0.0
        open_tr: list[tuple[Any, float]] = []
        by_day: dict[str, float] = defaultdict(float)
        by_month: dict[str, float] = defaultdict(float)
        gp = 0.0
        gl = 0.0
        wins = 0
        taken = 0
        busted = False

        def _settle(ts_lim: int) -> None:
            nonlocal equity, peak, max_dd, open_tr, gp, gl, wins
            still = []
            closing = []
            for tr_o, net_pnl in open_tr:
                if tr_o.exit_time <= ts_lim:
                    closing.append((tr_o, net_pnl))
                else:
                    still.append((tr_o, net_pnl))
            closing.sort(key=lambda x: x[0].exit_time)
            for _, net_pnl in closing:
                equity += net_pnl
                if net_pnl > 0:
                    gp += net_pnl
                    wins += 1
                elif net_pnl < 0:
                    gl += abs(net_pnl)
                if equity > peak:
                    peak = equity
                dd = peak - equity
                if dd > max_dd:
                    max_dd = dd
            open_tr = still

        for _, tr in ordered:
            _settle(tr.entry_time)
            if equity <= 0.0:
                busted = True
                open_tr = []
                break
            if len(open_tr) >= max_concurrent:
                continue
            r_usd = min(risk_usd, equity)
            fc, _, _ = _funding_cost_usd(tr, r_usd, long_bps, short_bps)
            net_pnl = float(tr.net_r) * r_usd - fc
            open_tr.append((tr, net_pnl))
            taken += 1
            dt = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc)
            by_day[dt.strftime("%Y-%m-%d")] += net_pnl
            by_month[dt.strftime("%Y-%m")] += net_pnl

        if not busted:
            _settle(10**12)
            if equity <= 0.0:
                busted = True
                equity = 0.0

        ends.append(max(0.0, equity))
        dds.append(max_dd)
        wds.append(min(by_day.values()) if by_day else 0.0)
        pfs.append(gp / gl if gl > 0 else 0.0)
        wrs.append((wins / taken * 100.0) if taken else 0.0)
        if equity > start_usd:
            win_runs += 1
        if busted:
            busts += 1
        for mk, mv in by_month.items():
            months_all[mk].append(mv)

    med_m = {mk: round(statistics.median(vs), 2) for mk, vs in sorted(months_all.items())}
    return {
        "end_usd": round(statistics.median(ends), 2),
        "dd_usd": round(statistics.median(dds), 2),
        "wd_usd": round(statistics.median(wds), 2),
        "pf": round(statistics.median(pfs), 2),
        "wr": round(statistics.median(wrs), 1),
        "win_pct": round(win_runs / n_seeds * 100.0, 0),
        "busts": busts,
        "months": med_m,
    }


def _make_base_c6() -> StrategyConfig:
    c = StrategyConfig.model_validate_json(
        Path("strategies/ict_2022_1h_1d_filtered_50usd.json").read_text(encoding="utf-8")
    )
    c.risk.min_sl_pct = 0.008
    c.risk.initial_equity = 50.0
    c.risk.fixed_risk_usd = 1.0
    c.risk.risk_per_trade_pct = 2.0
    c.risk.breakeven_trigger_r = 0.0
    c.risk.breakeven_offset_r = 0.1
    c.risk.trail_activation_r = 0.0
    c.risk.trail_distance_r = 1.5
    c.risk.trail_use_swings = False
    c.risk.partial_tp_r = 0.0
    c.risk.partial_tp_pct = 0.5
    c.risk.partial_move_sl_to_be = True
    return c


def build_variants() -> list[tuple[str, StrategyConfig]]:
    def _rr() -> StrategyConfig:
        c = _make_base_c6()
        c.risk.tp_mode = "fixed_rr"
        c.risk.rr_ratio = 4.5
        return c

    def _sd() -> StrategyConfig:
        c = _make_base_c6()
        c.risk.tp_mode = "sd_projection"
        c.risk.sd_level = 4.0
        c.risk.sd_lookback_bars = 24
        c.risk.sd_min_rr = 1.5
        return c

    out: list[tuple[str, StrategyConfig]] = []
    out.append(("01. Fixed 4.5R (Champion)", _rr()))
    out.append(("02. SD -4.0 (Raw)", _sd()))

    c = _sd(); c.risk.breakeven_trigger_r = 1.5
    out.append(("03. SD -4.0 + BE @ +1.5R", c))

    c = _sd(); c.risk.breakeven_trigger_r = 2.0
    out.append(("04. SD -4.0 + BE @ +2.0R", c))

    c = _sd(); c.risk.breakeven_trigger_r = 2.5
    out.append(("05. SD -4.0 + BE @ +2.5R", c))

    c = _sd(); c.risk.trail_activation_r = 2.0; c.risk.trail_distance_r = 1.5
    out.append(("06. SD -4.0 + Trail(2R, 1.5R)", c))

    c = _sd(); c.risk.trail_activation_r = 3.0; c.risk.trail_distance_r = 1.5
    out.append(("07. SD -4.0 + Trail(3R, 1.5R)", c))

    c = _sd(); c.risk.trail_activation_r = 4.5; c.risk.trail_distance_r = 1.5
    out.append(("08. SD -4.0 + Trail(4.5R, 1.5R)", c))

    c = _sd(); c.risk.breakeven_trigger_r = 2.0; c.risk.trail_activation_r = 4.5; c.risk.trail_distance_r = 1.5
    out.append(("09. SD -4.0 + BE(2R)+Trl(4.5R)", c))

    c = _sd(); c.risk.trail_activation_r = 2.0; c.risk.trail_use_swings = True
    out.append(("10. SD -4.0 + SwingTrail(2R)", c))

    c = _sd(); c.risk.partial_tp_r = 4.5; c.risk.partial_tp_pct = 0.5; c.risk.partial_move_sl_to_be = True
    out.append(("11. SD + 50% @ 4.5R + BE Run", c))

    c = _sd(); c.risk.partial_tp_r = 4.5; c.risk.partial_tp_pct = 0.5; c.risk.partial_move_sl_to_be = True; c.risk.trail_activation_r = 4.5; c.risk.trail_distance_r = 1.5
    out.append(("12. SD + 50% @ 4.5R + Trl Run", c))

    c = _sd(); c.risk.partial_tp_r = 4.5; c.risk.partial_tp_pct = 0.7; c.risk.partial_move_sl_to_be = True
    out.append(("13. SD + 70% @ 4.5R + BE Run", c))

    c = _rr(); c.risk.breakeven_trigger_r = 2.0
    out.append(("14. Fixed 4.5R + BE @ +2.0R", c))

    return out


def main() -> None:
    with DEFAULT_CACHE.open("rb") as fh:
        payload = pickle.load(fh)
    bundles = payload["bundles"]
    now_sec = int(payload["fetch_time"])
    min_1h_start = max(int(d["1h"]["time"].iloc[0]) for d in bundles.values())
    start_180_sec = max(now_sec - 180 * 86400, min_1h_start + 5 * 86400)
    oos_split_sec = now_sec - 30 * 86400

    print("Top-30 Clean Crypto (180d) | C6 + 0.8% min SL | $50 start, $1 SL risk, Max 3 Open, Realistic 8h Funding")
    print(f"{'Variant':<32} | {'UNSEEN 150d (Jun-Nov)':<37} | {'LAST 30D':<21} | {'FULL 180d (Jun-Dec)'}")
    print("-" * 130)

    month_table: list[tuple[str, dict[str, float]]] = []
    all_months: list[str] = []
    for name, cfg in build_variants():
        all_tr = [(s, t) for s, t in collect_trades(bundles, cfg) if start_180_sec <= t.entry_time <= now_sec]
        oos_tr = [(s, t) for s, t in all_tr if t.entry_time < oos_split_sec]
        l30_tr = [(s, t) for s, t in all_tr if t.entry_time >= oos_split_sec]

        ro = _sim(oos_tr)
        rl = _sim(l30_tr)
        rf = _sim(all_tr)
        print(
            f"{name:<32} | "
            f"${ro['end_usd']:>6.2f} DD${ro['dd_usd']:>4.1f} PF{ro['pf']:>4.2f} W:{ro['win_pct']:>3.0f}% | "
            f"${rl['end_usd']:>6.2f} DD${rl['dd_usd']:>4.1f} | "
            f"${rf['end_usd']:>6.2f} DD${rf['dd_usd']:>4.1f} WD${rf['wd_usd']:>+5.2f} PF{rf['pf']:>4.2f} WR{rf['wr']:>4.1f}%"
        )
        month_table.append((name, rf["months"]))
        for mk in rf["months"]:
            if mk not in all_months:
                all_months.append(mk)

    all_months.sort()
    print("\n--- MONTH-BY-MONTH Median $ PnL (Max 3 Open, $1 SL, Funding Included) ---")
    hdr = f"{'Variant':<32} | " + " | ".join(f"{m:>7}" for m in all_months) + " |   Total"
    print(hdr)
    print("-" * len(hdr))
    for name, mm in month_table:
        tot = sum(mm.get(m, 0.0) for m in all_months)
        vals = " | ".join(f"{mm.get(m, 0.0):>+7.2f}" for m in all_months)
        print(f"{name:<32} | {vals} | {tot:>+7.2f}")


if __name__ == "__main__":
    main()
