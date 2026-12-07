from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.bars import LEVELS, MarketBars
from backend.data import FIELDS, HistoryUnavailable, HourlyHistory, symbol_of
from backend.fibonacci import build_ruler
from backend.main import create_app
from backend.pivots import wilder_atr
from backend.prices import format_price, price_decimals
from backend.providers import crypto
from backend.providers.config import create_store
from backend.symbols import crypto_symbol


@pytest.mark.parametrize(("code", "pair"), [
    ("BTC", "BTC-USDT"), ("btcusdt", "BTC-USDT"), ("BTC-USDT", "BTC-USDT"),
    ("ETH", "ETH-USDT"), ("ETHUSDT", "ETH-USDT"), ("SOL", "SOL-USDT"),
    ("SOLUSDT", "SOL-USDT"), ("CRYPTO:NEWCOIN", "NEWCOIN-USDT"),
    ("PEPE", "PEPE-USDT"), ("QQQ", None), ("600519", None), ("US:ETH", None),
])
def test_spot_aliases_preserve_other_markets(code, pair):
    assert crypto_symbol(symbol_of(code)) == pair


def candle(stamp, price, flag="1"):
    return [str(crypto.timestamp_ms(stamp)), str(price), str(price * 1.01), str(price * .99),
            str(price), "10", "0", "0", flag]


def frame(index, price):
    return pd.DataFrame([(price, price * 1.01, price * .99, price, 10) for _ in index], index=index, columns=FIELDS)


def test_binance_https_backup_and_okx_older_cursor(monkeypatch):
    calls = []
    index = pd.date_range("2026-12-01", periods=3, tz="UTC")
    first, middle, last = (crypto.timestamp_ms(t) for t in index)
    def response(session, url, params):
        calls.append((url, params))
        if url.startswith(crypto.BINANCE[0]):
            import requests
            raise requests.ConnectionError("unavailable")
        if url.startswith(crypto.BINANCE[1]):
            return [candle(index[0], 100)]
        if url.endswith("history-candles"):
            return {"code": "0", "data": [candle(index[0], 100)]}
        return {"code": "0", "data": [candle(index[2], 105), candle(index[1], 110)]}
    monkeypatch.setattr(crypto, "json_response", response)
    monkeypatch.setattr(crypto, "sleep", lambda _: None)
    assert len(crypto.binance_rows(None, "BTC-USDT", "1d", first, last)) == 1
    assert calls[0][1]["symbol"] == "BTCUSDT" and calls[1][0].startswith(crypto.BINANCE[1])
    assert len(crypto.okx_rows(None, "BTC-USDT", "1d", first, last)) == 3
    assert calls[2][1]["bar"] == "1Dutc" and calls[3][1]["after"] == middle


def test_incremental_update_does_not_promote_previously_unconfirmed_okx_bar(tmp_path, monkeypatch):
    store = crypto.CryptoStore(tmp_path / "spot.sqlite3", {})
    as_of = pd.Timestamp.now(tz="UTC").floor("h")
    previous, current = as_of - pd.Timedelta(hours=1), as_of
    existing = frame(pd.DatetimeIndex([previous]), 100)
    monkeypatch.setattr(crypto, "okx_rows", lambda *args: [candle(previous, 999, "0"), candle(current, 110, "0")])
    df, _ = store.fetch(None, "OKX", "BTC-USDT", "1h", existing)
    assert list(df.index) == [current] and df.iloc[0].close == 110


