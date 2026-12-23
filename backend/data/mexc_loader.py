"""MEXC Perpetual Futures OHLCV loader with local Parquet/CSV caching."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

import ccxt
import pandas as pd

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent.parent / "cache"

TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "12h": 43200,
    "1d": 86400,
    "1w": 604800,
}

SUPPORTED_TIMEFRAMES: list[str] = ["5m", "15m", "1h", "4h"]

DEFAULT_SYMBOLS: list[str] = [
    "BTC/USDT:USDT",
    "ETH/USDT:USDT",
    "SOL/USDT:USDT",
    "XRP/USDT:USDT",
    "SUI/USDT:USDT",
    "DOGE/USDT:USDT",
    "BNB/USDT:USDT",
    "AVAX/USDT:USDT",
]

OHLCV_COLUMNS = ["time", "open", "high", "low", "close", "volume"]


def normalize_symbol(symbol: str) -> str:
    """Normalize user symbol input to CCXT linear swap format (e.g. BTC/USDT:USDT)."""
    cleaned = symbol.strip().upper()
    if not cleaned:
        raise ValueError("Symbol must not be empty.")

    # Already normalized perpetual format, e.g. BTC/USDT:USDT
    if ":" in cleaned and "/" in cleaned:
        return cleaned

    # Spot-style format, e.g. BTC/USDT -> BTC/USDT:USDT
    if "/" in cleaned:
        base, quote = cleaned.split("/", 1)
        return f"{base}/{quote}:{quote}"

    # Compact format, e.g. BTCUSDT or BTC_USDT
    compact = re.sub(r"[_-]", "", cleaned)
    for quote in ("USDT", "USDC", "USD"):
        if compact.endswith(quote) and len(compact) > len(quote):
            base = compact[: -len(quote)]
            return f"{base}/{quote}:{quote}"

    return cleaned


def validate_timeframe(timeframe: str) -> str:
    tf = timeframe.strip().lower()
    if tf not in TIMEFRAME_SECONDS:
        supported = ", ".join(SUPPORTED_TIMEFRAMES)
        raise ValueError(f"Unsupported timeframe '{timeframe}'. Supported: {supported}")
    return tf


def _safe_filename(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", symbol).strip("_")


def _cache_paths(symbol: str, timeframe: str, cache_dir: Path | None = None) -> tuple[Path, Path]:
    base_dir = cache_dir if cache_dir is not None else CACHE_DIR
    base_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{_safe_filename(symbol)}__{timeframe}"
    return base_dir / f"{stem}.parquet", base_dir / f"{stem}.csv"


def _create_exchange() -> ccxt.mexc:
    return ccxt.mexc(
        {
            "enableRateLimit": True,
            "options": {
                "defaultType": "swap",
            },
        }
    )


def clean_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Sort ascending, deduplicate timestamps, cast dtypes, and normalize time to UTC seconds."""
    if df.empty:
        return pd.DataFrame(
            {
                "time": pd.Series(dtype="int64"),
                "open": pd.Series(dtype="float64"),
                "high": pd.Series(dtype="float64"),
                "low": pd.Series(dtype="float64"),
                "close": pd.Series(dtype="float64"),
                "volume": pd.Series(dtype="float64"),
            }
        )

    out = df[OHLCV_COLUMNS].copy()
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out["time"] = pd.to_numeric(out["time"], errors="coerce")
    out = out.dropna(subset=OHLCV_COLUMNS)

    if out.empty:
        return clean_ohlcv_df(pd.DataFrame())

    # Convert milliseconds to integer UTC seconds if needed
    max_t = float(out["time"].max())
    if max_t > 10_000_000_000:
        out["time"] = (out["time"] // 1000).astype("int64")
    else:
        out["time"] = out["time"].astype("int64")

    for col in ("open", "high", "low", "close", "volume"):
        out[col] = out[col].astype("float64")

    out = out.drop_duplicates(subset=["time"], keep="last")
    out = out.sort_values("time", ascending=True).reset_index(drop=True)
    return out


def _read_cache(parquet_path: Path, csv_path: Path) -> pd.DataFrame | None:
    if parquet_path.exists():
        try:
            return clean_ohlcv_df(pd.read_parquet(parquet_path))
        except Exception as exc:
            logger.warning("Failed to read parquet cache %s: %s", parquet_path, exc)
    if csv_path.exists():
        try:
            return clean_ohlcv_df(pd.read_csv(csv_path))
        except Exception as exc:
            logger.warning("Failed to read csv cache %s: %s", csv_path, exc)
    return None


def _write_cache(df: pd.DataFrame, parquet_path: Path, csv_path: Path) -> None:
    try:
        df.to_parquet(parquet_path, index=False)
    except Exception as exc:
        logger.warning("Parquet write failed (%s); falling back to CSV: %s", parquet_path, exc)
        df.to_csv(csv_path, index=False)


def _fetch_paginated_ohlcv(
    exchange: ccxt.mexc,
    symbol: str,
    timeframe: str,
    since_ms: int,
    target_limit: int,
    chunk_limit: int = 1000,
) -> list[list[float]]:
    tf_ms = TIMEFRAME_SECONDS[timeframe] * 1000
    all_rows: list[list[float]] = []
    cursor_ms = since_ms
    now_ms = int(time.time() * 1000)
    last_ts = -1
    max_pages = max(5, (target_limit // 400) + 6)

    for _ in range(max_pages):
        batch = exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=cursor_ms, limit=chunk_limit)
        if not batch:
            break

        batch_last_ts = int(batch[-1][0])
        if batch_last_ts <= last_ts:
            break

        all_rows.extend(batch)
        last_ts = batch_last_ts
        cursor_ms = batch_last_ts + tf_ms

        if len(batch) < 2:
            break
        if cursor_ms >= now_ms:
            break
        if len(all_rows) >= target_limit + chunk_limit:
            break

    return all_rows


def load_ohlcv(
    symbol: str,
    timeframe: str = "15m",
    limit: int = 500,
    refresh: bool = False,
    cache_dir: Path | None = None,
) -> tuple[pd.DataFrame, bool]:
    """Load MEXC Perpetual OHLCV candles from local cache or live public REST API.

    Returns ``(df, from_cache)`` where ``df`` has ascending unique UTC integer-second ``time``.
    """
    norm_symbol = normalize_symbol(symbol)
    tf = validate_timeframe(timeframe)
    limit = max(10, int(limit))

    parquet_path, csv_path = _cache_paths(norm_symbol, tf, cache_dir=cache_dir)
    cached_df = _read_cache(parquet_path, csv_path)

    if cached_df is not None and not refresh and len(cached_df) >= limit:
        return cached_df.tail(limit).reset_index(drop=True), True

    tf_sec = TIMEFRAME_SECONDS[tf]
    now_ms = int(time.time() * 1000)

    # Fetch only forward from last cached candle if we already have enough history and are refreshing
    if cached_df is not None and refresh and len(cached_df) >= limit:
        last_cached_ms = int(cached_df["time"].iloc[-1]) * 1000
        since_ms = max(0, last_cached_ms - 5 * tf_sec * 1000)
        target_limit = max(50, int((now_ms - since_ms) / (tf_sec * 1000)) + 20)
    else:
        since_ms = now_ms - (limit + 50) * tf_sec * 1000
        target_limit = limit + 50

    try:
        exchange = _create_exchange()
        rows = _fetch_paginated_ohlcv(
            exchange=exchange,
            symbol=norm_symbol,
            timeframe=tf,
            since_ms=since_ms,
            target_limit=target_limit,
        )
        if not rows:
            if cached_df is not None and not cached_df.empty:
                logger.warning("Empty response from MEXC for %s %s; returning cache.", norm_symbol, tf)
                return cached_df.tail(limit).reset_index(drop=True), True
            raise RuntimeError(f"MEXC returned no OHLCV data for {norm_symbol} ({tf}).")

        fresh_df = clean_ohlcv_df(pd.DataFrame(rows, columns=OHLCV_COLUMNS))
        if cached_df is not None and not cached_df.empty:
            merged_df = clean_ohlcv_df(pd.concat([cached_df, fresh_df], ignore_index=True))
        else:
            merged_df = fresh_df

        _write_cache(merged_df, parquet_path, csv_path)
        return merged_df.tail(limit).reset_index(drop=True), False

    except Exception as exc:
        if cached_df is not None and not cached_df.empty:
            logger.warning(
                "MEXC fetch failed for %s %s (%s); falling back to cached data (%d bars).",
                norm_symbol,
                tf,
                exc,
                len(cached_df),
            )
            return cached_df.tail(limit).reset_index(drop=True), True
        raise RuntimeError(f"Failed to fetch {norm_symbol} ({tf}) from MEXC: {exc}") from exc


def df_to_candle_dicts(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Convert cleaned OHLCV DataFrame to Lightweight Charts v5 candle dictionaries."""
    if df.empty:
        return []
    records = df[OHLCV_COLUMNS].to_dict(orient="records")
    return [
        {
            "time": int(r["time"]),
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
            "volume": float(r["volume"]),
        }
        for r in records
    ]
