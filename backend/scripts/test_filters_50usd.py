"""$50 starting / $1-per-trade chronological portfolio simulator & researched filter ablation."""

from __future__ import annotations

import argparse
import pickle
import random
import statistics
import sys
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

from backend.backtest.engine import run_backtest
from backend.backtest.schema import StrategyConfig
from backend.scripts.scan_top100 import (
    _fetch_symbol_bundle,
    _is_crypto_symbol,
    _ticker_quote_volume,
)

DEFAULT_CACHE = Path(
    r"C:\Users\Franz Rey\.gemini\antigravity\brain\59334829-ff6a-4f13-bd96-7c8d4dc7dc5c\scratch\top100_30d.pkl"
)


def fetch_top100_bundle(top_n: int, workers: int, cache_path: Path) -> dict[str, Any]:
    t0 = time.time()
    print(f"Fetching top {top_n} crypto-only linear USDT perpetuals from MEXC (1d, 4h, 1h)...")
    master = ccxt.mexc({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    markets = master.load_markets()
    swap_symbols = [
        sym
        for sym, m in markets.items()
        if m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("active", True)
    ]
    tickers = master.fetch_tickers(swap_symbols) if len(swap_symbols) <= 300 else master.fetch_tickers()
    ranked: list[tuple[str, float]] = []
    excluded: list[str] = []
    for sym in swap_symbols:
        if not _is_crypto_symbol(sym):
            excluded.append(sym.split("/", 1)[0])
            continue
        tk = tickers.get(sym)
        if not tk:
            continue
        ranked.append((sym, _ticker_quote_volume(tk)))
    ranked.sort(key=lambda x: x[1], reverse=True)
    top_symbols = [s for s, _ in ranked[:top_n]]
    if "BTC/USDT:USDT" not in top_symbols:
        top_symbols.insert(0, "BTC/USDT:USDT")
    print(f"Selected {len(top_symbols)} crypto-only swaps (excluded {len(excluded)} non-crypto).")

    tf_specs = [("1d", 120), ("4h", 350), ("1h", 1000)]
    bundles: dict[str, dict[str, pd.DataFrame]] = {}
    failed: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            pool.submit(_fetch_symbol_bundle, sym, tf_specs, markets, master.markets_by_id)
            for sym in top_symbols
        ]
        done = 0
        for fut in as_completed(futs):
            sym, data, err = fut.result()
            done += 1
            if data is not None:
                bundles[sym] = data
            else:
                failed.append((sym, err or "unknown"))
            if done % 25 == 0 or done == len(top_symbols):
                print(
                    f"  Fetched {done}/{len(top_symbols)} (ok={len(bundles)}, skipped={len(failed)}) [{time.time()-t0:.1f}s]"
                )

    payload = {
        "fetch_time": int(time.time()),
        "bundles": bundles,
        "failed": failed,
        "excluded_count": len(excluded),
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("wb") as fh:
        pickle.dump(payload, fh)
    print(f"Cached {len(bundles)} symbols to {cache_path}")
    return payload


def summarize_all_trades_r(
    trades_with_sym: list[tuple[str, Any]],
    cutoff_sec: int,
    mid_sec: int,
) -> dict[str, Any]:
    """Order- and equity-independent per-trade statistics across all 100 coins."""
    recent = [(sym, tr) for sym, tr in trades_with_sym if tr.entry_time >= cutoff_sec]
    total = len(recent)
    wins = [float(tr.net_r) for _, tr in recent if tr.net_r > 0]
    losses = [float(tr.net_r) for _, tr in recent if tr.net_r < 0]
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = round(gp / gl, 3) if gl > 0 else (None if gp > 0 else 0.0)
    tot_r = sum(float(tr.net_r) for _, tr in recent)
    exp_r = (tot_r / total) if total else 0.0
    wr = (len(wins) / total * 100.0) if total else 0.0
    h1_r = sum(float(tr.net_r) for _, tr in recent if tr.entry_time < mid_sec)
    h2_r = sum(float(tr.net_r) for _, tr in recent if tr.entry_time >= mid_sec)

    by_coin: dict[str, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    for sym, tr in recent:
        by_coin[sym] += float(tr.net_r)
        dk = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc).strftime("%Y-%m-%d")
        by_day[dk] += float(tr.net_r)
    prof_coins = sum(1 for v in by_coin.values() if v > 0)
    worst_day_r = min(by_day.values()) if by_day else 0.0
    return {
        "trades": total,
        "coins": len(by_coin),
        "prof_coins": prof_coins,
        "wr": round(wr, 1),
        "pf": pf,
        "exp_r": round(exp_r, 3),
        "tot_r": round(tot_r, 1),
        "h1_r": round(h1_r, 1),
        "h2_r": round(h2_r, 1),
        "worst_day_r": round(worst_day_r, 1),
    }


def simulate_portfolio_50usd(
    trades_with_sym: list[tuple[str, Any]],
    cutoff_sec: int,
    mid_sec: int,
    start_usd: float = 50.0,
    risk_usd: float = 1.0,
    max_concurrent: int = 5,
    daily_loss_cap_usd: float | None = None,
    tie_seed: int | None = None,
) -> dict[str, Any]:
    """Chronological fixed-risk portfolio simulation across multiple coins."""
    filtered = [(sym, tr) for sym, tr in trades_with_sym if tr.entry_time >= cutoff_sec]
    if tie_seed is None:
        filtered.sort(key=lambda item: (item[1].entry_time, item[0]))
    else:
        rng = random.Random(tie_seed)
        tagged = [(item[1].entry_time, rng.random(), item) for item in filtered]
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
        still_open = []
        closing = []
        for item in open_trades:
            if item[1].exit_time <= ts_limit:
                closing.append(item)
            else:
                still_open.append(item)
        closing.sort(key=lambda x: (x[1].exit_time, x[0]))
        for sym_c, tr_c, pnl_c in closing:
            equity += pnl_c
            day_c = datetime.fromtimestamp(tr_c.exit_time, tz=timezone.utc).strftime("%Y-%m-%d")
            daily_realized[day_c] += pnl_c
            if equity > peak:
                peak = equity
            dd_usd = peak - equity
            dd_pct = (dd_usd / peak * 100.0) if peak > 0 else 100.0
            if dd_usd > max_dd_usd:
                max_dd_usd = dd_usd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
        open_trades = still_open

    for sym, tr in filtered:
        _settle_until(tr.entry_time)
        if equity <= 0.0:
            busted = True
            open_trades = []
            break
        if len(open_trades) >= max_concurrent:
            continue
        day_key = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc).strftime("%Y-%m-%d")
        if daily_loss_cap_usd is not None and daily_realized[day_key] <= -daily_loss_cap_usd:
            continue
        actual_risk = min(risk_usd, equity)
        pnl_usd = float(tr.net_r) * actual_risk
        open_trades.append((sym, tr, pnl_usd))
        taken.append((sym, tr, pnl_usd))

    if not busted:
        _settle_until(10**12)
        if equity <= 0.0:
            busted = True
            equity = 0.0

    total = len(taken)
    wins = [p for _, _, p in taken if p > 0]
    losses = [p for _, _, p in taken if p < 0]
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = round(gp / gl, 3) if gl > 0 else (None if gp > 0 else 0.0)
    wr = (len(wins) / total * 100.0) if total else 0.0
    h1_pnl = sum(p for _, tr, p in taken if tr.entry_time < mid_sec)
    h2_pnl = sum(p for _, tr, p in taken if tr.entry_time >= mid_sec)

    by_entry_day: dict[str, float] = defaultdict(float)
    for _, tr, p in taken:
        dk = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc).strftime("%Y-%m-%d")
        by_entry_day[dk] += p
    worst_day = min(by_entry_day.items(), key=lambda x: x[1]) if by_entry_day else ("--", 0.0)

    return {
        "trades": total,
        "wr": round(wr, 1),
        "pf": pf,
        "end_usd": round(max(0.0, equity), 2),
        "net_usd": round(max(0.0, equity) - start_usd, 2),
        "max_dd_usd": round(max_dd_usd, 2),
        "max_dd_pct": round(max_dd_pct, 1),
        "h1_usd": round(h1_pnl, 2),
        "h2_usd": round(h2_pnl, 2),
        "worst_day": (worst_day[0], round(worst_day[1], 2)),
        "busted": busted,
    }


