"""Causal ATR reversal detector. A confirmed pivot is never moved."""
from dataclasses import dataclass
from math import log
from typing import Mapping

from .bars import Bar


@dataclass(frozen=True)
class Pivot:
    time: str
    price: float
    kind: int                # +1 swing high, -1 swing low
    confirmed_at: str
    bar_time: str


@dataclass(frozen=True)
class Swing:
    time: str
    price: float
    kind: int


@dataclass(frozen=True)
class Detection:
    pivots: list[Pivot]
    pending: Swing | None
    atr: float | None


def wilder_atr(bars: list[Bar], length: int = 14) -> dict[str, float]:
    """Wilder true range in log-price units, using closed bars only."""
    atr = {}
    ranges = []
    previous = None
    value = None
    for bar in bars:
        if bar.is_forming:
            continue
        high, low = log(bar.high), log(bar.low)
        tr = high - low
        if previous is not None:
            tr = max(tr, abs(high - previous), abs(low - previous))
        previous = log(bar.close)
        ranges.append(tr)
        if len(ranges) == length:
            value = sum(ranges) / length
        elif value is not None:
            value += (tr - value) / length
        if value is not None and value > 0:
            atr[bar.period_end] = value
    return atr


def detect(bars: list[Bar], factor: float, gap: int = 2, seed: Pivot | None = None,
           atr_by_period: Mapping[str, float] | None = None) -> Detection:
    atr = wilder_atr(bars) if atr_by_period is None else atr_by_period
    pivots = [seed] if seed else []
    search = -seed.kind if seed else 0
    candidate = None
    lows, highs = None, None
    last_confirmation = -gap
    last_atr = None

    def extreme(bar: Bar, kind: int, index: int) -> tuple[Swing, int, str]:
        point = Swing(bar.high_on, bar.high, kind) if kind == 1 else Swing(bar.low_on, bar.low, kind)
        return point, index, bar.time

    def beyond(point: Swing, origin_index: int, confirmed_index: int):
        # A prior aggregate can contain both extremes if they occurred on distinct sessions.
        choices = [extreme(bars[j], -point.kind, j) for j in range(origin_index, confirmed_index + 1)]
        return max((item for item in choices if item[0].time > point.time),
                   key=lambda item: -point.kind * item[0].price, default=None)

    for i, bar in enumerate(bars):
        if bar.is_forming:
            continue
        scale = atr.get(bar.period_end)
        if scale is None:
            continue
        last_atr = scale
        threshold = factor * scale
        if search == 0:
            if lows is None or bar.low < lows[0].price:
                lows = extreme(bar, -1, i)
            if highs is None or bar.high > highs[0].price:
                highs = extreme(bar, 1, i)
            up = i - lows[1] >= gap and log(bar.high / lows[0].price) >= threshold
            down = i - highs[1] >= gap and log(highs[0].price / bar.low) >= threshold
            if up == down:
                continue
            point, index, bar_time = lows if up else highs
            last_confirmation = i
            pivots.append(Pivot(point.time, point.price, point.kind, bar.confirmed_on or bar.time, bar_time))
            search = -point.kind
            candidate = beyond(point, index, i)
            continue

        fresh = extreme(bar, search, i)
        if fresh[0].time <= pivots[-1].time:
            continue
        if candidate is None or search * (fresh[0].price - candidate[0].price) > 0:
            candidate = fresh
            continue  # Same-bar high/low ordering cannot confirm a reversal.
        point, index, bar_time = candidate
        reversal = (log(point.price / bar.low) if search > 0 else log(bar.high / point.price))
        if (i > index and i - last_confirmation >= gap
                and reversal >= threshold
                and search * (point.price - pivots[-1].price) > 0):
            pivots.append(Pivot(point.time, point.price, point.kind, bar.confirmed_on or bar.time, bar_time))
            last_confirmation = i
            search = -search
            candidate = beyond(point, index, i)

    pending = candidate[0] if candidate else None
    if pivots:
        for bar in bars:
            if not bar.is_forming:
                continue
            probe = extreme(bar, search, 0)[0]
            if (probe.time > pivots[-1].time
                    and search * (probe.price - pivots[-1].price) > 0
                    and (pending is None or search * (probe.price - pending.price) > 0)):
                pending = probe
    if pivots and pending and (pending.time <= pivots[-1].time
                              or search * (pending.price - pivots[-1].price) <= 0):
        pending = None
    return Detection(pivots, pending, last_atr)
