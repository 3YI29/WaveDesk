"""Conditional Fibonacci projections. Future dates come from the exchange calendar."""
from dataclasses import asdict
from math import exp, isfinite, log1p

from .rules import Boundary, CORRECTION, IMPULSE
from .bars import level_name
from .fibonacci import price_text
from .prices import format_price

NAMES = ("正常顺势走（主看）", "走强加速 / 横盘磨人", "破位走坏（认错重看）")
EXTENSIONS = (.618, 1.0, 1.618, 2.0, 2.618, 3.618, 4.236, 5.236, 6.854)


def waiting(reason: str, impact: str = "等大一级走势更清楚，再往下看。") -> list[dict]:
    return [{"id": i, "name": name, "visible": False, "trigger": reason,
             "targets": None, "invalidation": None, "parent_impact": impact, "points": []}
            for i, name in enumerate(NAMES, 1)]


def transition_message(direction, bound, parent):
    below = bound.breach == "below"
    edge = "跌破" if below else "突破"
    motion = "反弹" if direction > 0 else "回调"
    trend = "上涨" if parent["direction"] > 0 else "下跌"
    hold = "守住" if below else "反弹不过"
    return (f"这一波小浪暂时走完了，先当反向{motion}看。{hold} {format_price(bound.price)}，这段{motion}还能继续。"
            f"一旦{edge}，就回到{level_name(parent['level'])}原来的{trend}节奏。")


def reference_amplitude(count, direction, atr, progress, price, pivots):
    points = count.points
    if len(points) == 1:
        return max(progress, 2 * (atr or 0), price * .002), "anchor_progress_or_two_atr"
    if count.labels == IMPULSE and direction == count.direction and count.done >= 1:
        i = count.done if count.done % 2 else count.done - 1
        return abs(points[i].price - points[i - 1].price), "completed_impulse"
    prior = [p for p in pivots if p.time <= points[-1].time]
    swing = prior[-2:] if len(prior) >= 2 else points[-2:]
    return abs(swing[1].price - swing[0].price), "confirmed_swing"


def next_extensions(progress: float, amplitude: float, initial_ratio: float) -> list[float]:
    multiples = [r for r in EXTENSIONS if r >= initial_ratio and r * amplitude > progress]
    tier = EXTENSIONS[-1]
    while len(multiples) < 3:
        tier *= 1.618033988749895
        if tier * amplitude > progress:
            multiples.append(tier)
    return multiples[:3]


