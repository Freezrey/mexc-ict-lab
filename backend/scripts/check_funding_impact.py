"""Estimate 8-hour perpetual funding-fee impact & effective leverage on Top-30 180-day dataset."""

from __future__ import annotations

import pickle
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.backtest.schema import StrategyConfig
from backend.scripts.test_filters_50usd import collect_trades

DEFAULT_CACHE = Path(
    r"C:\Users\Franz Rey\.gemini\antigravity\brain\59334829-ff6a-4f13-bd96-7c8d4dc7dc5c\scratch\top30_180d_clean.pkl"
)


def _funding_cost_usd(tr: Any, risk_usd: float, long_bps: float, short_bps: float) -> tuple[float, float, int]:
    """Return (funding_paid_usd, notional_usd, funding_events). Positive cost reduces PnL."""
    sl_dist = abs(float(tr.entry_price) - float(tr.sl_price))
    notional = (float(tr.entry_price) / sl_dist) * risk_usd if sl_dist > 0 else 0.0
    hold_hours = max(0.0, (int(tr.exit_time) - int(tr.entry_time)) / 3600.0)
    events = int(hold_hours // 8)
    rate_bps = long_bps if tr.direction == "long" else short_bps
    cost_usd = notional * (rate_bps / 10_000.0) * events
    return cost_usd, notional, events


def _sim_with_funding(
    trades_with_sym: list[tuple[str, Any]],
    long_bps: float,
    short_bps: float,
    max_concurrent: int,
    start_usd: float = 50.0,
    risk_usd: float = 1.0,
    n_seeds: int = 50,
) -> dict[str, Any]:
    ends: list[float] = []
    dds: list[float] = []
    fund_totals: list[float] = []
    pfs: list[float] = []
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
        total_fund = 0.0
        gp = 0.0
        gl = 0.0
        busted = False

        def _settle(ts_lim: int) -> None:
            nonlocal equity, peak, max_dd, open_tr, gp, gl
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
            total_fund += fc
            net_pnl = float(tr.net_r) * r_usd - fc
            open_tr.append((tr, net_pnl))

        if not busted:
            _settle(10**12)
            if equity <= 0.0:
                busted = True
                equity = 0.0

        ends.append(max(0.0, equity))
        dds.append(max_dd)
        fund_totals.append(total_fund)
        if gl > 0:
            pfs.append(gp / gl)
        if equity > start_usd:
            win_runs += 1
        if busted:
            busts += 1

    return {
        "end_usd": round(statistics.median(ends), 2),
        "dd_usd": round(statistics.median(dds), 2),
        "fund_usd": round(statistics.median(fund_totals), 2),
        "pf": round(statistics.median(pfs), 2) if pfs else 0.0,
        "win_pct": round(win_runs / n_seeds * 100.0, 0),
        "busts": busts,
    }


def main() -> None:
    with DEFAULT_CACHE.open("rb") as fh:
        payload = pickle.load(fh)
    bundles = payload["bundles"]
    now_sec = int(payload["fetch_time"])
    min_1h_start = max(int(d["1h"]["time"].iloc[0]) for d in bundles.values())
    start_180_sec = max(now_sec - 180 * 86400, min_1h_start + 5 * 86400)
    oos_split_sec = now_sec - 30 * 86400

    saved_cfg = StrategyConfig.model_validate_json(
        Path("strategies/ict_2022_1h_1d_filtered_50usd.json").read_text(encoding="utf-8")
    )
    print(f"Loaded saved strategy: {saved_cfg.name} | tp_mode={saved_cfg.risk.tp_mode} | rr={saved_cfg.risk.rr_ratio}")
    print(f"Coins: {len(bundles)} | Window: {datetime.fromtimestamp(start_180_sec, tz=timezone.utc).strftime('%Y-%m-%d')} -> {datetime.fromtimestamp(now_sec, tz=timezone.utc).strftime('%Y-%m-%d')}")

    sd_cfg = saved_cfg.model_copy(deep=True)
    sd_cfg.risk.tp_mode = "sd_projection"
    sd_cfg.risk.sd_level = 4.0
    sd_cfg.risk.sd_lookback_bars = 24
    sd_cfg.risk.sd_min_rr = 1.5

    scenarios = [
        ("0. No Funding (Backtest)", 0.0, 0.0),
        ("1. Realistic (L:+1bp / S:-0.5bp)", 1.0, -0.5),
        ("2. All Pay 1.0 bp / 8h (0.01%)", 1.0, 1.0),
        ("3. Heavy All Pay 3.0 bp / 8h", 3.0, 3.0),
    ]

    for lbl, cfg in [("C6 Fixed 4.5R (Saved)", saved_cfg), ("C6 SD -4.0 (Comparison)", sd_cfg)]:
        all_tr = [(s, t) for s, t in collect_trades(bundles, cfg) if start_180_sec <= t.entry_time <= now_sec]
        oos_tr = [(s, t) for s, t in all_tr if t.entry_time < oos_split_sec]

        hold_hrs = [(int(t.exit_time) - int(t.entry_time)) / 3600.0 for _, t in all_tr]
        notionals = [
            (float(t.entry_price) / abs(float(t.entry_price) - float(t.sl_price))) * 1.0
            for _, t in all_tr
            if abs(float(t.entry_price) - float(t.sl_price)) > 0
        ]
        n_long = sum(1 for _, t in all_tr if t.direction == "long")
        n_short = sum(1 for _, t in all_tr if t.direction == "short")

        print(f"\n=== {lbl} ===")
        print(
            f"  Trades={len(all_tr)} (Long={n_long}, Short={n_short}) | "
            f"Avg Hold={statistics.mean(hold_hrs):.1f}h (med {statistics.median(hold_hrs):.1f}h, max {max(hold_hrs):.0f}h) | "
            f"Notional per $1 risk: avg ${statistics.mean(notionals):.1f}, med ${statistics.median(notionals):.1f}, p90 ${sorted(notionals)[int(0.9*len(notionals))]:.1f}"
        )
        print(
            f"  {'Funding Scenario (per 8h)':<34} | {'180d Max3 ($50, $1/tr)':<40} | {'UNSEEN 150d Max3':<32} | {'180d Max5'}"
        )
        print("  " + "-" * 130)
        for s_lbl, lb, sb in scenarios:
            f3 = _sim_with_funding(all_tr, lb, sb, max_concurrent=3)
            o3 = _sim_with_funding(oos_tr, lb, sb, max_concurrent=3)
            f5 = _sim_with_funding(all_tr, lb, sb, max_concurrent=5)
            print(
                f"  {s_lbl:<34} | "
                f"End${f3['end_usd']:>6.2f} Fund${f3['fund_usd']:>+5.2f} DD${f3['dd_usd']:>4.1f} PF{f3['pf']:>4.2f} | "
                f"End${o3['end_usd']:>6.2f} DD${o3['dd_usd']:>4.1f} W:{o3['win_pct']:>3.0f}% | "
                f"End${f5['end_usd']:>6.2f} Fund${f5['fund_usd']:>+5.2f} DD${f5['dd_usd']:>4.1f}"
            )


if __name__ == "__main__":
    main()
