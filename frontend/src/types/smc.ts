export type Timeframe = '5m' | '15m' | '1h' | '4h';
export type SessionName = 'asia' | 'london' | 'ny_am' | 'ny_pm' | 'off_session';
export type Direction = 'bullish' | 'bearish';
export type MitigationMode = 'touch' | 'ce' | 'full';

export interface Candle {
  time: number; // UTC unix seconds
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface Swing {
  id: string;
  kind: 'high' | 'low';
  price: number;
  formed_index: number;
  formed_time: number;
  confirmed_index: number;
  confirmed_time: number;
}

export interface FVG {
  id: string;
  direction: Direction;
  top: number;
  bottom: number;
  ce: number;
  formed_index: number;
  formed_time: number;
  confirmed_index: number;
  confirmed_time: number;
  mitigated_index: number | null;
  mitigated_time: number | null;
  superseded_index: number | null;
  superseded_time: number | null;
}

export interface OrderBlock {
  id: string;
  direction: Direction;
  top: number;
  bottom: number;
  formed_index: number;
  formed_time: number;
  confirmed_index: number;
  confirmed_time: number;
  volume: number;
  volume_strength: number;
  trigger: 'BOS' | 'CHoCH';
  mitigated_index: number | null;
  mitigated_time: number | null;
}

export interface StructureEvent {
  id: string;
  kind: 'BOS' | 'CHoCH' | 'CISD';
  direction: Direction;
  level: number;
  swing_index: number;
  swing_time: number;
  formed_index: number;
  formed_time: number;
  confirmed_index: number;
  confirmed_time: number;
}

export interface LiquiditySweep {
  id: string;
  direction: Direction;
  side: 'SSL' | 'BSL';
  level: number;
  swing_index: number;
  swing_time: number;
  formed_index: number;
  formed_time: number;
  confirmed_index: number;
  confirmed_time: number;
}

export interface SmcResponse {
  symbol: string;
  timeframe: Timeframe;
  count: number;
  from_cache: boolean;
  candles: Candle[];
  swings: Swing[];
  fvgs: FVG[];
  order_blocks: OrderBlock[];
  structures: StructureEvent[];
  liquidity_sweeps: LiquiditySweep[];
  sessions: SessionName[];
}

export interface LayerVisibility {
  fvgs: boolean;
  orderBlocks: boolean;
  structures: boolean;
  liquidity: boolean;
  killzones: boolean;
  showMitigated: boolean;
}

export interface SymbolsResponse {
  symbols: string[];
  timeframes: Timeframe[];
}

export interface DetectorParams {
  swing_length: number;
  htf_swing_length: number;
  merge_consecutive_fvg: boolean;
  fvg_mitigation_mode: MitigationMode;
  ob_mitigation_mode: MitigationMode;
  min_fvg_pct: number;
}

export interface FilterRules {
  use_htf_bias: boolean;
  htf_bias_mode?: 'structure' | 'fvg_tap' | 'structure_or_fvg_tap';
  htf_fvg_tap_lookback_bars?: number;
  htf_min_aligned?: number;
  killzones: SessionName[];
  require_liquidity_sweep: boolean;
  sweep_type?: 'swing' | 'crt' | 'any';
  sweep_lookback_bars: number;
  confirmation_types: ('BOS' | 'CHoCH' | 'CISD')[];
  confirmation_lookback_bars: number;
  require_ltf_zone_tap?: boolean;
  ltf_zone_tap_lookback_bars?: number;
  ltf_confirm_mode?: 'structure' | 'recent_shift' | 'shift_or_zone';
  ltf_confirm_lookback_bars?: number;
  ltf_min_aligned?: number;
  require_premium_discount?: boolean;
  require_ote?: boolean;
  min_displacement_body_ratio?: number;
  min_displacement_atr_mult?: number;
  min_adx?: number;
  require_ema_alignment?: boolean;
  ema_fast_period?: number;
  ema_slow_period?: number;
  require_btc_macro_filter?: boolean;
  btc_macro_tf?: string;
  btc_macro_ema_period?: number;
  min_sweep_vol_ratio?: number;
}

export interface EntryRules {
  entry_mode?: 'limit_retrace' | 'market_on_confirm';
  array_types: ('FVG' | 'OB')[];
  entry_level: 'edge' | 'ce';
  max_wait_bars: number;
  allow_multiple_open: boolean;
}

export interface RiskRules {
  sl_mode: 'swing_or_zone' | 'zone';
  sl_buffer_pct: number;
  tp_mode: 'fixed_rr' | 'opposing_liquidity' | 'sd_projection';
  rr_ratio: number;
  opposing_liquidity_min_rr: number;
  sd_level?: number;
  sd_lookback_bars?: number;
  sd_min_rr?: number;
  max_bars_in_trade: number;
  min_sl_pct?: number;
  max_sl_pct?: number;
  risk_per_trade_pct: number;
  fixed_risk_usd?: number;
  initial_equity: number;
  breakeven_trigger_r?: number;
  breakeven_offset_r?: number;
  trail_activation_r?: number;
  trail_distance_r?: number;
  trail_use_swings?: boolean;
  partial_tp_r?: number;
  partial_tp_pct?: number;
  partial_move_sl_to_be?: boolean;
}

export interface ExecutionCosts {
  entry_fee_bps: number;
  exit_fee_bps: number;
  slippage_bps: number;
}

export interface StrategyConfig {
  name: string;
  title: string;
  description: string;
  symbol: string;
  ltf: Timeframe;
  htf: Timeframe | '1d' | '1w';
  htf_timeframes?: string[];
  ltf_confirm_timeframes?: string[];
  direction: 'both' | 'long' | 'short';
  detector_params: DetectorParams;
  filters: FilterRules;
  entry: EntryRules;
  risk: RiskRules;
  execution: ExecutionCosts;
}

export interface TradeRecord {
  id: number;
  direction: 'long' | 'short';
  session: SessionName;
  htf_bias: string | null;
  zone_id: string;
  zone_type: 'FVG' | 'OB' | 'CRT';
  zone_top: number;
  zone_bottom: number;
  signal_index: number;
  signal_time: number;
  entry_index: number;
  entry_time: number;
  exit_index: number;
  exit_time: number;
  entry_price: number;
  sl_price: number;
  tp_price: number;
  exit_price: number;
  exit_reason: 'TP' | 'SL' | 'TIMEOUT' | 'END_OF_DATA';
  gross_r: number;
  net_r: number;
  pnl_usd: number;
  fees_usd: number;
  equity_after: number;
  confirmation_kind: string;
  sweep_side: string | null;
  sd_anchor_0?: number | null;
  sd_anchor_1?: number | null;
  sd_level?: number | null;
  entry_reason?: string;
  sl_reason?: string;
  tp_reason?: string;
  entry_label?: string;
  sl_anchor_label?: string;
  tp_label?: string;
  sweep_index?: number | null;
  sweep_price?: number | null;
}

export interface SessionStats {
  session: SessionName;
  trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  net_r: number;
  expectancy_r: number;
  pnl_usd: number;
}

export interface EquityPoint {
  time: number;
  index: number;
  equity: number;
  drawdown_pct: number;
}

export interface BacktestMetrics {
  total_trades: number;
  wins: number;
  losses: number;
  breakevens: number;
  win_rate: number;
  profit_factor: number | null;
  expectancy_r: number;
  avg_win_r: number;
  avg_loss_r: number;
  max_drawdown_pct: number;
  total_return_pct: number;
  final_equity: number;
  total_fees_usd: number;
}

export interface BacktestResult {
  strategy_name: string;
  strategy_title: string;
  symbol: string;
  ltf: string;
  htf: string;
  bars_tested: number;
  from_time: number | null;
  to_time: number | null;
  config: StrategyConfig;
  metrics: BacktestMetrics;
  session_breakdown: SessionStats[];
  equity_curve: EquityPoint[];
  trades: TradeRecord[];
}

export interface StrategiesResponse {
  strategies: StrategyConfig[];
  errors: { file: string; error: string }[];
}

export interface PaperPosition {
  id: number;
  symbol: string;
  direction: 'long' | 'short';
  session: SessionName;
  htf_bias: string | null;
  zone_id: string;
  zone_type: 'FVG' | 'OB' | 'CRT';
  zone_top: number;
  zone_bottom: number;
  signal_time: number;
  entry_time: number;
  exit_time?: number;
  entry_price: number;
  mark_price?: number;
  exit_price?: number;
  exit_reason?: string;
  sl_price: number;
  tp_price: number;
  risk_usd: number;
  contracts: number;
  base_qty: number;
  notional_usd: number;
  max_leverage: number;
  initial_margin_usd: number;
  entry_fee_usd: number;
  total_fees_usd?: number;
  funding_usd: number;
  unrealized_pnl_usd?: number;
  unrealized_r?: number;
  net_pnl_usd?: number;
  net_r?: number;
  confirmation_kind: string;
  sweep_side: string | null;
  sweep_price?: number | null;
  entry_reason: string;
  sl_reason: string;
  tp_reason: string;
  entry_label: string;
  sl_anchor_label: string;
  tp_label: string;
}

export interface PaperPendingOrder {
  id: string;
  symbol: string;
  direction: 'long' | 'short';
  session: SessionName;
  htf_bias: string | null;
  zone_id: string;
  zone_type: 'FVG' | 'OB' | 'CRT';
  zone_top: number;
  zone_bottom: number;
  signal_time: number;
  expire_time: number;
  entry_price: number;
  sl_price: number;
  tp_price: number;
  est_contracts: number;
  est_notional_usd: number;
  max_leverage: number;
  est_margin_usd: number;
  confirmation_kind: string;
  sweep_side: string | null;
  sweep_price?: number | null;
  entry_reason: string;
  sl_reason: string;
  tp_reason: string;
  entry_label: string;
  sl_anchor_label: string;
  tp_label: string;
}

export interface PaperMetrics {
  initial_equity: number;
  wallet_balance: number;
  unrealized_pnl_usd: number;
  total_equity: number;
  net_usd: number;
  net_pct: number;
  used_margin_usd: number;
  free_margin_usd: number;
  total_notional_usd: number;
  effective_leverage: number;
  margin_ratio_pct: number;
  open_count: number;
  pending_count: number;
  closed_count: number;
  wins: number;
  losses: number;
  win_rate: number;
  profit_factor: number | null;
  expectancy_r: number;
  max_drawdown_usd: number;
  max_drawdown_pct: number;
  total_fees_usd: number;
  total_funding_usd: number;
  liquidated: boolean;
}

export interface PaperDashboardResponse {
  generated_at: number;
  strategy_name: string;
  strategy_title: string;
  margin_mode: string;
  leverage_mode: string;
  risk_usd: number;
  max_open: number;
  started_at: number | null;
  last_scan_at: number | null;
  scan_count: number;
  btc_macro: {
    bias: 'bullish' | 'bearish' | null;
    close: number | null;
    ema: number | null;
    tf: string;
    ema_period: number;
  };
  watchlist_count: number;
  metrics: PaperMetrics;
  open_positions: PaperPosition[];
  pending_orders: PaperPendingOrder[];
  closed_trades: PaperPosition[];
  skipped_notes: string[];
}
