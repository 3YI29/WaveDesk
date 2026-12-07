import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import sys

import httpx
import pandas as pd
import pytest
import requests

from backend.data import HistoryUnavailable, HistoryStore
from backend.main import create_app
from backend.providers.base import BaseDataProvider
from backend.providers.config import create_store
from backend.providers.custom_template import CustomProvider
from backend.providers.yahoo import YahooProvider, merge_overnight
from backend.providers import auto, cn_direct, yahoo_chart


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
    assert provider.fetch_hourly("BTC-USD") is None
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


def test_yahoo_native_night_survives_futures_fill_and_cache_refresh(tmp_path):
    times = pd.to_datetime(["2026-12-04T23:00Z", "2026-12-07T01:00Z", "2026-12-07T02:00Z",
                            "2026-12-07T03:00Z", "2026-12-07T04:00Z"])
    etf = candles(times[[0, 2]], [100, 115])
    futures = candles(times, [200, 220, 230, 240, 250])
    observed = pd.Timestamp("2026-12-07T04:30Z")
    merged, sources = merge_overnight(etf, futures, observed)
    assert times[1] not in merged.index and times[4] not in merged.index
    assert merged.loc[times[2:4], "close"].tolist() == [115, 120]
    assert sources.loc[times[2:4]].tolist() == ["yahoo_etf", "futures_proxy"]

    provider = YahooProvider()
    store = HistoryStore(tmp_path / "cache.sqlite", provider, name="yahoo")
    revised, revised_sources = merge_overnight(etf.iloc[:1], futures, observed)
    for data, labels in ((merged, sources), (revised, revised_sources)):
        data.attrs["sources"] = labels.to_dict()
    payloads = iter((merged, revised))
    provider.fetch_hourly = lambda symbol: next(payloads)
    store._get("SPY", "1h")
    bars, _, metadata, _, _ = store._get("SPY", "1h", refresh=True)
    assert bars.loc[times[2], "close"] == 115
    assert metadata["sources"][times[2].isoformat()] == "yahoo_etf"


@pytest.mark.parametrize("symbol", ["NVDA", "MU"])
def test_yahoo_equity_hours_are_loaded_only_on_request(tmp_path, monkeypatch, symbol):
    provider = YahooProvider(enable_futures_overnight=True)
    calls = []

    def history(code, *, interval, **options):
        calls.append((code, interval, options["prepost"]))
        if interval == "1d":
            days = pd.bdate_range("2026-11-30", "2026-12-04")
            return candles(days, [100, 103, 101, 102, 100])
        hours = pd.date_range("2026-12-07T02:00Z", periods=7, freq="h")
        return candles(hours, [101, 105, 102, 100, 105, 103, 104])

    monkeypatch.setattr(provider, "_history", history)
    app = create_app(HistoryStore(tmp_path / "equities.sqlite", provider),
                     clock=lambda: datetime(2026, 12, 7, 10, tzinfo=timezone.utc))
    assert request(app, f"/api/waves/{symbol}?hourly=false").json()["hourly_deferred"]
    assert calls == [(symbol, "1d", False)]
    for _ in range(2):
        result = request(app, f"/api/waves/{symbol}?hourly=true").json()
        assert len(result["levels"]) == 6 and result["hourly_coverage"]["overnight_sources"] == ["yahoo_etf"]
        assert len(result["levels"]["1H"]["bars"]) == 7
    assert calls == [(symbol, "1d", False), (symbol, "1h", True)]


def test_yahoo_manual_proxy_overrides_windows_proxy_and_keeps_cache(tmp_path, monkeypatch):
    system = {"https": "http://127.0.0.1:8123", "ftp": "http://127.0.0.1:8124"}
    monkeypatch.setattr(yahoo_chart.request, "getproxies_registry", lambda: system, raising=False)
    monkeypatch.delenv("WAVEDESK_PROVIDER", raising=False)
    config = tmp_path / "config.yaml"
    config.write_text('provider: yahoo\nproxy: ""', encoding="utf-8")
    automatic = create_store(config, tmp_path)
    assert automatic.provider.proxies == {"https": system["https"]}

    config.write_text('provider: yahoo\nproxy: "http://127.0.0.1:7890"', encoding="utf-8")
    explicit = create_store(config, tmp_path)
    assert explicit.path == automatic.path
    assert explicit.provider.proxies == dict.fromkeys(("http", "https"), "http://127.0.0.1:7890")


def test_auto_route_times_out_and_returns_four_daily_levels(tmp_path, monkeypatch):
    calls = []
    now = datetime(2025, 7, 3, 16, tzinfo=timezone.utc)

    def timeout(*_args, **kwargs):
        calls.append(kwargs)
        raise requests.Timeout("simulated Yahoo timeout")

    def eastmoney(session, symbol):
        assert not session.trust_env
        assert symbol == "SPY"
        return [[date, "90", "91", "92", "89", "100"] for date in (
            "2025-06-30", "2025-07-01", "2025-07-02", "2025-07-03", "2025-07-04")]

    class Observed(datetime):
        @classmethod
        def now(cls, _tz):
            return now

    monkeypatch.setattr("backend.data.datetime", Observed)
    monkeypatch.setattr(auto.requests, "get", timeout)
    monkeypatch.setattr(cn_direct, "eastmoney_rows", eastmoney)
    monkeypatch.delenv("WAVEDESK_PROVIDER", raising=False)
    config = tmp_path / "config.yaml"
    config.write_text('provider: auto\nproxy: "http://127.0.0.1:7890"', encoding="utf-8")
    store = create_store(config, tmp_path)
    app = create_app(store, clock=lambda: now)
    assert request(app, "/api/health").status_code == 200
    assert request(app, "/").status_code == 200
    assert calls == []

    r = request(app, "/api/waves/SPY")
    assert r.status_code == 200, r.text
    data = r.json()
    assert calls and all(c["proxies"]["https"] == "http://127.0.0.1:7890" for c in calls)
    assert max(c["timeout"] for c in calls) <= auto.PROBE_SECONDS
    assert tuple(data["levels"]) == ("3M", "1M", "1W", "1D")
    assert data["source"] == "cn_direct"
    assert data["source_note"] == "国内直连 · 东方财富日线（已自动跳过 4H/1H）"
    assert data["levels"]["1D"]["bars"][-1]["time"] == "2025-07-03"
    assert data["levels"]["1D"]["bars"][-1]["is_forming"]
    assert data["levels"]["1D"]["closed_bars"] == 3
    assert store.yahoo._read("SPY", "1d") is None
    assert store.domestic.get("SPY", cache_only=True).source_detail == "东方财富"


