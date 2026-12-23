import { useState } from 'react';
import { ExternalLink, Loader2, RefreshCw, RotateCcw, X } from 'lucide-react';
import type { PaperDashboardResponse, PaperPendingOrder, PaperPosition } from '../types/smc';

interface PaperTradePanelProps {
  data: PaperDashboardResponse | null;
  loading: boolean;
  scanning: boolean;
  error: string | null;
  onScanNow: () => void;
  onReset: () => void;
  onInspectPosition: (pos: PaperPosition, kind: 'open' | 'closed') => void;
  onInspectPending: (ord: PaperPendingOrder) => void;
  onClose: () => void;
}

function fmtUtc(ts: number | null | undefined): string {
  if (!ts) return '--';
  return new Date(ts * 1000).toISOString().replace('T', ' ').slice(5, 16);
}

function fmtP(p: number | undefined): string {
  if (p === undefined || Number.isNaN(p)) return '--';
  if (p >= 1000) return p.toFixed(1);
  if (p >= 10) return p.toFixed(2);
  if (p >= 0.1) return p.toFixed(4);
  return p.toFixed(6);
}

export function PaperTradePanel({
  data,
  loading,
  scanning,
  error,
  onScanNow,
  onReset,
  onInspectPosition,
  onInspectPending,
  onClose,
}: PaperTradePanelProps) {
  const [tab, setTab] = useState<'open' | 'pending' | 'closed'>('open');
  const m = data?.metrics;
  const bm = data?.btc_macro;

  return (
    <section className="h-[315px] bg-[#111827] border-t border-slate-700 flex flex-col shrink-0">
      {/* Header */}
      <div className="px-3 py-2 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-slate-100 uppercase tracking-wide">
            Paper Trade
          </span>
          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-sky-300 border border-slate-700">
            CROSS • MAX LEV • $1 SL
          </span>
          {bm?.bias && (
            <span
              className={`text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded border ${
                bm.bias === 'bullish'
                  ? 'bg-emerald-950 text-emerald-300 border-emerald-800/60'
                  : 'bg-rose-950 text-rose-300 border-rose-800/60'
              }`}
            >
              BTC 1D: {bm.bias === 'bullish' ? 'LONGS' : 'SHORTS'} ({bm.close} vs {bm.ema})
            </span>
          )}
          <span className="text-[10px] text-slate-400">
            Scan #{data?.scan_count ?? 0} • {fmtUtc(data?.last_scan_at)}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <a
            href="http://localhost:8000/paper/"
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-1 text-[11px] font-medium px-2 py-1 rounded bg-[#0b0f17] text-slate-300 border border-slate-700 hover:bg-slate-800"
          >
            <ExternalLink className="w-3 h-3" />
            <span>Full Dashboard</span>
          </a>
          <button
            type="button"
            onClick={onScanNow}
            disabled={scanning}
            className="flex items-center gap-1 text-[11px] font-semibold px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white cursor-pointer"
          >
            {scanning ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
            <span>{scanning ? 'Scanning Top 30...' : 'Run Scan Now'}</span>
          </button>
          <button
            type="button"
            onClick={onReset}
            title="Reset paper account to $50.00"
            className="flex items-center gap-1 text-[11px] px-2 py-1 rounded bg-[#0b0f17] text-slate-400 hover:text-rose-300 border border-slate-700 cursor-pointer"
          >
            <RotateCcw className="w-3 h-3" />
            <span>Reset</span>
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close paper trade panel"
            className="text-slate-400 hover:text-white cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      {m && (
        <div className="px-3 py-1.5 bg-[#0b0f17] border-b border-slate-800 flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px] tabular-nums shrink-0">
          <div>
            <span className="text-slate-500 mr-1">Wallet</span>
            <span className="font-semibold text-slate-100">${m.wallet_balance.toFixed(2)}</span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">Equity</span>
            <span className={`font-semibold ${m.total_equity >= m.initial_equity ? 'text-emerald-400' : 'text-rose-400'}`}>
              ${m.total_equity.toFixed(2)} ({m.net_usd >= 0 ? '+' : ''}${m.net_usd.toFixed(2)})
            </span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">uPnL</span>
            <span className={m.unrealized_pnl_usd >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
              {m.unrealized_pnl_usd >= 0 ? '+' : ''}${m.unrealized_pnl_usd.toFixed(2)}
            </span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">Margin</span>
            <span className="text-slate-200">
              ${m.used_margin_usd.toFixed(2)} / ${m.free_margin_usd.toFixed(2)} free
            </span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">WR / PF</span>
            <span className="text-slate-200">
              {m.win_rate}% / {m.profit_factor ?? '∞'}
            </span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">Max DD</span>
            <span className="text-slate-200">
              ${m.max_drawdown_usd.toFixed(2)} ({m.max_drawdown_pct}%)
            </span>
          </div>
          <div>
            <span className="text-slate-500 mr-1">Fees / Fund</span>
            <span className="text-slate-300">
              ${m.total_fees_usd.toFixed(3)} / {-m.total_funding_usd >= 0 ? '+' : ''}${(-m.total_funding_usd).toFixed(3)}
            </span>
          </div>
        </div>
      )}

      {error && (
        <div className="px-3 py-1.5 bg-rose-950/80 text-rose-200 text-xs border-b border-rose-800/60 shrink-0">
          {error}
        </div>
      )}

      {/* Tabs */}
      <div className="px-3 flex items-center gap-4 border-b border-slate-800 text-[11px] shrink-0">
        <button
          type="button"
          onClick={() => setTab('open')}
          className={`py-1.5 font-semibold border-b-2 cursor-pointer ${
            tab === 'open' ? 'text-blue-400 border-blue-500' : 'text-slate-400 border-transparent'
          }`}
        >
          Running ({data?.open_positions.length ?? 0}/{data?.max_open ?? 3})
        </button>
        <button
          type="button"
          onClick={() => setTab('pending')}
          className={`py-1.5 font-semibold border-b-2 cursor-pointer ${
            tab === 'pending' ? 'text-blue-400 border-blue-500' : 'text-slate-400 border-transparent'
          }`}
        >
          Pending Limits ({data?.pending_orders.length ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setTab('closed')}
          className={`py-1.5 font-semibold border-b-2 cursor-pointer ${
            tab === 'closed' ? 'text-blue-400 border-blue-500' : 'text-slate-400 border-transparent'
          }`}
        >
          Closed ({data?.closed_trades.length ?? 0})
        </button>
      </div>

      {/* Table body */}
      <div className="flex-1 overflow-auto min-h-0">
        {loading && !data ? (
          <div className="h-full flex items-center justify-center text-xs text-slate-400 gap-2">
            <Loader2 className="w-4 h-4 animate-spin text-blue-400" />
            <span>Loading paper trade state...</span>
          </div>
        ) : tab === 'open' ? (
          data?.open_positions.length ? (
            <table className="w-full text-[11px] tabular-nums">
              <thead className="bg-[#0f1623] text-slate-400 sticky top-0">
                <tr>
                  <th className="text-left px-3 py-1.5">Symbol</th>
                  <th className="text-left px-2 py-1.5">Side</th>
                  <th className="text-right px-2 py-1.5">Entry</th>
                  <th className="text-right px-2 py-1.5">Mark</th>
                  <th className="text-right px-2 py-1.5">SL</th>
                  <th className="text-right px-2 py-1.5">TP</th>
                  <th className="text-right px-2 py-1.5">Notional</th>
                  <th className="text-right px-2 py-1.5">Lev</th>
                  <th className="text-right px-2 py-1.5">uPnL</th>
                  <th className="text-right px-3 py-1.5">Entered</th>
                </tr>
              </thead>
              <tbody>
                {data.open_positions.map((p) => (
                  <tr
                    key={p.id}
                    onClick={() => onInspectPosition(p, 'open')}
                    className="border-b border-slate-800/70 hover:bg-blue-500/10 cursor-pointer"
                  >
                    <td className="px-3 py-1.5 font-semibold text-slate-100">{p.symbol.split('/')[0]}</td>
                    <td className={`px-2 py-1.5 uppercase font-semibold ${p.direction === 'long' ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {p.direction}
                    </td>
                    <td className="text-right px-2 py-1.5">{fmtP(p.entry_price)}</td>
                    <td className="text-right px-2 py-1.5">{fmtP(p.mark_price)}</td>
                    <td className="text-right px-2 py-1.5 text-rose-300">{fmtP(p.sl_price)}</td>
                    <td className="text-right px-2 py-1.5 text-emerald-300">{fmtP(p.tp_price)}</td>
                    <td className="text-right px-2 py-1.5">${p.notional_usd.toFixed(2)}</td>
                    <td className="text-right px-2 py-1.5">{p.max_leverage.toFixed(0)}x</td>
                    <td className={`text-right px-2 py-1.5 font-semibold ${(p.unrealized_pnl_usd ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {(p.unrealized_pnl_usd ?? 0) >= 0 ? '+' : ''}${(p.unrealized_pnl_usd ?? 0).toFixed(2)}
                    </td>
                    <td className="text-right px-3 py-1.5 text-slate-400">{fmtUtc(p.entry_time)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="h-full flex items-center justify-center text-xs text-slate-500">
              No running trades yet — click Run Scan Now to check closed 1H candles across Top {data?.watchlist_count || 30} crypto coins.
            </div>
          )
        ) : tab === 'pending' ? (
          data?.pending_orders.length ? (
            <table className="w-full text-[11px] tabular-nums">
              <thead className="bg-[#0f1623] text-slate-400 sticky top-0">
                <tr>
                  <th className="text-left px-3 py-1.5">Symbol</th>
                  <th className="text-left px-2 py-1.5">Side</th>
                  <th className="text-right px-2 py-1.5">Limit</th>
                  <th className="text-right px-2 py-1.5">SL</th>
                  <th className="text-right px-2 py-1.5">TP</th>
                  <th className="text-right px-2 py-1.5">Est Notional</th>
                  <th className="text-right px-2 py-1.5">Lev</th>
                  <th className="text-right px-2 py-1.5">Zone</th>
                  <th className="text-right px-3 py-1.5">Expires</th>
                </tr>
              </thead>
              <tbody>
                {data.pending_orders.map((o) => (
                  <tr
                    key={o.id}
                    onClick={() => onInspectPending(o)}
                    className="border-b border-slate-800/70 hover:bg-blue-500/10 cursor-pointer"
                  >
                    <td className="px-3 py-1.5 font-semibold text-slate-100">{o.symbol.split('/')[0]}</td>
                    <td className={`px-2 py-1.5 uppercase font-semibold ${o.direction === 'long' ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {o.direction}
                    </td>
                    <td className="text-right px-2 py-1.5">{fmtP(o.entry_price)}</td>
                    <td className="text-right px-2 py-1.5 text-rose-300">{fmtP(o.sl_price)}</td>
                    <td className="text-right px-2 py-1.5 text-emerald-300">{fmtP(o.tp_price)}</td>
                    <td className="text-right px-2 py-1.5">${o.est_notional_usd.toFixed(2)}</td>
                    <td className="text-right px-2 py-1.5">{o.max_leverage.toFixed(0)}x</td>
                    <td className="text-right px-2 py-1.5 text-slate-300">{o.zone_type} CE</td>
                    <td className="text-right px-3 py-1.5 text-slate-400">{fmtUtc(o.expire_time)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="h-full flex items-center justify-center text-xs text-slate-500">
              No pending 50% CE limit orders right now.
            </div>
          )
        ) : data?.closed_trades.length ? (
          <table className="w-full text-[11px] tabular-nums">
            <thead className="bg-[#0f1623] text-slate-400 sticky top-0">
              <tr>
                <th className="text-left px-3 py-1.5">Symbol</th>
                <th className="text-left px-2 py-1.5">Side</th>
                <th className="text-right px-2 py-1.5">Entry</th>
                <th className="text-right px-2 py-1.5">Exit</th>
                <th className="text-left px-2 py-1.5">Reason</th>
                <th className="text-right px-2 py-1.5">Net PnL</th>
                <th className="text-right px-2 py-1.5">Net R</th>
                <th className="text-right px-3 py-1.5">Closed</th>
              </tr>
            </thead>
            <tbody>
              {data.closed_trades.map((t) => (
                <tr
                  key={t.id}
                  onClick={() => onInspectPosition(t, 'closed')}
                  className="border-b border-slate-800/70 hover:bg-blue-500/10 cursor-pointer"
                >
                  <td className="px-3 py-1.5 font-semibold text-slate-100">{t.symbol.split('/')[0]}</td>
                  <td className={`px-2 py-1.5 uppercase font-semibold ${t.direction === 'long' ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {t.direction}
                  </td>
                  <td className="text-right px-2 py-1.5">{fmtP(t.entry_price)}</td>
                  <td className="text-right px-2 py-1.5">{fmtP(t.exit_price)}</td>
                  <td className="px-2 py-1.5">{t.exit_reason}</td>
                  <td className={`text-right px-2 py-1.5 font-semibold ${(t.net_pnl_usd ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {(t.net_pnl_usd ?? 0) >= 0 ? '+' : ''}${(t.net_pnl_usd ?? 0).toFixed(2)}
                  </td>
                  <td className={`text-right px-2 py-1.5 ${(t.net_r ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {(t.net_r ?? 0) >= 0 ? '+' : ''}{(t.net_r ?? 0).toFixed(2)}R
                  </td>
                  <td className="text-right px-3 py-1.5 text-slate-400">{fmtUtc(t.exit_time)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="h-full flex items-center justify-center text-xs text-slate-500">
            No closed paper trades yet.
          </div>
        )}
      </div>
    </section>
  );
}
