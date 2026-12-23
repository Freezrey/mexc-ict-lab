import { useState } from 'react';
import {
  Activity,
  BarChart3,
  Clock,
  Layers,
  PlayCircle,
  RefreshCw,
  Wallet,
} from 'lucide-react';
import type { LayerVisibility, Timeframe } from '../types/smc';

interface ToolbarProps {
  symbol: string;
  availableSymbols: string[];
  timeframe: Timeframe;
  availableTimeframes: Timeframe[];
  limit: number;
  swingLength: number;
  mergeFvg: boolean;
  fromCache: boolean | null;
  loading: boolean;
  layers: LayerVisibility;
  replayActive: boolean;
  backtestOpen: boolean;
  paperOpen: boolean;
  onSymbolChange: (symbol: string) => void;
  onTimeframeChange: (tf: Timeframe) => void;
  onLimitChange: (limit: number) => void;
  onSwingLengthChange: (val: number) => void;
  onMergeFvgChange: (val: boolean) => void;
  onRefresh: () => void;
  onToggleLayer: (key: keyof LayerVisibility) => void;
  onToggleReplay: () => void;
  onToggleBacktest: () => void;
  onTogglePaper: () => void;
}

const LIMITS = [300, 500, 1000, 1500];

export function Toolbar({
  symbol,
  availableSymbols,
  timeframe,
  availableTimeframes,
  limit,
  swingLength,
  mergeFvg,
  fromCache,
  loading,
  layers,
  replayActive,
  backtestOpen,
  paperOpen,
  onSymbolChange,
  onTimeframeChange,
  onLimitChange,
  onSwingLengthChange,
  onMergeFvgChange,
  onRefresh,
  onToggleLayer,
  onToggleReplay,
  onToggleBacktest,
  onTogglePaper,
}: ToolbarProps) {
  const [customInput, setCustomInput] = useState(symbol);

  const commitSymbol = () => {
    const trimmed = customInput.trim();
    if (trimmed && trimmed !== symbol) {
      onSymbolChange(trimmed);
    }
  };

  const layerItems: { key: keyof LayerVisibility; label: string; dot: string }[] = [
    { key: 'fvgs', label: 'FVGs', dot: 'bg-emerald-400' },
    { key: 'orderBlocks', label: 'Order Blocks', dot: 'bg-sky-400' },
    { key: 'structures', label: 'BOS/CHoCH', dot: 'bg-purple-400' },
    { key: 'liquidity', label: 'Liquidity', dot: 'bg-yellow-400' },
    { key: 'killzones', label: 'Killzones', dot: 'bg-amber-400' },
    { key: 'showMitigated', label: 'Show Mitigated', dot: 'bg-slate-400' },
  ];

  return (
    <header className="bg-[#111827] border-b border-slate-800 px-3 py-2 flex flex-col gap-2 shrink-0">
      {/* Row 1: Brand + Symbol + Timeframe + Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 pr-2 border-r border-slate-800">
            <Activity className="w-4 h-4 text-blue-400" />
            <span className="text-sm font-semibold tracking-tight text-slate-100">
              MEXC ICT Lab
            </span>
            <span className="text-[10px] font-medium uppercase px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
              Phase 1
            </span>
          </div>

          {/* Preset dropdown */}
          <select
            value={availableSymbols.includes(symbol) ? symbol : '__custom__'}
            onChange={(e) => {
              if (e.target.value !== '__custom__') {
                setCustomInput(e.target.value);
                onSymbolChange(e.target.value);
              }
            }}
            aria-label="Select MEXC perpetual pair"
            className="bg-[#0b0f17] text-slate-100 text-xs font-medium px-2 py-1.5 rounded border border-slate-700 focus:outline-none focus:border-blue-500"
          >
            {availableSymbols.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
            {!availableSymbols.includes(symbol) && (
              <option value="__custom__">{symbol}</option>
            )}
          </select>

          {/* Custom pair input */}
          <input
            type="text"
            value={customInput}
            onChange={(e) => setCustomInput(e.target.value)}
            onBlur={commitSymbol}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitSymbol();
            }}
            placeholder="e.g. BTC/USDT:USDT"
            aria-label="Custom MEXC perpetual symbol"
            className="w-36 bg-[#0b0f17] text-slate-200 text-xs px-2 py-1.5 rounded border border-slate-700 focus:outline-none focus:border-blue-500 font-mono"
          />

          {/* Timeframe pills */}
          <div className="flex items-center bg-[#0b0f17] rounded p-0.5 border border-slate-800">
            {availableTimeframes.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => onTimeframeChange(tf)}
                className={`px-2 py-1 text-xs font-semibold rounded transition-colors cursor-pointer ${
                  timeframe === tf
                    ? 'bg-blue-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {tf}
              </button>
            ))}
          </div>

          {/* Bar count */}
          <select
            value={limit}
            onChange={(e) => onLimitChange(Number(e.target.value))}
            aria-label="Candle limit"
            className="bg-[#0b0f17] text-slate-300 text-xs px-2 py-1.5 rounded border border-slate-700 focus:outline-none focus:border-blue-500 tabular-nums"
          >
            {LIMITS.map((n) => (
              <option key={n} value={n}>
                {n} bars
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            title="Fetch latest candles from MEXC public REST API"
            className="flex items-center gap-1 bg-[#0b0f17] hover:bg-slate-800 disabled:opacity-50 text-slate-200 text-xs px-2.5 py-1.5 rounded border border-slate-700 transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin text-blue-400' : ''}`} />
            <span>Sync</span>
          </button>

          {fromCache !== null && (
            <span
              className={`text-[10px] font-medium px-1.5 py-0.5 rounded border flex items-center gap-1 ${
                fromCache
                  ? 'bg-slate-800/80 text-slate-300 border-slate-700'
                  : 'bg-emerald-950/70 text-emerald-300 border-emerald-800/60'
              }`}
            >
              <Clock className="w-2.5 h-2.5" />
              {fromCache ? 'CACHE' : 'LIVE'}
            </span>
          )}
        </div>

        {/* Right: Replay & Backtest toggles */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onToggleReplay}
            className={`flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded border transition-colors cursor-pointer ${
              replayActive
                ? 'bg-amber-600/20 text-amber-300 border-amber-500/60'
                : 'bg-[#0b0f17] text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            <PlayCircle className="w-3.5 h-3.5" />
            <span>Replay</span>
          </button>

          <button
            type="button"
            onClick={onToggleBacktest}
            className={`flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded border transition-colors cursor-pointer ${
              backtestOpen
                ? 'bg-blue-600 text-white border-blue-500'
                : 'bg-[#0b0f17] text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            <BarChart3 className="w-3.5 h-3.5" />
            <span>Backtest</span>
          </button>

          <button
            type="button"
            onClick={onTogglePaper}
            className={`flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded border transition-colors cursor-pointer ${
              paperOpen
                ? 'bg-emerald-600 text-white border-emerald-500'
                : 'bg-[#0b0f17] text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            <Wallet className="w-3.5 h-3.5" />
            <span>Paper Trade</span>
          </button>
        </div>
      </div>

      {/* Row 2: Layer Toggles + Detector Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="flex items-center gap-1 text-[11px] font-medium text-slate-400 mr-1">
            <Layers className="w-3.5 h-3.5" />
            Layers
          </span>
          {layerItems.map(({ key, label, dot }) => (
            <label
              key={key}
              className={`flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-medium border cursor-pointer select-none transition-colors ${
                layers[key]
                  ? 'bg-slate-800/90 text-slate-100 border-slate-600'
                  : 'bg-[#0b0f17] text-slate-500 border-slate-800 hover:text-slate-300'
              }`}
            >
              <input
                type="checkbox"
                checked={layers[key]}
                onChange={() => onToggleLayer(key)}
                className="sr-only"
              />
              <span className={`w-2 h-2 rounded-full ${layers[key] ? dot : 'bg-slate-700'}`} />
              <span>{label}</span>
            </label>
          ))}
        </div>

        <div className="flex items-center gap-3 text-[11px] text-slate-400">
          <label className="flex items-center gap-1.5">
            <span>Swing N:</span>
            <select
              value={swingLength}
              onChange={(e) => onSwingLengthChange(Number(e.target.value))}
              className="bg-[#0b0f17] text-slate-200 px-1.5 py-0.5 rounded border border-slate-700 tabular-nums"
            >
              {[2, 3, 4, 5, 7, 10].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={mergeFvg}
              onChange={(e) => onMergeFvgChange(e.target.checked)}
              className="accent-blue-500 rounded"
            />
            <span className="text-slate-300">Merge FVG</span>
          </label>
        </div>
      </div>
    </header>
  );
}
