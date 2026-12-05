"""Nested historical counts and chart layers. Live projections are calculated separately."""
from bisect import bisect_left
from collections import Counter
from dataclasses import replace

import pandas as pd

from .bars import HOURLY_LEVELS
from .pivots import Pivot, detect, wilder_atr
from .rules import CORRECTION, IMPULSE, child_candidates, read_count


def expected(label):
    if label and label.upper() in ("1", "3", "5", "C"):
        return list(IMPULSE)
    if label:
        return [name.lower() for name in CORRECTION]
    return []


def point_for(times, date, value):
    return {"time": times[min(bisect_left(times, date), len(times) - 1)], "date": date, "value": value}


def leg(level, start, end, label=None, parent_id=None, floor="", direction=None, end_source="atr"):
    result = {
        "id": f"{level}:{start.time}:{end.time if end else 'live'}",
        "parent_segment_id": parent_id, "label": label, "state": "active" if not end else ("counted" if label else "technical"),
        "start_time": start.time, "start_price": start.price,
        "end_time": end.time if end else None, "end_price": end.price if end else None,
        "direction": direction if not end else ((end.price > start.price) - (end.price < start.price)),
        "expected_structure": expected(label),
        "available_since": max(start.confirmed_at, end.confirmed_at if end else "", floor),
    }
    if end:
        result["end_source"] = end_source
        result["endpoint_confirmed_at"] = end.confirmed_at
    return result


def count_legs(level, count, parent_id, floor="", inherited_end=None):
    labels = count.labels if count.labels == IMPULSE else tuple(label.lower() for label in count.labels)
    return [
        leg(level, start, end, label, parent_id, floor, end_source="parent_endpoint" if end is inherited_end else "atr")
        for start, end, label in zip(count.points, count.points[1:], labels)
    ]


def technical_legs(level, pivots, parent_id=None, floor="", inherited_end=None):
    return [
        leg(level, start, end, parent_id=parent_id, floor=floor,
            end_source="parent_endpoint" if end is inherited_end else "atr")
        for start, end in zip(pivots, pivots[1:])
    ]


def clean_prefix(market, count, overlap, violation):
    for i in range(1, count.done + 1):
        if violation(market, replace(count, points=count.points[:i + 1]), overlap):
            return replace(count, points=count.points[:i])
    return count


def historical_group(market, level, source, times, atr, factor, gap, overlap, violation):
    start_date, end_date = source["start_time"], source["end_time"]
    floor = source["available_since"]
    direction = source["direction"]
    pid = source["id"]
    seed = Pivot(start_date, source["start_price"], -direction, floor, point_for(times, start_date, 0)["time"])
    terminal = Pivot(end_date, source["end_price"], direction,
                     source["endpoint_confirmed_at"], point_for(times, end_date, 0)["time"])
    if not direction:
        return group_for(times, technical_legs(level, [seed, terminal], pid, floor, terminal),
                         source, "unresolved")
    # The cut period is forming unless its scheduled last session is in the slice.
    # A parent endpoint supplies a known boundary, never an ATR confirmation.
    bars = market.sample_after(level, start_date, end_date)
    detection = detect(bars, factor, gap, seed, atr)
    interior = [p for p in detection.pivots[1:] if p.time < end_date]
    pivots = [seed, *interior, terminal]
    labels = tuple(s.upper() for s in source["expected_structure"])
    templates = (labels,) if labels else (IMPULSE, CORRECTION)
    result = None
    best_partial = None
    for template in templates:
        candidates = child_candidates(pivots, direction, template, overlap)
        for candidate in candidates:
            complete = candidate.done == len(template) and candidate.points[-1] is terminal
            # A closed parent endpoint is only numbered when the entire count fits it.
            if not complete and (candidate.done == len(template) or candidate.points[-1] is terminal):
                continue
            if violation(market, candidate, overlap):
                continue
            if complete:
                result = candidate
                break
            if best_partial is None or (candidate.done, candidate.points[-1].time) > (
                    best_partial.done, best_partial.points[-1].time):
                best_partial = candidate
        if result:
            break
    selected = result or (best_partial if level not in HOURLY_LEVELS else None)
    state = "complete" if result else ("partial" if selected else "unresolved")
    waves = count_legs(level, selected, pid, floor, terminal) if selected else []
    if not result:
        tail = [selected.points[-1]] if selected else [seed]
        tail.extend(p for p in interior if p.time > tail[0].time)
        tail.append(terminal)
        waves.extend(technical_legs(level, tail, pid, floor, terminal))
    return group_for(times, waves, source, state)


