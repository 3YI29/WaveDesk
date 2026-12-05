from datetime import datetime, timezone

import pandas as pd
import pytest

from backend.bars import Bar, DAILY_LEVELS, MarketBars, calendar
from backend.data import History
from backend.engine import analyze, completed_legs_violation
from backend.pivots import Pivot, detect, wilder_atr
from backend.rules import IMPULSE, impulse_violation, read_count


def candles(values, forming=False):
    times = pd.date_range("2024-01-01", periods=len(values)).strftime("%Y-%m-%d")
    return [Bar(t, t, p, p+.25, p-.25, p, 1, t, t, forming and i == len(values)-1)
            for i, (t, p) in enumerate(zip(times, values))]


def market_data(start, finish, values=None):
    sessions = calendar(int(start[:4])-1, int(finish[:4])+1).sessions
    days = sessions[(sessions >= pd.Timestamp(start)) & (sessions <= pd.Timestamp(finish))]
    base = [100 + i % 9 for i in range(len(days))] if values is None else values
    return pd.DataFrame({"open": base, "high": [x+.25 for x in base], "low": [x-.25 for x in base],
                         "close": base, "volume": 100}, index=days)


def test_confirmed_pivots_are_prefix_invariant():
    bars = candles([100]*14 + [98, 96, 99, 102, 107, 103, 101, 99, 103, 110, 106, 98, 109, 93, 115])
    full = detect(bars, 1.0, 2)
    assert len(full.pivots) >= 4
    for end in range(14, len(bars)+1):
        partial = detect(bars[:end], 1.0, 2)
        expected = [p for p in full.pivots if p.confirmed_at <= bars[end-1].time]
        assert partial.pivots == expected
    assert all(p.time < p.confirmed_at for p in full.pivots)


def test_forming_bar_does_not_confirm_or_change_atr():
    vals = [100]*14 + [95, 92, 109, 113, 115]
    closed = candles(vals)
    a = candles(vals + [15], forming=True)
    b = candles(vals + [325], forming=True)
    for update in (a, b):
        assert wilder_atr(update) == wilder_atr(closed)
        assert detect(update, 1.1).pivots == detect(closed, 1.1).pivots


@pytest.mark.parametrize(("values", "rule"), [
    ([100, 110, 95], "铁律 1"),
    ([100, 110, 108, 116, 111, 130], "铁律 2"),
    ([100, 110, 105, 129, 109], "铁律 3"),
])
@pytest.mark.parametrize("direction", [1, -1])
def test_iron_rules_in_both_directions(values, rule, direction):
    prices = values if direction > 0 else [250-price for price in values]
    assert impulse_violation(prices, direction).startswith(rule)


def test_valid_impulse_and_etf_overlap():
    assert not impulse_violation([100, 110, 106, 125, 115, 127], 1)
    assert impulse_violation([100, 110, 106, 125, 109.8], 1).startswith("铁律 3")
    assert not impulse_violation([100, 110, 106, 125, 109.8], 1, overlap=.03)


def test_ignored_lower_degree_extreme_cannot_hide_a_rule_breach():
    dates = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    data = market_data(dates[0], dates[-1], [100, 115, 95, 106])
    now = datetime(2026, 1, 9, 3, tzinfo=timezone.utc)
    view = MarketBars(data, now, now)
    points = [Pivot(t, p, k, t, t) for t, p, k in zip((dates[0], dates[1], dates[3]),
                                                       (99.75, 115.25, 105.75), (-1, 1, -1))]
    count = read_count(points, 1, IMPULSE)
    assert not count.violation
    assert completed_legs_violation(view, count, 0).startswith("铁律 1")


def test_holiday_early_close_and_period_forming():
    data = market_data("2026-09-01", "2026-11-27")
    for hour, closed in ((17, False), (19, True)):
        now = datetime(2026, 11, 27, hour, tzinfo=timezone.utc)
        view = MarketBars(data, now, now)
        assert not view.frames["1D"][-1].is_forming == closed
        assert not view.frames["1W"][-1].is_forming == closed
        assert view.frames["1M"][-1].is_forming
        assert view.frames["3M"][-1].is_forming
    next_session = datetime(2026, 11, 30, 22, tzinfo=timezone.utc)
    stale = MarketBars(data, datetime(2026, 11, 27, 17, tzinfo=timezone.utc), next_session)
    assert stale.frames["1D"][-1].is_forming


def test_short_history_downgrades_to_month():
    data = market_data("2024-03-01", "2026-12-03")
    now = datetime(2026, 12, 4, 5, tzinfo=timezone.utc)
    result = analyze(History("NEW", data, now, "EQUITY"), now)
    assert result["highest_level"] == "1M"
    assert result["levels"]["3M"]["status"] == "insufficient"
    assert result["levels"]["1M"]["parent"] is None
    assert tuple(result["levels"]) == DAILY_LEVELS
    assert all(len(level["scenarios"]) == 3 for level in result["levels"].values())



def test_later_eod_history_cannot_supply_a_historical_intraday_bar():
    data = market_data("2026-11-20", "2026-11-27")
    observed = datetime(2026, 11, 28, 1, tzinfo=timezone.utc)
    intraday = datetime(2026, 11, 27, 17, tzinfo=timezone.utc)
    view = MarketBars(data, observed, intraday)
    assert view.frames["1D"][-1].time == "2026-11-25"
    assert view.frames["1W"][-1].is_forming


@pytest.mark.parametrize("wave", [1, 3, 5])
@pytest.mark.parametrize("direction", [1, -1])
def test_implicit_subwaves_cannot_cross_odd_wave_origins(wave, direction):
    prices = [100, 120, 112, 150, 132, 168]
    start = "2026-01-05"
    end = "2026-01-21"
    days = market_data(start, end).index
    values = []
    for leg in range(1, wave + 1):
        origin, target = prices[leg - 1:leg + 1]
        interior = origin - 2 if leg == wave else (origin + target) / 2
        values.extend((origin, interior))
    values.append(prices[wave])
    dates = days[:len(values)]
    mirror = lambda p: p if direction == 1 else 300 - p
    fake = market_data(start, dates[-1].date().isoformat(), list(map(mirror, values)))
    now = datetime(2026, 1, 22, 5, tzinfo=timezone.utc)
    view = MarketBars(fake, now, now)
    points = []
    for index, (t, level) in enumerate(zip(dates[::2], prices)):
        kind = direction * (1 if index % 2 else -1)
        day = t.date().isoformat()
        points.append(Pivot(day, mirror(level) + kind * .25, kind, day, day))
    count = read_count(points, direction, IMPULSE)
    assert count.done == wave and count.violation is None
    assert f"第 {wave} 浪" in completed_legs_violation(view, count, 0)

    repaired = fake.copy()
    midpoint = mirror((prices[wave - 1] + prices[wave]) / 2)
    repaired.loc[dates[-2], ["open", "high", "low", "close"]] = [
        midpoint, midpoint + .25, midpoint - .25, midpoint,
    ]
    assert completed_legs_violation(MarketBars(repaired, now, now), count, 0) is None
