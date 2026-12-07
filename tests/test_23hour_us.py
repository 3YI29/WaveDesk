import pandas as pd

from backend.bars import MarketBars, NY
from backend.data import FIELDS, HourlyHistory


def candles(index, values):
    return pd.DataFrame([(v, v + 1, v - 1, v, 20) for v in values], index=index, columns=FIELDS)


def test_23_hour_buckets_skip_maintenance_and_keep_the_current_bar_forming():
    daily = candles(pd.to_datetime(["2026-12-04"]), [100])
    starts = pd.date_range("2026-12-06 20:00", periods=4, freq="h", tz=NY).tz_convert("UTC")
    data = candles(starts, [999, 101, 102, 103])

    def load(at):
        observed = pd.Timestamp(at)
        hours = HourlyHistory(data, observed, extended=True)
        return MarketBars(daily, observed, observed, hours)

    live = load("2026-12-07T04:30:00Z")
    assert [b.is_forming for b in live.frames["1H"]] == [False, False, True]
    bar = live.frames["4H"][0]
    assert (bar.open, bar.high, bar.volume, bar.time, bar.is_forming) == (101, 104, 60, "2026-12-07T05:00:00Z", True)
    closed = load("2026-12-07T05:00:00Z")
    assert not closed.frames["4H"][0].is_forming
    assert not any(b.is_forming for b in closed.frames["1H"])
    # A previous snapshot may contain the final quote. It must not reveal
    # the unfinished hour when replaying before that hour closed.
    replay_at = pd.Timestamp("2026-12-07T04:30:00Z")
    saved = HourlyHistory(data, pd.Timestamp("2026-12-07T05:00:00Z"), extended=True)
    replay = MarketBars(daily, saved.observed_at, replay_at, saved)
    assert [b.close for b in replay.frames["1H"]] == [101, 102]
    assert replay.frames["4H"][0].is_forming


def test_23_hour_projection_before_evening_open():
    start = pd.Timestamp("2026-12-07T20:00:00Z")
    observed = pd.Timestamp("2026-12-08T01:00:00Z")
    hours = pd.DatetimeIndex([pd.Timestamp("2026-12-07T02:00:00Z"), start, observed - pd.Timedelta(hours=1)])
    daily = candles(pd.to_datetime(["2026-12-04", "2026-12-07"]), [100, 102])
    market = MarketBars(daily, observed, observed, HourlyHistory(candles(hours, [100, 101, 102]), observed, extended=True))
    assert market.future_dates("1H", market.frames["1H"][-1], 2) == [
        "2026-12-08T03:00:00Z", "2026-12-08T04:00:00Z"]
    assert market.future_dates("4H", market.frames["4H"][-1], 2) == [
        "2026-12-08T05:00:00Z", "2026-12-08T09:00:00Z"]
