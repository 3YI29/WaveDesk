from dataclasses import replace

import pandas as pd
import pytest

from backend.bars import MarketBars, calendar
from backend.gravity import GravityOptions, TIERS, confirmed_closes, gravity_book, gravity_matrix, history_biases


def tiers(**values):
    return {tier: values.get(tier, []) for tier in TIERS}


def test_default_forward_ma5_and_short_history_still_scores():
    matrix = gravity_matrix("1D", 80, tiers(**{"1D": [27, 90, 100, 110]}))
    row = matrix["rows"][0]
    assert row["forward_ma5"] == (2 * 80 + 110 + 100 + 90) / 5
    assert row["bias_pct"] == pytest.approx((80 - 92) / 92 * 100)
    assert row["revert_pct"] == 15
    assert row["pct_rank"] is None and row["direction_score"] == 1
    assert matrix["weighted_score"] == 1 and matrix["up_ratio"] == 1


@pytest.mark.parametrize(("steps", "target"), [(1, 92), (2, 90), (3, 86), (4, 80), (5, 80)])
def test_forward_fill_replaces_oldest_close_first(steps, target):
    closes = tiers(**{"1D": [90, 100, 110]})
    data = gravity_matrix("1D", 80, closes, GravityOptions(steps=steps))
    assert data["rows"][0]["forward_ma5"] == target


def test_rank_counts_ties_and_window_stops_at_lookback():
    closes = [100] * 25
    assert history_biases(closes, 12) == [0] * 12
    opts = GravityOptions(length=12)
    row = gravity_matrix("1D", 100, tiers(**{"1D": closes}), opts)["rows"][0]
    assert row["samples"] == 12 and row["pct_rank"] == 100 and row["direction_score"] == -2
    row = gravity_matrix("1D", 100, tiers(**{"1D": closes[:15]}), opts)["rows"][0]
    assert row["samples"] == 11 and row["pct_rank"] is None and row["direction_score"] == 0


def test_higher_period_gate_and_exact_weighted_score_and_unweighted_direction():
    closes = tiers(**{"1W": [140] * 16, "1M": [90] * 16, "3M": [101] * 5, "12M": [100] * 4})
    options = GravityOptions(weights=(1, 2, 7, 0, 5))
    matrix = gravity_matrix("1W", 100, closes, options)
    assert [row["status"] for row in matrix["rows"]] == ["below_chart", "ok", "ok", "disabled", "ok"]
    assert [row["direction_score"] for row in matrix["rows"]] == [None, 2, -2, None, 0]
    assert matrix["weighted_score"] == (2 * 2 - 2 * 7) / 14
    assert matrix["up_ratio"] == matrix["down_ratio"] == 1 / 3
    reversed_sign = gravity_matrix("1M", 100, closes, options, samples={tier: [20] * 12 for tier in TIERS})
    assert reversed_sign["rows"][2]["direction_score"] == 2
    assert reversed_sign["down_count"] == 1 and reversed_sign["up_count"] == 0
    disabled = gravity_matrix("1D", 100, closes, replace(options, weights=(0,) * 5))
    assert disabled["weighted_score"] is None and disabled["valid_tiers"] == 0


@pytest.mark.parametrize(("market_name", "cutoff"), [
    ("XNYS", "2026-12-07T16:00Z"), ("XSHG", "2026-12-07T04:00Z"), ("24/7", "2026-12-07T16:00Z"),
])
def test_calendar_closed_samples_ignore_forming_and_future_bars(market_name, cutoff):
    now = pd.Timestamp(cutoff)
    sessions = calendar(2021, 2027, market_name).sessions
    index = sessions[(sessions >= "2022-01-01") & (sessions <= "2026-12-07")]
    data = pd.DataFrame(100.0, index=index, columns=["open", "high", "low", "close", "volume"])
    data.iloc[-1] = 1000
    market = MarketBars(data, now, now, calendar_name=market_name)
    assert market.frames["1D"][-1].is_forming
    closes = confirmed_closes(market)
    assert all(values and set(values) == {100} for values in closes.values())
    assert len(closes["12M"]) == 4
    later = now + pd.Timedelta(days=2)
    replay = MarketBars(data, later, now, calendar_name=market_name)
    assert confirmed_closes(replay) == closes
    year = gravity_matrix("12M", 110, closes)
    assert all(row["status"] == "below_chart" for row in year["rows"][:-1])
    assert year["rows"][-1]["forward_ma5"] == 104


def test_pine_offset_does_not_reuse_the_chart_candle_as_history_after_close():
    now = pd.Timestamp("2026-12-08T00:00Z")
    index = pd.date_range("2026-12-01", "2026-12-07")
    data = pd.DataFrame(100.0, index=index, columns=["open", "high", "low", "close", "volume"])
    data.iloc[-1] = 120
    market = MarketBars(data, now, now, calendar_name="24/7")
    assert not market.frames["1D"][-1].is_forming
    matrices = gravity_book(market, {"1D": (120, "2026-12-07"), "4H": (120, "2026-12-08T00:00:00Z")},
                            GravityOptions())
    assert all(matrix["rows"][0]["forward_ma5"] == 108 for matrix in matrices.values())
