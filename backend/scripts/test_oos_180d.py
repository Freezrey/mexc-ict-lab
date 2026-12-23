"""True Out-of-Sample 180-day validation ($50 / $1 risk) across Top 15 liquid crypto perpetuals.

Evaluates the exact locked strategies (ZERO parameter changes) separating:
- UNSEEN OOS (~150 days prior to last 30 days)
- Last 30 days (in-sample filter-selection window)
- Full 180 days + Month-by-Month $ breakdown
"""

from __future__ import annotations

import argparse
import pickle
import random
import statistics
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.backtest.schema import StrategyConfig
from backend.data.mexc_loader import (
    OHLCV_COLUMNS,
    TIMEFRAME_SECONDS,
    _fetch_paginated_ohlcv,
    clean_ohlcv_df,
)
from backend.scripts.test_filters_50usd import collect_trades

DEFAULT_CACHE = Path(
    r"C:\Users\Franz Rey\.gemini\antigravity\brain\59334829-ff6a-4f13-bd96-7c8d4dc7dc5c\scratch\top15_180d.pkl"
)

PREFERRED_TOP15 = [
    "BTC/USDT:USDT",
    "ETH/USDT:USDT",
    "SOL/USDT:USDT",
    "XRP/USDT:USDT",
    "DOGE/USDT:USDT",
    "SUI/USDT:USDT",
    "BNB/USDT:USDT",
    "AVAX/USDT:USDT",
    "LINK/USDT:USDT",
    "ADA/USDT:USDT",
    "LTC/USDT:USDT",
    "BCH/USDT:USDT",
    "UNI/USDT:USDT",
    "NEAR/USDT:USDT",
    "DOT/USDT:USDT",
]

_thread_local = threading.local()


def _get_worker_exchange(shared_markets: dict[str, Any], markets_by_id: dict[str, Any]) -> ccxt.mexc:
    ex = getattr(_thread_local, "exchange", None)
    if ex is None:
        ex = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
        ex.markets = shared_markets
        ex.markets_by_id = markets_by_id
        ex.symbols = sorted(shared_markets.keys())
        ex.currencies_by_id = {}
        ex.currencies = {}
        _thread_local.exchange = ex
    return ex


def _fetch_one_symbol(
    symbol: str,
    tf_specs: list[tuple[str, int]],
    shared_markets: dict[str, Any],
    markets_by_id: dict[str, Any],
) -> tuple[str, dict[str, pd.DataFrame] | None, str | None]:
    ex = _get_worker_exchange(shared_markets, markets_by_id)
    now_ms = int(time.time() * 1000)
    try:
        out: dict[str, pd.DataFrame] = {}
        for tf, target_lim in tf_specs:
            tf_ms = TIMEFRAME_SECONDS[tf] * 1000
            since_ms = now_ms - (target_lim + 25) * tf_ms
            last_exc: Exception | None = None
            rows: list[list[float]] = []
            for attempt in range(3):
                try:
                    rows = _fetch_paginated_ohlcv(
                        exchange=ex,
                        symbol=symbol,
                        timeframe=tf,
                        since_ms=since_ms,
                        target_limit=target_lim,
                        chunk_limit=1000,
                    )
                    if rows:
                        break
                except Exception as exc:
                    last_exc = exc
                    time.sleep(0.8 * (attempt + 1))
            if not rows:
                return symbol, None, f"{tf}: {last_exc or 'empty'}"
            df = clean_ohlcv_df(pd.DataFrame(rows, columns=OHLCV_COLUMNS)).tail(target_lim).reset_index(drop=True)
            out[tf] = df
        return symbol, out, None
    except Exception as exc:
        return symbol, None, str(exc)


