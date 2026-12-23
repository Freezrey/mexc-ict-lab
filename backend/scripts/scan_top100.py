"""Fast, polite Top-N MEXC Perpetual scanner (supports crypto-only & 30d head-to-head comparison)."""

from __future__ import annotations

import argparse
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

from backend.backtest.engine import run_backtest
from backend.backtest.schema import StrategyConfig
from backend.data.mexc_loader import OHLCV_COLUMNS, TIMEFRAME_SECONDS, clean_ohlcv_df

_thread_local = threading.local()

NON_CRYPTO_BASES = {
    "NVIDIA", "NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "GOOG", "META", "MSFT",
    "MSTR", "COIN", "PLTR", "HOOD", "AMD", "INTC", "NFLX", "BABA", "TSM", "ARM",
    "MU", "CRCL", "CRWV", "NBIS", "SKHY", "ORCL", "AVGO", "SMCI", "RDDT", "GME",
    "SOXL", "SOXS", "TQQQ", "SQQQ", "QQQ", "SPY", "IVV", "SPX500", "NAS100",
    "US30", "US100", "US500", "USTEC", "HK50", "JP225", "DE40",
    "GOLD", "XAU", "XAUT", "PAXG", "SILVER", "XAG", "PLATINUM", "XPT",
    "PALLADIUM", "XPD", "COPPER", "UKOIL", "USOIL", "WTI", "BRENT", "NGAS", "NATGAS",
    "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD", "CNH", "DXY", "USDX",
    "UVXY", "ANTHROPIC", "OPENAI", "TESLA", "EWY", "DRAM", "KORU", "SNXX", "MUU",
}


def _is_crypto_symbol(symbol: str) -> bool:
    base = symbol.split("/", 1)[0].upper()
    if base.endswith("STOCK") or base.endswith("ETF") or base.endswith("ON"):
        if base not in {"TON", "BON", "NEON", "AION", "MON", "RON", "MOON"}:
            if base.endswith("STOCK") or base.endswith("ETF"):
                return False
    if base in NON_CRYPTO_BASES:
        return False
    return True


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


def _ticker_quote_volume(ticker: dict[str, Any]) -> float:
    qv = ticker.get("quoteVolume")
    if qv is not None:
        try:
            return float(qv)
        except (TypeError, ValueError):
            pass
    info = ticker.get("info") or {}
    for key in ("amount24", "turnover", "quoteVolume"):
        if key in info and info[key] is not None:
            try:
                return float(info[key])
            except (TypeError, ValueError):
                pass
    try:
        bv = float(ticker.get("baseVolume") or 0.0)
        last = float(ticker.get("last") or 0.0)
        return bv * last
    except (TypeError, ValueError):
        return 0.0


def _fetch_single_tf(ex: ccxt.mexc, symbol: str, tf: str, limit: int) -> pd.DataFrame:
    tf_ms = TIMEFRAME_SECONDS[tf] * 1000
    since_ms = int(time.time() * 1000) - (limit + 5) * tf_ms
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            rows = ex.fetch_ohlcv(symbol, timeframe=tf, since=since_ms, limit=limit)
            if not rows:
                raise RuntimeError("empty OHLCV")
            return clean_ohlcv_df(pd.DataFrame(rows, columns=OHLCV_COLUMNS)).tail(limit).reset_index(drop=True)
        except Exception as exc:
            last_exc = exc
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"{symbol} {tf}: {last_exc}")


def _fetch_symbol_bundle(
    symbol: str,
    tf_specs: list[tuple[str, int]],
    shared_markets: dict[str, Any],
    markets_by_id: dict[str, Any],
) -> tuple[str, dict[str, pd.DataFrame] | None, str | None]:
    ex = _get_worker_exchange(shared_markets, markets_by_id)
    try:
        out: dict[str, pd.DataFrame] = {}
        for tf, lim in tf_specs:
            df = _fetch_single_tf(ex, symbol, tf, lim)
            min_req = 20 if tf == "1d" else 60
            if len(df) < min_req:
                return symbol, None, f"insufficient {tf} bars ({len(df)})"
            out[tf] = df
        return symbol, out, None
    except Exception as exc:
        return symbol, None, str(exc)


def _summarize(trades: list[tuple[str, Any]]) -> dict[str, Any]:
    total = len(trades)
    wins = [t for _, t in trades if t.net_r > 0]
    losses = [t for _, t in trades if t.net_r < 0]
    gp = sum(t.net_r for t in wins)
    gl = abs(sum(t.net_r for t in losses))
    pf = round(gp / gl, 3) if gl > 0 else (None if gp > 0 else 0.0)
    tot_r = sum(t.net_r for _, t in trades)
    exp_r = (tot_r / total) if total else 0.0
    wr = (len(wins) / total * 100.0) if total else 0.0
    avg_w = (sum(t.net_r for t in wins) / len(wins)) if wins else 0.0
    avg_l = (sum(t.net_r for t in losses) / len(losses)) if losses else 0.0
    return {
        "trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "wr": round(wr, 2),
        "avg_w": round(avg_w, 2),
        "avg_l": round(avg_l, 2),
        "pf": pf,
        "exp_r": round(exp_r, 4),
        "tot_r": round(tot_r, 2),
    }


