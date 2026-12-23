"""Pydantic v2 strategy configuration and backtest result schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DetectorParams(BaseModel):
    swing_length: int = Field(default=5, ge=1, le=30)
    htf_swing_length: int = Field(default=5, ge=1, le=30)
    merge_consecutive_fvg: bool = False
    fvg_mitigation_mode: Literal["touch", "ce", "full"] = "ce"
    ob_mitigation_mode: Literal["touch", "ce", "full"] = "touch"
    min_fvg_pct: float = Field(default=0.0, ge=0.0)


class FilterRules(BaseModel):
    use_htf_bias: bool = True
    htf_bias_mode: Literal["structure", "fvg_tap", "structure_or_fvg_tap"] = "structure"
    htf_fvg_tap_lookback_bars: int = Field(default=24, ge=1, le=200)
    htf_min_aligned: int = Field(default=0, ge=0, le=5)
    killzones: list[Literal["asia", "london", "ny_am", "ny_pm", "off_session"]] = Field(
        default_factory=lambda: ["ny_am", "ny_pm", "london"]
    )
    require_liquidity_sweep: bool = True
    sweep_type: Literal["swing", "crt", "any"] = "swing"
    sweep_lookback_bars: int = Field(default=20, ge=1, le=200)
    confirmation_types: list[Literal["BOS", "CHoCH", "CISD"]] = Field(
        default_factory=lambda: ["CHoCH", "CISD"]
    )
    confirmation_lookback_bars: int = Field(default=15, ge=1, le=200)
    require_ltf_zone_tap: bool = False
    ltf_zone_tap_lookback_bars: int = Field(default=24, ge=1, le=200)
    ltf_confirm_mode: Literal["structure", "recent_shift", "shift_or_zone"] = "structure"
    ltf_confirm_lookback_bars: int = Field(default=24, ge=1, le=500)
    ltf_min_aligned: int = Field(default=0, ge=0, le=5)
    require_premium_discount: bool = False
    require_ote: bool = False
    min_displacement_body_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    min_displacement_atr_mult: float = Field(default=0.0, ge=0.0, le=10.0)
    min_adx: float = Field(default=0.0, ge=0.0, le=100.0)
    require_ema_alignment: bool = False
    ema_fast_period: int = Field(default=20, ge=2, le=200)
    ema_slow_period: int = Field(default=50, ge=5, le=400)
    require_btc_macro_filter: bool = False
    btc_macro_tf: str = "4h"
    btc_macro_ema_period: int = Field(default=50, ge=5, le=300)
    min_sweep_vol_ratio: float = Field(default=0.0, ge=0.0, le=10.0)


class EntryRules(BaseModel):
    entry_mode: Literal["limit_retrace", "market_on_confirm"] = "limit_retrace"
    array_types: list[Literal["FVG", "OB"]] = Field(default_factory=lambda: ["FVG", "OB"])
    entry_level: Literal["edge", "ce"] = "edge"
    max_wait_bars: int = Field(default=12, ge=1, le=100)
    allow_multiple_open: bool = False


class RiskRules(BaseModel):
    sl_mode: Literal["swing_or_zone", "zone"] = "swing_or_zone"
    sl_buffer_pct: float = Field(default=0.0005, ge=0.0, le=0.05)
    tp_mode: Literal["fixed_rr", "opposing_liquidity", "sd_projection"] = "fixed_rr"
    rr_ratio: float = Field(default=2.5, gt=0.1, le=30.0)
    opposing_liquidity_min_rr: float = Field(default=1.5, gt=0.1, le=30.0)
    sd_level: float = Field(default=4.0, gt=0.25, le=12.0)
    sd_lookback_bars: int = Field(default=24, ge=4, le=120)
    sd_min_rr: float = Field(default=1.5, gt=0.1, le=30.0)
    max_bars_in_trade: int = Field(default=96, ge=1, le=5000)
    min_sl_pct: float = Field(default=0.0, ge=0.0, le=0.1)
    max_sl_pct: float = Field(default=0.0, ge=0.0, le=0.5)
    risk_per_trade_pct: float = Field(default=1.0, gt=0.05, le=25.0)
    fixed_risk_usd: float = Field(default=0.0, ge=0.0)
    initial_equity: float = Field(default=10000.0, gt=0.0)
    breakeven_trigger_r: float = Field(default=0.0, ge=0.0, le=20.0)
    breakeven_offset_r: float = Field(default=0.1, ge=-1.0, le=5.0)
    trail_activation_r: float = Field(default=0.0, ge=0.0, le=20.0)
    trail_distance_r: float = Field(default=1.5, ge=0.25, le=10.0)
    trail_use_swings: bool = False
    partial_tp_r: float = Field(default=0.0, ge=0.0, le=20.0)
    partial_tp_pct: float = Field(default=0.5, gt=0.0, lt=1.0)
    partial_move_sl_to_be: bool = True


class ExecutionCosts(BaseModel):
    entry_fee_bps: float = Field(default=2.0, ge=0.0, le=100.0)
    exit_fee_bps: float = Field(default=5.0, ge=0.0, le=100.0)
    slippage_bps: float = Field(default=2.0, ge=0.0, le=100.0)


class StrategyConfig(BaseModel):
    name: str
    title: str
    description: str = ""
    symbol: str = "BTC/USDT:USDT"
    ltf: str = "5m"
    htf: str = "1h"
    htf_timeframes: list[str] = Field(default_factory=list)
    ltf_confirm_timeframes: list[str] = Field(default_factory=list)
    direction: Literal["both", "long", "short"] = "both"
    detector_params: DetectorParams = Field(default_factory=DetectorParams)
    filters: FilterRules = Field(default_factory=FilterRules)
    entry: EntryRules = Field(default_factory=EntryRules)
    risk: RiskRules = Field(default_factory=RiskRules)
    execution: ExecutionCosts = Field(default_factory=ExecutionCosts)


class TradeRecord(BaseModel):
    id: int
    direction: Literal["long", "short"]
    session: str
    htf_bias: str | None = None
    zone_id: str
    zone_type: Literal["FVG", "OB", "CRT"]
    zone_top: float
    zone_bottom: float
    signal_index: int
    signal_time: int
    entry_index: int
    entry_time: int
    exit_index: int
    exit_time: int
    entry_price: float
    sl_price: float
    tp_price: float
    exit_price: float
    exit_reason: Literal["TP", "SL", "TIMEOUT", "END_OF_DATA"]
    gross_r: float
    net_r: float
    pnl_usd: float
    fees_usd: float
    equity_after: float
    confirmation_kind: str
    sweep_side: str | None = None
    sd_anchor_0: float | None = None
    sd_anchor_1: float | None = None
    sd_level: float | None = None
    entry_reason: str = ""
    sl_reason: str = ""
    tp_reason: str = ""
    entry_label: str = ""
    sl_anchor_label: str = ""
    tp_label: str = ""
    sweep_index: int | None = None
    sweep_price: float | None = None


class SessionStats(BaseModel):
    session: str
    trades: int
    wins: int
    losses: int
    win_rate: float
    net_r: float
    expectancy_r: float
    pnl_usd: float


class EquityPoint(BaseModel):
    time: int
    index: int
    equity: float
    drawdown_pct: float


class BacktestMetrics(BaseModel):
    total_trades: int
    wins: int
    losses: int
    breakevens: int
    win_rate: float
    profit_factor: float | None
    expectancy_r: float
    avg_win_r: float
    avg_loss_r: float
    max_drawdown_pct: float
    total_return_pct: float
    final_equity: float
    total_fees_usd: float


class BacktestResult(BaseModel):
    strategy_name: str
    strategy_title: str
    symbol: str
    ltf: str
    htf: str
    bars_tested: int
    from_time: int | None
    to_time: int | None
    config: StrategyConfig
    metrics: BacktestMetrics
    session_breakdown: list[SessionStats]
    equity_curve: list[EquityPoint]
    trades: list[TradeRecord]
