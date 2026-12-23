---
name: ict-strategy-extractor
description: >-
  Extract structured ICT / Smart Money Concepts (SMC) trading setups from YouTube
  links, video transcripts, chart breakdown notes, or trade playbooks and save
  them as validated JSON strategy files under /strategies/ compatible with the
  local MEXC ICT/SMC Lab bar-by-bar backtester.
---

# ICT / SMC Strategy Extractor Skill

Use this skill whenever the user shares a trading breakdown video, transcript, screenshot description, or strategy notes and wants to turn the setup into a testable Phase 1 backtest rule file.

> **Scope Guard (Phase 1 Only):** Never add API keys, signing logic, live order placement, or exchange execution secrets to strategy JSON files. Strategies are strictly for historical simulation and visual verification on public MEXC Perpetual OHLCV data.

---

## 1. Extraction Workflow

Read the user's video/transcript/notes and extract each of the 8 core dimensions. If the source leaves a parameter ambiguous, pick the most faithful conservative default and state your assumption explicitly in the summary to the user.

1. **Market Context & HTF Bias**
   - Instrument symbol (CCXT swap format, e.g., `BTC/USDT:USDT`, `ETH/USDT:USDT`, `SOL/USDT:USDT`).
   - Higher Timeframe (`htf`: `1h` or `4h`) and Lower Timeframe (`ltf`: `5m` or `15m`).
   - Whether HTF BOS/CHoCH directional bias must align (`use_htf_bias: true|false`).
   - Allowed trade direction (`both`, `long`, or `short`).

2. **Liquidity Draw & Sweep Filter**
   - Does the setup require a sell-side (`SSL`) or buy-side (`BSL`) swing liquidity sweep first? (`require_liquidity_sweep: true|false`).
   - Maximum bars between the liquidity sweep and confirmation (`sweep_lookback_bars`).

3. **Killzone / Session Windows (UTC)**
   - Map any EST/EDT/London mentions to the detector's UTC session buckets:
     - `asia` (`00:00–04:00 UTC`)
     - `london` (`07:00–10:00 UTC`)
     - `ny_am` (`12:00–15:00 UTC`)
     - `ny_pm` (`18:00–20:00 UTC`)
     - `off_session` (all other UTC hours)

4. **LTF Confirmation Structure**
   - Allowed causal confirmation triggers (`confirmation_types`): subset of `["BOS", "CHoCH", "CISD"]`.
   - Lookback window after sweep or recent bars (`confirmation_lookback_bars`).

5. **Entry PD Array (Zone)**
   - Allowed entry arrays (`array_types`): subset of `["FVG", "OB"]`. *(Note: Breakers are not yet emitted as a separate primitive in Phase 1; note this if mentioned.)*
   - Entry fill level (`entry_level`): `"edge"` (proximal edge of FVG/OB) or `"ce"` (50% Consequent Encroachment / midpoint).
   - How many bars to wait for a retrace fill before cancelling the pending limit order (`max_wait_bars`).

6. **Stop Loss Rule**
   - `sl_mode`: `"swing_or_zone"` (wider of entry zone boundary and swept swing extreme) or `"zone"` (just beyond FVG/OB distal edge).
   - `sl_buffer_pct`: fractional buffer beyond the SL anchor (e.g., `0.0005` = 5 bps).

7. **Take Profit Rule**
   - `tp_mode`: `"fixed_rr"` (fixed Risk:Reward multiple) or `"opposing_liquidity"` (nearest confirmed opposing swing at least `opposing_liquidity_min_rr` away, falling back to `rr_ratio`).
   - `rr_ratio`: target multiple (e.g., `2.0`, `2.5`, `3.0`).
   - `max_bars_in_trade`: time-stop timeout in LTF bars.

8. **Execution Costs & Risk Parameters**
   - `entry_fee_bps`: maker/taker entry fee in basis points (default `2.0` bps for limit retrace).
   - `exit_fee_bps`: exit fee in basis points (default `5.0` bps).
   - `slippage_bps`: adverse slippage on stop/timeout exits (default `2.0` bps).
   - `risk_per_trade_pct` (default `1.0`) and `initial_equity` (default `10000.0`).