def fetch_top15_180d(cache_path: Path, workers: int = 3) -> dict[str, Any]:
    t0 = time.time()
    print("Loading MEXC swap markets...")
    master = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    markets = master.load_markets()
    selected = [s for s in PREFERRED_TOP15 if s in markets and markets[s].get("active", True)]
    print(f"Selected {len(selected)}/15 liquid major pairs: {', '.join(s.split('/')[0] for s in selected)}")

    tf_specs = [("1d", 280), ("1h", 4600)]
    bundles: dict[str, dict[str, pd.DataFrame]] = {}
    failed: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            pool.submit(_fetch_one_symbol, sym, tf_specs, markets, master.markets_by_id)
            for sym in selected
        ]
        for fut in as_completed(futs):
            sym, data, err = fut.result()
            if data is not None:
                bundles[sym] = data
                h_df = data["1h"]
                d_df = data["1d"]
                span_d = (int(h_df["time"].iloc[-1]) - int(h_df["time"].iloc[0])) / 86400.0
                print(
                    f"  OK {sym.split('/')[0]:<5} | 1h={len(h_df):>4} ({span_d:>5.1f}d) "
                    f"1d={len(d_df):>3} [{time.time()-t0:.1f}s]"
                )
            else:
                failed.append((sym, err or "unknown"))
                print(f"  FAIL {sym}: {err}")

    payload = {
        "fetch_time": int(time.time()),
        "bundles": bundles,
        "failed": failed,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("wb") as fh:
        pickle.dump(payload, fh)
    print(f"Cached {len(bundles)} symbols to {cache_path} in {time.time()-t0:.1f}s")
    return payload


def _in_window(trades_with_sym: list[tuple[str, Any]], start_sec: int, end_sec: int) -> list[tuple[str, Any]]:
    return [(s, t) for s, t in trades_with_sym if start_sec <= t.entry_time < end_sec]


def summarize_order_free(trades_with_sym: list[tuple[str, Any]]) -> dict[str, Any]:
    total = len(trades_with_sym)
    wins = [float(t.net_r) for _, t in trades_with_sym if t.net_r > 0]
    losses = [float(t.net_r) for _, t in trades_with_sym if t.net_r < 0]
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = round(gp / gl, 3) if gl > 0 else (None if gp > 0 else 0.0)
    tot_r = sum(float(t.net_r) for _, t in trades_with_sym)
    exp_r = (tot_r / total) if total else 0.0
    wr = (len(wins) / total * 100.0) if total else 0.0
    by_coin: dict[str, float] = defaultdict(float)
    for s, t in trades_with_sym:
        by_coin[s] += float(t.net_r)
    prof = sum(1 for v in by_coin.values() if v > 0)
    return {
        "trades": total,
        "wr": round(wr, 1),
        "pf": pf,
        "exp_r": round(exp_r, 3),
        "tot_r": round(tot_r, 1),
        "prof_coins": prof,
        "coins": len(by_coin),
    }


def simulate_window(
    trades_with_sym: list[tuple[str, Any]],
    start_usd: float = 50.0,
    risk_usd: float = 1.0,
    max_concurrent: int = 3,
    daily_loss_cap_usd: float | None = None,
    tie_seed: int | None = None,
) -> dict[str, Any]:
    if tie_seed is None:
        filtered = sorted(trades_with_sym, key=lambda item: (item[1].entry_time, item[0]))
    else:
        rng = random.Random(tie_seed)
        tagged = [(item[1].entry_time, rng.random(), item) for item in trades_with_sym]
        tagged.sort(key=lambda x: (x[0], x[1]))
        filtered = [x[2] for x in tagged]

    equity = start_usd
    peak = start_usd
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    open_trades: list[tuple[str, Any, float]] = []
    taken: list[tuple[str, Any, float]] = []
    daily_realized: dict[str, float] = defaultdict(float)
    busted = False

    def _settle_until(ts_limit: int) -> None:
        nonlocal equity, peak, max_dd_usd, max_dd_pct, open_trades
        still = []
        closing = []
        for item in open_trades:
            if item[1].exit_time <= ts_limit:
                closing.append(item)
            else:
                still.append(item)
        closing.sort(key=lambda x: (x[1].exit_time, x[0]))
        for _, tr_c, pnl_c in closing:
            equity += pnl_c
            dc = datetime.fromtimestamp(tr_c.exit_time, tz=timezone.utc).strftime("%Y-%m-%d")
            daily_realized[dc] += pnl_c
            if equity > peak:
                peak = equity
            dd_u = peak - equity
            dd_p = (dd_u / peak * 100.0) if peak > 0 else 100.0
            if dd_u > max_dd_usd:
                max_dd_usd = dd_u
            if dd_p > max_dd_pct:
                max_dd_pct = dd_p
        open_trades = still

    for sym, tr in filtered:
        _settle_until(tr.entry_time)
        if equity <= 0.0:
            busted = True
            open_trades = []
            break
        if len(open_trades) >= max_concurrent:
            continue
        dk = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc).strftime("%Y-%m-%d")
        if daily_loss_cap_usd is not None and daily_realized[dk] <= -daily_loss_cap_usd:
            continue
        actual_risk = min(risk_usd, equity)
        pnl_u = float(tr.net_r) * actual_risk
        open_trades.append((sym, tr, pnl_u))
        taken.append((sym, tr, pnl_u))

    if not busted:
        _settle_until(10**12)
        if equity <= 0.0:
            busted = True
            equity = 0.0

    by_day: dict[str, float] = defaultdict(float)
    by_month: dict[str, float] = defaultdict(float)
    for _, tr, p in taken:
        dt = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc)
        by_day[dt.strftime("%Y-%m-%d")] += p
        by_month[dt.strftime("%Y-%m")] += p

    wd = min(by_day.values()) if by_day else 0.0
    wins = [p for _, _, p in taken if p > 0]
    losses = [p for _, _, p in taken if p < 0]
    gp, gl = sum(wins), abs(sum(losses))
    pf = round(gp / gl, 3) if gl > 0 else (None if gp > 0 else 0.0)
    wr = (len(wins) / len(taken) * 100.0) if taken else 0.0
    return {
        "trades": len(taken),
        "wr": round(wr, 1),
        "pf": pf,
        "end_usd": round(max(0.0, equity), 2),
        "net_usd": round(max(0.0, equity) - start_usd, 2),
        "max_dd_usd": round(max_dd_usd, 2),
        "max_dd_pct": round(max_dd_pct, 1),
        "worst_day": round(wd, 2),
        "busted": busted,
        "by_month": dict(sorted(by_month.items())),
    }


