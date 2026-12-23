"""FastAPI endpoint tests (offline using monkeypatched OHLCV loader)."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from backend import main as api_main


def _mock_df(limit: int = 200, step: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(77)
    start_ts = int(datetime(2025, 2, 1, 0, 0, tzinfo=timezone.utc).timestamp())
    price = 80000.0
    rows = []
    for i in range(limit):
        o = price
        c = o + float(rng.normal(np.sin(i / 10.0) * 100.0, 180.0))
        h = max(o, c) + abs(float(rng.normal(90.0, 50.0)))
        l = min(o, c) - abs(float(rng.normal(90.0, 50.0)))
        v = float(max(20.0, rng.lognormal(4.5, 0.4)))
        rows.append({"time": start_ts + i * step, "open": o, "high": h, "low": l, "close": c, "volume": v})
        price = c
    return pd.DataFrame(rows)


def test_health_and_symbols():
    client = TestClient(api_main.app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    s = client.get("/api/symbols")
    assert s.status_code == 200
    body = s.json()
    assert "BTC/USDT:USDT" in body["symbols"]
    assert "5m" in body["timeframes"]


def test_candles_smc_strategies_and_backtest(monkeypatch):
    def fake_load_ohlcv(symbol: str, timeframe: str = "15m", limit: int = 500, refresh: bool = False):
        step = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400}.get(timeframe, 300)
        return _mock_df(limit=min(limit, 300), step=step), True

    monkeypatch.setattr(api_main, "load_ohlcv", fake_load_ohlcv)
    client = TestClient(api_main.app)

    c = client.get("/api/candles?symbol=BTC/USDT:USDT&timeframe=5m&limit=100")
    assert c.status_code == 200
    c_body = c.json()
    assert c_body["count"] == 100
    assert c_body["from_cache"] is True
    assert len(c_body["candles"]) == 100

    smc = client.get("/api/smc?symbol=BTC/USDT:USDT&timeframe=5m&limit=150&swing_length=4")
    assert smc.status_code == 200
    s_body = smc.json()
    for key in ("candles", "swings", "fvgs", "order_blocks", "structures", "liquidity_sweeps", "sessions"):
        assert key in s_body

    st = client.get("/api/strategies")
    assert st.status_code == 200
    st_body = st.json()
    assert any(item["name"] == "ny_sweep_fvg" for item in st_body["strategies"])
    assert st_body["errors"] == []

    bt = client.post("/api/backtest", json={"strategy_name": "ny_sweep_fvg", "limit": 250})
    assert bt.status_code == 200
    bt_body = bt.json()
    assert bt_body["strategy_name"] == "ny_sweep_fvg"
    assert "metrics" in bt_body
    assert "session_breakdown" in bt_body
    assert "trades" in bt_body