---

## 2. Exact Strategy JSON Schema (`strategies/<strategy_name>.json`)

Every field maps directly to `backend/backtest/schema.py::StrategyConfig`:

```json
{
  "name": "snake_case_unique_id",
  "title": "Human-Readable Strategy Title",
  "description": "Concise summary of the source setup, HTF draw, trigger, and invalidation rules.",
  "symbol": "BTC/USDT:USDT",
  "ltf": "5m",
  "htf": "1h",
  "direction": "both",
  "detector_params": {
    "swing_length": 4,
    "htf_swing_length": 4,
    "merge_consecutive_fvg": false,
    "fvg_mitigation_mode": "ce",
    "ob_mitigation_mode": "touch",
    "min_fvg_pct": 0.0
  },
  "filters": {
    "use_htf_bias": true,
    "killzones": ["ny_am", "ny_pm"],
    "require_liquidity_sweep": true,
    "sweep_lookback_bars": 24,
    "confirmation_types": ["CHoCH", "CISD"],
    "confirmation_lookback_bars": 18
  },
  "entry": {
    "array_types": ["FVG", "OB"],
    "entry_level": "edge",
    "max_wait_bars": 14,
    "allow_multiple_open": false
  },
  "risk": {
    "sl_mode": "swing_or_zone",
    "sl_buffer_pct": 0.0005,
    "tp_mode": "fixed_rr",
    "rr_ratio": 2.0,
    "opposing_liquidity_min_rr": 1.5,
    "max_bars_in_trade": 96,
    "risk_per_trade_pct": 1.0,
    "initial_equity": 10000.0
  },
  "execution": {
    "entry_fee_bps": 2.0,
    "exit_fee_bps": 5.0,
    "slippage_bps": 2.0
  }
}
```

### Schema Field Reference