def simulate_tie_averaged(
    trades_with_sym: list[tuple[str, Any]],
    cutoff_sec: int,
    mid_sec: int,
    max_concurrent: int = 5,
    daily_loss_cap_usd: float | None = None,
    n_seeds: int = 50,
) -> dict[str, Any]:
    """Run N random same-timestamp tie-break orderings to remove alphabetical luck."""
    runs = [
        simulate_portfolio_50usd(
            trades_with_sym,
            cutoff_sec,
            mid_sec,
            start_usd=50.0,
            risk_usd=1.0,
            max_concurrent=max_concurrent,
            daily_loss_cap_usd=daily_loss_cap_usd,
            tie_seed=seed,
        )
        for seed in range(n_seeds)
    ]
    med_end = statistics.median(r["end_usd"] for r in runs)
    med_dd = statistics.median(r["max_dd_usd"] for r in runs)
    med_dd_pct = statistics.median(r["max_dd_pct"] for r in runs)
    med_wr = statistics.median(r["wr"] for r in runs)
    med_tr = int(statistics.median(r["trades"] for r in runs))
    med_h1 = statistics.median(r["h1_usd"] for r in runs)
    med_h2 = statistics.median(r["h2_usd"] for r in runs)
    med_wd = statistics.median(r["worst_day"][1] for r in runs)
    win_runs = sum(1 for r in runs if r["end_usd"] > 50.0)
    bust_runs = sum(1 for r in runs if r["busted"])
    pfs = [r["pf"] for r in runs if r["pf"] is not None]
    med_pf = round(statistics.median(pfs), 2) if pfs else 0.0
    return {
        "trades": med_tr,
        "wr": round(med_wr, 1),
        "pf": med_pf,
        "end_usd": round(med_end, 2),
        "max_dd_usd": round(med_dd, 2),
        "max_dd_pct": round(med_dd_pct, 1),
        "h1_usd": round(med_h1, 1),
        "h2_usd": round(med_h2, 1),
        "worst_day_usd": round(med_wd, 2),
        "pct_prof_runs": round(win_runs / n_seeds * 100.0, 0),
        "bust_runs": bust_runs,
        "p10_end": round(sorted(r["end_usd"] for r in runs)[int(0.1 * n_seeds)], 2),
        "p90_end": round(sorted(r["end_usd"] for r in runs)[int(0.9 * n_seeds)], 2),
    }