def test_tencent_uses_qualified_symbol_and_verifies_unadjusted_rows(monkeypatch):
    calls = []
    row = ["2025-07-01", "90", "91", "92", "89", "100"]

    def mocked_get(session, url, **options):
        assert not session.trust_env
        if url == cn_direct.EASTMONEY:
            assert options["params"]["fqt"] == 1
            assert options["params"]["secid"] == "107.DRAM"
            raise requests.Timeout("Eastmoney unavailable")
        if url.startswith("https://qt.gtimg.cn/"):
            return SimpleNamespace(content=b'v_usDRAM="200~Name~DRAM.AM~0";', raise_for_status=lambda: None)
        param = options["params"]["param"]
        calls.append(param)
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"code": 0, "data": {"usDRAM.AM": {"day": [row]}}})

    monkeypatch.setattr(requests.Session, "get", mocked_get)
    result = cn_direct.ChinaDirectProvider().fetch_daily("DRAM")
    assert calls == ["usDRAM.AM,day,,,1000,qfq", "usDRAM.AM,day,,,1000,hfq"]
    assert result.attrs["source_detail"] == "腾讯财经"
    assert result.iloc[0].to_dict() == dict(open=90, high=92, low=89, close=91, volume=100)


def test_yahoo_has_adjusted_daily_fallback_and_second_host_on_429(monkeypatch):
    calls = []
    ticker_calls = []

    class LimitedTicker:
        def history(self, **options):
            raise RuntimeError("yfinance rate limited")

    def ticker(symbol):
        from backend.providers.yahoo import yf
        ticker_calls.append((symbol, yf.config.network.proxy))
        return LimitedTicker()

    def get(url, **kwargs):
        calls.append((url, kwargs))
        response = requests.Response()
        response.status_code = 429 if "query1." in url else 200
        response._content = b'''{"chart":{"error":null,"result":[{"meta":{"instrumentType":"ETF"},
            "timestamp":[1735839000,1735925400],"indicators":{"quote":[{"open":[100,108],
            "high":[112,111],"low":[98,104],"close":[110,109],"volume":[500,600]}],
            "adjclose":[{"adjclose":[55,109]}]}}]}}'''
        return response

    monkeypatch.setattr("backend.providers.yahoo.yf.Ticker", ticker)
    monkeypatch.setattr(yahoo_chart.requests, "get", get)
    provider = YahooProvider(proxy="http://127.0.0.1:7890")
    bars = provider.fetch_daily("SPY")
    assert ticker_calls == [("SPY", provider.proxies)]
    assert [url.split("/")[2] for url, _ in calls] == list(yahoo_chart.HOSTS)
    options = calls[-1][1]
    assert options["proxies"] == provider.proxies
    assert "Mozilla/5.0" in options["headers"]["User-Agent"]
    assert options["params"]["period2"] - options["params"]["period1"] == 99 * 365 * 86400
    assert options["params"]["includePrePost"] == "false"
    assert str(bars.index[0].date()) == "2025-01-02" and bars.attrs["asset_type"] == "ETF"
    assert bars.iloc[0].to_dict() == dict(open=50, high=56, low=49, close=55, volume=500)


def test_unavailable_yahoo_has_actionable_help(monkeypatch):
    def failure(*_args, **_kwargs):
        raise requests.Timeout("test")

    monkeypatch.setattr("backend.providers.yahoo.yf.Ticker", failure)
    monkeypatch.setattr(yahoo_chart.requests, "get", failure)
    with pytest.raises(HistoryUnavailable, match=r"TUN.*config\.yaml.*proxy"):
        YahooProvider().fetch_hourly("QQQ")


def test_yahoo_chart_drops_irregular_live_quote_and_keeps_ext_hours(monkeypatch):
    utc = pd.to_datetime(["2025-01-02T13:00:00Z", "2025-01-02T14:00:00Z", "2025-01-02T14:59:57Z"])
    result = {"chart": {"error": None, "result": [{"meta": {"instrumentType": "ETF"},
              "timestamp": [int(t.timestamp()) for t in utc], "indicators": {
                  "quote": [dict(open=[100, 101, 102], high=[100, 101, 102],
                                 low=[100, 101, 102], close=[100, 101, 102], volume=[0, 0, 1])]}}]}}

    def get(_url, **options):
        params = options["params"]
        assert params["includePrePost"] == "true" and params["interval"] == "1h"
        assert 729 * 86400 < params["period2"] - params["period1"] < 730 * 86400
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: result)

    def unavailable(_symbol):
        raise OSError("test")

    monkeypatch.setattr("backend.providers.yahoo.yf.Ticker", unavailable)
    monkeypatch.setattr(yahoo_chart.requests, "get", get)
    bars = YahooProvider().fetch_hourly("SPY")
    assert list(bars.index) == list(utc[:2])
    assert set(bars.attrs["sources"].values()) == {"yahoo_etf"}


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