| Section | Field | Allowed Values / Bounds |
|---|---|---|
| Root | `name` | Unique `snake_case` identifier matching filename |
| Root | `symbol` | CCXT perpetual format (`BTC/USDT:USDT`, etc.) |
| Root | `ltf`, `htf` | `"5m"`, `"15m"`, `"30m"`, `"1h"`, `"4h"`, `"1d"`, `"1w"` |
| Root | `htf_timeframes` | Optional list of HTF bias TFs, e.g. `["1w", "1d", "4h"]` (falls back to `[htf]`) |
| Root | `ltf_confirm_timeframes` | Optional list of intermediate LTF confirm TFs, e.g. `["30m", "15m"]` |
| Root | `direction` | `"both"`, `"long"`, `"short"` |
| `detector_params` | `swing_length`, `htf_swing_length` | Integer `1..30` |
| `detector_params` | `merge_consecutive_fvg` | `true` / `false` |
| `detector_params` | `fvg_mitigation_mode`, `ob_mitigation_mode` | `"touch"`, `"ce"`, `"full"` |
| `filters` | `htf_bias_mode` | `"structure"`, `"fvg_tap"`, `"structure_or_fvg_tap"` (default `"structure"`) |
| `filters` | `htf_fvg_tap_lookback_bars` | Integer `1..200` (default `24`) |
| `filters` | `htf_min_aligned` | `0` = all `htf_timeframes`, or `1..5` (e.g. `2` for 2/3 HTF agreement) |
| `filters` | `ltf_confirm_mode` | `"structure"`, `"recent_shift"`, `"shift_or_zone"` (default `"structure"`) |
| `filters` | `ltf_confirm_lookback_bars` | Integer `1..500` in execution `ltf` bars (default `24`) |
| `filters` | `ltf_min_aligned` | `0` = all `ltf_confirm_timeframes`, or `1..5` |
| `risk` | `min_sl_pct`, `max_sl_pct` | Optional SL distance bounds as fractions (`0.0` = disabled) |
| `filters` | `sweep_type` | `"swing"`, `"crt"`, `"any"` (default `"swing"`) |
| `filters` | `require_ltf_zone_tap` | `true` / `false` (default `false`) |
| `filters` | `ltf_zone_tap_lookback_bars` | Integer `1..200` (default `24`) |
| `filters` | `killzones` | List of `"asia"`, `"london"`, `"ny_am"`, `"ny_pm"`, `"off_session"` |
| `filters` | `confirmation_types` | List of `"BOS"`, `"CHoCH"`, `"CISD"` |
| `entry` | `entry_mode` | `"limit_retrace"`, `"market_on_confirm"` (default `"limit_retrace"`) |
| `entry` | `array_types` | List of `"FVG"`, `"OB"` |
| `entry` | `entry_level` | `"edge"`, `"ce"` |
| `risk` | `sl_mode` | `"swing_or_zone"`, `"zone"` |
| `risk` | `tp_mode` | `"fixed_rr"`, `"opposing_liquidity"`, `"sd_projection"` |
| `risk` | `sd_level` | Positive multiplier `0.25..12.0` (e.g. `4.0` projects to `-4.0` SD beyond manipulation leg origin) |
| `risk` | `sd_lookback_bars` | Lookback window `4..120` bars for manipulation extreme (`anchor_1`) and origin swing (`anchor_0`) |
| `risk` | `sd_min_rr` | Minimum R:R floor when using `sd_projection` (default `1.5`) |
| `risk` | `fixed_risk_usd` | Optional fixed dollar risk per trade (`0.0` = use `risk_per_trade_pct`, e.g., `1.0` on a `$50` account) |
| `risk` | `breakeven_trigger_r`, `breakeven_offset_r` | Optional BE trigger in R (`0.0` = off) and fee buffer offset (default `0.1R`) |
| `risk` | `trail_activation_r`, `trail_distance_r`, `trail_use_swings` | Optional causal trailing stop (`0.0` = off), R-distance trail or confirmed swing trail |
| `risk` | `partial_tp_r`, `partial_tp_pct`, `partial_move_sl_to_be` | Optional scale-out level in R (`0.0` = off), fraction closed (default `0.5`), move runner SL to BE |
| `filters` | `require_premium_discount` | `true` / `false` (causal dealing-range 50% EQ: longs <= EQ, shorts >= EQ) |
| `filters` | `require_ote` | `true` / `false` (causal 62%–79% Optimal Trade Entry retracement of dealing range) |
| `filters` | `min_displacement_body_ratio` | `0.0..1.0` minimum `\|close-open\|/(high-low)` on displacement/FVG candle |
| `filters` | `min_displacement_atr_mult` | `0.0..10.0` minimum displacement body relative to trailing causal `ATR(14)` |
| `filters` | `min_adx` | `0.0..100.0` minimum causal `ADX(14)` on LTF (skip choppy ranges) |
| `filters` | `require_ema_alignment` | `true` / `false` (`ema_fast_period` > `ema_slow_period` for longs, `<` for shorts; defaults 20/50) |
| `filters` | `require_btc_macro_filter` | `true` / `false` (causal closed BTC `btc_macro_tf` close vs `EMA(btc_macro_ema_period)`; defaults `4h`, `50`) |
| `filters` | `min_sweep_vol_ratio` | `0.0..10.0` minimum sweep-bar volume divided by trailing 20-bar mean volume |

---

## 3. Save & Validate

1. Write the file to `strategies/<strategy_name>.json` (never overwrite an existing strategy unless explicitly requested).
2. Validate against Pydantic `StrategyConfig` immediately:

```powershell
backend\.venv\Scripts\python.exe -c "from pathlib import Path; from backend.backtest.schema import StrategyConfig; cfg = StrategyConfig.model_validate_json(Path('strategies/<strategy_name>.json').read_text(encoding='utf-8')); print('VALID:', cfg.name, cfg.ltf, cfg.htf)"
```

3. Report to the user:
   - File path created
   - Extracted rule table (marking any assumptions made)
   - Any rules from the video that could not yet be modeled in Phase 1 (e.g., SMT divergence, news blackout calendars, partial TPs) so nothing is silently dropped.
   - Instruct the user to open the **Backtest** drawer in the UI and select the new strategy (it auto-discovers every `strategies/*.json`).