def collect_trades(
    bundles: dict[str, dict[str, pd.DataFrame]],
    cfg_template: StrategyConfig,
) -> list[tuple[str, Any]]:
    btc_macro_df = None
    if cfg_template.filters.require_btc_macro_filter and "BTC/USDT:USDT" in bundles:
        btc_macro_df = bundles["BTC/USDT:USDT"].get(cfg_template.filters.btc_macro_tf)
    out: list[tuple[str, Any]] = []
    for sym, dmap in bundles.items():
        cfg = cfg_template.model_copy(deep=True)
        cfg.symbol = sym
        extra = {"BTC_MACRO": btc_macro_df} if btc_macro_df is not None else None
        res = run_backtest(dmap[cfg.ltf], dmap[cfg.htf], cfg, extra_tfs=extra)
        for tr in res.trades:
            out.append((sym, tr))
    return out


def _make_base(base: StrategyConfig, tp_mode: str, tp_param: float) -> StrategyConfig:
    c = base.model_copy(deep=True)
    c.ltf = "1h"
    c.htf = "1d"
    c.risk.initial_equity = 50.0
    c.risk.fixed_risk_usd = 1.0
    c.risk.risk_per_trade_pct = 2.0
    c.risk.tp_mode = tp_mode  # type: ignore[assignment]
    if tp_mode == "sd_projection":
        c.risk.sd_level = tp_param
        c.risk.sd_lookback_bars = 24
        c.risk.sd_min_rr = 1.5
    else:
        c.risk.rr_ratio = tp_param
    return c