def projections(last_time: str, price: float, dates: list[str], count, active: dict,
                bounds: list[Boundary], atr: float | None, parent: dict | None,
                break_info: dict | None, conflict: str | None, *, observed_extreme=None,
                pivots=(), transition: str | None = None) -> list[dict]:
    result = waiting(conflict or "等收盘后出现新的转折点再看。")
    if transition:
        for item in result:
            item["parent_impact"] = transition
    if not bounds or len(dates) < 11:
        return result

    d = active["direction"]
    points = count.points
    base = points[-1].price
    progress = max(0, d * (price - base), d * ((observed_extreme if observed_extreme is not None else price) - base))
    extreme = base + d * progress
    amplitude, reference = reference_amplitude(count, d, atr, progress, price, pivots)
    amplitude = max(amplitude, price * .002)
    low = max((b.price for b in bounds if b.breach == "below"), default=0)
    high = min((b.price for b in bounds if b.breach == "above"), default=float("inf"))
    directional = [b for b in bounds if b.breach == ("below" if d > 0 else "above")]
    ordinary = min(directional, key=lambda b: abs(price - b.price), default=bounds[0])
    primary = (next((b for b in bounds if b.level == break_info["level"]
                     and b.price == break_info["price"]), ordinary) if break_info else ordinary)
    parent_level = parent["level"] if parent else None
    impact = (f"大一级{level_name(parent_level)}先按原来的走势看。等当前周期收盘确认下一处转折。"
              if parent else "这个大周期先按原来的走势看，等收盘确认下一处转折。")

    def clip(value: float) -> float:
        return min(high, max(low, value))

    def trace(values: list[tuple[int, float]]) -> list[dict]:
        return [{"time": last_time, "value": price}] + [
            {"time": dates[(1, 3, 6, 8, 10)[i]], "value": value} for i, value in values]

    def publish(index, route, target_a, target_b, path, boundary, impact):
        item = result[index]
        if min(target_a, target_b, *(v for _, v in path)) <= 0:
            item["trigger"] = "眼下的涨跌幅还推不出合适的目标价，先等一等。"
            return
        item.update(visible=True, route=route, targets=sorted((target_a, target_b)),
                    invalidation=asdict(boundary),
                    parent_impact=f"{transition} {impact}" if transition else impact,
                    points=trace(path))

    if not break_info and not conflict and low <= price <= high and low < high:
        corrective = active["label"] in ("2", "4", "B")
        if corrective:
            # The active direction is the pullback; the following leg points the other way.
            retr_a, retr_b = (clip(points[-1].price + d * amplitude * r) for r in (.382, .5))
            alt = clip(points[-1].price + d * amplitude * .618)
            standard = clip((retr_a + retr_b) / 2)
            resumed = clip(standard - d * amplitude)
            alt_resumed = clip(alt - d * amplitude * .618)
            publish(0, "pullback",
                    retr_a, retr_b, [(1, standard), (4, resumed)], primary, impact)
            publish(1, "deep_pullback",
                    clip(alt - d * amplitude * .118), alt,
                    [(1, standard), (2, alt), (4, alt_resumed)], primary, impact)
        else:
            ratios = next_extensions(progress, amplitude, .618 if count.labels == CORRECTION else 1.0)
            raw_near, raw_far, raw_alt = [base + d * amplitude * ratio for ratio in ratios]
            near, far, alt_far = map(clip, (raw_near, raw_far, raw_alt))
            retest = clip(price - d * amplitude * .382)
            diagnostics = dict(reference_amplitude=amplitude, reference_source=reference, observed_extreme=extreme)
            result[0].update(**diagnostics, fib_multipliers=ratios[:2],
                             target_clipped=(near, far) != (raw_near, raw_far))
            result[1].update(**diagnostics)
            if min(near, far) > 0 and d * (near - extreme) > 0 and d * (far - near) > 0:
                publish(0, "follow",
                        near, far, [(0, retest), (2, far)], primary, impact)
            else:
                result[0]["trigger"] = "高低点和防守线之间暂时留不出新的目标区，先等下一处转折。"
            if result[0]["visible"] and alt_far > 0 and d * (alt_far - far) > 0:
                result[1].update(fib_multipliers=ratios[1:], target_clipped=(far, alt_far) != (raw_far, raw_alt))
                publish(1, "extend",
                        far, alt_far,
                        [(0, clip(price - d * amplitude * .15)), (2, clip(price + d * amplitude * .25)), (4, alt_far)],
                        primary, impact)
            elif d * (retest-price) < 0:
                shallow = clip(price - d * amplitude * .236)
                if f"{format_price(retest)}" == f"{format_price(shallow)}":
                    shallow = price
                    compact = price + (retest - price) * .618
                    if f"{format_price(compact)}" != f"{format_price(price)}":
                        retest = compact
                if f"{format_price(retest)}" != f"{format_price(shallow)}":
                    publish(1, "range",
                            retest, shallow, [(0, retest), (2, shallow), (4, retest)], primary, impact)
                else:
                    result[1]["trigger"] = "现价太贴近防守线，暂时看不出可用的横盘区间。"
    else:
        for item in result[:2]:
            item["trigger"] = conflict or "防守线已经被穿过，先放下原来的看法，等下一处转折。"

    side = -1 if primary.breach == "below" else 1
    base = min(primary.price, price) if side < 0 else max(primary.price, price)
    # The failure branch measures from the broken boundary, so use the recent local
    # swing/ATR scale rather than the intact impulse's extension scale.
    last_leg = abs(points[-1].price - points[-2].price) if len(points) >= 2 else 0
    defense_scale = max(last_leg, atr or 0, price * .002)
    defense = [max(price * .001, base + side * defense_scale * r) for r in (.5, 1.0)]
    reversal = Boundary(primary.price, "above" if side < 0 else "below",
                        primary.level, "价格穿回原来的防守线时，先停下红线方案", last_time)
    if all(isfinite(v) for v in defense):
        publish(2, "break", *defense,
                [(0, primary.price), (2, defense[0]), (4, defense[1])],
                reversal, impact)
    return result


def directional_levels(ruler, price, direction, *, limit=None):
    if not ruler:
        return []
    return sorted((line for line in ruler["levels"] if line["price"] > 0
                   and direction * (line["price"] - price) > 0
                   and (limit is None or direction * (line["price"] - limit) <= 0)),
                  key=lambda line: direction * line["price"])


def zone(prices):
    return f"{format_price(prices[0])}–{format_price(prices[-1])}"


def target_guidance(ruler, price, targets, direction):
    low, high = targets
    if price <= low and price < high:
        direction = 1
    elif price >= high and price > low:
        direction = -1
    far = high if direction > 0 else low
    checkpoints = directional_levels(ruler, price, direction, limit=far)[:2]
    side, kind, move = ("上方", "压力", "走强") if direction > 0 else ("下方", "支撑", "走弱")
    ahead = ""
    if checkpoints:
        levels = " 和 ".join(price_text(line) for line in checkpoints)
        ahead = f"{side}先看 {levels}的{kind}，"
    beyond = directional_levels(ruler, far, direction)
    tail = f"若继续{move}，再留意 {price_text(beyond[0])}。" if beyond else ""
    return f"{ahead}目标 {zone(targets)}。{tail}"


