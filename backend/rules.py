"""Impulse rules and auditable bounds for the active leg."""
from dataclasses import dataclass

from .pivots import Pivot

IMPULSE = ("1", "2", "3", "4", "5")
CORRECTION = ("A", "B", "C")


@dataclass(frozen=True)
class Boundary:
    price: float
    breach: str
    level: str
    reason: str
    effective_from: str

    def breached(self, low: float, high: float) -> bool:
        return low < self.price if self.breach == "below" else high > self.price


@dataclass(frozen=True)
class Count:
    labels: tuple[str, ...]
    points: list[Pivot]
    direction: int
    violation: str | None = None

    @property
    def done(self) -> int:
        return len(self.points) - 1


def impulse_violation(prices: list[float], direction: int, overlap: float = 0.0) -> str | None:
    p = [x * direction for x in prices]
    if len(p) >= 3 and p[2] < p[0]:
        return "铁律 1：2 浪越过 1 浪起点。"
    if len(p) >= 6 and p[3]-p[2] < min(p[1]-p[0], p[5]-p[4]):
        return "铁律 2：3 浪短于 1 浪与 5 浪。"
    if len(p) >= 5 and p[4] < p[1] - overlap * (p[1]-p[0]):
        return "铁律 3：4 浪进入 1 浪区间。"
    if len(p) >= 4 and p[3] <= p[1]:
        return "3 浪尚未越过 1 浪终点。"
    return None


def read_count(points: list[Pivot], direction: int, labels: tuple[str, ...],
               overlap: float = 0.0) -> Count:
    accepted = points[:1]
    for i, point in enumerate(points[1:len(labels)+1], 1):
        sign = direction if i % 2 else -direction
        if point.kind != sign or sign * (point.price - accepted[-1].price) <= 0:
            return Count(labels, accepted, direction, "拐点方向与父级结构不符。")
        prices = [p.price for p in accepted] + [point.price]
        if labels == IMPULSE:
            error = impulse_violation(prices, direction, overlap)
            if error:
                return Count(labels, accepted, direction, error)
        accepted.append(point)
    return Count(labels, accepted, direction)


def root_candidates(pivots: list[Pivot], overlap: float, valid=lambda count: True) -> list[Count]:
    if not pivots:
        return []
    candidates: list[tuple[int, Count]] = []
    for size in range(1, min(len(pivots), 5) + 1):
        tail = pivots[-size:]
        sample = read_count(tail, -tail[0].kind, IMPULSE, overlap)
        if sample.violation is None and valid(sample):
            candidates.append((sample.done, sample))
    # Only count ABC after an actual, rules-valid completed five-wave sequence.
    for done in range(3):
        if len(pivots) < 6 + done:
            continue
        tail = pivots[-(6 + done):]
        impulse = read_count(tail[:6], -tail[0].kind, IMPULSE, overlap)
        if impulse.violation is None and impulse.done == 5 and valid(impulse):
            correction = read_count(tail[5:], -impulse.direction, CORRECTION)
            if correction.violation is None:
                candidates.append((5 + correction.done, correction))
    return [count for _, count in sorted(candidates, key=lambda candidate: -candidate[0])]


def active_boundary(count: Count, level: str, overlap: float) -> Boundary:
    points, d, n = count.points, count.direction, count.done
    origin = points[-1]
    side = "below" if d > 0 else "above"
    if count.labels == IMPULSE:
        if n == 1:
            level_price, reason = points[0].price, "2 浪不得越过 1 浪起点"
        elif n == 3:
            slack = overlap * abs(points[1].price - points[0].price)
            level_price, reason = points[1].price - d * slack, "4 浪重叠边界"
        else:
            level_price, reason = origin.price, "推动浪起点"
            if n == 4 and abs(points[3].price-points[2].price) < abs(points[1].price-points[0].price):
                # When W3 is already shorter than W1, W5 may only equal or be shorter than W3.
                cap = origin.price + d * abs(points[3].price-points[2].price)
                return Boundary(cap, "above" if d > 0 else "below", level,
                                "5 浪长度上限，防止 3 浪成为最短", origin.time)
    elif n == 1:
        level_price, reason = points[0].price, "主方案 B 浪越过 A 浪起点时切换计数"
    else:
        level_price, reason = origin.price, "当前 A/C 浪起点"
    return Boundary(level_price, side, level, reason, origin.time)



def child_candidates(points: list[Pivot], direction: int, labels: tuple[str, ...],
                     overlap: float = 0.0) -> list[Count]:
    """Keep the parent anchor; smaller complete swings may be skipped as subdivisions."""
    buckets = [[Count(labels, points[:1], direction)]] + [[] for _ in labels]
    for point in points[1:]:
        for depth in range(len(labels) - 1, -1, -1):
            expected = direction if depth % 2 == 0 else -direction
            if point.kind != expected:
                continue
            for previous in buckets[depth]:
                anchor = previous.points[-1]
                if expected * (point.price - anchor.price) <= 0:
                    continue
                sequence = previous.points + [point]
                if labels == IMPULSE and impulse_violation([p.price for p in sequence], direction, overlap):
                    continue
                buckets[depth + 1].append(Count(labels, sequence, direction))
            candidates = buckets[depth + 1]
            # Preserve both recent endpoints and clear, large components.
            recent = sorted(candidates, key=lambda c: c.points[-1].time, reverse=True)[:12]
            broad = sorted(candidates, key=lambda c: abs(c.points[-1].price - points[0].price),
                           reverse=True)[:8]
            unique = {tuple(p.time for p in c.points): c for c in recent + broad}
            buckets[depth + 1] = list(unique.values())
    return [count for bucket in reversed(buckets[1:]) for count in bucket]