def make_individual_variants(
    base: StrategyConfig, tp_mode: str, tp_param: float
) -> list[tuple[str, StrategyConfig, float | None]]:
    def _cfg() -> StrategyConfig:
        return _make_base(base, tp_mode, tp_param)

    out: list[tuple[str, StrategyConfig, float | None]] = []
    out.append(("01. Baseline (No Extra Filter)", _cfg(), None))

    c = _cfg(); c.filters.require_premium_discount = True
    out.append(("02. + Premium/Discount (50% EQ)", c, None))

    c = _cfg(); c.filters.require_ote = True
    out.append(("03. + OTE Zone (62-79% Fib)", c, None))

    c = _cfg(); c.filters.min_displacement_body_ratio = 0.60
    out.append(("04. + Disp Body >= 60%", c, None))

    c = _cfg(); c.filters.min_displacement_body_ratio = 0.60; c.filters.min_displacement_atr_mult = 1.2
    out.append(("05. + Disp Body>=60% & >=1.2x ATR", c, None))

    c = _cfg(); c.filters.min_adx = 20.0
    out.append(("06. + ADX(14) >= 20", c, None))

    c = _cfg(); c.filters.min_adx = 25.0
    out.append(("07. + ADX(14) >= 25", c, None))

    c = _cfg(); c.filters.require_ema_alignment = True
    out.append(("08. + EMA 20/50 Alignment", c, None))

    c = _cfg(); c.filters.require_btc_macro_filter = True; c.filters.btc_macro_tf = "4h"; c.filters.btc_macro_ema_period = 50
    out.append(("09. + BTC 4H EMA-50 Macro", c, None))

    c = _cfg(); c.filters.require_btc_macro_filter = True; c.filters.btc_macro_tf = "1d"; c.filters.btc_macro_ema_period = 20
    out.append(("10. + BTC 1D EMA-20 Macro", c, None))

    c = _cfg(); c.filters.min_sweep_vol_ratio = 1.3
    out.append(("11. + Sweep Vol >= 1.3x Avg", c, None))

    c = _cfg(); c.filters.killzones = ["london", "ny_am", "ny_pm"]
    out.append(("12. + Killzones (LDN+NY Only)", c, None))

    out.append(("13. + Daily Loss Cap (-$3/day)", _cfg(), 3.0))
    return out


