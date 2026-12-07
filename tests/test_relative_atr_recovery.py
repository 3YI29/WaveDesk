from dataclasses import replace
from math import log

import pandas as pd
import pytest

from backend.bars import Bar, MarketBars
from backend.engine import DEFAULT_FACTORS, _unfinished_break
from backend.pivots import Detection, Pivot, detect, wilder_atr
from backend.scenarios import break_recovery


def test_suspended_china_week_keeps_ohlc_and_waits_for_market_close():
    data = pd.DataFrame([
        (100, 105, 98, 103, 10),
        (103, 111, 101, 110, 20),
        (110, 112, 99, 105, 30),
        (105, 106, 102, 104, 15),
    ], index=pd.to_datetime(["2026-06-01", "2026-06-03", "2026-06-04", "2026-06-08"]),
        columns=["open", "high", "low", "close", "volume"])
    after = pd.Timestamp("2026-06-08 16:00+08:00")
    market = MarketBars(data, after, after, calendar_name="XSHG")
    week = market.frames["1W"][0]
    assert (week.time, week.confirmed_on) == ("2026-06-04", "2026-06-05")
    assert (week.open, week.high, week.low, week.close, week.volume) == (100, 112, 98, 105, 60)
    assert not week.is_forming and market.omitted_periods == set()
    assert market.frames["1M"] and market.frames["3M"]

    live = pd.Timestamp("2026-06-04 16:00+08:00")
    earlier = MarketBars(data.iloc[:3], live, live, calendar_name="XSHG")
    assert earlier.frames["1W"][0].is_forming
    assert not wilder_atr(earlier.frames["1W"], length=1)
    assert market.sample("1W", end="2026-06-04")[0].is_forming


def test_relative_atr_and_pivot_confirmations_survive_large_price_scale():
    moves = [100, 101, 103, 106, 103, 99, 97, 100, 105, 108, 104, 100, 96, 100] * 5
    dates = pd.date_range("2026-01-01", periods=len(moves)).strftime("%Y-%m-%d")
    low = [Bar(d, d, v, v * 1.01, v * .99, v, 10, d, d, False) for d, v in zip(dates, moves, strict=True)]
    high = [replace(b, open=b.open * 14, high=b.high * 14, low=b.low * 14, close=b.close * 14) for b in low]
    atr_low, atr_high = wilder_atr(low), wilder_atr(high)
    assert atr_low == pytest.approx(atr_high)
    assert wilder_atr(low[:1], length=1)[low[0].time] == pytest.approx(log(1.01 / .99))
    small, large = detect(low, 1.2, 1), detect(high, 1.2, 1)
    assert len(small.pivots) >= 5
    assert [(p.time, p.kind, p.confirmed_at) for p in small.pivots] == [
        (p.time, p.kind, p.confirmed_at) for p in large.pivots]
    assert [p.price * 14 for p in small.pivots] == pytest.approx([p.price for p in large.pivots])
    formed = replace(high[-1], high=9999, low=1, is_forming=True)
    assert detect([*high[:-1], formed], 1.2, 1).pivots == detect(high[:-1], 1.2, 1).pivots

    # A confirmation uses the closed period date, not a suspended stock's last trade.
    index = next(i for i, bar in enumerate(low) if bar.time == small.pivots[-1].confirmed_at)
    settled = replace(low[index], confirmed_on="2026-12-07")
    assert detect([*low[:index], settled], 1.2, 1).pivots[-1].confirmed_at == "2026-12-07"


def test_broken_quarter_has_drawable_defense_and_a_reclaim_level():
    data = pd.DataFrame([(419, 440, 400, 409.6, 30)], index=pd.to_datetime(["2026-12-07"]),
                        columns=["open", "high", "low", "close", "volume"])
    now = pd.Timestamp("2026-12-07 16:00+08:00")
    market = MarketBars(data, now, now, calendar_name="XSHG")
    last = market.frames["3M"][-1]
    assert last.is_forming
    official = market.future_dates("3M", last)
    dates = market.defense_dates("3M", last, official)
    assert len(dates) == 12 and dates == sorted(set(dates))
    assert dates[:len(official)] == official and len(market.frames["3M"]) == 1
    row = {"bars": [{"time": last.time, "close": last.close}], "future_dates": dates, "atr14_pct": 12}
    breach = {"date": "2026-12-07", "breach": "below", "price": 503.806, "level": "3M"}
    scenarios = break_recovery(row, breach, None)
    assert [s["visible"] for s in scenarios] == [False, False, True]
    red = scenarios[-1]
    assert 0 < red["targets"][0] < red["targets"][1] < last.close
    assert [pt["time"] for pt in red["points"]] == sorted({pt["time"] for pt in red["points"]})
    assert red["points"][-1]["value"] == red["targets"][0]
    assert red["invalidation"]["breach"] == "above"
    assert "重新站回 503.81" in red["trigger"]


def test_recovery_uses_only_support_known_before_the_monthly_turn(monkeypatch):
    days = pd.to_datetime(["2026-06-22", "2026-09-30", "2026-11-13", "2026-12-07"])
    closes = [1415, 800, 494, 409]
    data = pd.DataFrame({"open": closes, "high": [c + 1 for c in closes], "low": [c - 1 for c in closes],
                         "close": closes, "volume": 100}, index=days)
    now = pd.Timestamp("2026-12-07 16:00+08:00")
    market = MarketBars(data, now, now, calendar_name="XSHG")
    usable = Pivot("2026-03-09", 503.806, -1, "2026-03-20", "2026-03-13")
    late = Pivot("2026-06-19", 570, -1, "2026-08-07", "2026-06-19")
    monkeypatch.setattr("backend.engine.detect", lambda *args: Detection([usable, late], None, None))
    turn = {"direction": -1, "anchor_start_time": "2026-06-22", "available_since": "2026-07-31"}
    levels = {"1M": {"breach": None, "active": turn}}
    period, breach, _ = _unfinished_break(market, levels, "1M", DEFAULT_FACTORS, 2)
    assert (period, breach["price"], breach["date"]) == ("3M", 503.806, "2026-11-13")
    turn["direction"] = 1
    assert _unfinished_break(market, levels, "1M", DEFAULT_FACTORS, 2) is None
