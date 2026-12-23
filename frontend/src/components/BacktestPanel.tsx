import { useEffect, useState } from 'react';
import { Loader2, Play, X } from 'lucide-react';
import type { BacktestResult, StrategyConfig, TradeRecord } from '../types/smc';

interface BacktestPanelProps {
  strategies: StrategyConfig[];
  selectedStrategyName: string;
  result: BacktestResult | null;
  running: boolean;
  error: string | null;
  selectedTradeId: number | null;
  onSelectStrategy: (name: string) => void;
  onRunBacktest: (overrides: {
    tpMode: 'fixed_rr' | 'opposing_liquidity' | 'sd_projection';
    rrRatio: number;
    sdLevel: number;
    entryFeeBps: number;
    exitFeeBps: number;
    slippageBps: number;
    barsLimit: number;
  }) => void;
  onSelectTrade: (trade: TradeRecord | null) => void;
  onClose: () => void;
}

function fmtUtc(ts: number): string {
  return new Date(ts * 1000).toISOString().replace('T', ' ').slice(5, 16);
}

function fmtPrice(p: number): string {
  if (p >= 1000) return p.toFixed(1);
  if (p >= 10) return p.toFixed(2);
  return p.toFixed(4);
}

export function BacktestPanel({
  strategies,
  selectedStrategyName,
  result,
  running,
  error,
  selectedTradeId,
  onSelectStrategy,
  onRunBacktest,
  onSelectTrade,
  onClose,
}: BacktestPanelProps) {
  const [tab, setTab] = useState<'trades' | 'sessions' | 'json'>('trades');
  const currentStrategy = strategies.find((s) => s.name === selectedStrategyName) ?? strategies[0];

  const [tpMode, setTpMode] = useState<'fixed_rr' | 'opposing_liquidity' | 'sd_projection'>(
    currentStrategy?.risk.tp_mode ?? 'fixed_rr',
  );
  const [rrRatio, setRrRatio] = useState(currentStrategy?.risk.rr_ratio ?? 2.0);
  const [sdLevel, setSdLevel] = useState(currentStrategy?.risk.sd_level ?? 4.0);
  const [entryFeeBps, setEntryFeeBps] = useState(currentStrategy?.execution.entry_fee_bps ?? 2.0);
  const [exitFeeBps, setExitFeeBps] = useState(currentStrategy?.execution.exit_fee_bps ?? 5.0);
  const [slippageBps, setSlippageBps] = useState(currentStrategy?.execution.slippage_bps ?? 2.0);
  const [barsLimit, setBarsLimit] = useState(currentStrategy?.ltf === '5m' ? 6000 : 2000);

  useEffect(() => {
    if (!currentStrategy) return;
    setTpMode(currentStrategy.risk.tp_mode);
    setRrRatio(currentStrategy.risk.rr_ratio);
    setSdLevel(currentStrategy.risk.sd_level ?? 4.0);
    setEntryFeeBps(currentStrategy.execution.entry_fee_bps);
    setExitFeeBps(currentStrategy.execution.exit_fee_bps);
    setSlippageBps(currentStrategy.execution.slippage_bps);
    setBarsLimit(currentStrategy.ltf === '5m' ? 6000 : 2000);
  }, [currentStrategy]);

  const tfStackLabel = currentStrategy
    ? `${(currentStrategy.htf_timeframes?.length ? currentStrategy.htf_timeframes : [currentStrategy.htf]).join('·')} → ${[
        ...(currentStrategy.ltf_confirm_timeframes ?? []),
        currentStrategy.ltf,
      ].join('·')}`
    : null;

  const metrics = result?.metrics;

  return (
    <section className="h-[310px] bg-[#111827] border-t border-slate-700 flex flex-col shrink-0">
      {/* Header & Controls */}
      <div className="px-3 py-2 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-slate-100 uppercase tracking-wide">
            Backtester
          </span>

          <select
            value={selectedStrategyName}
            onChange={(e) => onSelectStrategy(e.target.value)}
            aria-label="Select strategy"
            className="bg-[#0b0f17] text-slate-100 text-xs px-2 py-1 rounded border border-slate-700 focus:outline-none focus:border-blue-500"
          >
            {strategies.map((s) => (
              <option key={s.name} value={s.name}>
                {s.title}
              </option>
            ))}
          </select>

          {tfStackLabel && (
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800/90 text-sky-300 border border-slate-700">
              {tfStackLabel}
            </span>
          )}

          <select
            value={tpMode}
            onChange={(e) =>
              setTpMode(e.target.value as 'fixed_rr' | 'opposing_liquidity' | 'sd_projection')
            }
            aria-label="Take profit mode"
            className="bg-[#0b0f17] text-slate-200 text-xs px-1.5 py-0.5 rounded border border-slate-700 focus:outline-none focus:border-blue-500"
          >
            <option value="fixed_rr">Fixed R:R</option>
            <option value="sd_projection">SD Proj</option>
            <option value="opposing_liquidity">Opp Liq</option>
          </select>

          {tpMode === 'sd_projection' ? (
            <label className="flex items-center gap-1 text-[11px] text-purple-300">
              <span>-SD</span>
              <input
                type="number"
                step="0.5"
                min="0.5"
                max="12"
                value={sdLevel}
                onChange={(e) => setSdLevel(Number(e.target.value))}
                className="w-14 bg-[#0b0f17] text-purple-200 text-xs px-1.5 py-0.5 rounded border border-purple-700/70 tabular-nums"
              />
            </label>
          ) : (
            <label className="flex items-center gap-1 text-[11px] text-slate-400">
              <span>R:R</span>
              <input
                type="number"
                step="0.5"
                min="0.5"
                max="25"
                value={rrRatio}
                onChange={(e) => setRrRatio(Number(e.target.value))}
                className="w-14 bg-[#0b0f17] text-slate-200 text-xs px-1.5 py-0.5 rounded border border-slate-700 tabular-nums"
              />
            </label>
          )}

          <label className="flex items-center gap-1 text-[11px] text-slate-400">
            <span>Fee In/Out (bps)</span>
            <input
              type="number"
              step="0.5"
              min="0"
              value={entryFeeBps}
              onChange={(e) => setEntryFeeBps(Number(e.target.value))}
              className="w-12 bg-[#0b0f17] text-slate-200 text-xs px-1 py-0.5 rounded border border-slate-700 tabular-nums"
            />
            <span>/</span>
            <input
              type="number"
              step="0.5"
              min="0"
              value={exitFeeBps}
              onChange={(e) => setExitFeeBps(Number(e.target.value))}
              className="w-12 bg-[#0b0f17] text-slate-200 text-xs px-1 py-0.5 rounded border border-slate-700 tabular-nums"
            />
          </label>

          <label className="flex items-center gap-1 text-[11px] text-slate-400">
            <span>Slip (bps)</span>
            <input
              type="number"
              step="0.5"
              min="0"
              value={slippageBps}
              onChange={(e) => setSlippageBps(Number(e.target.value))}
              className="w-12 bg-[#0b0f17] text-slate-200 text-xs px-1 py-0.5 rounded border border-slate-700 tabular-nums"
            />
          </label>

          <select
            value={barsLimit}
            onChange={(e) => setBarsLimit(Number(e.target.value))}
            aria-label="Backtest candle count"
            className="bg-[#0b0f17] text-slate-200 text-xs px-1.5 py-1 rounded border border-slate-700 tabular-nums"
          >
            {[500, 1000, 1500, 2000, 2500, 4000, 6000].map((n) => (
              <option key={n} value={n}>
                {n} bars
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={running || strategies.length === 0}
            onClick={() =>
              onRunBacktest({ tpMode, rrRatio, sdLevel, entryFeeBps, exitFeeBps, slippageBps, barsLimit })
            }
            className="flex items-center gap-1 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-xs font-semibold px-3 py-1 rounded cursor-pointer"
          >
            {running ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Play className="w-3.5 h-3.5" />
            )}
            <span>{running ? 'Running...' : 'Run Backtest'}</span>
          </button>

          {selectedTradeId !== null && (
            <button
              type="button"
              onClick={() => onSelectTrade(null)}
              className="text-[11px] text-slate-400 hover:text-slate-200 px-2 py-0.5 rounded border border-slate-700 cursor-pointer"
            >
              Clear Trade Overlay
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center bg-[#0b0f17] p-0.5 rounded border border-slate-800 text-[11px]">
            {(['trades', 'sessions', 'json'] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                className={`px-2 py-0.5 rounded font-medium cursor-pointer ${
                  tab === t ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {t === 'trades' ? 'Trade Log' : t === 'sessions' ? 'Sessions' : 'Strategy JSON'}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close backtest panel"
            className="p-1 text-slate-400 hover:text-slate-200 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      {metrics && (
        <div className="grid grid-cols-3 sm:grid-cols-6 gap-2 px-3 py-2 border-b border-slate-800 bg-[#0d1320] shrink-0">
          <KpiCard
            label="Win Rate"
            value={`${metrics.win_rate.toFixed(1)}%`}
            tone={metrics.win_rate >= 45 ? 'pos' : 'neutral'}
          />
          <KpiCard
            label="Profit Factor"
            value={metrics.profit_factor === null ? '∞' : metrics.profit_factor.toFixed(2)}
            tone={
              metrics.profit_factor === null || metrics.profit_factor >= 1.2
                ? 'pos'
                : metrics.profit_factor < 1
                  ? 'neg'
                  : 'neutral'
            }
          />
          <KpiCard
            label="Expectancy"
            value={`${metrics.expectancy_r >= 0 ? '+' : ''}${metrics.expectancy_r.toFixed(2)}R`}
            tone={metrics.expectancy_r > 0 ? 'pos' : metrics.expectancy_r < 0 ? 'neg' : 'neutral'}
          />
          <KpiCard
            label="Max Drawdown"
            value={`-${metrics.max_drawdown_pct.toFixed(2)}%`}
            tone={metrics.max_drawdown_pct > 15 ? 'neg' : 'neutral'}
          />
          <KpiCard
            label="Total Trades"
            value={`${metrics.total_trades} (${metrics.wins}W/${metrics.losses}L)`}
            tone="neutral"
          />
          <KpiCard
            label="Net Return"
            value={`${metrics.total_return_pct >= 0 ? '+' : ''}${metrics.total_return_pct.toFixed(2)}%`}
            tone={metrics.total_return_pct > 0 ? 'pos' : metrics.total_return_pct < 0 ? 'neg' : 'neutral'}
          />
        </div>
      )}

      {/* Body */}
      <div className="flex-1 overflow-auto px-3 py-2">
        {error && (
          <div className="text-xs text-rose-300 bg-rose-950/50 border border-rose-800/60 px-3 py-2 rounded mb-2">
            {error}
          </div>
        )}

        {!result && !error && (
          <div className="h-full flex items-center justify-center text-xs text-slate-400">
            Select a strategy and click <strong className="mx-1 text-slate-200">Run Backtest</strong> to simulate bar-by-bar on MEXC perpetual history.
          </div>
        )}

        {result && tab === 'trades' && (
          result.trades.length === 0 ? (
            <div className="h-full flex items-center justify-center text-xs text-slate-400">
              0 trades triggered across {result.bars_tested} bars with the current filters. Try increasing bars or loosening HTF/killzone filters.
            </div>
          ) : (
            <table className="w-full text-[11px] text-left border-collapse tabular-nums">
              <thead className="sticky top-0 bg-[#111827] text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-1 px-2">#</th>
                  <th className="py-1 px-2">Dir</th>
                  <th className="py-1 px-2">Session</th>
                  <th className="py-1 px-2">Setup</th>
                  <th className="py-1 px-2">Entry Time (UTC)</th>
                  <th className="py-1 px-2 text-right">Entry</th>
                  <th className="py-1 px-2 text-right">SL</th>
                  <th className="py-1 px-2 text-right">TP</th>
                  <th className="py-1 px-2">Exit</th>
                  <th className="py-1 px-2">Entry / SL Reason</th>
                  <th className="py-1 px-2 text-right">Net R</th>
                  <th className="py-1 px-2 text-right">PnL ($)</th>
                  <th className="py-1 px-2 text-right">Fees ($)</th>
                </tr>
              </thead>
              <tbody>
                {result.trades.map((tr) => {
                  const selected = tr.id === selectedTradeId;
                  const won = tr.net_r > 0;
                  return (
                    <tr
                      key={tr.id}
                      onClick={() => onSelectTrade(tr)}
                      className={`border-b border-slate-800/70 cursor-pointer transition-colors ${
                        selected
                          ? 'bg-blue-600/20 text-white'
                          : 'hover:bg-slate-800/60 text-slate-300'
                      }`}
                    >
                      <td className="py-1 px-2 font-mono">{tr.id}</td>
                      <td className="py-1 px-2">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase ${
                            tr.direction === 'long'
                              ? 'bg-emerald-950 text-emerald-300 border border-emerald-800/50'
                              : 'bg-rose-950 text-rose-300 border border-rose-800/50'
                          }`}
                        >
                          {tr.direction}
                        </span>
                      </td>
                      <td className="py-1 px-2 uppercase text-[10px] text-slate-400">{tr.session}</td>
                      <td className="py-1 px-2 text-[10px] text-slate-300">
                        {tr.sweep_side ? `${tr.sweep_side}→` : ''}
                        {tr.confirmation_kind}→{tr.zone_type}
                      </td>
                      <td className="py-1 px-2 font-mono text-slate-400">{fmtUtc(tr.entry_time)}</td>
                      <td className="py-1 px-2 text-right font-mono">{fmtPrice(tr.entry_price)}</td>
                      <td className="py-1 px-2 text-right font-mono text-rose-300">{fmtPrice(tr.sl_price)}</td>
                      <td className="py-1 px-2 text-right font-mono text-emerald-300">{fmtPrice(tr.tp_price)}</td>
                      <td className="py-1 px-2 text-[10px] font-semibold">{tr.exit_reason}</td>
                      <td
                        className="py-1 px-2 text-[10px] text-slate-400 max-w-[200px] truncate"
                        title={`ENTRY: ${tr.entry_reason ?? ''}\nSL: ${tr.sl_reason ?? ''}\nTP: ${tr.tp_reason ?? ''}`}
                      >
                        {tr.entry_label ? `${tr.entry_label}` : tr.zone_type}
                        {tr.sl_anchor_label ? ` · ${tr.sl_anchor_label}` : ''}
                      </td>
                      <td
                        className={`py-1 px-2 text-right font-semibold ${
                          won ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {tr.net_r >= 0 ? '+' : ''}
                        {tr.net_r.toFixed(2)}R
                      </td>
                      <td
                        className={`py-1 px-2 text-right font-mono ${
                          tr.pnl_usd >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {tr.pnl_usd >= 0 ? '+' : ''}
                        {tr.pnl_usd.toFixed(2)}
                      </td>
                      <td className="py-1 px-2 text-right font-mono text-slate-400">
                        {tr.fees_usd.toFixed(2)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )
        )}

        {result && tab === 'sessions' && (
          <table className="w-full text-xs text-left border-collapse tabular-nums">
            <thead className="text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-1.5 px-2">Session (UTC)</th>
                <th className="py-1.5 px-2 text-right">Trades</th>
                <th className="py-1.5 px-2 text-right">Wins</th>
                <th className="py-1.5 px-2 text-right">Losses</th>
                <th className="py-1.5 px-2 text-right">Win Rate</th>
                <th className="py-1.5 px-2 text-right">Total R</th>
                <th className="py-1.5 px-2 text-right">Expectancy</th>
                <th className="py-1.5 px-2 text-right">PnL ($)</th>
              </tr>
            </thead>
            <tbody>
              {result.session_breakdown.map((s) => (
                <tr key={s.session} className="border-b border-slate-800/70 text-slate-300">
                  <td className="py-1.5 px-2 font-semibold uppercase">{s.session}</td>
                  <td className="py-1.5 px-2 text-right">{s.trades}</td>
                  <td className="py-1.5 px-2 text-right text-emerald-400">{s.wins}</td>
                  <td className="py-1.5 px-2 text-right text-rose-400">{s.losses}</td>
                  <td className="py-1.5 px-2 text-right">{s.win_rate.toFixed(1)}%</td>
                  <td
                    className={`py-1.5 px-2 text-right font-semibold ${
                      s.net_r > 0 ? 'text-emerald-400' : s.net_r < 0 ? 'text-rose-400' : ''
                    }`}
                  >
                    {s.net_r >= 0 ? '+' : ''}
                    {s.net_r.toFixed(2)}R
                  </td>
                  <td className="py-1.5 px-2 text-right">
                    {s.expectancy_r >= 0 ? '+' : ''}
                    {s.expectancy_r.toFixed(2)}R
                  </td>
                  <td className="py-1.5 px-2 text-right font-mono">
                    {s.pnl_usd >= 0 ? '+' : ''}
                    {s.pnl_usd.toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {result && tab === 'json' && (
          <pre className="text-[11px] font-mono text-slate-300 bg-[#0b0f17] p-3 rounded border border-slate-800 overflow-auto">
            {JSON.stringify(result.config, null, 2)}
          </pre>
        )}
      </div>
    </section>
  );
}

function KpiCard({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: 'pos' | 'neg' | 'neutral';
}) {
  const valCls =
    tone === 'pos'
      ? 'text-emerald-400'
      : tone === 'neg'
        ? 'text-rose-400'
        : 'text-slate-100';
  return (
    <div className="bg-[#111827] border border-slate-800 rounded px-2.5 py-1.5">
      <div className="text-[10px] uppercase tracking-wider text-slate-400">{label}</div>
      <div className={`text-xs font-bold tabular-nums mt-0.5 ${valCls}`}>{value}</div>
    </div>
  );
}