def simulate_median(
    trades_with_sym: list[tuple[str, Any]],
    max_concurrent: int,
    daily_loss_cap_usd: float | None = None,
    n_seeds: int = 50,
) -> dict[str, Any]:
    runs = [
        simulate_window(
            trades_with_sym,
            start_usd=50.0,
            risk_usd=1.0,
            max_concurrent=max_concurrent,
            daily_loss_cap_usd=daily_loss_cap_usd,
            tie_seed=s,
        )
        for s in range(n_seeds)
    ]
    ends = sorted(r["end_usd"] for r in runs)
    pfs = [r["pf"] for r in runs if r["pf"] is not None]
    months = sorted({m for r in runs for m in r["by_month"]})
    med_months = {m: round(statistics.median(r["by_month"].get(m, 0.0) for r in runs), 2) for m in months}
    return {
        "trades": int(statistics.median(r["trades"] for r in runs)),
        "wr": round(statistics.median(r["wr"] for r in runs), 1),
        "pf": round(statistics.median(pfs), 2) if pfs else 0.0,
        "end_usd": round(statistics.median(ends), 2),
        "p10": round(ends[int(0.1 * n_seeds)], 2),
        "p90": round(ends[int(0.9 * n_seeds)], 2),
        "dd_usd": round(statistics.median(r["max_dd_usd"] for r in runs), 2),
        "dd_pct": round(statistics.median(r["max_dd_pct"] for r in runs), 1),
        "wd": round(statistics.median(r["worst_day"] for r in runs), 2),
        "win_pct": round(sum(1 for e in ends if e > 50.0) / n_seeds * 100.0, 0),
        "busts": sum(1 for r in runs if r["busted"]),
        "med_months": med_months,
    }


