import type {
  BacktestResult,
  MitigationMode,
  PaperDashboardResponse,
  SmcResponse,
  StrategiesResponse,
  StrategyConfig,
  SymbolsResponse,
  Timeframe,
} from '../types/smc';

async function parseError(res: Response): Promise<string> {
  try {
    const data = (await res.json()) as { detail?: string };
    return data.detail ?? `${res.status} ${res.statusText}`;
  } catch {
    return `${res.status} ${res.statusText}`;
  }
}

export async function fetchSymbols(): Promise<SymbolsResponse> {
  const res = await fetch('/api/symbols');
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as SymbolsResponse;
}

export async function fetchSmcData(params: {
  symbol: string;
  timeframe: Timeframe;
  limit: number;
  refresh?: boolean;
  swingLength?: number;
  mergeFvg?: boolean;
  fvgMitigation?: MitigationMode;
  obMitigation?: MitigationMode;
}): Promise<SmcResponse> {
  const q = new URLSearchParams({
    symbol: params.symbol,
    timeframe: params.timeframe,
    limit: String(params.limit),
    refresh: String(Boolean(params.refresh)),
    swing_length: String(params.swingLength ?? 5),
    merge_fvg: String(Boolean(params.mergeFvg)),
    fvg_mitigation: params.fvgMitigation ?? 'ce',
    ob_mitigation: params.obMitigation ?? 'touch',
  });
  const res = await fetch(`/api/smc?${q.toString()}`);
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as SmcResponse;
}

export async function fetchStrategies(): Promise<StrategiesResponse> {
  const res = await fetch('/api/strategies');
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as StrategiesResponse;
}

export async function runBacktestApi(payload: {
  strategy_name?: string;
  config?: StrategyConfig;
  symbol?: string;
  ltf?: Timeframe;
  htf?: Timeframe | '1d';
  limit?: number;
  refresh?: boolean;
}): Promise<BacktestResult> {
  const res = await fetch('/api/backtest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as BacktestResult;
}

export async function fetchPaperState(): Promise<PaperDashboardResponse> {
  const res = await fetch('/api/paper/state');
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as PaperDashboardResponse;
}

export async function triggerPaperScan(topN = 30, maxOpen = 3): Promise<PaperDashboardResponse> {
  const res = await fetch('/api/paper/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ top_n: topN, max_open: maxOpen }),
  });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as PaperDashboardResponse;
}

export async function resetPaperAccount(): Promise<PaperDashboardResponse> {
  const res = await fetch('/api/paper/reset', { method: 'POST' });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as PaperDashboardResponse;
}