def group_for(times, waves, source, status):
    closed = [w for w in waves if w["end_time"] is not None]
    path = []
    marks = []
    if closed:
        first = closed[0]
        path.append(point_for(times, first["start_time"], first["start_price"]))
        for wave in closed:
            point = point_for(times, wave["end_time"], wave["end_price"])
            path.append(dict(point, state=wave["state"], available_since=wave["available_since"]))
            if wave["label"]:
                marks.append(dict(point, label=wave["label"], kind=wave["direction"],
                                  available_since=wave["available_since"]))
    return {"parent_segment_id": source["id"] if source else None,
            "parent_label": source["label"] if source else None,
            "start_time": source["start_time"] if source else (waves[0]["start_time"] if waves else None),
            "end_time": source["end_time"] if source else None,
            "available_since": source["available_since"] if source else None,
            "status": status, "path": path, "marks": marks, "segments": waves}


def root_prefix(market, level, pivots, overlap, violation):
    records = []
    i = 0
    while i + 1 < len(pivots):
        sample = pivots[i:i + 6]
        count = read_count(sample, -sample[0].kind, IMPULSE, overlap)
        if count.done == 5 and not count.violation and not violation(market, count, overlap):
            records.extend(count_legs(level, count, None, sample[-1].confirmed_at))
            i += count.done
            correction = read_count(pivots[i:i + 4], -count.direction, CORRECTION, overlap)
            if correction.done == 3 and not correction.violation:
                records.extend(count_legs(level, correction, None, correction.points[-1].confirmed_at))
                i += correction.done
        else:
            records.extend(technical_legs(level, pivots[i:i + 2]))
            i += 1
    return records


def live_group(market, level, row, count, times, source, overlap, violation):
    # The confirmed portion uses the same count that generated the existing live
    # markers. Its active scenario and technical reversal detector stay unchanged.
    raw = [Pivot(p["time"], p["price"], p["kind"], p["confirmed_at"], p["bar_time"]) for p in row["pivots"]]
    floor = source["available_since"] if source else ""
    parent_id = source["id"] if source else None
    if count:
        count = clean_prefix(market, count, overlap, violation)
        current_anchor = row["active"]["anchor_start_time"] if row["active"] else None
        first = count.points[0]
        records = root_prefix(market, level, [p for p in raw if p.time < first.time] + [first],
                              overlap, violation) if not source else []
        recognition = max(floor, count.points[-1].confirmed_at)
        records.extend(count_legs(level, count, parent_id, recognition))
        if current_anchor and current_anchor > count.points[-1].time:
            tail = [count.points[-1]] + [p for p in raw if count.points[-1].time < p.time <= current_anchor]
            records.extend(technical_legs(level, tail, parent_id, floor))
    else:
        records = []
    if row["active"]:
        item = row["active"]
        seed = Pivot(item["anchor_start_time"], item["anchor_start_price"], -item["direction"],
                     item["available_since"], item["chart_time"])
        label = item["label"].lower() if item["label"].isalpha() else item["label"]
        records.append(leg(level, seed, None, label, parent_id, floor, item["direction"]))
    return group_for(times, records, source, "live")