def test_crypto_failover_is_for_all_intervals_and_cached_with_accurate_prices(tmp_path, monkeypatch):
    calls = []
    def quotes(venue, symbol, interval, start, end):
        calls.append((venue, symbol, interval))
        if venue == "Binance" and interval != "1d":
            raise HistoryUnavailable("Binance hours unavailable")
        frequency = crypto.FREQUENCY[interval]
        first = pd.Timestamp(end, unit="ms", tz="UTC").floor(frequency) - pd.Timedelta(days=10)
        return [candle(first + i * pd.Timedelta(frequency), .00000724 if venue == "OKX" else .00000985)
                for i in range(8)]
    monkeypatch.setattr(crypto, "binance_rows", lambda session, *args: quotes("Binance", *args))
    monkeypatch.setattr(crypto, "okx_rows", lambda session, *args: quotes("OKX", *args))
    monkeypatch.setenv("WAVEDESK_PROVIDER", "auto")
    store = create_store(tmp_path / "config.yaml", tmp_path)
    with TestClient(create_app(store)) as client:
        first = client.get("/api/waves/CRYPTO:PEPE")
        assert first.status_code == 200, first.text
        result = first.json()
        assert result["symbol"] == "PEPE-USDT"
        assert result["source"] == "OKX 现货 · 24/7" and tuple(result["levels"]) == LEVELS
        assert result["timezone"] == "UTC" and result["price_precision"] == 8
        for level in ("1D", "4H", "1H"):
            assert result["levels"][level]["bars"][-1]["close"] == pytest.approx(.00000724)
        again = client.get("/api/waves/PEPEUSDT").json()
    assert again["cached"] and again["latest_close"] == result["latest_close"]
    assert [(v, k) for v, _, k in calls] == [("Binance", "1d"), ("Binance", "4h"), ("Binance", "1h"),
                                             ("OKX", "1d"), ("OKX", "4h"), ("OKX", "1h")]


