"""Six degrees of wave analysis, from larger intervals to smaller ones."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from math import expm1

from .bars import DAILY_LEVELS, HOURLY_LEVELS, LEVELS, LEVEL_LABELS, MarketBars, level_name
from .data import History
from .pivots import Pivot, detect, wilder_atr
from .prices import format_price
from .rules import IMPULSE, CORRECTION, Boundary, active_boundary, read_count, root_candidates, child_candidates
from .fibonacci import level_ruler
from .gravity import gravity_book
from .scenarios import break_recovery, describe_scenarios, projections, transition_message, waiting
from .subdivision import nested_layers

PRESETS = {
    "fine": ({"3M": 1.2, "1M": 1.3, "1W": 1.4, "1D": 1.5, "4H": 1.5, "1H": 1.6}, 1),
    "standard": ({"3M": 1.4, "1M": 1.5, "1W": 1.6, "1D": 1.8, "4H": 1.8, "1H": 2.0}, 2),
    "macro": ({"3M": 1.8, "1M": 2.0, "1W": 2.2, "1D": 2.5, "4H": 2.2, "1H": 2.5}, 2),
}
DEFAULT_FACTORS = PRESETS["standard"][0]
KNOWN_ETF = {"SPY", "QQQ", "SOXX"}
ROOT_REQUIREMENTS = {
    "3M": (20, 6, "1M", "季线样本不足"),
    "1M": (18, 4, "1W", "上市时间较短，月线暂不参考"),
    "1W": (18, 4, "1D", "上市时间较短，周线暂不参考"),
}
SPOT_ROOT_REQUIREMENTS = {
    **ROOT_REQUIREMENTS,
    "1D": (20, 2, "4H", "日线的收盘或拐点还不够"),
    "4H": (20, 2, "1H", "4 小时的收盘或拐点还不够"),
}


def display_time(times: list[str], date: str) -> str:
    return times[min(bisect_left(times, date), len(times)-1)]


def crossed(market: MarketBars, bounds: list[Boundary], closed_only: bool = False, level="1D") -> dict | None:
    first = None
    for bound in bounds:
        subset = market.price_slice(level, bound.effective_from, closed_only=closed_only)
        if level in HOURLY_LEVELS and len(bound.effective_from) == 10:
            # Retain earlier daily breaches outside the rolling hourly archive.
            first_hour_day = market.intraday_prices(level).index[0][:10]
            historic = market.price_slice("1D", bound.effective_from, closed_only=True)
            prior = historic[historic.index < first_hour_day]
            breach = prior[prior.low.lt(bound.price) if bound.breach == "below" else prior.high.gt(bound.price)]
            if not breach.empty:
                item = dict(asdict(bound), date=breach.index[0].date().isoformat())
                if first is None or item["date"] < first["date"]:
                    first = item
                continue
        for dt, _, high, low, _, _ in subset.itertuples():
            if bound.breached(low, high):
                item = dict(asdict(bound), date=dt if isinstance(dt, str) else dt.date().isoformat())
                if first is None or item["date"] < first["date"]:
                    first = item
                break
    return first


def completed_legs_violation(market: MarketBars, count, overlap: float, level="1D") -> str | None:
    if count.labels != IMPULSE:
        return None
    # Skipping a minor swing cannot hide a breach of the relevant wave boundaries.
    for i in range(1, count.done + 1):
        start, end = count.points[i - 1:i + 1]
        segment = market.price_slice(level, start.time, end.time, closed_only=level in HOURLY_LEVELS)
        if segment.empty:
            continue
        prefix = replace(count, points=count.points[:i])
        low, high = float(segment.low.min()), float(segment.high.max())
        for rule in bounds_for(prefix, "validation", overlap):
            if not rule.breached(low, high):
                continue
            number = {2: 1, 4: 3}.get(i)
            if i == 5 and "长度上限" in rule.reason:
                number = 2
            title = f"铁律 {number}" if number else "推动浪起点失效"
            return f"{title}：第 {i} 浪期间穿越了结构边界（{rule.reason}）。"
    return None


def bounds_for(count, level: str, overlap: float) -> list[Boundary]:
    main = active_boundary(count, level, overlap)
    bounds = [main]
    if "长度上限" in main.reason:
        origin = count.points[-1]
        bounds.append(Boundary(origin.price, "below" if count.direction > 0 else "above",
                               level, "5 浪起点", origin.time))
    return bounds


def _focus(bars, date: str | None) -> str | None:
    return display_time([b.time for b in bars], date) if date and bars else None


def _unfinished_break(market, levels, top, factors, gap):
    root = levels[top]
    if root["breach"] and root["bars"][-1]["is_forming"]:
        return top, root["breach"], "旧结构"
    quarters = market.frames["3M"]
    if (market.calendar.name != "XSHG" or top != "1M" or not root["active"]
            or not quarters or not quarters[-1].is_forming):
        return None
    # If the quarter lacks enough relative-ATR turns to assign a count, keep a
    # watch on the last confirmed weekly level before the larger monthly turn.
    turn = root["active"]
    if turn["direction"] >= 0 or len(quarters) < 2:
        return None
    weekly = detect(market.frames["1W"], factors["1W"], gap).pivots
    prior = next((p for p in reversed(weekly) if p.kind == -1
                  and p.time < turn["anchor_start_time"] and p.confirmed_at <= turn["available_since"]), None)
    if prior is None or market.frames["1D"][-1].close >= prior.price:
        return None
    edge = Boundary(prior.price, "below", "1W", "上一段上涨之前的确认低点",
                    max(turn["available_since"], quarters[-2].period_end))
    breach = crossed(market, [edge])
    return ("3M", breach, "上一段走势的周线防守位") if breach else None


def analyze(history: History, now: datetime, factors: dict[str, float] | None = None,
            gap: int = 2, allow_etf_overlap: bool = False, gravity=None) -> dict:
    intraday = history.hourly_enabled or history.hourly is not None
    hours = history.hourly if intraday else None
    market = MarketBars(history.daily, history.observed_at, now, hours, calendar_name=history.calendar)
    spot_hours = market.always_open and intraday
    root_requirements = SPOT_ROOT_REQUIREMENTS if spot_hours else ROOT_REQUIREMENTS
    factors = {**DEFAULT_FACTORS, **(factors or {})}
    etf = history.asset_type == "ETF" or (history.asset_type == "UNKNOWN" and history.symbol in KNOWN_ETF)
    overlap = .03 if etf and allow_etf_overlap else 0
    top = "3M"
    levels = {}
    live_counts = {}
    parent = None
    for level in LEVELS if intraday else DAILY_LEVELS:
        bars = market.frames[level]
        hourly = level in HOURLY_LEVELS
        times = [b.time for b in bars]
        closed = sum(not b.is_forming for b in bars)
        atr = wilder_atr(bars)
        atr_pct = next((expm1(atr[b.period_end]) for b in reversed(bars)
                        if not b.is_forming and b.period_end in atr), None)
        atr_price = (next(b.close for b in reversed(bars) if not b.is_forming) * atr_pct
                     if atr_pct is not None else None)
        upstream = None
        inherited = []
        if parent and parent["active"]:
            pa = parent["active"]
            upstream = {k: pa[k] for k in ("level", "anchor_start_time", "anchor_start_price",
                                           "direction", "expected_structure", "available_since")}
            upstream.update(chart_time=_focus(bars, pa["anchor_start_time"]),
                            parent_invalidation=pa["invalidation"])
            inherited = [Boundary(**fields) for fields in parent["constraints"]]
            if hourly:
                anchor = market.hour_anchor(pa["anchor_start_time"], pa["anchor_start_price"], -pa["direction"])
                upstream.update(child_anchor_time=anchor, chart_time=_focus(bars, anchor),
                                available_since=market.session_close(pa["available_since"]))
        future_dates = market.future_dates(level, bars[-1]) if bars else []
        row = dict(level=level, label=LEVEL_LABELS[level], status="insufficient", message="",
                   closed_bars=closed, bars=[{k: getattr(b, k) for k in
                                             ("time", "period_end", "open", "high", "low", "close",
                                              "volume", "is_forming")} for b in bars],
                   pivot_count=0, pivots=[], confirmed_path=[], pending_path=[], wave_marks=[],
                   structure=None, active=None, parent=upstream, constraints=[], breach=None,
                   scenarios=waiting("等待可验证的活跃浪。"), future_dates=future_dates,
                   focus_time=upstream["chart_time"] if upstream else None, atr14=atr_price,
                   atr14_pct=atr_pct * 100 if atr_pct is not None else None, transition=None)
        levels[level] = row
        if hourly and market.extended:
            for payload, bar in zip(row["bars"], bars):
                payload["source"] = bar.source
        detection = None
        if spot_hours and parent is None and level == "4H" and hours is None:
            # The daily-only response can indicate that the hour histories are needed.
            # It cannot decide between a 4H and 1H root before they are loaded.
            row["message"] = history.hourly_warning or "小时行情待加载。"
            continue
        if parent is None and level in root_requirements:
            minimum_bars, minimum_pivots, next_level, reason = root_requirements[level]
            detection = detect(bars, factors[level], gap, atr_by_period=atr)
            pivots = len(detection.pivots)
            if closed < minimum_bars or pivots < minimum_pivots:
                top = next_level
                next_name = level_name(next_level)
                message = f"{reason}（{closed} 根已收盘、{pivots} 个确认拐点），以{next_name}为最高级。"
                row.update(skipped=True, message=message, pivot_count=pivots,
                           scenarios=waiting(message, f"先从{next_name}开始看。"))
                continue
        if level == "1D" and closed < 20 and not spot_hours:
            message = "上市不足 20 个交易日，暂不数浪。"
            row.update(message=message, scenarios=waiting(message, "等日线收满 20 根再看。"))
            parent = row
            continue
        if spot_hours and parent is None and level == "1H" and closed < 20:
            message = "1 小时收盘柱还不足 20 根，暂时先看 K 线。"
            row.update(message=message, scenarios=waiting(message))
            continue
        if not bars:
            row["message"] = (history.hourly_warning or "小时行情还不够，请尝试刷新。") if hourly else "可用行情不足。"
            parent = row
            continue

        if upstream:
            anchor_time = upstream.get("child_anchor_time", upstream["anchor_start_time"])
            if hourly and not market.intraday_prices(level).index[0][:10] <= anchor_time <= times[-1]:
                row["message"] = "大一级起点在当前小时行情范围外，先等行情补齐或大一级换浪。"
                row["status"] = "blocked"
                parent = row
                continue
            seed = Pivot(anchor_time, upstream["anchor_start_price"],
                         -upstream["direction"], upstream["available_since"], upstream["chart_time"])
            sub_bars = market.sample_after(level, seed.time)
            detection = detect(sub_bars, factors[level], gap, seed, atr)
            direction = upstream["direction"]
            labels = tuple(upstream["expected_structure"])
            count = read_count(detection.pivots, direction, labels, overlap)
            last_pivot = detection.pivots[-1]
            historical_violation = completed_legs_violation(market, count, overlap, level)
            if historical_violation:
                count = replace(count, violation=historical_violation)
            if count.points[-1] != last_pivot or count.violation:
                for option in child_candidates(detection.pivots, direction, labels, overlap):
                    if option.points[-1] != last_pivot or completed_legs_violation(market, option, overlap, level):
                        continue
                    if option.done == len(labels) or not crossed(
                            market, bounds_for(option, level, overlap), closed_only=True, level=level):
                        count = option
                        break
        else:
            if detection is None:
                detection = detect(bars, factors[level], gap, atr_by_period=atr)
            options = root_candidates(detection.pivots, overlap,
                                      lambda candidate: not completed_legs_violation(market, candidate, overlap, level))
            count = next((c for c in options if not crossed(market, bounds_for(c, level, overlap),
                                                           closed_only=True, level=level)), options[0] if options else None)

        pivots = detection.pivots
        row["pivot_count"] = len(pivots) - bool(upstream)
        if parent and parent["active"] is None:
            parent_name = level_name(parent["level"])
            phrase = f"先等{parent_name}找出这段走势的起点。"
            row.update(status="blocked", message=phrase, scenarios=waiting(phrase))
            parent = row
            continue
        if count is None:
            row["message"] = "还没出现幅度足够大的反转，先等收盘确认。"
            parent = row
            continue

        def chart_point(pivot):
            return {"time": display_time(times, pivot.time), "value": pivot.price}

        def availability(pivot):
            return max(pivot.confirmed_at, upstream["available_since"]) if upstream else pivot.confirmed_at

        row["pivots"] = [dict(asdict(p), available_since=availability(p)) for p in pivots]
        path = [dict(chart_point(p), date=p.time) for p in pivots]
        sizes = Counter(p["time"] for p in path)
        order = Counter()
        for point in path:
            t = point["time"]
            order[t] += 1
            point.update(same_bar_order=order[t], same_bar_count=sizes[t])
        row["confirmed_path"] = path
        points_by_date = {point["date"]: point for point in path}
        pending = detection.pending
        if pending and pivots and pending.time > pivots[-1].time:
            row["pending_path"] = [path[-1], dict(chart_point(pending), date=pending.time)]
        row["structure"] = list(count.labels)
        live_counts[level] = count
        row["wave_marks"] = [dict(points_by_date[p.time], label=label, kind=p.kind,
                                  available_since=availability(p))
                             for label, p in zip(count.labels, count.points[1:])]
        row["focus_time"] = row["focus_time"] or chart_point(count.points[0])["time"]

        phase = "subdivision"
        if count.done == len(count.labels) and not count.violation:
            row["completed_structure"] = list(count.labels)
            if count.points[-1] != pivots[-1]:
                row.update(status="complete", message="这一波小浪已经走完，暂时还看不出下一波怎么走。",
                           scenarios=waiting("先等大一级走出新方向，或等这里出现新的转折。"))
                parent = row
                continue
            phase = "after_subdivision"
            following = CORRECTION if count.labels == IMPULSE else IMPULSE
            count = read_count(count.points[-1:], -count.direction, following, overlap)

        if count.done == len(count.labels):
            # Preserve the reasons and known anchor, but do not publish a live invalid count.
            row.update(status="conflict", message=count.violation, scenarios=waiting(count.violation))
            parent = row
            continue

        active_label = count.labels[count.done]
        direction = count.direction * (-1 if count.done % 2 else 1)
        origin = count.points[-1]
        local_bounds = bounds_for(count, level, overlap)
        local_bound = local_bounds[0]
        bounds = [*inherited, *local_bounds]

        active = dict(level=level, label=active_label, direction=direction, phase=phase,
                      expected_structure=list(IMPULSE if active_label in ("1", "3", "5", "C")
                                              else CORRECTION),
                      anchor_start_time=origin.time, anchor_start_price=origin.price,
                      chart_time=chart_point(origin)["time"], available_since=availability(origin),
                      invalidation=asdict(local_bound))
        transition = None
        if phase == "after_subdivision" and upstream:
            transition = transition_message(direction, local_bound, upstream)
        break_info = crossed(market, bounds, level=level)
        status, message = "active", "这段还在走，等收盘后确认下一次转折。"
        ancestor_conflict = (f"{level_name(parent['level'])}得重新数，这里先保留起点方便对照。"
                             if upstream and parent["status"] == "conflict" else None)
        structural_issue = ancestor_conflict or count.violation
        if structural_issue:
            status, message = "conflict", structural_issue
        elif break_info:
            edge = "跌破" if break_info["breach"] == "below" else "突破"
            status, message = ("invalidated", f"{break_info['date']} 已{edge}{level_name(break_info['level'])}"
                               f"防守价 {format_price(break_info['price'])}，这段走势要重看。")
        elif count.done == 0:
            status = "provisional"
            message = transition or "目前先看这个起点，等下一次转折来确认。"
        if transition and status != "provisional":
            message += transition
        # Measure only observed sessions after the anchor. Its opposite intraday extreme
        # may have happened before the anchor and therefore does not count as progress.
        since_origin = market.price_slice(level, origin.time)
        extreme = (float(since_origin.high.max() if direction > 0 else since_origin.low.min())
                   if not since_origin.empty else bars[-1].close)
        row.update(status=status, message=message, transition=transition, active=active, constraints=list(map(asdict, bounds)),
                   breach=break_info, scenarios=projections(bars[-1].time, bars[-1].close, future_dates,
                                    count, active, bounds, row["atr14"], upstream, break_info, structural_issue,
                                    observed_extreme=extreme, pivots=pivots, transition=transition))
        parent = row

    nested_layers(market, levels, live_counts, factors, gap, overlap, completed_legs_violation)
    recovery = _unfinished_break(market, levels, top, factors, gap)
    parts = []
    larger = None
    for level, row in levels.items():
        ruler = level_ruler(market, row, larger, live_counts.get(level))
        row["fibonacci"] = ruler
        describe_scenarios(row, ruler, larger)
        if recovery and row["bars"]:
            degree, breach, reference = recovery
            label = "本季" if degree == "3M" else "本周期" if level == degree else level_name(degree)
            cross = "跌破" if breach["breach"] == "below" else "突破"
            turn = "低点" if breach["breach"] == "below" else "高点"
            dates = market.defense_dates(level, market.frames[level][-1], row["future_dates"])
            dates_note = "右侧超出已公布交易日历的日期仅供画图参考。" if dates != row["future_dates"] else ""
            latest = row["bars"][-1]["close"]
            reclaimed = latest > breach["price"] if breach["breach"] == "below" else latest < breach["price"]
            tracking = "现价已回到防守线另一侧，红线暂作参考。" if reclaimed else "先跟踪红色防守路径。"
            row.update(future_dates=dates, recovery=breach,
                       message=f"{label}尚未收盘，{reference}已{cross} {format_price(breach['price'])}。"
                               f"{tracking}等{label}收盘或确认新{turn}后重数。{dates_note}")
            row["scenarios"] = break_recovery(row, breach, ruler)
        larger = row
        if not row["active"]:
            continue
        tag = row["active"]["label"]
        label = {"3M": f"季[{tag}]", "1M": f"月({tag})",
                 "1W": f"周{tag}", "1D": f"日{tag.lower()}",
                 "4H": f"4时{tag.lower()}", "1H": f"1时{tag.lower()}"}[level]
        parts.append(label + ({"conflict": "×", "invalidated": "×", "provisional": "?"}.get(row["status"], "")))
    last = market.frames["1D"][-1]
    matrices = gravity_book(market, {level: (bars[-1].close, bars[-1].time) if bars else (None, None)
                                     for level, bars in market.frames.items()}, gravity) if gravity is not None else None
    return dict(symbol=history.symbol, source=history.source, cached=history.cached, timezone=str(market.tz),
                observed_at=history.observed_at.isoformat(), latest_date=last.time, latest_close=last.close,
                latest_is_forming=last.is_forming, earliest_date=market.frames["1D"][0].time,
                highest_level=top, chain=" → ".join(parts), levels=levels, warning=history.warning, gravity=matrices,
                omitted_periods=sum(level in DAILY_LEVELS for level, _ in market.omitted_periods),
                asset_type=history.asset_type,
                etf_overlap_used=bool(overlap), factors=factors, min_gap=gap,
                hourly_observed_at=hours.observed_at.isoformat() if hours else None,
                hourly_cached=hours.cached if hours else False,
                hourly_warning=history.hourly_warning if intraday else None,
                hourly_coverage=market.hourly_coverage,
                hourly_omitted_periods=sum(level == "4H" for level, _ in market.omitted_periods))