def skeleton_for(times, parents, latest):
    pieces = []
    for source in parents:
        start = point_for(times, source["start_time"], source["start_price"])
        end = point_for(times, source["end_time"] or latest["time"],
                        source["end_price"] if source["end_time"] else latest["close"])
        label = source["label"]
        mark = dict(end, label=f"[{label.upper()}]" if label else None, kind=source["direction"])
        if not source["end_time"]:
            mark["label"] = f"[{label.upper()}?]" if label else None
        pieces.append({"segment_id": source["id"], "state": source["state"], "path": [start, end],
                       "mark": mark if mark["label"] else None})
    return pieces


def nested_layers(market, levels, counts, factors, gap, overlap, violation):
    latest = market.daily.index[-1]
    previous = None
    for level, row in levels.items():
        row.update(segments=[], parent_skeleton=[], sub_waves=[], coverage=None)
        if not row["bars"]:
            previous = row
            continue
        times = [b["time"] for b in row["bars"]]
        hourly = level in HOURLY_LEVELS
        if hourly:
            cutoff = (pd.Timestamp(times[-1]) - pd.DateOffset(months=6 if level == "4H" else 2)).date().isoformat()
        else:
            cutoff = (latest - pd.DateOffset(years=2 if level == "1D" else 4)).date().isoformat()
        parents = (previous["segments"] if previous else [])
        if hourly:
            recent_ids = {p["id"] for p in parents[-3:]}
            parents = [dict(p,
                            start_time=market.hour_anchor(p["start_time"], p["start_price"], -p["direction"]),
                            end_time=market.hour_anchor(p["end_time"], p["end_price"], p["direction"]) if p["end_time"] else None,
                            available_since=market.session_close(p["available_since"]),
                            **({"endpoint_confirmed_at": market.session_close(p["endpoint_confirmed_at"])}
                               if p["end_time"] else {}))
                       for p in parents if p["id"] in recent_ids or (p["end_time"] or times[-1]) >= cutoff]
            parents = [p for p in parents if market.hour_prices.index[0] <= p["start_time"] <= times[-1]
                       and (not p["end_time"] or p["start_time"] < p["end_time"] <= times[-1])]
        elif level == "1D":
            parents = [p for p in parents if (p["end_time"] or times[-1]) >= cutoff]
        validate = (lambda market, count, overlap: violation(market, count, overlap, level)) if hourly else violation
        row["parent_skeleton"] = skeleton_for(times, parents, row["bars"][-1])
        finished = [p for p in parents if p["end_time"]]
        if finished:
            atr = wilder_atr(market.frames[level])
            row["sub_waves"] = [historical_group(market, level, p, times, atr, factors[level], gap, overlap, validate)
                                for p in finished]
        source = next((p for p in parents if p["state"] == "active"), None)
        if counts.get(level) and (not row["parent"] or source):
            row["sub_waves"].append(live_group(market, level, row, counts[level], times, source, overlap, validate))
        row["segments"] = [w for group in row["sub_waves"] for w in group["segments"]]
        states = Counter(group["status"] for group in row["sub_waves"])
        recent = [w for w in row["segments"] if w["end_time"] and w["end_time"] >= cutoff]
        first = min((w["start_time"] for w in recent), default=max(cutoff, times[0]))
        # Keep the latest large-degree origin in view, while trimming older legacy slices.
        recent_origin = (latest - pd.DateOffset(years=4, months=4)).date().isoformat()
        active_origin = source["start_time"] if source else None
        if level in ("1M", "1W") and active_origin and recent_origin <= active_origin < cutoff:
            first = min(first, active_origin)
        display_from = max(first, recent_origin if level != "1D" else cutoff)
        if hourly:
            display_from = min(cutoff, parents[0]["start_time"]) if parents else cutoff
        row["coverage"] = {"counted": sum(w["state"] == "counted" for w in recent),
                           "technical": sum(w["state"] == "technical" for w in recent),
                           "groups": dict(states), "display_from": point_for(times, display_from, 0)["time"]}
        previous = row