def make_combo_variants(
    base: StrategyConfig, tp_mode: str, tp_param: float
) -> list[tuple[str, StrategyConfig, float | None]]:
    def _cfg() -> StrategyConfig:
        return _make_base(base, tp_mode, tp_param)

    combos: list[tuple[str, StrategyConfig, float | None]] = []

    combos.append(("00. Baseline (No Extra Filter)", _cfg(), None))

    # Combinations built strictly from the 4 filters that individually improved ALL-COIN R & H2
    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_sweep_vol_ratio = 1.3
    combos.append(("C1. Prem/Disc + SweepVol>=1.3x", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_displacement_body_ratio = 0.60
    c.filters.min_displacement_atr_mult = 1.2
    combos.append(("C2. Prem/Disc + Disp(60%+1.2ATR)", c, None))

    c = _cfg()
    c.filters.min_sweep_vol_ratio = 1.3
    c.filters.min_displacement_body_ratio = 0.60
    c.filters.min_displacement_atr_mult = 1.2
    combos.append(("C3. SweepVol1.3x + Disp(60%+1.2A)", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.require_btc_macro_filter = True
    c.filters.btc_macro_tf = "1d"
    c.filters.btc_macro_ema_period = 20
    combos.append(("C4. Prem/Disc + BTC 1D EMA-20", c, None))

    c = _cfg()
    c.filters.min_sweep_vol_ratio = 1.3
    c.filters.require_btc_macro_filter = True
    c.filters.btc_macro_tf = "1d"
    c.filters.btc_macro_ema_period = 20
    combos.append(("C5. SweepVol1.3x + BTC 1D EMA20", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_sweep_vol_ratio = 1.3
    c.filters.require_btc_macro_filter = True
    c.filters.btc_macro_tf = "1d"
    c.filters.btc_macro_ema_period = 20
    combos.append(("C6. PD + Vol1.3x + BTC 1D EMA20", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_displacement_body_ratio = 0.60
    c.filters.min_displacement_atr_mult = 1.2
    c.filters.min_sweep_vol_ratio = 1.3
    combos.append(("C7. PD + Disp1.2ATR + Vol1.3x", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_sweep_vol_ratio = 1.3
    c.filters.killzones = ["london", "ny_am", "ny_pm"]
    combos.append(("C8. PD + Vol1.3x + LDN/NY KZ", c, None))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_sweep_vol_ratio = 1.3
    c.filters.require_btc_macro_filter = True
    c.filters.btc_macro_tf = "1d"
    c.filters.btc_macro_ema_period = 20
    combos.append(("C9. C6 + DailyCap (-$3/day)", c, 3.0))

    c = _cfg()
    c.filters.require_premium_discount = True
    c.filters.min_displacement_body_ratio = 0.60
    c.filters.min_displacement_atr_mult = 1.2
    c.filters.require_btc_macro_filter = True
    c.filters.btc_macro_tf = "1d"
    c.filters.btc_macro_ema_period = 20
    combos.append(("C10. PD + Disp1.2A + BTC1D EMA20", c, None))

    return combos


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--top", type=int, default=100)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--days", type=float, default=30.0)
    parser.add_argument("--cache", type=str, default=str(DEFAULT_CACHE))
    parser.add_argument("--fetch-only", action="store_true")
    parser.add_argument("--mode", choices=["individual", "combos", "both"], default="both")
    parser.add_argument("--max-open", type=int, default=5)
    parser.add_argument("--seeds", type=int, default=50)
    args = parser.parse_args()

    cache_path = Path(args.cache)
    if args.refresh or not cache_path.exists():
        payload = fetch_top100_bundle(args.top, args.workers, cache_path)
    else:
        with cache_path.open("rb") as fh:
            payload = pickle.load(fh)
        print(f"Loaded cached bundle ({len(payload['bundles'])} symbols) from {cache_path}")

    if args.fetch_only:
        return

    bundles: dict[str, dict[str, pd.DataFrame]] = payload["bundles"]
    now_sec = int(payload["fetch_time"])
    cutoff_sec = int(now_sec - args.days * 86400)
    mid_sec = int(cutoff_sec + (args.days * 86400) / 2.0)

    print(
        f"Window: {datetime.fromtimestamp(cutoff_sec, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} "
        f"-> {datetime.fromtimestamp(now_sec, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} ({args.days:g} days)"
    )
    print(f"Coins: {len(bundles)} | Start $50.00 | Risk $1.00/trade | MaxOpen={args.max_open} | TieShuffles={args.seeds}")

    base = StrategyConfig.model_validate_json(
        Path("strategies/ict_2022_1h_1d_ce.json").read_text(encoding="utf-8")
    )

    sections = []
    if args.mode in ("individual", "both"):
        sections.append(("INDIVIDUAL FILTERS", make_individual_variants))
    if args.mode in ("combos", "both"):
        sections.append(("COMBINATIONS", make_combo_variants))

    for sec_name, builder in sections:
        for tp_mode, tp_param, tp_title in [
            ("fixed_rr", 4.5, "FIXED 4.5R"),
            ("sd_projection", 4.0, "SD -4.0"),
        ]:
            print(f"\n=== {sec_name} | ICT 2022 CE Sniper (1H/1D) — {tp_title} ===")
            print(
                f"{'Filter':<33} | "
                f"{'ALL 100 COINS (Order-Free R)':<53} | "
                f"50-Seed Median ($50 start, $1/tr, max {args.max_open} open)"
            )
            print("-" * 155)
            for name, cfg, dcap in builder(base, tp_mode, tp_param):
                raw_trades = collect_trades(bundles, cfg)
                all_r = summarize_all_trades_r(raw_trades, cutoff_sec, mid_sec)
                sim = simulate_tie_averaged(
                    raw_trades,
                    cutoff_sec,
                    mid_sec,
                    max_concurrent=args.max_open,
                    daily_loss_cap_usd=dcap,
                    n_seeds=args.seeds,
                )
                print(
                    f"{name:<33} | "
                    f"{all_r['trades']:>3}tr WR{all_r['wr']:>4.1f}% PF{str(all_r['pf']):>5} "
                    f"exp{all_r['exp_r']:>+.3f} H1/H2 {all_r['h1_r']:>+5.1f}/{all_r['h2_r']:>+5.1f} "
                    f"Br:{all_r['prof_coins']:>2}/{all_r['coins']:<2} | "
                    f"{sim['trades']:>3}tr PF{sim['pf']:>4.2f} End${sim['end_usd']:>6.2f} "
                    f"[p10 ${sim['p10_end']:.0f}-p90 ${sim['p90_end']:.0f}] "
                    f"DD${sim['max_dd_usd']:>4.1f}({sim['max_dd_pct']:>4.1f}%) "
                    f"H2${sim['h2_usd']:>+5.1f} WinRuns:{sim['pct_prof_runs']:>3.0f}% Bust:{sim['bust_runs']}"
                )


if __name__ == "__main__":
    main()
