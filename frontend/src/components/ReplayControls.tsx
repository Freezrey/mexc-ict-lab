import {
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Pause,
  Play,
} from 'lucide-react';
import type { SessionName } from '../types/smc';

interface ReplayControlsProps {
  currentIndex: number;
  totalBars: number;
  currentTimeSec: number | null;
  currentSession: SessionName | null;
  activeFvgCount: number;
  activeObCount: number;
  isPlaying: boolean;
  onIndexChange: (index: number) => void;
  onTogglePlay: () => void;
}

const SESSION_BADGE: Record<SessionName, { label: string; cls: string }> = {
  asia: { label: 'ASIA', cls: 'bg-violet-950/80 text-violet-300 border-violet-700/60' },
  london: { label: 'LONDON', cls: 'bg-sky-950/80 text-sky-300 border-sky-700/60' },
  ny_am: { label: 'NY AM', cls: 'bg-amber-950/80 text-amber-300 border-amber-700/60' },
  ny_pm: { label: 'NY PM', cls: 'bg-orange-950/80 text-orange-300 border-orange-700/60' },
  off_session: { label: 'OFF-SESSION', cls: 'bg-slate-800/80 text-slate-400 border-slate-700' },
};

function formatUtc(ts: number | null): string {
  if (ts === null) return '--';
  return new Date(ts * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
}

export function ReplayControls({
  currentIndex,
  totalBars,
  currentTimeSec,
  currentSession,
  activeFvgCount,
  activeObCount,
  isPlaying,
  onIndexChange,
  onTogglePlay,
}: ReplayControlsProps) {
  const maxIdx = Math.max(0, totalBars - 1);
  const step = (delta: number) => {
    const next = Math.min(maxIdx, Math.max(0, currentIndex + delta));
    onIndexChange(next);
  };

  const badge = currentSession ? SESSION_BADGE[currentSession] : null;

  return (
    <div className="bg-[#0f172a] border-b border-amber-500/30 px-3 py-1.5 flex flex-wrap items-center gap-3 shrink-0">
      <div className="flex items-center gap-1">
        <span className="text-[10px] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/40 mr-1">
          Anti-Repaint Replay
        </span>
        <button
          type="button"
          onClick={() => step(-10)}
          disabled={currentIndex <= 0}
          title="Back 10 candles"
          className="p-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
        >
          <ChevronsLeft className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={() => step(-1)}
          disabled={currentIndex <= 0}
          title="Previous candle"
          className="p-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={onTogglePlay}
          title={isPlaying ? 'Pause replay' : 'Auto step forward'}
          className="flex items-center gap-1 px-2.5 py-1 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-semibold cursor-pointer"
        >
          {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
          <span>{isPlaying ? 'Pause' : 'Play'}</span>
        </button>
        <button
          type="button"
          onClick={() => step(1)}
          disabled={currentIndex >= maxIdx}
          title="Next candle"
          className="p-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
        >
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          onClick={() => step(10)}
          disabled={currentIndex >= maxIdx}
          title="Forward 10 candles"
          className="p-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 cursor-pointer"
        >
          <ChevronsRight className="w-3.5 h-3.5" />
        </button>
      </div>

      <input
        type="range"
        min={0}
        max={maxIdx}
        value={Math.min(currentIndex, maxIdx)}
        onChange={(e) => onIndexChange(Number(e.target.value))}
        aria-label="Replay bar slider"
        className="flex-1 min-w-[160px] accent-amber-400 cursor-pointer"
      />

      <div className="flex items-center gap-2 text-xs tabular-nums">
        <span className="text-slate-200 font-semibold">
          Bar {Math.min(currentIndex + 1, totalBars)} / {totalBars}
        </span>
        <span className="text-slate-400 font-mono text-[11px]">{formatUtc(currentTimeSec)}</span>
        {badge && (
          <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${badge.cls}`}>
            {badge.label}
          </span>
        )}
        <span className="text-[11px] text-emerald-300 bg-emerald-950/60 border border-emerald-800/50 px-1.5 py-0.5 rounded">
          FVGs: {activeFvgCount}
        </span>
        <span className="text-[11px] text-sky-300 bg-sky-950/60 border border-sky-800/50 px-1.5 py-0.5 rounded">
          OBs: {activeObCount}
        </span>
      </div>
    </div>
  );
}
