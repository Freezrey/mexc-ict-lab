# MEXC ICT / SMC Lab (Phase 1)

Local-first Python + React/TypeScript workbench for researching, visually verifying, and backtesting ICT / Smart Money Concepts (**Fair Value Gaps**, **Order Blocks**, **BOS / CHoCH / CISD**, **Liquidity Sweeps**, and **UTC Killzones**) on **MEXC Perpetual Futures** public market data.

> **Phase 1 Scope:** Public market data ingestion, strictly causal non-repainting detection, interactive Lightweight Charts v5 visual verifier, bar-by-bar backtesting, and the video-to-strategy Agent Skill. No API keys, signing, or live order execution.

## Quick Start

### Option A: Windows PowerShell (single command)
```powershell
.\run.ps1
```

### Option B: Bash / WSL / Git Bash
```bash
./run.sh
```

- **Backend API:** http://127.0.0.1:8000 (FastAPI docs at `/docs`)
- **Frontend UI:** http://localhost:5173

## Key Architecture

| Path | Responsibility |
|---|---|
| `backend/data/mexc_loader.py` | Public MEXC swap OHLCV loader via `ccxt` (`defaultType: 'swap'`), local Parquet/CSV caching in `backend/cache/`, UTC integer-second normalization. |
| `backend/smc/detector.py` | Single-pass strictly causal ICT/SMC detector tracking `formed_index` and `confirmed_index` (prefix-invariant / zero lookahead). |
| `backend/backtest/schema.py` | Pydantic v2 schemas for `/strategies/*.json` and backtest results. |
| `backend/backtest/engine.py` | Strict bar-by-bar simulator with causal HTF bias alignment, conservative SL-before-TP intrabar checks, fees, and slippage. |
| `backend/main.py` | FastAPI endpoints: `/api/health`, `/api/symbols`, `/api/candles`, `/api/smc`, `/api/strategies`, `/api/backtest`. |
| `frontend/src/chart/ZoneBoxPrimitive.ts` | Custom Lightweight Charts v5 `ISeriesPrimitive` rendering Killzones, FVG/OB boxes, BOS/CHoCH/CISD lines, liquidity sweeps, and trade Entry/SL/TP overlays using `logicalToCoordinate`. |
| `frontend/src/chart/ChartView.tsx` | React StrictMode-safe Lightweight Charts v5 candlestick chart with v5 `createSeriesMarkers`. |
| `strategies/ny_sweep_fvg.json` | Starter strategy: HTF 1H bias + London/NY sweep + LTF 5m CHoCH/CISD/BOS + FVG/OB retrace. |
| `.agents/skills/ict-strategy-extractor/SKILL.md` | Antigravity Agent Skill for extracting trading breakdown videos/notes into validated `/strategies/*.json` files. |

## Verification Commands

```powershell
# Unit, API, and anti-lookahead prefix-invariance tests
backend\.venv\Scripts\pytest.exe backend\tests -v

# Frontend TypeScript check + production build
npm --prefix frontend run build
```