def test_us_prefix_keeps_etf_on_stock_route(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEDESK_PROVIDER", "yahoo")
    store = create_store(tmp_path / "config.yaml", tmp_path)
    calls = []
    def fetch(code):
        calls.append(code)
        return frame(pd.DatetimeIndex(["2026-06-01"]), 25)
    monkeypatch.setattr(store.provider, "fetch_daily", fetch)
    result = store.get("US:ETH", include_hourly=False)
    assert result.source == "yahoo" and result.calendar == "XNYS" and calls == ["ETH"]


@pytest.mark.parametrize(("provider", "code"), [("cn_direct", "WIF-USDT"), ("auto", "CRYPTO:WIF")])
def test_long_tail_spot_stays_six_levels_without_stock_data(tmp_path, monkeypatch, provider, code):
    from test_spot_roots import new_spot
    from backend.providers import auto

    history = new_spot()
    monkeypatch.setenv("WAVEDESK_PROVIDER", provider)
    store = create_store(tmp_path / "config.yaml", tmp_path)
    stock_store = store if provider == "cn_direct" else store.yahoo

    def fail(*args, **kwargs):
        pytest.fail("Spot cannot probe or load a stock provider")

    monkeypatch.setattr(auto, "yahoo_reachable", fail)
    monkeypatch.setattr(stock_store.provider, "fetch_daily", fail)
    origins = {"1d": history.daily, "4h": history.hourly.four_hours, "1h": history.hourly.bars}

    def fetch(session, venue, symbol, interval, existing):
        assert venue == "Binance" and symbol == "WIF-USDT"
        return origins[interval], history.observed_at

    monkeypatch.setattr(stock_store.crypto, "fetch", fetch)
    with TestClient(create_app(store, clock=lambda: history.observed_at)) as client:
        daily = client.get(f"/api/waves/{code}?hourly=false").json()
        assert daily["hourly_deferred"] and daily["highest_level"] == "4H"
        result = client.get(f"/api/waves/{code}").json()
    assert result["source"] == "Binance 现货 · 24/7" and result["symbol"] == "WIF-USDT"
    assert tuple(result["levels"]) == LEVELS and result["highest_level"] == "4H"
    assert all(result["levels"][key]["bars"] for key in ("4H", "1H"))


def test_missing_native_four_hour_candles_can_be_aggregated_from_one_hour(tmp_path, monkeypatch):
    from test_spot_roots import new_spot

    history = new_spot()
    spot = crypto.CryptoStore(tmp_path / "spot.sqlite3", {})

    def fetch(session, venue, symbol, interval, existing):
        if venue == "OKX" or interval == "4h":
            raise HistoryUnavailable("interval unavailable")
        return (history.daily if interval == "1d" else history.hourly.bars), history.observed_at

    monkeypatch.setattr(spot, "fetch", fetch)
    data = spot.get("WIF-USDT")
    assert data.hourly_enabled and data.hourly.four_hours is None
    market = MarketBars(data.daily, data.observed_at, data.observed_at, data.hourly, calendar_name=data.calendar)
    assert all(market.frames[key] for key in ("4H", "1H"))
    count = data.hourly.bars.loc[:"2026-11-22T03:00Z"].volume.sum()
    assert market.frames["4H"][0].volume == count and market.frames["4H"][-1].is_forming


def test_crypto_utc_sunday_native_four_hour_archive_and_forming_replay():
    now = pd.Timestamp("2026-12-07T02:30Z")
    one = frame(pd.date_range("2026-12-05T00:00Z", "2026-12-07T02:00Z", freq="h"), 100)
    four = frame(pd.date_range("2026-12-04T00:00Z", "2026-12-07T00:00Z", freq="4h"), 105)
    daily = frame(pd.date_range("2026-12-04", "2026-12-07"), 110)
    data = HourlyHistory(one, now, extended=True, four_hours=four, four_observed_at=now, default_source="binance")
    market = MarketBars(daily, now, now, data, calendar_name="24/7")
    assert [b.time for b in market.frames["1W"]] == ["2026-12-06", "2026-12-07"]
    assert market.frames["1W"][0].confirmed_on == "2026-12-07T00:00:00Z"
    assert [b.is_forming for b in market.frames["1D"]] == [False, False, False, True]
    assert market.frames["1H"][-1].is_forming and market.frames["4H"][-1].is_forming
    assert market.frames["4H"][0].time < market.frames["1H"][0].time
    assert market.frames["4H"][0].close == 105
    assert market.frames["4H"][0].time in market.intraday_prices("4H").index
    hours = market.frames["1H"]
    last_friday_open = next(bar for bar in market.frames["4H"] if bar.time == "2026-12-04T20:00:00Z")
    assert market.future_dates("4H", last_friday_open, 3) == [
        "2026-12-05T00:00:00Z", "2026-12-05T04:00:00Z", "2026-12-05T08:00:00Z"]
    assert market.future_dates("1H", hours[-1], 2) == ["2026-12-07T04:00:00Z", "2026-12-07T05:00:00Z"]
    assert hours[-1].time not in wilder_atr(hours, length=1)
    assert market.frames["4H"][-1].time not in wilder_atr(market.frames["4H"], length=1)

    earlier = datetime(2026, 12, 7, 1, 10, tzinfo=timezone.utc)
    replay = MarketBars(daily, now, earlier, data, calendar_name="24/7")
    assert replay.frames["1D"][-1].time == "2026-12-06"
    assert replay.frames["1H"][-1].time == "2026-12-07T01:00:00Z"
    assert replay.frames["4H"][-1].is_forming
    assert replay.frames["4H"][-1].close == 100  # It uses observed 1H quotes, not the later 4H snapshot.


def test_micro_prices_are_visible_in_the_quote_and_ruler():
    value = .00000724
    assert price_decimals(value) == 8 and format_price(value) == "0.00000724"
    assert price_decimals(.14) == 4 and format_price(.14) == "0.1400"
    assert format_price(25017.5) == "25017.50"
    ruler = build_ruler({"time": "2026-12-05", "price": .0000052},
                        {"time": "2026-12-06", "price": value}, .0000062,
                        source="test", confirmed=True)
    assert "0.00000724" in ruler["anchor_desc"] and "0.00000620" in ruler["position_desc"]
