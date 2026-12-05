from copy import deepcopy
from datetime import date, timedelta

import pytest

from backend.pivots import Pivot
from backend.rules import Boundary, Count, IMPULSE
from backend.scenarios import describe_scenarios, projections


def project(prices, direction, close, extreme, failure_cap=None):
    today = date(2026, 1, 1)
    dates = [(today + timedelta(days=i)).isoformat() for i in range(1, 13)]
    points = [Pivot(str(today), price, direction * (1 if i % 2 else -1), str(today), str(today))
              for i, price in enumerate(prices)]
    active = {"level": "1D", "direction": direction, "label": IMPULSE[len(points) - 1]}
    base = prices[-1]
    bounds = [Boundary(base, "below" if direction > 0 else "above", "1D", "", str(today))]
    if failure_cap is not None:
        bounds.append(Boundary(failure_cap, "above" if direction > 0 else "below", "1W", "", str(today)))
    return projections(str(today), close, dates, Count(IMPULSE, points, direction), active,
                       bounds, 10, None, None, None, observed_extreme=extreme)


@pytest.mark.parametrize("d", [1, -1])
def test_standard_extends_past_the_swing_extreme_on_fixed_fib_levels(d):
    # The previous complete wave measured 60, even though its retracement measured 20.
    p = lambda x: 500 + d * x
    standard, alternate, _ = project([p(0), p(60), p(40)], d, p(165), p(170))
    assert standard["reference_source"] == "completed_impulse"
    assert standard["reference_amplitude"] == 60
    assert standard["fib_multipliers"] == [2.618, 3.618]
    assert standard["targets"] == pytest.approx(sorted((p(40 + 60 * 2.618), p(40 + 60 * 3.618))))
    assert all(d * (v - p(170)) > 0 for v in standard["targets"])
    assert alternate["fib_multipliers"] == [3.618, 4.236]


@pytest.mark.parametrize(("extreme", "amplitude"), [(105, 20), (140, 40)])
def test_single_anchor_uses_observed_excursion_or_two_atr(extreme, amplitude):
    standard, _, _ = project([100], 1, 102, extreme)
    assert standard["reference_source"] == "anchor_progress_or_two_atr"
    assert standard["reference_amplitude"] == amplitude
    assert standard["targets"][0] > extreme


def test_parent_cap_clips_or_suppresses_standard_extension():
    open_window, _, _ = project([100], 1, 104, 105, failure_cap=125)
    assert open_window["targets"] == [120, 125]
    assert open_window["target_clipped"]
    closed_window, _, _ = project([100], 1, 104, 105, failure_cap=115)
    assert not closed_window["visible"] and closed_window["targets"] is None


@pytest.mark.parametrize("direction", [1, -1])
def test_range_uses_close_when_both_pullbacks_clip_to_same_boundary(direction):
    base = 100
    close = base + direction * 4
    cap = base + direction * 15
    standard, alternate, _ = project([base], direction, close, close, failure_cap=cap)
    assert not standard["visible"]
    assert alternate["route"] == "range"
    inner = close + (base - close) * .618
    assert alternate["targets"] == pytest.approx(sorted((inner, close)))
    assert [point["value"] for point in alternate["points"]] == pytest.approx([close, inner, close, inner])


def test_range_does_not_publish_indistinguishable_prices_at_display_precision():
    _, alternate, _ = project([100], 1, 100.004, 100.004, failure_cap=110)
    assert not alternate["visible"] and alternate["targets"] is None
    assert alternate["points"] == []


def test_spy_hourly_boundary_example_produces_a_compact_range():
    _, alternate, _ = project([700, 760, 732.98], 1, 739.03, 741.32, failure_cap=781.62)
    assert alternate["route"] == "range"
    assert [round(price, 2) for price in alternate["targets"]] == [735.29, 739.03]
    assert [round(p["value"], 2) for p in alternate["points"]] == [739.03, 735.29, 739.03, 735.29]


def test_descriptions_list_fibonacci_levels_in_price_order_without_changing_projections():
    ruler = {"levels": [{"ratio": ratio, "price": price} for ratio, price in [
        (.236, 659.49), (.382, 649.60), (.5, 641.60), (.618, 633.61), (.786, 622.23),
    ]]}
    for route in ("follow", "extend", "pullback", "deep_pullback", "range", "break"):
        for direction in (-1, 1):
            targets = [628.70, 638.16] if direction < 0 else [655, 662]
            old = dict(route=route, visible=True, targets=targets, points=[{"value": 647.61}],
                       invalidation={"price": 670, "breach": "above" if direction < 0 else "below"})
            item = deepcopy(old)
            row = dict(active={"direction": direction}, bars=[{"close": 647.61}], scenarios=[item], breach=None)
            describe_scenarios(row, ruler, None)
            if direction < 0:
                assert ("下方先看 0.500（641.60） 和 0.618（633.61）的支撑，目标 628.70–638.16。"
                        "若继续走弱，再留意 0.786（622.23）。") in item["trigger"]
                assert "0.382（649.60）" not in item["trigger"]
            else:
                assert "上方先看 0.382（649.60） 和 0.236（659.49）的压力，目标 655.00–662.00。" in item["trigger"]
                assert "0.500（641.60）" not in item["trigger"]
            assert {key: item[key] for key in old} == old