def _build_crt_1h_4h_config(tp_mode: str, param: float) -> StrategyConfig:
    return StrategyConfig(
        name=f"crt_htf_fvg_1h_4h_{tp_mode}",
        title=f"Video CRT + 4H FVG Tap (1H/4H, {tp_mode})",
        description="Video-inspired 1H/4H CRT + 4H FVG tap + LTF zone tap + market_on_confirm CISD/CHoCH.",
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
            "killzones": ["asia", "london", "ny_am", "ny_pm", "off_session"],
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
        risk={
            "sl_mode": "swing_or_zone",
            "sl_buffer_pct": 0.001,
            "tp_mode": tp_mode,  # type: ignore[arg-type]
            "rr_ratio": param if tp_mode == "fixed_rr" else 4.0,
            "opposing_liquidity_min_rr": 3.0,
            "sd_level": param if tp_mode == "sd_projection" else 4.0,
            "sd_lookback_bars": 24,
            "sd_min_rr": 1.5,
            "max_bars_in_trade": 168,
            "risk_per_trade_pct": 1.0,
            "initial_equity": 10000.0,
        },
        execution={
            "entry_fee_bps": 2.0,
            "exit_fee_bps": 5.0,
            "slippage_bps": 2.0,
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan top N MEXC perpetual coins.")
    parser.add_argument("--strategy", type=str, default="strategies/ict_2022_1h_1d_ce.json")
    parser.add_argument("--mode", choices=["quick3d", "compare30d"], default="quick3d")
    parser.add_argument("--crypto-only", action="store_true")
    parser.add_argument("--top", type=int, default=100)
    parser.add_argument("--days", type=float, default=3.0)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    base_ict = StrategyConfig.model_validate_json(Path(args.strategy).read_text(encoding="utf-8"))

    t0 = time.time()
    kind_lbl = "crypto-only" if args.crypto_only else "all"
    print(f"Discovering top {args.top} active {kind_lbl} linear USDT perpetual swaps on MEXC...")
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
        if args.crypto_only and not _is_crypto_symbol(sym):
            excluded.append(sym.split("/", 1)[0])
            continue
        tk = tickers.get(sym)
        if not tk:
            continue
        ranked.append((sym, _ticker_quote_volume(tk)))
    ranked.sort(key=lambda x: x[1], reverse=True)
    top_symbols = [s for s, _ in ranked[: args.top]]
    print(
        f"Found {len(swap_symbols)} linear swaps (excluded {len(excluded)} non-crypto); "
        f"selected top {len(top_symbols)} by 24h volume."
    )
    if excluded:
        print(f"Sample excluded: {', '.join(excluded[:12])}")
    print(f"Top 5: {', '.join(top_symbols[:5])} | #{len(top_symbols)-4}-{len(top_symbols)}: {', '.join(top_symbols[-5:])}")

    if args.mode == "compare30d":
        tf_specs = [("1d", 120), ("4h", 350), ("1h", 1000)]
    else:
        tf_specs = [("1d", 120), ("1h", 400), ("15m", 450)]

    bundles: dict[str, dict[str, pd.DataFrame]] = {}
    failed: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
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

    now_sec = int(time.time())
    cutoff_sec = int(now_sec - args.days * 86400)
    mid_sec = int(cutoff_sec + (args.days * 86400) / 2.0)
    print(
        f"\nWindow: {datetime.fromtimestamp(cutoff_sec, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} "
        f"-> {datetime.fromtimestamp(now_sec, tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} ({args.days:g} days)"
    )

    if args.mode == "compare30d":
        run_specs: list[tuple[str, StrategyConfig]] = []
        for tp_mode, param, tlbl in [("fixed_rr", 4.5, "Fixed 4.5R"), ("sd_projection", 4.0, "SD -4.0")]:
            c = base_ict.model_copy(deep=True)
            c.ltf = "1h"
            c.htf = "1d"
            c.risk.tp_mode = tp_mode  # type: ignore[assignment]
            if tp_mode == "sd_projection":
                c.risk.sd_level = param
                c.risk.sd_lookback_bars = 24
                c.risk.sd_min_rr = 1.5
            else:
                c.risk.rr_ratio = param
            run_specs.append((f"ICT 2022 CE Sniper (1H/1D) | {tlbl}", c))
        run_specs.append(("Video CRT + 4H FVG Tap (1H/4H) | Fixed 4.0R", _build_crt_1h_4h_config("fixed_rr", 4.0)))
        run_specs.append(("Video CRT + 4H FVG Tap (1H/4H) | SD -4.0", _build_crt_1h_4h_config("sd_projection", 4.0)))
    else:
        run_specs = []
        for tf in ("1h", "15m"):
            for tp_mode, param, tlbl in [("fixed_rr", 4.5, "Fixed 4.5R"), ("sd_projection", 4.0, "SD -4.0")]:
                c = base_ict.model_copy(deep=True)
                c.ltf = tf
                c.htf = "1d"
                c.risk.tp_mode = tp_mode  # type: ignore[assignment]
                if tp_mode == "sd_projection":
                    c.risk.sd_level = param
                    c.risk.sd_lookback_bars = 24
                    c.risk.sd_min_rr = 1.5
                else:
                    c.risk.rr_ratio = param
                run_specs.append((f"{tf} | {tlbl}", c))

    for label, template_cfg in run_specs:
        all_t: list[tuple[str, Any]] = []
        closed_t: list[tuple[str, Any]] = []
        open_t: list[tuple[str, Any]] = []
        first_half: list[tuple[str, Any]] = []
        second_half: list[tuple[str, Any]] = []
        by_coin: dict[str, list[Any]] = defaultdict(list)
        by_day: dict[str, list[tuple[str, Any]]] = defaultdict(list)

        for sym, dmap in bundles.items():
            cfg = template_cfg.model_copy(deep=True)
            cfg.symbol = sym
            res = run_backtest(dmap[cfg.ltf], dmap[cfg.htf], cfg)
            recent = [tr for tr in res.trades if tr.entry_time >= cutoff_sec]
            for tr in recent:
                all_t.append((sym, tr))
                by_coin[sym].append(tr)
                day_key = datetime.fromtimestamp(tr.entry_time, tz=timezone.utc).strftime("%Y-%m-%d")
                by_day[day_key].append((sym, tr))
                if tr.entry_time < mid_sec:
                    first_half.append((sym, tr))
                else:
                    second_half.append((sym, tr))
                if tr.exit_reason == "END_OF_DATA":
                    open_t.append((sym, tr))
                else:
                    closed_t.append((sym, tr))

        s_all = _summarize(all_t)
        s_cl = _summarize(closed_t)
        s_op = _summarize(open_t)
        s_1h = _summarize(first_half)
        s_2h = _summarize(second_half)

        coin_totals = sorted(
            [(sym, sum(t.net_r for t in trs), len(trs)) for sym, trs in by_coin.items()],
            key=lambda x: x[1],
            reverse=True,
        )
        prof_coins = sum(1 for _, r, _ in coin_totals if r > 0)
        med_coin_r = statistics.median([r for _, r, _ in coin_totals]) if coin_totals else 0.0
        pct_prof = (prof_coins / len(coin_totals) * 100.0) if coin_totals else 0.0

        worst_day = ("--", 0.0, 0)
        best_day = ("--", 0.0, 0)
        if by_day:
            day_totals = [(d, sum(t.net_r for _, t in ts), len(ts)) for d, ts in by_day.items()]
            worst_day = min(day_totals, key=lambda x: x[1])
            best_day = max(day_totals, key=lambda x: x[1])

        print(f"\n=== {label} (coins traded: {len(coin_totals)}/{len(bundles)}) ===")
        print(
            f"  CLOSED ONLY:  {s_cl['trades']} tr ({s_cl['wins']}W/{s_cl['losses']}L) "
            f"WR={s_cl['wr']}% avgW={s_cl['avg_w']:+.2f}R avgL={s_cl['avg_l']:+.2f}R "
            f"PF={s_cl['pf']} expR={s_cl['exp_r']:+.4f}R totR={s_cl['tot_r']:+.2f}R"
        )
        print(
            f"  STILL OPEN:   {s_op['trades']} tr (unrealized totR={s_op['tot_r']:+.2f}R, avg={s_op['exp_r']:+.2f}R)"
        )
        print(
            f"  ALL COMBINED: {s_all['trades']} tr ({s_all['wins']}W/{s_all['losses']}L) "
            f"WR={s_all['wr']}% PF={s_all['pf']} expR={s_all['exp_r']:+.4f}R totR={s_all['tot_r']:+.2f}R"
        )
        print(
            f"  1ST 15D:      {s_1h['trades']} tr WR={s_1h['wr']}% PF={s_1h['pf']} expR={s_1h['exp_r']:+.4f}R totR={s_1h['tot_r']:+.2f}R"
        )
        print(
            f"  2ND 15D:      {s_2h['trades']} tr WR={s_2h['wr']}% PF={s_2h['pf']} expR={s_2h['exp_r']:+.4f}R totR={s_2h['tot_r']:+.2f}R"
        )
        print(
            f"  BREADTH:      {prof_coins}/{len(coin_totals)} coins profitable ({pct_prof:.1f}%), median coin={med_coin_r:+.2f}R"
        )
        print(
            f"  BEST/WORST D: best={best_day[0]} ({best_day[1]:+.2f}R/{best_day[2]} tr) | worst={worst_day[0]} ({worst_day[1]:+.2f}R/{worst_day[2]} tr)"
        )
        if coin_totals:
            top5 = ", ".join(f"{s.split('/')[0]}({r:+.2f}R/{n})" for s, r, n in coin_totals[:5])
            bot5 = ", ".join(f"{s.split('/')[0]}({r:+.2f}R/{n})" for s, r, n in coin_totals[-5:])
            print(f"  Best 5:       {top5}")
            print(f"  Worst 5:      {bot5}")

    if failed:
        print(f"\nSkipped {len(failed)} symbols: " + ", ".join(s for s, _ in failed[:15]))


if __name__ == "__main__":
    main()
