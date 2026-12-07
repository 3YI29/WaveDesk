"""A read-only price ruler for the selected swing."""
from bisect import bisect_left

from .bars import HOURLY_LEVELS, utc_label
from .prices import format_price
from .rules import CORRECTION, IMPULSE

RETRACEMENTS = (.236, .382, .500, .618, .786)
EXTENSIONS = (1.272, 1.618)


def price_text(level):
    return f"{level['ratio']:.3f}（{format_price(level['price'])}）"


def price_position(levels, current):
    ordered = sorted(levels, key=lambda item: item["price"])
    exact = next((item for item in ordered if f"{format_price(item['price'])}" == f"{format_price(current)}"), None)
    if exact:
        return {"state": "at", "lower": exact, "upper": exact}, f"现价 {format_price(current)} 正好在 {price_text(exact)} 附近"
    index = bisect_left([item["price"] for item in ordered], current)
    lower = ordered[index - 1] if index else None
    upper = ordered[index] if index < len(ordered) else None
    if lower and upper:
        return ({"state": "between", "lower": lower, "upper": upper},
                f"现价 {format_price(current)} 位于 {price_text(lower)} 与 {price_text(upper)} 之间")
    return ({"state": "above" if lower else "below", "lower": lower, "upper": upper},
            f"现价 {format_price(current)} 在 {price_text(lower or upper)} {'上方' if lower else '下方'}")


def build_ruler(start, end, current, *, source, confirmed, available_since=None):
    delta = end["price"] - start["price"]
    if not delta or start["time"] >= end["time"]:
        return None
    # Retrace back from the end; extend past the end in the measured swing's direction.
    levels = [{"ratio": ratio, "kind": "retracement", "price": end["price"] - delta * ratio}
              for ratio in RETRACEMENTS]
    levels.extend({"ratio": ratio, "kind": "extension", "price": start["price"] + delta * ratio}
                  for ratio in EXTENSIONS)
    pos, desc = price_position([level for level in levels if level["price"] > 0], current)
    return dict(start=start, end=end, direction=1 if delta > 0 else -1, source=source,
                confirmed=confirmed, available_since=available_since, current_price=current,
                levels=levels, position=pos, position_desc=desc,
                anchor_desc=(f"标尺基准：{start['time']} {'低点' if delta > 0 else '高点'} {format_price(start['price'])}"
                             f" → {end['time']} {'高点' if delta > 0 else '低点'} {format_price(end['price'])}"))


def pullback_origin(row, count):
    active = row["active"]
    if not active:
        return None
    label = active["label"]
    date, price = active["anchor_start_time"], active["anchor_start_price"]
    if active["phase"] == "after_subdivision" or label in ("2", "4"):
        return date, price, -active["direction"]
    if label in CORRECTION:
        # While B or C is running, the whole correction still began at the A-wave origin.
        if count and count.labels == CORRECTION:
            date, price = count.points[0].time, count.points[0].price
        direction = active["direction"] if label == "B" else -active["direction"]
        return date, price, direction
    breach = row["breach"]
    if breach and breach["effective_from"] == date:
        return date, price, 1 if breach["breach"] == "below" else -1
    return None


def confirmed_cycles(market, scope, origin, allow_abc):
    date, price, direction = origin
    labels = {"3": IMPULSE[:3], "5": IMPULSE}
    if allow_abc:
        labels["c"] = ("a", "b", "c")
    for group in scope.get("sub_waves", ()):
        legs = group["segments"]
        for i, end in enumerate(legs):
            if end["state"] != "counted" or end["direction"] != direction or end["end_price"] != price:
                continue
            if market.hour_anchor(end["end_time"], price, direction) != date:
                continue
            wanted = labels.get(end["label"])
            if not wanted or i + 1 < len(wanted):
                continue
            cycle = legs[i + 1 - len(wanted):i + 1]
            if tuple(leg["label"] for leg in cycle) != wanted or any(leg["state"] != "counted" for leg in cycle):
                continue
            if any((a["end_time"], a["end_price"]) != (b["start_time"], b["start_price"])
                   for a, b in zip(cycle, cycle[1:])):
                continue
            first = cycle[0]
            extreme = max(cycle, key=lambda leg: direction * leg["end_price"])
            start = market.hour_anchor(first["start_time"], first["start_price"], -direction)
            finish = market.hour_anchor(extreme["end_time"], extreme["end_price"], direction)
            known = max(market.session_close(leg["available_since"]) for leg in cycle)
            yield start, first["start_price"], finish, extreme["end_price"], known


