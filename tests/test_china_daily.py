import pandas as pd
import pytest

from backend.bars import DAILY_LEVELS, MarketBars, calendar
from backend.china import cn_symbol


@pytest.mark.parametrize(("alias", "code"), [
    ("600519", "600519.SS"), ("600519.SH", "600519.SS"), ("sh600519", "600519.SS"),
    ("000001", "000001.SZ"), ("SZ000001", "000001.SZ"), ("300750.SZ", "300750.SZ"),
    ("SPY", None), ("688001.SZ", None), ("830799", None),
])
def test_mainland_symbol_aliases(alias, code):
    assert cn_symbol(alias) == code


def mainland_history():
    dates = calendar(2019, 2026, "XSHG").sessions
    dates = dates[dates <= pd.Timestamp("2026-12-07")]
    prices = [100 + i * .03 + (i % 21) * .4 + (i % 170) * .11 for i in range(len(dates))]
    return pd.DataFrame({"open": prices, "high": [v + 1 for v in prices], "low": [v - 1 for v in prices],
                         "close": prices, "volume": 100}, index=dates)


def test_china_calendar_marks_1500_close_and_respects_known_holidays():
    daily = mainland_history()
    before, after = pd.Timestamp("2026-12-07 14:59+08:00"), pd.Timestamp("2026-12-07 15:00+08:00")
    forming = MarketBars(daily, before, before, calendar_name="XSHG")
    closed = MarketBars(daily, after, after, calendar_name="XSHG")
    assert tuple(forming.frames) == DAILY_LEVELS + ("1H", "4H")
    assert all(forming.frames[level] for level in DAILY_LEVELS)
    assert forming.frames["1D"][-1].time == closed.frames["1D"][-1].time == "2026-12-07"
    assert forming.frames["1D"][-1].is_forming and not closed.frames["1D"][-1].is_forming
    replay = MarketBars(daily, after, before, calendar_name="XSHG")
    assert replay.frames["1D"][-1].time == "2026-12-04"
    assert "2026-10-01" not in {row.time for row in closed.frames["1D"]}



def test_api_routes_mainland_without_yahoo_and_reuses_the_cache(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import create_app
    from backend.providers.config import create_store

    def unexpected(*args, **kwargs):
        pytest.fail("A shares must not probe Yahoo.")

    calls = []
    def load(symbol):
        calls.append(symbol)
        data = mainland_history()
        data.attrs["source_detail"] = "腾讯财经"
        return data

    monkeypatch.setattr("backend.providers.auto.yahoo_reachable", unexpected)
    monkeypatch.setattr("backend.providers.cn_a.china_daily", load)
    monkeypatch.setenv("WAVEDESK_PROVIDER", "auto")
    store = create_store(tmp_path / "config.yaml", tmp_path)
    with TestClient(create_app(store, clock=lambda: pd.Timestamp("2026-12-07 16:00+08:00"))) as client:
        for code in ("600519", "SH600519", "600519.SH"):
            response = client.get("/api/waves/" + code)
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["symbol"] == "600519.SS" and result["currency"] == "CNY"
            assert result["timezone"] == "Asia/Shanghai"
            assert tuple(result["levels"]) == DAILY_LEVELS
            assert all(result["levels"][level]["bars"] for level in DAILY_LEVELS)
    assert calls == ["600519.SS"]
