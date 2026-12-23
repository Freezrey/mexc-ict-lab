"""CLI entrypoint for the MEXC Cross-Margin Paper Trading Simulator."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.paper.mexc_simulator import (
    DEFAULT_MAX_OPEN,
    DEFAULT_STRATEGY_PATH,
    DEFAULT_TOP_N,
    reset_paper_state,
    run_live_paper_scan,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one MEXC Cross-Margin paper-trading scan.")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP_N, help="Top N crypto-only coins to scan")
    parser.add_argument("--max-open", type=int, default=DEFAULT_MAX_OPEN, help="Max concurrent open trades")
    parser.add_argument("--strategy", type=str, default=str(DEFAULT_STRATEGY_PATH))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--reset", action="store_true", help="Reset paper account to $50.00 before scanning")
    parser.add_argument("--reset-only", action="store_true", help="Only reset paper account to $50.00")
    args = parser.parse_args()

    if args.reset or args.reset_only:
        reset_paper_state(initial_equity=50.0, risk_usd=1.0, max_open=args.max_open)
        print("Paper account reset to $50.00 Cross-Margin ($1.00 SL risk/trade).")
        if args.reset_only:
            return

    dash = run_live_paper_scan(
        top_n=args.top,
        strategy_path=args.strategy,
        max_open=args.max_open,
        workers=args.workers,
    )
    m = dash["metrics"]
    bm = dash.get("btc_macro") or {}
    scan_utc = (
        datetime.fromtimestamp(dash["last_scan_at"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if dash.get("last_scan_at")
        else "--"
    )
    print(f"\n=== MEXC PAPER TRADE SCAN @ {scan_utc} (Watchlist: {dash['watchlist_count']} coins) ===")
    print(
        f"BTC 1D Macro: {str(bm.get('bias') or 'unknown').upper()} "
        f"(close={bm.get('close')} vs EMA20={bm.get('ema')})"
    )
    print(
        f"Wallet: ${m['wallet_balance']:.2f} | Equity: ${m['total_equity']:.2f} (uPnL ${m['unrealized_pnl_usd']:+.2f}) | "
        f"Net: ${m['net_usd']:+.2f} ({m['net_pct']:+.1f}%)"
    )
    print(
        f"Margin Used: ${m['used_margin_usd']:.2f} | Free: ${m['free_margin_usd']:.2f} | "
        f"Eff Lev: {m['effective_leverage']:.2f}x | DD: ${m['max_drawdown_usd']:.2f} ({m['max_drawdown_pct']:.1f}%)"
    )
    print(
        f"Trades: Open={m['open_count']}/{dash['max_open']} | Pending={m['pending_count']} | "
        f"Closed={m['closed_count']} (WR {m['win_rate']:.1f}%, PF {m['profit_factor']}) | "
        f"Fees=${m['total_fees_usd']:.3f} | Funding=${m['total_funding_usd']:+.3f}"
    )
    if dash["open_positions"]:
        print("\nOpen Positions:")
        for p in dash["open_positions"]:
            print(
                f"  #{p['id']} {p['symbol'].split('/')[0]} {p['direction'].upper()} @ {p['entry_price']} "
                f"| SL {p['sl_price']} | TP {p['tp_price']} | Notional ${p['notional_usd']:.2f} "
                f"({p['max_leverage']:.0f}x) | uPnL ${p.get('unrealized_pnl_usd', 0):+.2f}"
            )
    if dash["pending_orders"]:
        print("\nPending 50% CE Limits:")
        for o in dash["pending_orders"]:
            print(
                f"  {o['id']} {o['symbol'].split('/')[0]} {o['direction'].upper()} @ {o['entry_price']} "
                f"| SL {o['sl_price']} | TP {o['tp_price']} | Est ${o['est_notional_usd']:.2f}"
            )
    if dash.get("skipped_notes"):
        print("\nNotes:")
        for n in dash["skipped_notes"][-5:]:
            print(f"  - {n}")


if __name__ == "__main__":
    main()
