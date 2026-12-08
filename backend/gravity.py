"""Forward MA5 gravity from the current quote and closed target candles."""
from dataclasses import dataclass

from fastapi import Query
import pandas as pd


TIERS = ("1D", "1W", "1M", "3M", "12M")
DEFAULT_WEIGHTS = (1, 2, 3, 4, 5)
LOWER_FRAMES = ("15m", "1H", "4H")


@dataclass(frozen=True)
class GravityOptions:
    steps: int = 1
    length: int = 60
    lower: float = 10.0
    upper: float = 90.0
    minimum: int = 12
    weights: tuple[int, ...] = DEFAULT_WEIGHTS  # Zero disables the tier.


def gravity_settings(
    gravity_steps: int = Query(1, ge=1, le=5),
    gravity_length: int = Query(60, ge=10, le=250),
    gravity_lower: float = Query(10, ge=1, le=50),
    gravity_upper: float = Query(90, ge=50, le=99),
    gravity_minimum: int = Query(12, ge=5, le=50),
    gravity_weights: str = Query("1,2,3,4,5", pattern=r"^[0-9]{1,9}(,[0-9]{1,9}){4}$"),
) -> GravityOptions:
    return GravityOptions(gravity_steps, gravity_length, gravity_lower, gravity_upper,
                          gravity_minimum, tuple(map(int, gravity_weights.split(","))))


def confirmed_closes(market, chart_time=None, *, bars_by_tier=None):
    """Pine offsets start at [1], even on the last tick of the chart's candle."""
    if bars_by_tier is None:
        bars_by_tier = target_bars(market)
    if chart_time is None:
        return {tier: [bar.close for bar in bars if not bar.is_forming] for tier, bars in bars_by_tier.items()}
    stamp = pd.Timestamp(chart_time)
    if stamp.tzinfo is not None:
        # Intraday chart timestamps label the right edge. Midnight belongs to the prior session.
        stamp = min(stamp - pd.Timedelta(nanoseconds=1), market.as_of).tz_convert(market.tz).tz_localize(None)
    day = stamp.normalize()
    cutoff = {"1D": day.date().isoformat()}
    for tier in TIERS[1:]:
        cutoff[tier] = pd.tseries.frequencies.to_offset(market.frequencies[tier]).rollforward(day).date().isoformat()
    return {tier: [bar.close for bar in bars if not bar.is_forming and bar.period_end < cutoff[tier]]
            for tier, bars in bars_by_tier.items()}


def target_bars(market):
    annual = market.sample("12M")
    return {**{tier: market.frames[tier] for tier in TIERS[:-1]}, "12M": annual}


def history_biases(closes, length):
    trailing = closes[-(length + 4):]
    if len(trailing) < 5:
        return []
    samples = []
    for i, close in enumerate(trailing[4:], start=4):
        average = sum(trailing[i - 4:i + 1]) / 5
        if average:
            samples.append((close - average) / average * 100)
    return samples


def gravity_matrix(frame, price, closes, options=GravityOptions(), *, samples=None):
    eligible = 0 if frame in LOWER_FRAMES else TIERS.index(frame)
    future_fill = min(options.steps, 4)
    historical = 4 - future_fill
    rows = []
    for index, (tier, weight) in enumerate(zip(TIERS, options.weights)):
        row = dict(period=tier, weight=weight, status="disabled" if not weight else "below_chart" if index < eligible
                   else "insufficient", forward_ma5=None, bias_pct=None, revert_pct=None, pct_rank=None,
                   samples=0, direction_score=None)
        rows.append(row)
        if row["status"] != "insufficient" or price is None or len(closes[tier]) < historical:
            continue
        # Pine returns close directly for four filled positions, avoiding rounding -0.00%.
        past = sum(reversed(closes[tier][-historical:])) if historical else 0
        forward = ((1 + future_fill) * price + past) / 5 if historical else price
        if not forward or not price:
            continue
        bias = (price - forward) / forward * 100
        history = samples[tier] if samples is not None else history_biases(closes[tier], options.length)
        rank = 100 * sum(value <= bias for value in history) / len(history) if len(history) >= options.minimum else None
        score = (2 if rank is not None and rank <= options.lower else
                 -2 if rank is not None and rank >= options.upper else 1 if bias < 0 else -1 if bias > 0 else 0)
        row.update(status="ok", forward_ma5=forward, bias_pct=bias, revert_pct=(forward - price) / price * 100,
                   pct_rank=rank, samples=len(history), direction_score=score)
    valid = [row for row in rows if row["status"] == "ok"]
    weight_sum = sum(row["weight"] for row in valid)
    up = sum(row["bias_pct"] < 0 for row in valid)
    down = sum(row["bias_pct"] > 0 for row in valid)
    n = len(valid)
    label = ("N/A" if not n else "强向上共振" if up == n else "强向下共振" if down == n else
             "偏向上" if up > down else "偏向下" if down > up else "多空分歧" if up else "贴合均线")
    return dict(frame=frame, price=price, rows=rows, valid_tiers=n, up_count=up, down_count=down,
                up_ratio=up / n if n else None, down_ratio=down / n if n else None, conclusion=label,
                weighted_score=sum(row["direction_score"] * row["weight"] for row in valid) / weight_sum
                if weight_sum else None)


def gravity_book(market, quotes, options):
    targets = target_bars(market)
    windows = {}
    matrices = {}
    for frame, (price, chart_time) in quotes.items():
        if chart_time not in windows:
            windows[chart_time] = confirmed_closes(market, chart_time, bars_by_tier=targets)
        matrices[frame] = gravity_matrix(frame, price, windows[chart_time], options)
    return matrices
