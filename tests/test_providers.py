import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import sys

import httpx
import pandas as pd
import pytest

from backend.data import HistoryUnavailable, HistoryStore
from backend.main import create_app
from backend.providers.base import BaseDataProvider
from backend.providers.config import create_store
from backend.providers.custom_template import CustomProvider
from backend.providers.yahoo import YahooProvider, merge_overnight


def candles(index, closes):
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 10}, index=index)


def write_quotes(path, times, closes):
    frame = candles(times, closes)
    frame.index.name = "time"
    frame.to_csv(path)


def request(app, path, **kwargs):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.get(path, **kwargs)
    return asyncio.run(run())


def test_csv_uses_market_calendar_and_explicit_hourly_timezone(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEDESK_PROVIDER", "csv")
    config = tmp_path / "config.yaml"
    config.write_text("csv: {calendar: '24/7', supports_24h: true}", encoding="utf-8")
    (tmp_path / "csv").mkdir()
    dates = pd.date_range("2025-01-01", "2025-06-30", freq="D")
    hours = pd.date_range("2025-06-27", "2025-07-01", freq="h", inclusive="left", tz="UTC")
    write_quotes(tmp_path / "csv/BTC-USD_1d.csv", dates, range(100, 100 + len(dates)))
    write_quotes(tmp_path / "csv/BTC-USD_1h.csv", hours, range(200, 200 + len(hours)))
    store = create_store(config, tmp_path)
    app = create_app(store, clock=lambda: datetime(2025, 7, 1, 1, tzinfo=timezone.utc))
    r = request(app, "/api/waves/BTC-USD")
    assert r.status_code == 200, r.text
    result = r.json()
    assert list(result["levels"]) == ["3M", "1M", "1W", "1D", "4H", "1H"]
    assert any(pd.Timestamp(bar["time"]).weekday() == 6 for bar in result["levels"]["1D"]["bars"])
    assert result["levels"]["1H"]["bars"][-1]["time"] == "2025-07-01T00:00:00Z"
    assert all(not bar["is_forming"] for bar in result["levels"]["1H"]["bars"])
    assert request(app, "/api/matrix").status_code == 404
    assert request(app, "/api/charts/BTC-USD").status_code == 404
    r = request(app, "/")
    assert all(term not in r.text for term in ("terminal.js", "15m", "均线矩阵", "四屏"))
    assert request(app, "/api/health").json()["symbols"] == ["SPY", "QQQ", "DIA", "IWM"]


def test_csv_rejects_naive_hours_and_accepts_equity_style_codes(tmp_path):
    from backend.providers.csv import CSVProvider

    write_quotes(tmp_path / "00700.HK_1h.csv", ["2025-06-27 09:30:00"], [410])
    with pytest.raises(ValueError, match="时区偏移"):
        CSVProvider(tmp_path, calendar="XHKG").fetch_hourly("00700.HK")


def test_yahoo_normalizes_bars_and_leaves_proxy_disabled(monkeypatch):
    calls = []

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol
            self.history_metadata = {"instrumentType": "ETF"}

        def history(self, **kwargs):
            calls.append((self.symbol, kwargs))
            if kwargs["interval"] == "1d":
                return candles(pd.date_range("2025-01-02", periods=2, tz="America/New_York"), [100, 110])
            return candles(pd.date_range("2025-01-02 16:00Z", periods=2, freq="h"), [100, 110])

    monkeypatch.setattr("backend.providers.yahoo.yf.Ticker", Ticker)
    provider = YahooProvider()
    assert str(provider.fetch_daily("SPY").index[0]) == "2025-01-02 00:00:00"
    assert str(provider.fetch_hourly("SPY").index.tz) == "UTC"
    assert provider.fetch_hourly("DIA") is None
    assert calls[0][1]["auto_adjust"]
    assert calls[0][1]["period"] == "max"
    assert calls[1][1]["prepost"]
    assert all(symbol == "SPY" for symbol, _ in calls)


def test_proxy_uses_only_closed_matching_hours_and_never_fabricates_volume():
    times = pd.to_datetime(["2025-01-02T23:00Z", "2025-01-03T00:00Z", "2025-01-03T01:00Z"])
    etf = candles(times[:2], [100, 105])
    futures = candles(times, [200, 210, 220])
    output, sources = merge_overnight(etf, futures, pd.Timestamp("2025-01-03T02:00Z"))
    assert output.loc[times[2], "open"] == 110
    assert output.loc[times[2], "volume"] == 0
    assert sources.loc[times[2]] == "futures_proxy"


def test_custom_constructor_is_loaded_and_isolated(tmp_path, monkeypatch):
    class Example(BaseDataProvider):
        def fetch_daily(self, symbol):
            return candles(pd.bdate_range("2025-06-01", periods=4), [10, 11, 12, 13])

    monkeypatch.setitem(sys.modules, "external_feed", SimpleNamespace(Example=Example))
    monkeypatch.setenv("WAVEDESK_PROVIDER", "custom")
    monkeypatch.setenv("WAVEDESK_CUSTOM_PROVIDER", "external_feed:Example")
    store = create_store(tmp_path / "config.yaml", tmp_path)
    assert isinstance(store.provider, Example)
    assert store.get("CUSTOM").daily.close.iloc[-1] == 13
    assert store.get("CUSTOM").cached
    assert not store.get("CUSTOM").hourly_enabled
    assert store.path.name.startswith("quotes_custom_")
    with pytest.raises(HistoryUnavailable, match="custom.class"):
        CustomProvider().fetch_daily("SPY")


def test_cache_keeps_daily_data_when_refresh_is_unavailable(tmp_path):
    class Example(BaseDataProvider):
        def fetch_daily(self, symbol):
            if self.unavailable:
                raise HistoryUnavailable("无网络")
            return candles(pd.bdate_range("2025-06-01", periods=3), [10, 11, 12])

    provider = Example()
    provider.unavailable = False
    store = HistoryStore(tmp_path / "fresh.sqlite3", provider)
    first = store.get("SPY")
    provider.unavailable = True
    cached = store.get("SPY", refresh=True)
    assert cached.cached and cached.observed_at == first.observed_at and "无网络" in cached.warning
