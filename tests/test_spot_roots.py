"""Exercise short UTC spot histories at the same closed-bar rules as live charts."""
from math import sin

import pandas as pd
import pytest

from backend.bars import LEVELS
from backend.data import History, HourlyHistory
from backend.engine import analyze


def new_spot(days=15, trailing_hours=None):
    now = pd.Timestamp("2026-12-07T12:05Z")
    start = now.normalize() - pd.Timedelta(days=days)
    if trailing_hours is not None:
        start = now.floor("h") - pd.Timedelta(hours=trailing_hours)
    index = pd.date_range(start, now.floor("h"), freq="h")
    values = [100 + .06 * i + 9 * sin(i * .157) + 1.2 * sin(i * .61) for i in range(len(index))]
    hours = pd.DataFrame({"open": values, "high": [p + .25 for p in values], "low": [p - .25 for p in values],
                          "close": values, "volume": 10}, index=index)
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    daily = hours.resample("D").agg(agg).tz_localize(None)
    four = hours.resample("4h").agg(agg)
    recent = HourlyHistory(hours, now, extended=True, four_hours=four, four_observed_at=now,
                           default_source="binance")
    return History("WIF-USDT", daily, now, "CRYPTO", "crypto", hourly=recent, hourly_enabled=True,
                   calendar="24/7", source_detail="Binance")


def test_fifteen_day_spot_begins_on_four_hours_and_anchors_one_hour():
    history = new_spot()
    result = analyze(history, history.observed_at)
    assert tuple(result["levels"]) == LEVELS
    assert result["highest_level"] == "4H"
    assert result["levels"]["1D"]["closed_bars"] == 15
    assert all(result["levels"][key]["skipped"] for key in ("3M", "1M", "1W", "1D"))
    four, one = (result["levels"][key] for key in ("4H", "1H"))
    assert four["parent"] is None and one["parent"]["level"] == "4H"
    assert one["parent"]["anchor_start_time"] == four["active"]["anchor_start_time"]
    assert one["parent"]["anchor_start_price"] == four["active"]["anchor_start_price"]
    for row in (four, one):
        assert row["bars"][-1]["is_forming"]
        assert len(row["fibonacci"]["levels"]) == 7
        assert len(row["scenarios"]) == 3
        assert any(scenario["points"] for scenario in row["scenarios"])


@pytest.mark.parametrize("hours", [8, 66])
def test_spot_keeps_one_hour_open_when_four_hour_root_is_insufficient(hours):
    history = new_spot(trailing_hours=hours)
    result = analyze(history, history.observed_at)
    assert result["highest_level"] == "1H"
    four, one = (result["levels"][key] for key in ("4H", "1H"))
    assert four["skipped"] and one["parent"] is None
    assert len(one["bars"]) == hours + 1
    if hours < 20:
        assert one["active"] is None and not any(item["points"] for item in one["scenarios"])
        assert "不足 20 根" in one["message"]
    else:
        assert one["active"] is not None and one["fibonacci"]


def test_daily_only_spot_response_requests_hour_data_before_choosing_hourly_root():
    history = new_spot()
    history.hourly = None
    result = analyze(history, history.observed_at)
    assert result["highest_level"] == "4H"
    assert result["levels"]["4H"]["message"] == "小时行情待加载。"