def break_recovery(row, breach, ruler):
    """Keep a known broken line visible while the larger structure is unresolved."""
    scenarios = waiting("大周期走法待确认，先跟踪红色防守路径。")
    last = row["bars"][-1]
    price, border = last["close"], breach["price"]
    side = -1 if breach["breach"] == "below" else 1
    base = min(border, price) if side < 0 else max(border, price)
    log_step = log1p((row["atr14_pct"] or 2.0) / 100)
    near, far = (base * exp(side * log_step * ratio) for ratio in (.618, 1.618))
    targets = sorted([near, far])
    reclaim = "重新站回" if side < 0 else "重新跌回"
    cross = "跌破" if side < 0 else "突破"
    start = (f"已{cross} {format_price(border)}。" if side * (price - border) >= 0
             else f"现价已收回 {format_price(border)}，再次{cross}时才看这条红线。")
    dates = row["future_dates"]
    points = [{"time": last["time"], "value": price}]
    if dates:
        if len(dates) >= 3:
            points.append({"time": dates[0], "value": (base + price) / 2})
        if len(dates) >= 2:
            points.append({"time": dates[(len(dates) - 1) // 2], "value": near})
        points.append({"time": dates[-1], "value": far})
    release = Boundary(border, "above" if side < 0 else "below", breach["level"],
                       f"{reclaim}防守价，停止沿用红线", last["time"])
    scenarios[2].update(visible=True, route="break_recovery", targets=targets, points=points,
                        invalidation=asdict(release),
                        trigger=f"{start}{target_guidance(ruler, price, targets, side)}{reclaim} {format_price(border)} 就收起红线。",
                        parent_impact="等大周期收盘或确认新的转折后，再用新的高低点重数。")
    return scenarios


def describe_scenarios(row, ruler, parent):
    active = row["active"]
    if not active:
        return
    d = active["direction"]
    price = row["bars"][-1]["close"]
    orders = row["scenarios"]
    parent_bound = parent["active"]["invalidation"] if parent and parent["active"] else None
    parent_name = level_name(parent["level"]) if parent_bound else ""
    up = d > 0
    same_move = "往上走" if up else "往下探"

    for item in orders:
        if not item["visible"]:
            continue
        route = item["route"]
        targets = item["targets"]
        bound = item["invalidation"]
        border = bound["price"]
        hold = f"守住 {format_price(border)}" if bound["breach"] == "below" else f"价格还没突破 {format_price(border)}"
        if route == "follow":
            pause = "小回踩稳住" if up else "短线反弹走弱"
            guide = target_guidance(ruler, price, targets, d)
            item["trigger"] = f"只要{hold}，{pause}后就还有机会{same_move}。{guide}"
        elif route in ("pullback", "deep_pullback"):
            retest = "回踩" if not up else "反弹"
            guide = target_guidance(ruler, price, targets, d)
            if route == "pullback":
                restart = item["points"][-1]["value"]
                item["trigger"] = (f"只要{hold}，先观察这次{retest}。{guide}"
                                   f"如果在目标区转头，再看能不能回到 {format_price(restart)}。")
            else:
                item["trigger"] = f"如果{retest}走得更深，{guide}在目标区反复拉锯，整理时间就会拉长。"
        elif route == "extend":
            guide = target_guidance(ruler, price, targets, d)
            item["trigger"] = f"如果价格加快{same_move}，{guide}要是反复走不动，就多看几根 K 线再定。"
        elif route == "range":
            guide = target_guidance(ruler, price, targets, -d)
            item["trigger"] = f"如果走不动，先按横盘看。{guide}等价格走出区间再定方向。"
        else:
            breaks_down = bound["breach"] == "above"
            side = -1 if breaks_down else 1
            cross = "跌破" if breaks_down else "突破"
            breach = row["breach"]
            opener = f"{breach['date']} 已{cross}" if breach else f"一旦{cross}"
            guide = target_guidance(ruler, price, targets, side)
            item["trigger"] = f"{opener} {format_price(border)}，前两种看法先放下。{guide}"
            if parent_bound:
                crossing = "跌破" if parent_bound["breach"] == "below" else "突破"
                bigger_price = parent_bound["price"]
                together = crossing == cross and side * (border - bigger_price) >= 0
                if together:
                    impact = f"这个走法也穿过了{parent_name}的防守价 {format_price(bigger_price)}，两个周期一起重看。"
                else:
                    impact = (f"先重看当前周期。{parent_name}还按原来的节奏看，等价格{crossing}它自己的防守价 "
                              f"{format_price(bigger_price)}，再把{parent_name}一起重看。")
            else:
                impact = "这是当前最大周期的防守线。破了就从上一个确认的高低点重新数，小周期跟着重排。"
            transition = row.get("transition")
            item["parent_impact"] = f"{transition} {impact}" if transition else impact