def hourly_pullback_ruler(market, row, parent, count, origin, point, current):
    active = row["active"]
    allow_abc = active["phase"] == "after_subdivision" and count and count.labels == CORRECTION
    candidates = []
    for scope, source in ((row, "confirmed_cycle_local"), (parent, "confirmed_cycle_parent")):
        if not scope:
            continue
        for start, start_price, end, end_price, known in confirmed_cycles(market, scope, origin, allow_abc):
            known = max(known, active["available_since"])
            if (market.hour_prices.index[0] <= start < end <= row["bars"][-1]["time"]
                    and end <= known <= utc_label(market.as_of)):
                candidates.append((start, start_price, end, end_price, known, source))
    if candidates:
        start, start_price, end, end_price, known, source = min(candidates, key=lambda item: item[0])
        return build_ruler(point(start, start_price), point(end, end_price), current,
                           source=source, confirmed=True, available_since=known)
    return None


def level_ruler(market, row, parent, local_count=None):
    if not row["bars"]:
        return None
    times = [b["time"] for b in row["bars"]]
    current = row["bars"][-1]["close"]
    hourly = row["level"] in HOURLY_LEVELS

    def point(date, price):
        return dict(time=date, price=price, chart_time=times[min(bisect_left(times, date), len(times) - 1)])

    def known(date):
        return not hourly or market.session_close(date) <= utc_label(market.as_of)

    active = row["active"]
    origin = pullback_origin(row, local_count) if hourly else None
    if origin and (ruler := hourly_pullback_ruler(market, row, parent, local_count, origin, point, current)):
        return ruler

    if (active and active["phase"] == "after_subdivision" and local_count
            and local_count.labels == IMPULSE and local_count.done == len(IMPULSE)
            and not local_count.violation and known(active["available_since"])):
        start, end = local_count.points[0], local_count.points[-1]
        return build_ruler(point(start.time, start.price), point(end.time, end.price), current,
                           source="completed_impulse", confirmed=True,
                           available_since=max(end.confirmed_at, active["available_since"]))

    if parent and parent["active"]:
        active = parent["active"]
        start = active["anchor_start_time"]
        latest_done = next((s for s in reversed(parent.get("segments", []))
                            if s["state"] == "counted" and s["end_time"] == start and known(s["available_since"])), None)
        if latest_done:
            base = latest_done["start_time"]
            recognition = latest_done["available_since"]
            if hourly:
                base = market.hour_anchor(base, latest_done["start_price"], -latest_done["direction"])
                start = row["parent"]["child_anchor_time"]
                recognition = market.session_close(recognition)
            if not hourly or times[0][:10] <= base < start <= times[-1]:
                return build_ruler(point(base, latest_done["start_price"]),
                                   point(start, latest_done["end_price"]), current, source="confirmed_parent",
                                   confirmed=True, available_since=recognition)
        if hourly:
            start = row["parent"]["child_anchor_time"]
        dates = market.price_slice(row["level"], start, times[-1] if hourly else None)
        if not origin and not dates.empty:
            direction = active["direction"]
            extreme = dates.high.idxmax() if direction > 0 else dates.low.idxmin()
            price = float(dates.loc[extreme, "high" if direction > 0 else "low"])
            if direction * (price - active["anchor_start_price"]) > 0:
                return build_ruler(point(start, active["anchor_start_price"]),
                                   point(extreme if hourly else extreme.date().isoformat(), price),
                                   current, source="observed_parent", confirmed=False)

    confirmed = next((s for s in reversed(row.get("segments", []))
                      if s["state"] == "counted" and known(s["available_since"])), None)
    if confirmed:
        return build_ruler(point(confirmed["start_time"], confirmed["start_price"]),
                           point(confirmed["end_time"], confirmed["end_price"]), current,
                           source="confirmed_local", confirmed=True, available_since=confirmed["available_since"])
    pivots = [p for p in row["pivots"] if known(p["available_since"])]
    if len(pivots) >= 2:
        a, b = pivots[-2:]
        return build_ruler(point(a["time"], a["price"]), point(b["time"], b["price"]), current,
                           source="confirmed_swing", confirmed=True,
                           available_since=max(a["available_since"], b["available_since"]))
    return None
