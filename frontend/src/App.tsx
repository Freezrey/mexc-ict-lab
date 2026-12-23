import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, Loader2, X } from 'lucide-react';
import {
  fetchPaperState,
  fetchSmcData,
  fetchStrategies,
  fetchSymbols,
  resetPaperAccount,
  runBacktestApi,
  triggerPaperScan,
} from './api/client';
import { ChartView } from './chart/ChartView';
import { BacktestPanel } from './components/BacktestPanel';
import { PaperTradePanel } from './components/PaperTradePanel';
import { ReplayControls } from './components/ReplayControls';
import { Toolbar } from './components/Toolbar';
import type {
  BacktestResult,
  LayerVisibility,
  PaperDashboardResponse,
  PaperPendingOrder,
  PaperPosition,
  SmcResponse,
  StrategyConfig,
  Timeframe,
  TradeRecord,
} from './types/smc';

const DEFAULT_SYMBOLS = [
  'BTC/USDT:USDT',
  'ETH/USDT:USDT',
  'SOL/USDT:USDT',
  'XRP/USDT:USDT',
  'SUI/USDT:USDT',
];
const DEFAULT_TIMEFRAMES: Timeframe[] = ['5m', '15m', '1h', '4h'];

export default function App() {
  const [availableSymbols, setAvailableSymbols] = useState<string[]>(DEFAULT_SYMBOLS);
  const [availableTimeframes, setAvailableTimeframes] = useState<Timeframe[]>(DEFAULT_TIMEFRAMES);

  const [symbol, setSymbol] = useState('BTC/USDT:USDT');
  const [timeframe, setTimeframe] = useState<Timeframe>('5m');
  const [limit, setLimit] = useState(500);
  const [swingLength, setSwingLength] = useState(5);
  const [mergeFvg, setMergeFvg] = useState(false);

  const [smcData, setSmcData] = useState<SmcResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fitTrigger, setFitTrigger] = useState(0);

  const [layers, setLayers] = useState<LayerVisibility>({
    fvgs: true,
    orderBlocks: true,
    structures: true,
    liquidity: true,
    killzones: true,
    showMitigated: false,
  });

  // Replay mode (strict anti-repainting visual verification)
  const [replayActive, setReplayActive] = useState(false);
  const [replayIndex, setReplayIndex] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);

  // Backtesting state
  const [backtestOpen, setBacktestOpen] = useState(false);
  const [strategies, setStrategies] = useState<StrategyConfig[]>([]);
  const [selectedStrategyName, setSelectedStrategyName] = useState('');
  const [backtestResult, setBacktestResult] = useState<BacktestResult | null>(null);
  const [backtestRunning, setBacktestRunning] = useState(false);
  const [backtestError, setBacktestError] = useState<string | null>(null);
  const [selectedTrade, setSelectedTrade] = useState<TradeRecord | null>(null);

  // Paper Trading state
  const [paperOpen, setPaperOpen] = useState(false);
  const [paperData, setPaperData] = useState<PaperDashboardResponse | null>(null);
  const [paperLoading, setPaperLoading] = useState(false);
  const [paperScanning, setPaperScanning] = useState(false);
  const [paperError, setPaperError] = useState<string | null>(null);

  // Initial metadata load
  useEffect(() => {
    fetchSymbols()
      .then((res) => {
        if (res.symbols.length > 0) setAvailableSymbols(res.symbols);
        if (res.timeframes.length > 0) setAvailableTimeframes(res.timeframes);
      })
      .catch(() => {
        // Keep defaults; main data fetch reports backend error clearly
      });

    fetchStrategies()
      .then((res) => {
        setStrategies(res.strategies);
        if (res.strategies.length > 0) {
          setSelectedStrategyName(res.strategies[0].name);
        }
      })
      .catch(() => {});
  }, []);

  const loadData = useCallback(
    async (refresh = false, customLimit?: number) => {
      setLoading(true);
      setError(null);
      try {
        const data = await fetchSmcData({
          symbol,
          timeframe,
          limit: customLimit ?? limit,
          refresh,
          swingLength,
          mergeFvg,
        });
        setSmcData(data);
        setReplayIndex(Math.max(0, data.candles.length - 1));
        setFitTrigger((c) => c + 1);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    },
    [symbol, timeframe, limit, swingLength, mergeFvg],
  );

  useEffect(() => {
    void loadData(false);
  }, [loadData]);

  // Auto-step timer for Replay mode
  useEffect(() => {
    if (!replayActive || !isPlaying || !smcData) return;
    const maxIdx = smcData.candles.length - 1;
    if (replayIndex >= maxIdx) {
      setIsPlaying(false);
      return;
    }
    const timer = window.setInterval(() => {
      setReplayIndex((prev) => {
        if (prev >= maxIdx) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 280);
    return () => window.clearInterval(timer);
  }, [replayActive, isPlaying, replayIndex, smcData]);

  // Strictly causal slice of SMC structures for Replay & live view
  const sliced = useMemo(() => {
    if (!smcData) {
      return {
        candles: [],
        sessions: [],
        fvgs: [],
        orderBlocks: [],
        structures: [],
        liquiditySweeps: [],
        activeFvgCount: 0,
        activeObCount: 0,
      };
    }
    const maxIdx = replayActive
      ? Math.min(replayIndex, Math.max(0, smcData.candles.length - 1))
      : smcData.candles.length - 1;

    const candles = replayActive ? smcData.candles.slice(0, maxIdx + 1) : smcData.candles;
    const sessions = replayActive ? smcData.sessions.slice(0, maxIdx + 1) : smcData.sessions;

    const fvgs = smcData.fvgs
      .filter((f) => f.confirmed_index <= maxIdx)
      .map((f) => ({
        ...f,
        mitigated_index:
          f.mitigated_index !== null && f.mitigated_index <= maxIdx ? f.mitigated_index : null,
        mitigated_time:
          f.mitigated_index !== null && f.mitigated_index <= maxIdx ? f.mitigated_time : null,
        superseded_index:
          f.superseded_index !== null && f.superseded_index <= maxIdx ? f.superseded_index : null,
        superseded_time:
          f.superseded_index !== null && f.superseded_index <= maxIdx ? f.superseded_time : null,
      }));

    const orderBlocks = smcData.order_blocks
      .filter((o) => o.confirmed_index <= maxIdx)
      .map((o) => ({
        ...o,
        mitigated_index:
          o.mitigated_index !== null && o.mitigated_index <= maxIdx ? o.mitigated_index : null,
        mitigated_time:
          o.mitigated_index !== null && o.mitigated_index <= maxIdx ? o.mitigated_time : null,
      }));

    const structures = smcData.structures.filter((s) => s.confirmed_index <= maxIdx);
    const liquiditySweeps = smcData.liquidity_sweeps.filter((l) => l.confirmed_index <= maxIdx);

    const activeFvgCount = fvgs.filter(
      (f) => f.mitigated_index === null && f.superseded_index === null,
    ).length;
    const activeObCount = orderBlocks.filter((o) => o.mitigated_index === null).length;

    return {
      candles,
      sessions,
      fvgs,
      orderBlocks,
      structures,
      liquiditySweeps,
      activeFvgCount,
      activeObCount,
    };
  }, [smcData, replayActive, replayIndex]);

  const handleToggleLayer = (key: keyof LayerVisibility) => {
    setLayers((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const handleToggleReplay = () => {
    setReplayActive((prev) => {
      const next = !prev;
      setIsPlaying(false);
      if (next && smcData) {
        setReplayIndex(Math.min(smcData.candles.length - 1, Math.max(40, Math.floor(smcData.candles.length * 0.65))));
      }
      return next;
    });
  };

  const handleRunBacktest = async (overrides: {
    tpMode: 'fixed_rr' | 'opposing_liquidity' | 'sd_projection';
    rrRatio: number;
    sdLevel: number;
    entryFeeBps: number;
    exitFeeBps: number;
    slippageBps: number;
    barsLimit: number;
  }) => {
    const base = strategies.find((s) => s.name === selectedStrategyName);
    if (!base) return;
    setBacktestRunning(true);
    setBacktestError(null);
    setSelectedTrade(null);

    const config: StrategyConfig = {
      ...base,
      symbol,
      ltf: timeframe,
      risk: {
        ...base.risk,
        tp_mode: overrides.tpMode,
        rr_ratio: overrides.rrRatio,
        sd_level: overrides.sdLevel,
      },
      execution: {
        entry_fee_bps: overrides.entryFeeBps,
        exit_fee_bps: overrides.exitFeeBps,
        slippage_bps: overrides.slippageBps,
      },
    };

    try {
      const res = await runBacktestApi({
        config,
        symbol,
        ltf: timeframe,
        limit: overrides.barsLimit,
      });
      setBacktestResult(res);
      // Ensure chart holds the same bar range so trade indices line up 1:1 when clicked
      if (overrides.barsLimit !== limit) {
        setLimit(overrides.barsLimit);
      }
    } catch (err) {
      setBacktestError(err instanceof Error ? err.message : String(err));
    } finally {
      setBacktestRunning(false);
    }
  };

  const handleSelectTrade = (trade: TradeRecord | null) => {
    if (trade && replayActive) {
      setReplayActive(false);
      setIsPlaying(false);
    }
    setSelectedTrade(trade);
  };

  const loadPaperState = useCallback(async () => {
    setPaperLoading(true);
    setPaperError(null);
    try {
      const res = await fetchPaperState();
      setPaperData(res);
    } catch (err) {
      setPaperError(err instanceof Error ? err.message : String(err));
    } finally {
      setPaperLoading(false);
    }
  }, []);

  const handlePaperScan = async () => {
    setPaperScanning(true);
    setPaperError(null);
    try {
      const res = await triggerPaperScan(30, 3);
      setPaperData(res);
    } catch (err) {
      setPaperError(err instanceof Error ? err.message : String(err));
    } finally {
      setPaperScanning(false);
    }
  };

  const handlePaperReset = async () => {
    setPaperError(null);
    try {
      const res = await resetPaperAccount();
      setPaperData(res);
      setSelectedTrade(null);
    } catch (err) {
      setPaperError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleInspectPaperPosition = (pos: PaperPosition, kind: 'open' | 'closed') => {
    setReplayActive(false);
    setIsPlaying(false);
    setSymbol(pos.symbol);
    setTimeframe('1h');
    setSelectedTrade({
      id: pos.id,
      direction: pos.direction,
      session: pos.session,
      htf_bias: pos.htf_bias,
      zone_id: pos.zone_id,
      zone_type: pos.zone_type,
      zone_top: pos.zone_top,
      zone_bottom: pos.zone_bottom,
      signal_index: 0,
      signal_time: pos.signal_time,
      entry_index: 0,
      entry_time: pos.entry_time,
      exit_index: 0,
      exit_time: pos.exit_time ?? Math.floor(Date.now() / 1000),
      entry_price: pos.entry_price,
      sl_price: pos.sl_price,
      tp_price: pos.tp_price,
      exit_price: pos.exit_price ?? pos.mark_price ?? pos.entry_price,
      exit_reason: kind === 'open' ? 'END_OF_DATA' : (pos.exit_reason === 'TP' ? 'TP' : pos.exit_reason === 'SL' ? 'SL' : 'TIMEOUT'),
      gross_r: pos.net_r ?? pos.unrealized_r ?? 0,
      net_r: pos.net_r ?? pos.unrealized_r ?? 0,
      pnl_usd: pos.net_pnl_usd ?? pos.unrealized_pnl_usd ?? 0,
      fees_usd: pos.total_fees_usd ?? pos.entry_fee_usd,
      equity_after: paperData?.metrics.total_equity ?? 50,
      confirmation_kind: pos.confirmation_kind,
      sweep_side: pos.sweep_side,
      entry_reason: pos.entry_reason,
      sl_reason: pos.sl_reason,
      tp_reason: pos.tp_reason,
      entry_label: pos.entry_label,
      sl_anchor_label: pos.sl_anchor_label,
      tp_label: pos.tp_label,
      sweep_price: pos.sweep_price,
    });
  };

  const handleInspectPaperPending = (ord: PaperPendingOrder) => {
    setReplayActive(false);
    setIsPlaying(false);
    setSymbol(ord.symbol);
    setTimeframe('1h');
    setSelectedTrade({
      id: 0,
      direction: ord.direction,
      session: ord.session,
      htf_bias: ord.htf_bias,
      zone_id: ord.zone_id,
      zone_type: ord.zone_type,
      zone_top: ord.zone_top,
      zone_bottom: ord.zone_bottom,
      signal_index: 0,
      signal_time: ord.signal_time,
      entry_index: 0,
      entry_time: ord.signal_time,
      exit_index: 0,
      exit_time: ord.expire_time,
      entry_price: ord.entry_price,
      sl_price: ord.sl_price,
      tp_price: ord.tp_price,
      exit_price: ord.entry_price,
      exit_reason: 'END_OF_DATA',
      gross_r: 0,
      net_r: 0,
      pnl_usd: 0,
      fees_usd: 0,
      equity_after: paperData?.metrics.total_equity ?? 50,
      confirmation_kind: ord.confirmation_kind,
      sweep_side: ord.sweep_side,
      entry_reason: ord.entry_reason,
      sl_reason: ord.sl_reason,
      tp_reason: ord.tp_reason,
      entry_label: `LIMIT ${ord.entry_label}`,
      sl_anchor_label: ord.sl_anchor_label,
      tp_label: ord.tp_label,
      sweep_price: ord.sweep_price,
    });
  };

  const currentCandle =
    sliced.candles.length > 0 ? sliced.candles[sliced.candles.length - 1] : null;
  const currentSession =
    sliced.sessions.length > 0 ? sliced.sessions[sliced.sessions.length - 1] : null;

  return (
    <div className="h-screen w-screen flex flex-col bg-[#0b0f17] text-slate-100 overflow-hidden">
      <Toolbar
        symbol={symbol}
        availableSymbols={availableSymbols}
        timeframe={timeframe}
        availableTimeframes={availableTimeframes}
        limit={limit}
        swingLength={swingLength}
        mergeFvg={mergeFvg}
        fromCache={smcData?.from_cache ?? null}
        loading={loading}
        layers={layers}
        replayActive={replayActive}
        backtestOpen={backtestOpen}
        paperOpen={paperOpen}
        onSymbolChange={(s) => {
          setSelectedTrade(null);
          setSymbol(s);
        }}
        onTimeframeChange={(tf) => {
          setSelectedTrade(null);
          setTimeframe(tf);
        }}
        onLimitChange={(n) => {
          setSelectedTrade(null);
          setLimit(n);
        }}
        onSwingLengthChange={setSwingLength}
        onMergeFvgChange={setMergeFvg}
        onRefresh={() => void loadData(true)}
        onToggleLayer={handleToggleLayer}
        onToggleReplay={handleToggleReplay}
        onToggleBacktest={() => {
          setPaperOpen(false);
          setBacktestOpen((v) => !v);
        }}
        onTogglePaper={() => {
          setBacktestOpen(false);
          setPaperOpen((v) => {
            const next = !v;
            if (next) void loadPaperState();
            return next;
          });
        }}
      />

      {replayActive && smcData && (
        <ReplayControls
          currentIndex={replayIndex}
          totalBars={smcData.candles.length}
          currentTimeSec={currentCandle?.time ?? null}
          currentSession={currentSession}
          activeFvgCount={sliced.activeFvgCount}
          activeObCount={sliced.activeObCount}
          isPlaying={isPlaying}
          onIndexChange={(idx) => {
            setIsPlaying(false);
            setReplayIndex(idx);
          }}
          onTogglePlay={() => setIsPlaying((p) => !p)}
        />
      )}

      {/* Main chart viewport */}
      <main className="flex-1 relative min-h-0">
        {error && (
          <div className="absolute top-3 left-3 right-3 z-30 flex items-center gap-2 bg-rose-950/90 border border-rose-700/70 text-rose-200 text-xs px-3 py-2 rounded shadow-lg">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading && !smcData && (
          <div className="absolute inset-0 z-20 flex items-center justify-center bg-[#0b0f17]/80">
            <div className="flex items-center gap-2 text-xs text-slate-300">
              <Loader2 className="w-4 h-4 animate-spin text-blue-400" />
              <span>Loading {symbol} ({timeframe}) from MEXC...</span>
            </div>
          </div>
        )}

        <ChartView
          candles={sliced.candles}
          sessions={sliced.sessions}
          fvgs={sliced.fvgs}
          orderBlocks={sliced.orderBlocks}
          structures={sliced.structures}
          liquiditySweeps={sliced.liquiditySweeps}
          layers={layers}
          selectedTrade={selectedTrade}
          replayActive={replayActive}
          fitTrigger={fitTrigger}
        />

        {/* Trade Reason Card (visible when a trade row is clicked) */}
        {selectedTrade && (
          <div className="absolute top-3 left-3 z-20 max-w-md bg-[#0b0f17]/92 border border-slate-700/90 rounded-md px-3 py-2 shadow-xl backdrop-blur-sm text-[11px] leading-snug">
            <div className="flex items-center justify-between gap-3 mb-1.5 pb-1 border-b border-slate-800">
              <div className="flex items-center gap-1.5">
                <span className="font-mono font-bold text-slate-100">
                  Trade #{selectedTrade.id}
                </span>
                <span
                  className={`px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase ${
                    selectedTrade.direction === 'long'
                      ? 'bg-emerald-950 text-emerald-300 border border-emerald-800/60'
                      : 'bg-rose-950 text-rose-300 border border-rose-800/60'
                  }`}
                >
                  {selectedTrade.direction}
                </span>
                <span
                  className={`font-semibold tabular-nums ${
                    selectedTrade.net_r > 0 ? 'text-emerald-400' : 'text-rose-400'
                  }`}
                >
                  {selectedTrade.exit_reason} {selectedTrade.net_r >= 0 ? '+' : ''}
                  {selectedTrade.net_r.toFixed(2)}R ({selectedTrade.pnl_usd >= 0 ? '+' : ''}$
                  {selectedTrade.pnl_usd.toFixed(0)})
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSelectedTrade(null)}
                aria-label="Close trade reason card"
                className="text-slate-400 hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="space-y-1 text-slate-300">
              <div>
                <span className="font-semibold text-blue-400 mr-1">Entry:</span>
                <span>{selectedTrade.entry_reason || `${selectedTrade.zone_type} ${selectedTrade.confirmation_kind}`}</span>
              </div>
              <div>
                <span className="font-semibold text-rose-400 mr-1">SL:</span>
                <span>{selectedTrade.sl_reason || `${selectedTrade.sl_price}`}</span>
              </div>
              <div>
                <span className="font-semibold text-emerald-400 mr-1">TP:</span>
                <span>{selectedTrade.tp_reason || `${selectedTrade.tp_price}`}</span>
              </div>
            </div>
          </div>
        )}

        {/* Compact floating legend */}
        {smcData && (
          <div className="absolute bottom-2 left-3 z-10 pointer-events-none flex items-center gap-2 bg-[#0b0f17]/85 border border-slate-800 rounded px-2 py-1 text-[10px] text-slate-400 tabular-nums">
            <span className="text-slate-200 font-semibold">{smcData.symbol}</span>
            <span>{smcData.timeframe}</span>
            <span className="text-emerald-400">FVGs {sliced.activeFvgCount}</span>
            <span className="text-sky-400">OBs {sliced.activeObCount}</span>
            <span className="text-yellow-400">Sweeps {sliced.liquiditySweeps.length}</span>
            <span className="text-purple-400">Struct {sliced.structures.length}</span>
          </div>
        )}
      </main>

      {backtestOpen && (
        <BacktestPanel
          strategies={strategies}
          selectedStrategyName={selectedStrategyName}
          result={backtestResult}
          running={backtestRunning}
          error={backtestError}
          selectedTradeId={selectedTrade?.id ?? null}
          onSelectStrategy={(name) => {
            setSelectedStrategyName(name);
            setSelectedTrade(null);
            const found = strategies.find((s) => s.name === name);
            if (found && availableTimeframes.includes(found.ltf)) {
              setTimeframe(found.ltf);
            }
          }}
          onRunBacktest={(opts) => void handleRunBacktest(opts)}
          onSelectTrade={handleSelectTrade}
          onClose={() => setBacktestOpen(false)}
        />
      )}

      {paperOpen && (
        <PaperTradePanel
          data={paperData}
          loading={paperLoading}
          scanning={paperScanning}
          error={paperError}
          onScanNow={() => void handlePaperScan()}
          onReset={() => void handlePaperReset()}
          onInspectPosition={handleInspectPaperPosition}
          onInspectPending={handleInspectPaperPending}
          onClose={() => setPaperOpen(false)}
        />
      )}
    </div>
  );
}
