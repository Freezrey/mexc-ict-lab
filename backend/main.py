"""FastAPI server for the local ICT/SMC Research, Visual Verifier & Backtesting Workbench."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.backtest.engine import run_backtest
from backend.backtest.schema import BacktestResult, StrategyConfig
from backend.paper.mexc_simulator import (
    load_dashboard_payload,
    reset_paper_state,
    run_live_paper_scan,
)
from backend.data.mexc_loader import (
    DEFAULT_SYMBOLS,
    SUPPORTED_TIMEFRAMES,
    TIMEFRAME_SECONDS,
    df_to_candle_dicts,
    load_ohlcv,
    normalize_symbol,
    validate_timeframe,
)
from backend.smc.detector import detect_smc

ROOT_DIR = Path(__file__).resolve().parent.parent
STRATEGIES_DIR = ROOT_DIR / "strategies"

app = FastAPI(
    title="MEXC ICT/SMC Lab API",
    version="1.0.0",
    description="Local-first market data, non-repainting ICT/SMC detector, and bar-by-bar backtester (Phase 1).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class BacktestRequest(BaseModel):
    strategy_name: str | None = None
    config: StrategyConfig | None = None
    symbol: str | None = None
    ltf: str | None = None
    htf: str | None = None
    limit: int = 1500
    refresh: bool = False


def _load_strategy_by_name(name: str) -> StrategyConfig:
    safe_name = name.removesuffix(".json")
    path = STRATEGIES_DIR / f"{safe_name}.json"
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Strategy '{safe_name}' not found in /strategies/.")
    try:
        raw = path.read_text(encoding="utf-8")
        return StrategyConfig.model_validate_json(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid strategy JSON '{safe_name}': {exc}") from exc


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "mode": "phase1_research_only"}


@app.get("/api/symbols")
def get_symbols() -> dict[str, Any]:
    return {
        "symbols": DEFAULT_SYMBOLS,
        "timeframes": SUPPORTED_TIMEFRAMES,
    }


@app.get("/api/candles")
def get_candles(
    symbol: str = Query(default="BTC/USDT:USDT"),
    timeframe: str = Query(default="15m"),
    limit: int = Query(default=500, ge=20, le=5000),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        norm_symbol = normalize_symbol(symbol)
        tf = validate_timeframe(timeframe)
        df, from_cache = load_ohlcv(norm_symbol, tf, limit=limit, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "symbol": norm_symbol,
        "timeframe": tf,
        "count": len(df),
        "from_cache": from_cache,
        "candles": df_to_candle_dicts(df),
    }


@app.get("/api/smc")
def get_smc(
    symbol: str = Query(default="BTC/USDT:USDT"),
    timeframe: str = Query(default="15m"),
    limit: int = Query(default=500, ge=20, le=5000),
    refresh: bool = Query(default=False),
    swing_length: int = Query(default=5, ge=1, le=30),
    merge_fvg: bool = Query(default=False),
    fvg_mitigation: Literal["touch", "ce", "full"] = Query(default="ce"),
    ob_mitigation: Literal["touch", "ce", "full"] = Query(default="touch"),
    min_fvg_pct: float = Query(default=0.0, ge=0.0),
) -> dict[str, Any]:
    try:
        norm_symbol = normalize_symbol(symbol)
        tf = validate_timeframe(timeframe)
        df, from_cache = load_ohlcv(norm_symbol, tf, limit=limit, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    smc = detect_smc(
        df,
        swing_length=swing_length,
        merge_consecutive_fvg=merge_fvg,
        fvg_mitigation_mode=fvg_mitigation,
        ob_mitigation_mode=ob_mitigation,
        min_fvg_pct=min_fvg_pct,
    )

    return {
        "symbol": norm_symbol,
        "timeframe": tf,
        "count": len(df),
        "from_cache": from_cache,
        "candles": df_to_candle_dicts(df),
        **smc,
    }


@app.get("/api/strategies")
def list_strategies() -> dict[str, Any]:
    STRATEGIES_DIR.mkdir(parents=True, exist_ok=True)
    strategies: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for path in sorted(STRATEGIES_DIR.glob("*.json")):
        try:
            cfg = StrategyConfig.model_validate_json(path.read_text(encoding="utf-8"))
            strategies.append(cfg.model_dump())
        except Exception as exc:
            errors.append({"file": path.name, "error": str(exc)})

    return {"strategies": strategies, "errors": errors}


@app.post("/api/backtest", response_model=BacktestResult)
def run_strategy_backtest(req: BacktestRequest) -> BacktestResult:
    if req.config is not None:
        cfg = req.config.model_copy(deep=True)
    elif req.strategy_name:
        cfg = _load_strategy_by_name(req.strategy_name)
    else:
        raise HTTPException(status_code=400, detail="Provide either 'strategy_name' or 'config'.")

    if req.symbol:
        cfg.symbol = normalize_symbol(req.symbol)
    else:
        cfg.symbol = normalize_symbol(cfg.symbol)

    if req.ltf:
        cfg.ltf = validate_timeframe(req.ltf)
    else:
        cfg.ltf = validate_timeframe(cfg.ltf)

    if req.htf:
        cfg.htf = validate_timeframe(req.htf)
    else:
        cfg.htf = validate_timeframe(cfg.htf)

    limit = max(50, min(int(req.limit), 10000))

    try:
        ltf_df, _ = load_ohlcv(cfg.symbol, cfg.ltf, limit=limit, refresh=req.refresh)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    ltf_sec = TIMEFRAME_SECONDS[cfg.ltf]
    span_sec = len(ltf_df) * ltf_sec

    needed_extra_tfs: list[str] = []
    if cfg.filters.use_htf_bias:
        for tf in (cfg.htf_timeframes if cfg.htf_timeframes else [cfg.htf]):
            norm_tf = validate_timeframe(tf)
            if norm_tf not in needed_extra_tfs:
                needed_extra_tfs.append(norm_tf)
    for tf in cfg.ltf_confirm_timeframes:
        norm_tf = validate_timeframe(tf)
        if norm_tf not in needed_extra_tfs:
            needed_extra_tfs.append(norm_tf)

    extra_tfs: dict[str, Any] = {}
    for tf in needed_extra_tfs:
        tf_sec = TIMEFRAME_SECONDS[tf]
        if tf == "1w":
            tf_limit = 120
        elif tf == "1d":
            tf_limit = max(220, int(math.ceil(span_sec / tf_sec)) + 120)
        elif tf == "4h":
            tf_limit = max(350, int(math.ceil(span_sec / tf_sec)) + 200)
        elif tf == "30m":
            tf_limit = max(400, int(math.ceil(span_sec / tf_sec)) + 120)
        elif tf == "15m":
            tf_limit = max(600, int(math.ceil(span_sec / tf_sec)) + 120)
        else:
            tf_limit = max(250, int(math.ceil(span_sec / tf_sec)) + 120)
        try:
            df_tf, _ = load_ohlcv(cfg.symbol, tf, limit=tf_limit, refresh=req.refresh)
            extra_tfs[tf] = df_tf
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Failed to load TF data ({cfg.symbol} {tf}): {exc}"
            ) from exc

    htf_df = extra_tfs.get(cfg.htf)
    if cfg.filters.require_btc_macro_filter:
        btc_tf = validate_timeframe(cfg.filters.btc_macro_tf)
        btc_tf_sec = TIMEFRAME_SECONDS[btc_tf]
        btc_limit = max(350, int(math.ceil(span_sec / btc_tf_sec)) + cfg.filters.btc_macro_ema_period + 60)
        try:
            btc_df, _ = load_ohlcv("BTC/USDT:USDT", btc_tf, limit=btc_limit, refresh=req.refresh)
            extra_tfs["BTC_MACRO"] = btc_df
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Failed to load BTC macro data ({btc_tf}): {exc}"
            ) from exc
    return run_backtest(ltf_df, htf_df, cfg, extra_tfs=extra_tfs)


class PaperScanRequest(BaseModel):
    top_n: int = 30
    max_open: int = 3


@app.get("/api/paper/state")
def get_paper_state() -> dict[str, Any]:
    return load_dashboard_payload()


@app.post("/api/paper/scan")
def trigger_paper_scan(req: PaperScanRequest | None = None) -> dict[str, Any]:
    top_n = req.top_n if req is not None else 30
    max_open = req.max_open if req is not None else 3
    try:
        return run_live_paper_scan(top_n=max(5, min(top_n, 50)), max_open=max(1, min(max_open, 10)))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Paper scan failed: {exc}") from exc


@app.post("/api/paper/reset")
def reset_paper_account() -> dict[str, Any]:
    return reset_paper_state(initial_equity=50.0, risk_usd=1.0, max_open=3)


DOCS_DIR = ROOT_DIR / "docs"
DOCS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/paper", StaticFiles(directory=str(DOCS_DIR), html=True), name="paper_dashboard")
