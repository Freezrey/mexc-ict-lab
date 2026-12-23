"""Top-30 crypto-only 180-day comparison: Static vs Rolling Auto-Switcher vs Market-Weather Switcher vs Risk Brake.

Strictly causal (zero lookahead):
- Rolling Auto-Switcher scores playbooks strictly on trades CLOSED before each 30-day block begins.
- Market-Weather Switcher reads only closed BTC 1D candles (visible at bar_time + 86400).
- Equity-Curve Risk Brake reads only already-settled PnL and peak equity.
"""

from __future__ import annotations

import argparse
import bisect
import pickle
import random
import statistics
import sys
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ccxt
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.backtest.engine import _compute_adx, _compute_atr
from backend.backtest.schema import StrategyConfig
from backend.scripts.scan_top100 import _is_crypto_symbol, _ticker_quote_volume
from backend.scripts.test_filters_50usd import collect_trades
from backend.scripts.test_oos_180d import _fetch_one_symbol, _in_window, summarize_order_free

DEFAULT_CACHE = Path(
    r"C:\Users\Franz Rey\.gemini\antigravity\brain\59334829-ff6a-4f13-bd96-7c8d4dc7dc5c\scratch\top30_180d.pkl"
)


def fetch_top30_180d(cache_path: Path, target_count: int = 30, workers: int = 4) -> dict[str, Any]:
    t0 = time.time()
    print(f"Discovering Top {target_count} liquid crypto-only MEXC swaps with >=180d history...")
    master = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    markets = master.load_markets()
    swap_symbols = [
        sym
        for sym, m in markets.items()
        if m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("active", True)
    ]
    tickers = master.fetch_tickers(swap_symbols) if len(swap_symbols) <= 300 else master.fetch_tickers()
    ranked: list[tuple[str, float]] = []
    for sym in swap_symbols:
        if not _is_crypto_symbol(sym):
            continue
        tk = tickers.get(sym)
        if not tk:
            continue
        ranked.append((sym, _ticker_quote_volume(tk)))
    ranked.sort(key=lambda x: x[1], reverse=True)
    candidates = [s for s, _ in ranked[:60]]
    if "BTC/USDT:USDT" in candidates:
        candidates.remove("BTC/USDT:USDT")
    candidates.insert(0, "BTC/USDT:USDT")

    tf_specs = [("1d", 280), ("1h", 4600)]
    bundles: dict[str, dict[str, pd.DataFrame]] = {}
    skipped: list[tuple[str, str]] = []

    # Fetch in small batches in volume rank order so we keep the top 30 by liquidity
    batch_start = 0
    while len(bundles) < target_count and batch_start < len(candidates):
        need = target_count - len(bundles)
        batch = candidates[batch_start : batch_start + max(need, 8)]
        batch_start += len(batch)
        batch_results: dict[str, tuple[dict[str, pd.DataFrame] | None, str | None]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                pool.submit(_fetch_one_symbol, sym, tf_specs, markets, master.markets_by_id)
                for sym in batch
            ]
            for fut in as_completed(futs):
                sym, data, err = fut.result()
                batch_results[sym] = (data, err)

        for sym in batch:
            if len(bundles) >= target_count:
                break
            data, err = batch_results[sym]
            if data is None:
                skipped.append((sym, err or "error"))
                continue
            h_len = len(data["1h"])
            d_len = len(data["1d"])
            if h_len < 4300 or d_len < 220:
                skipped.append((sym, f"short history (1h={h_len}, 1d={d_len})"))
                continue
            bundles[sym] = data

        print(f"  Progress: {len(bundles)}/{target_count} kept, {len(skipped)} skipped [{time.time()-t0:.1f}s]")

    print(f"Selected coins ({len(bundles)}): {', '.join(s.split('/')[0] for s in bundles.keys())}")
    if skipped:
        sk_txt = ", ".join(f"{s.split('/')[0]}({r})" for s, r in skipped[:8])
        print(f"Skipped sample: {sk_txt}")

    payload = {
        "fetch_time": int(time.time()),
        "bundles": bundles,
        "skipped": skipped,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("wb") as fh:
        pickle.dump(payload, fh)
    print(f"Cached {len(bundles)} coins to {cache_path} in {time.time()-t0:.1f}s")
    return payload


def build_btc_regime_lookup(btc_1d: pd.DataFrame) -> tuple[list[int], list[float], list[float]]:
    times = btc_1d["time"].to_numpy(dtype=np.int64)
    highs = btc_1d["high"].to_numpy(dtype=np.float64)
    lows = btc_1d["low"].to_numpy(dtype=np.float64)
    closes = btc_1d["close"].to_numpy(dtype=np.float64)
    adx14 = _compute_adx(highs, lows, closes, 14)
    atr14 = _compute_atr(highs, lows, closes, 14)

    vis_times: list[int] = []
    adx_vals: list[float] = []
    atr_ratios: list[float] = []
    for i in range(len(times)):
        vis_times.append(int(times[i]) + 86400)
        adx_vals.append(float(adx14[i]))
        if i >= 20 and atr14[i] > 0.0:
            s = max(14, i - 60)
            hist = [float(x) for x in atr14[s : i + 1] if x > 0.0]
            med = statistics.median(hist) if hist else float(atr14[i])
            atr_ratios.append(float(atr14[i]) / med if med > 0.0 else 1.0)
        else:
            atr_ratios.append(1.0)
    return vis_times, adx_vals, atr_ratios


def get_btc_regime(
    lookup: tuple[list[int], list[float], list[float]],
    ts: int,
) -> tuple[float, float]:
    vis_times, adx_vals, atr_ratios = lookup
    idx = bisect.bisect_right(vis_times, ts) - 1
    if idx < 0:
        return 0.0, 1.0
    return adx_vals[idx], atr_ratios[idx]


def build_rolling_switcher(
    pools: dict[str, list[tuple[str, Any]]],
    candidates: list[str],
    start_sec: int,
    end_sec: int,
    block_days: int = 30,
    allow_cash: bool = False,
) -> tuple[list[tuple[str, Any]], list[tuple[str, str, str]]]:
    """Strictly causal rolling 30d auto-switcher scoring only already-closed trades."""
    block_sec = block_days * 86400
    out: list[tuple[str, Any]] = []
    decisions: list[tuple[str, str, str]] = []

    cursor = start_sec
    while cursor < end_sec:
        blk_end = min(end_sec, cursor + block_sec)
        lookback_start = cursor - block_sec
        scores: dict[str, float] = {}
        for name in candidates:
            r_sum = sum(
                float(t.net_r)
                for _, t in pools[name]
                if lookback_start <= t.exit_time < cursor
            )
            scores[name] = r_sum

        best_name = max(candidates, key=lambda nm: scores[nm])
        if allow_cash and scores[best_name] <= 0.0:
            picked = "CASH"
        else:
            picked = best_name
            out.extend(
                (s, t) for s, t in pools[picked] if cursor <= t.entry_time < blk_end
            )

        lbl = datetime.fromtimestamp(cursor, tz=timezone.utc).strftime("%Y-%m-%d")
        sc_txt = " ".join(f"{k}={v:+.1f}R" for k, v in scores.items())
        decisions.append((lbl, picked, sc_txt))
        cursor = blk_end

    return out, decisions


def build_weather_switcher(
    c6_rr: list[tuple[str, Any]],
    c6_sd: list[tuple[str, Any]],
    regime_lookup: tuple[list[int], list[float], list[float]],
    mode: str,
) -> list[tuple[str, Any]]:
    """Switch causally between SD -4.0, Fixed 4.5R, and CASH based on closed BTC 1D regime."""
    out: list[tuple[str, Any]] = []
    if mode == "adx_sd_rr_cash":
        for s, t in c6_sd:
            adx, _ = get_btc_regime(regime_lookup, t.entry_time)
            if adx >= 25.0:
                out.append((s, t))
        for s, t in c6_rr:
            adx, _ = get_btc_regime(regime_lookup, t.entry_time)
            if 15.0 <= adx < 25.0:
                out.append((s, t))
    elif mode == "adx_sd_rr":
        for s, t in c6_sd:
            adx, _ = get_btc_regime(regime_lookup, t.entry_time)
            if adx >= 25.0:
                out.append((s, t))
        for s, t in c6_rr:
            adx, _ = get_btc_regime(regime_lookup, t.entry_time)
            if adx < 25.0:
                out.append((s, t))
    elif mode == "atr_sd_rr_cash":
        for s, t in c6_sd:
            _, ar = get_btc_regime(regime_lookup, t.entry_time)
            if ar >= 1.15:
                out.append((s, t))
        for s, t in c6_rr:
            _, ar = get_btc_regime(regime_lookup, t.entry_time)
            if 0.75 <= ar < 1.15:
                out.append((s, t))
    return out


def simulate_adaptive_window(
    trades_with_sym: list[tuple[str, Any]],
    start_usd: float = 50.0,
    risk_usd: float = 1.0,
    max_concurrent: int = 3,
    equity_brake: bool = False,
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
    recent_r: deque[float] = deque(maxlen=8)
    brake_active = False
    busted = False

    def _settle_until(ts_limit: int) -> None:
        nonlocal equity, peak, max_dd_usd, max_dd_pct, open_trades, brake_active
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
            recent_r.append(float(tr_c.net_r))
            if equity > peak:
                peak = equity
            dd_u = peak - equity
            dd_p = (dd_u / peak * 100.0) if peak > 0 else 100.0
            if dd_u > max_dd_usd:
                max_dd_usd = dd_u
            if dd_p > max_dd_pct:
                max_dd_pct = dd_p
            if equity_brake:
                if not brake_active and (dd_u >= 8.0 or (len(recent_r) >= 8 and sum(recent_r) < -3.0)):
                    brake_active = True
                elif brake_active and dd_u <= 4.0 and sum(recent_r) >= 0.0:
                    brake_active = False
        open_trades = still

    for sym, tr in filtered:
        _settle_until(tr.entry_time)
        if equity <= 0.0:
            busted = True
            open_trades = []
            break
        if len(open_trades) >= max_concurrent:
            continue
        cur_risk = risk_usd * 0.5 if (equity_brake and brake_active) else risk_usd
        actual_risk = min(cur_risk, equity)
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
        "max_dd_usd": round(max_dd_usd, 2),
        "max_dd_pct": round(max_dd_pct, 1),
        "worst_day": round(wd, 2),
        "busted": busted,
        "by_month": dict(sorted(by_month.items())),
    }


def simulate_adaptive_median(
    trades_with_sym: list[tuple[str, Any]],
    max_concurrent: int,
    equity_brake: bool = False,
    n_seeds: int = 50,
) -> dict[str, Any]:
    runs = [
        simulate_adaptive_window(
            trades_with_sym,
            start_usd=50.0,
            risk_usd=1.0,
            max_concurrent=max_concurrent,
            equity_brake=equity_brake,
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
        "dd_usd": round(statistics.median(r["max_dd_usd"] for r in runs), 2),
        "wd": round(statistics.median(r["worst_day"] for r in runs), 2),
        "win_pct": round(sum(1 for e in ends if e > 50.0) / n_seeds * 100.0, 0),
        "busts": sum(1 for r in runs if r["busted"]),
        "med_months": med_months,
    }


def _make_cfg(base: StrategyConfig, variant: str) -> StrategyConfig:
    c = base.model_copy(deep=True)
    c.ltf = "1h"
    c.htf = "1d"
    c.risk.initial_equity = 50.0
    c.risk.fixed_risk_usd = 1.0
    c.risk.risk_per_trade_pct = 2.0
    if variant == "base_rr":
        c.risk.tp_mode = "fixed_rr"
        c.risk.rr_ratio = 4.5
    elif variant == "c5_rr":
        c.risk.tp_mode = "fixed_rr"
        c.risk.rr_ratio = 4.5
        c.filters.min_sweep_vol_ratio = 1.3
        c.filters.require_btc_macro_filter = True
        c.filters.btc_macro_tf = "1d"
        c.filters.btc_macro_ema_period = 20
    elif variant == "c6_rr":
        c.risk.tp_mode = "fixed_rr"
        c.risk.rr_ratio = 4.5
        c.filters.require_premium_discount = True
        c.filters.min_sweep_vol_ratio = 1.3
        c.filters.require_btc_macro_filter = True
        c.filters.btc_macro_tf = "1d"
        c.filters.btc_macro_ema_period = 20
    elif variant == "c6_sd":
        c.risk.tp_mode = "sd_projection"
        c.risk.sd_level = 4.0
        c.risk.sd_lookback_bars = 24
        c.risk.sd_min_rr = 1.5
        c.filters.require_premium_discount = True
        c.filters.min_sweep_vol_ratio = 1.3
        c.filters.require_btc_macro_filter = True
        c.filters.btc_macro_tf = "1d"
        c.filters.btc_macro_ema_period = 20
    return c


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--fetch-only", action="store_true")
    parser.add_argument("--top", type=int, default=30)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seeds", type=int, default=50)
    parser.add_argument("--cache", type=str, default=str(DEFAULT_CACHE))
    args = parser.parse_args()

    cache_path = Path(args.cache)
    if args.refresh or not cache_path.exists():
        payload = fetch_top30_180d(cache_path, target_count=args.top, workers=args.workers)
    else:
        with cache_path.open("rb") as fh:
            payload = pickle.load(fh)
        print(f"Loaded cached Top-{len(payload['bundles'])} 180d bundle from {cache_path}")

    if args.fetch_only:
        return

    bundles: dict[str, dict[str, pd.DataFrame]] = payload["bundles"]
    now_sec = int(payload["fetch_time"])
    min_1h_start = max(int(d["1h"]["time"].iloc[0]) for d in bundles.values())
    start_180_sec = max(now_sec - 180 * 86400, min_1h_start + 5 * 86400)
    oos_split_sec = now_sec - 30 * 86400
    oos_days = (oos_split_sec - start_180_sec) / 86400.0

    def _fmt_d(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")

    print(f"Coins ({len(bundles)}): {', '.join(s.split('/')[0] for s in bundles.keys())}")
    print(f"UNSEEN OOS: {_fmt_d(start_180_sec)} -> {_fmt_d(oos_split_sec)} ({oos_days:.1f}d)")
    print(f"LAST 30D:   {_fmt_d(oos_split_sec)} -> {_fmt_d(now_sec)} (30.0d)")

    base = StrategyConfig.model_validate_json(
        Path("strategies/ict_2022_1h_1d_ce.json").read_text(encoding="utf-8")
    )
    pools = {
        nm: collect_trades(bundles, _make_cfg(base, nm))
        for nm in ("base_rr", "c5_rr", "c6_rr", "c6_sd")
    }
    regime_lookup = build_btc_regime_lookup(bundles["BTC/USDT:USDT"]["1d"])

    a1_no_cash, dec_a1 = build_rolling_switcher(
        pools, ["c6_rr", "c6_sd", "c5_rr"], start_180_sec, now_sec + 86400, block_days=30, allow_cash=False
    )
    a1_cash, dec_a1c = build_rolling_switcher(
        pools, ["c6_rr", "c6_sd", "c5_rr"], start_180_sec, now_sec + 86400, block_days=30, allow_cash=True
    )
    a2_adx_cash = build_weather_switcher(pools["c6_rr"], pools["c6_sd"], regime_lookup, "adx_sd_rr_cash")
    a2_adx = build_weather_switcher(pools["c6_rr"], pools["c6_sd"], regime_lookup, "adx_sd_rr")
    a2_atr_cash = build_weather_switcher(pools["c6_rr"], pools["c6_sd"], regime_lookup, "atr_sd_rr_cash")

    strategies: list[tuple[str, list[tuple[str, Any]], bool]] = [
        ("S0. Baseline Fixed 4.5R", pools["base_rr"], False),
        ("S1. C5 Fixed 4.5R (Vol+BTC1D)", pools["c5_rr"], False),
        ("S2. C6 Fixed 4.5R (Saved)", pools["c6_rr"], False),
        ("S3. C6 SD -4.0", pools["c6_sd"], False),
        ("A1a. Rolling 30d Auto-Switch", a1_no_cash, False),
        ("A1b. Rolling 30d + CASH Pause", a1_cash, False),
        ("A2a. BTC ADX Weather+CASH", a2_adx_cash, False),
        ("A2b. BTC ADX Weather (NoCash)", a2_adx, False),
        ("A2c. BTC ATR Vol Weather+CASH", a2_atr_cash, False),
        ("A3a. C6 4.5R + Risk Brake", pools["c6_rr"], True),
        ("A3b. BTC ADX Weather + Brake", a2_adx, True),
    ]

    for w_label, w_start, w_end in [
        (f"UNSEEN OOS ({oos_days:.0f}d) — TOP {len(bundles)} COINS", start_180_sec, oos_split_sec),
        (f"LAST 30D (In-Sample) — TOP {len(bundles)} COINS", oos_split_sec, now_sec + 86400),
        (f"FULL ({oos_days+30:.0f}d) — TOP {len(bundles)} COINS", start_180_sec, now_sec + 86400),
    ]:
        print(f"\n=== {w_label} ===")
        print(
            f"{'Strategy':<30} | {'All Coins (Order-Free R)':<38} | "
            f"{'Max 3 Open ($50, $1/tr)':<37} | {'Max 5 Open ($50, $1/tr)'}"
        )
        print("-" * 140)
        for name, tr_pool, brake in strategies:
            wt = _in_window(tr_pool, w_start, w_end)
            ra = summarize_order_free(wt)
            m3 = simulate_adaptive_median(wt, max_concurrent=3, equity_brake=brake, n_seeds=args.seeds)
            m5 = simulate_adaptive_median(wt, max_concurrent=5, equity_brake=brake, n_seeds=args.seeds)
            print(
                f"{name:<30} | "
                f"{ra['trades']:>3}tr WR{ra['wr']:>4.1f}% PF{str(ra['pf']):>5} {ra['tot_r']:>+6.1f}R {ra['prof_coins']:>2}/{ra['coins']:<2} | "
                f"${m3['end_usd']:>6.2f} DD${m3['dd_usd']:>4.1f} W:{m3['win_pct']:>3.0f}% B:{m3['busts']:>2} | "
                f"${m5['end_usd']:>6.2f} DD${m5['dd_usd']:>4.1f} W:{m5['win_pct']:>3.0f}% B:{m5['busts']:>2}"
            )

    print("\n=== ROLLING 30-DAY AUTO-SWITCHER DECISIONS (A1b: With CASH Pause) ===")
    for blk_dt, picked, sc_txt in dec_a1c:
        print(f"  Block starting {blk_dt}: picked {picked:<6} | prior 30d closed: {sc_txt}")

    print("\n=== MONTH-BY-MONTH Median $ PnL (Max 3 Open, $50 start, $1/tr) ===")
    all_months: list[str] = []
    m_rows: list[tuple[str, dict[str, float]]] = []
    for name, tr_pool, brake in strategies:
        wt = _in_window(tr_pool, start_180_sec, now_sec + 86400)
        m3 = simulate_adaptive_median(wt, max_concurrent=3, equity_brake=brake, n_seeds=args.seeds)
        m_rows.append((name, m3["med_months"]))
        for mk in m3["med_months"]:
            if mk not in all_months:
                all_months.append(mk)
    all_months.sort()
    hdr = f"{'Strategy':<30} | " + " | ".join(f"{m:>7}" for m in all_months) + " |   Total"
    print(hdr)
    print("-" * len(hdr))
    for name, mm in m_rows:
        tot = sum(mm.get(m, 0.0) for m in all_months)
        vals = " | ".join(f"{mm.get(m, 0.0):>+7.2f}" for m in all_months)
        print(f"{name:<30} | {vals} | {tot:>+7.2f}")


if __name__ == "__main__":
    main()