def make_locked_strategies(tp_mode: str, tp_val: float) -> list[tuple[str, StrategyConfig, float | None]]:
    base = StrategyConfig.model_validate_json(
        Path("strategies/ict_2022_1h_1d_ce.json").read_text(encoding="utf-8")
    )

    def _b() -> StrategyConfig:
        c = base.model_copy(deep=True)
        c.ltf = "1h"
        c.htf = "1d"
        c.risk.initial_equity = 50.0
        c.risk.fixed_risk_usd = 1.0
        c.risk.risk_per_trade_pct = 2.0
        c.risk.tp_mode = tp_mode  # type: ignore[assignment]
        if tp_mode == "sd_projection":
            c.risk.sd_level = tp_val
            c.risk.sd_lookback_bars = 24
            c.risk.sd_min_rr = 1.5
        else:
            c.risk.rr_ratio = tp_val
        return c

    out: list[tuple[str, StrategyConfig, float | None]] = []

    out.append(("01. Baseline (No Extra Filter)", _b(), None))

    c2 = _b()
    c2.filters.require_premium_discount = True
    c2.filters.min_displacement_body_ratio = 0.60
    c2.filters.min_displacement_atr_mult = 1.2
    out.append(("C2. Prem/Disc + Big Disp", c2, None))

    c5 = _b()
    c5.filters.min_sweep_vol_ratio = 1.3
    c5.filters.require_btc_macro_filter = True
    c5.filters.btc_macro_tf = "1d"
    c5.filters.btc_macro_ema_period = 20
    out.append(("C5. Vol>=1.3x + BTC 1D EMA20", c5, None))

    c6 = _b()
    c6.filters.require_premium_discount = True
    c6.filters.min_sweep_vol_ratio = 1.3
    c6.filters.require_btc_macro_filter = True
    c6.filters.btc_macro_tf = "1d"
    c6.filters.btc_macro_ema_period = 20
    out.append(("C6. Saved (PD+Vol1.3+BTC1D)", c6, None))

    out.append(("C6 + -$3/day Loss Cap", c6.model_copy(deep=True), 3.0))
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--fetch-only", action="store_true")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--cache", type=str, default=str(DEFAULT_CACHE))
    parser.add_argument("--seeds", type=int, default=50)
    args = parser.parse_args()

    cache_path = Path(args.cache)
    if args.refresh or not cache_path.exists():
        payload = fetch_top15_180d(cache_path, workers=args.workers)
    else:
        with cache_path.open("rb") as fh:
            payload = pickle.load(fh)
        print(f"Loaded cached Top-15 180d bundle ({len(payload['bundles'])} coins) from {cache_path}")

    if args.fetch_only:
        return

    bundles: dict[str, dict[str, pd.DataFrame]] = payload["bundles"]
    now_sec = int(payload["fetch_time"])
    min_1h_start = max(int(d["1h"]["time"].iloc[0]) for d in bundles.values())
    # Allow ~10 days warmup before reporting OOS start
    actual_days = (now_sec - min_1h_start) / 86400.0
    start_180_sec = max(now_sec - 180 * 86400, min_1h_start + 5 * 86400)
    oos_split_sec = now_sec - 30 * 86400
    oos_days = (oos_split_sec - start_180_sec) / 86400.0

    def _fmt_d(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")

    print(
        f"\nCommon 1H coverage: {_fmt_d(min_1h_start)} -> {_fmt_d(now_sec)} ({actual_days:.1f} days across {len(bundles)} coins)"
    )
    print(f"UNSEEN OOS window:  {_fmt_d(start_180_sec)} -> {_fmt_d(oos_split_sec)} ({oos_days:.1f} days)  [NEVER touched during filter selection]")
    print(f"LAST 30D window:    {_fmt_d(oos_split_sec)} -> {_fmt_d(now_sec)} (30.0 days)  [In-sample filter selection month]")
    print(f"Sizing: Start $50.00 | Fixed Risk $1.00/trade | {args.seeds} tie-break shuffles")

    for tp_mode, tp_val, tp_title in [
        ("fixed_rr", 4.5, "FIXED 4.5R"),
        ("sd_projection", 4.0, "SD -4.0"),
    ]:
        print(f"\n{'='*138}")
        print(f"LOCKED STRATEGIES | ICT 2022 CE Sniper (1H/1D) — {tp_title}")
        print(f"{'='*138}")

        strats = make_locked_strategies(tp_mode, tp_val)
        cached_trades: list[tuple[str, list[tuple[str, Any]], float | None]] = [
            (name, collect_trades(bundles, cfg), dcap) for name, cfg, dcap in strats
        ]

        for w_label, w_start, w_end in [
            (f"UNSEEN OOS ({oos_days:.0f}d)", start_180_sec, oos_split_sec),
            ("LAST 30D (In-Sample)", oos_split_sec, now_sec + 86400),
            (f"FULL ({oos_days+30:.0f}d)", start_180_sec, now_sec + 86400),
        ]:
            print(f"\n--- {w_label} ---")
            print(
                f"{'Strategy':<29} | {'All 15 Coins (Order-Free R)':<39} | "
                f"{'Max 3 Open ($50, $1/tr)':<41} | {'Max 5 Open ($50, $1/tr)'}"
            )
            print("-" * 138)
            for name, all_tr, dcap in cached_trades:
                wt = _in_window(all_tr, w_start, w_end)
                r_all = summarize_order_free(wt)
                m3 = simulate_median(wt, max_concurrent=3, daily_loss_cap_usd=dcap, n_seeds=args.seeds)
                m5 = simulate_median(wt, max_concurrent=5, daily_loss_cap_usd=dcap, n_seeds=args.seeds)
                print(
                    f"{name:<29} | "
                    f"{r_all['trades']:>3}tr WR{r_all['wr']:>4.1f}% PF{str(r_all['pf']):>5} "
                    f"{r_all['tot_r']:>+6.1f}R {r_all['prof_coins']:>2}/{r_all['coins']:<2} | "
                    f"${m3['end_usd']:>6.2f} DD${m3['dd_usd']:>4.1f} WD${m3['wd']:>+5.2f} W:{m3['win_pct']:>3.0f}% B:{m3['busts']} | "
                    f"${m5['end_usd']:>6.2f} DD${m5['dd_usd']:>4.1f} WD${m5['wd']:>+5.2f} W:{m5['win_pct']:>3.0f}% B:{m5['busts']}"
                )

        # Month-by-month breakdown (Full window, max 3 open, $1 risk)
        print(f"\n--- MONTH-BY-MONTH Median $ PnL (Max 3 Open, $1/trade) — {tp_title} ---")
        full_months: list[str] = []
        month_rows: list[tuple[str, dict[str, float]]] = []
        for name, all_tr, dcap in cached_trades:
            wt = _in_window(all_tr, start_180_sec, now_sec + 86400)
            m3 = simulate_median(wt, max_concurrent=3, daily_loss_cap_usd=dcap, n_seeds=args.seeds)
            month_rows.append((name, m3["med_months"]))
            for mk in m3["med_months"]:
                if mk not in full_months:
                    full_months.append(mk)
        full_months.sort()
        hdr = f"{'Strategy':<29} | " + " | ".join(f"{m:>7}" for m in full_months) + " |   Total"
        print(hdr)
        print("-" * len(hdr))
        for name, mm in month_rows:
            tot = sum(mm.get(m, 0.0) for m in full_months)
            vals = " | ".join(f"{mm.get(m, 0.0):>+7.2f}" for m in full_months)
            print(f"{name:<29} | {vals} | {tot:>+7.2f}")


if __name__ == "__main__":
    main()
