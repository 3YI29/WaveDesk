"""Session-aware resampling with daily provenance for each extreme."""
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

import exchange_calendars as xc
import pandas as pd

DAILY_LEVELS = ("3M", "1M", "1W", "1D")
HOURLY_LEVELS = ("4H", "1H")
LEVELS = DAILY_LEVELS + HOURLY_LEVELS
FREQUENCIES = {"3M": "QE", "1M": "ME", "1W": "W-FRI"}
LEVEL_LABELS = {"3M": "季", "1M": "月", "1W": "周", "1D": "日", "4H": "4 小时", "1H": "1 小时"}
NY = "America/New_York"
HOURS_23_START = pd.Timestamp("2026-12-06")


def futures_hour(local, *, include_maintenance=False) -> bool:
    day, hour = local.weekday(), local.hour
    if day == 5 or (day == 6 and hour < 18) or (day == 4 and hour >= 17):
        return False
    return include_maintenance or hour != 17


def is_night_hour(local):
    """NYSE Arca/Nasdaq skip the 20:00–21:00 ET maintenance hour after launch."""
    day = local.tz_localize(None).normalize() if local.tzinfo else local.normalize()
    return local.hour < 4 or local.hour >= (21 if day >= HOURS_23_START else 20)


def level_name(level: str) -> str:
    return LEVEL_LABELS[level] + ("" if level in HOURLY_LEVELS else "线")


def utc_label(stamp: pd.Timestamp) -> str:
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def session_slots(opening, closing, break_start=pd.NaT, break_end=pd.NaT):
    parts = [(opening, closing)] if pd.isna(break_start) else [(opening, break_start), (break_end, closing)]
    return [(start, min(start + pd.Timedelta(hours=1), end))
            for begin, end in parts for start in pd.date_range(begin, end, freq="h", inclusive="left")]


@dataclass(frozen=True)
class Bar:
    time: str
    period_end: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    high_on: str
    low_on: str
    is_forming: bool
    source: str | None = None
    confirmed_on: str | None = None


@lru_cache(maxsize=8)
def calendar(first_year: int, last_year: int, name="XNYS"):
    start, end = pd.Timestamp(f"{first_year}-01-01"), pd.Timestamp(f"{last_year}-12-31")
    if name == "XSHG":
        # Mainland holidays are published in advance for a finite range.
        # Keep that verified schedule rather than requesting fictional dates.
        stock_calendar = xc.get_calendar(name)
        start = max(start, stock_calendar.bound_min())
        end = min(end, stock_calendar.bound_max())
    return xc.get_calendar(name, start=start, end=end)


class MarketBars:
    def __init__(self, daily: pd.DataFrame, observed_at: datetime, as_of: datetime, hourly=None, *, calendar_name="XNYS"):
        self.as_of = pd.Timestamp(as_of).tz_convert("UTC")
        self.observed = min(self.as_of, pd.Timestamp(observed_at).tz_convert("UTC"))
        self.calendar = calendar(daily.index[0].year - 1, self.as_of.year + 4, calendar_name)
        self.tz = self.calendar.tz
        self.always_open = self.calendar.name == "24/7"
        self.frequencies = {**FREQUENCIES, "12M": "YE"}
        if self.always_open:
            self.frequencies["1W"] = "W-SUN"
        today = self.as_of.tz_convert(self.tz).date()
        data = daily.loc[:pd.Timestamp(today)]
        if self.as_of < pd.Timestamp(observed_at) and not data.empty:
            # A later complete daily row cannot stand in for a historical intraday snapshot.
            asof_sessions = self.calendar.schedule["close"]
            data = data[data.index.isin(asof_sessions.index[asof_sessions.le(self.as_of)])]
        self.daily = data[data.index.isin(self.calendar.sessions)]
        self.omitted_periods: set[tuple[str, str]] = set()
        self.sessions = self.calendar.schedule["close"]
        self.period_ends = {level: self.sessions.index.to_series().resample(frequency).last()
                            for level, frequency in self.frequencies.items()}
        if self.daily.empty:
            raise ValueError("所选交易日历下没有可用日线。")
        self.final_closed_session = self.sessions.index[self.sessions.le(self.observed)][-1]
        self.frames = {level: self.sample(level) for level in DAILY_LEVELS}
        self._hour_groups = []
        self._hourly = []
        self._native_four = {}
        self.extended = bool(hourly and hourly.extended)
        self.hourly_observed = min(self.as_of, pd.Timestamp(hourly.observed_at)) if hourly else None
        self.hourly_coverage = None
        if hourly is not None and not hourly.bars.empty:
            if self.extended:
                self._load_extended_hours(hourly)
            else:
                self._load_hours(hourly)
        if self.always_open and hourly is not None and hourly.four_hours is not None:
            self._load_native_four(hourly)
        self.frames.update({"1H": self._hourly, "4H": self._sample_four_hours()})
        # Smaller bars expose skipped highs/lows inside a 4H candle for the rule checks.
        self.hour_prices = pd.DataFrame(
            [(b.open, b.high, b.low, b.close, b.volume) for b in self._hourly],
            index=pd.Index([b.time for b in self._hourly], dtype="object"),
            columns=["open", "high", "low", "close", "volume"])
        self.four_prices = self.hour_prices
        if self._native_four:
            # Older 4H history precedes the 1H archive. Inside that archive use
            # native hours to preserve the ordering of intrabar extremes.
            older = [bar for bar in self.frames["4H"]
                     if self.hour_prices.empty or bar.time < self.hour_prices.index[0]]
            earlier = pd.DataFrame([(b.open, b.high, b.low, b.close, b.volume) for b in older],
                                   index=[b.time for b in older], columns=self.hour_prices.columns)
            self.four_prices = pd.concat([earlier, self.hour_prices]) if older else self.hour_prices

    def _load_extended_hours(self, hourly):
        observed = self.hourly_observed
        historical = self.as_of < pd.Timestamp(hourly.observed_at)
        groups = {}
        used = []
        for start, values in zip(hourly.bars.index, hourly.bars.itertuples(index=False, name=None)):
            end = start + pd.Timedelta(hours=1)
            local = start.tz_convert(self.tz)
            if (local.minute or local.second or start >= observed or (historical and end > observed)
                    or (self.calendar.name == "XNYS" and local.hour == 20 and not is_night_hour(local))):
                continue
            label = utc_label(end)
            source = hourly.sources.get(start, hourly.default_source) if hourly.sources is not None else hourly.default_source
            bar = Bar(label, label, *map(float, values), label, label, end > observed, source)
            self._hourly.append(bar)
            used.append(local)
            # Calculate the end on the local wall clock, including midnight and DST.
            wall_end = local.tz_localize(None).normalize() + pd.Timedelta(hours=(local.hour // 4 + 1) * 4)
            group_end = utc_label(wall_end.tz_localize(self.tz, nonexistent="shift_forward", ambiguous=False).tz_convert("UTC"))
            groups.setdefault(group_end, []).append(bar)
        self._hour_groups = sorted(groups.items())
        if used:
            self.hourly_coverage = {
                "first_date": used[0].date().isoformat(), "last_date": used[-1].date().isoformat(),
                "day_start": f"{min(t.hour for t in used if 4 <= t.hour < 20):02d}:00"
                if any(4 <= t.hour < 20 for t in used) else None,
                "day_end": f"{max(t.hour + 1 for t in used if 4 <= t.hour < 20):02d}:00"
                if any(4 <= t.hour < 20 for t in used) else None,
                "overnight": any(is_night_hour(t) for t in used),
                "overnight_sources": sorted({b.source for b, t in zip(self._hourly, used)
                                             if is_night_hour(t)}),
                "futures_proxy": any(b.source == "futures_proxy" for b in self._hourly),
            }
            if self.always_open:
                self.hourly_coverage.update(day_start="00:00", day_end="24:00", continuous=True)

    def _load_native_four(self, hourly):
        span = pd.Timedelta(hours=4)
        fetched = pd.Timestamp(hourly.four_observed_at or hourly.observed_at)
        observed = min(self.as_of, fetched)
        historical = self.as_of < fetched
        hours_by_end = dict(self._hour_groups)
        for start, values in zip(hourly.four_hours.index, hourly.four_hours.itertuples(index=False, name=None)):
            end = start + span
            if start >= observed or (historical and end > observed) or start != start.floor("4h"):
                continue
            label = utc_label(end)
            hours = hours_by_end.get(label, [])
            _, high, low, _, _ = values
            high_on = next((b.high_on for b in hours if b.high == high), label)
            low_on = next((b.low_on for b in hours if b.low == low), label)
            self._native_four[label] = Bar(label, label, *map(float, values), high_on, low_on,
                                           end > observed, hourly.default_source)
            hours_by_end.setdefault(label, [])
        self._hour_groups = sorted(hours_by_end.items())

    def _load_hours(self, hourly):
        observed_at = pd.Timestamp(hourly.observed_at).tz_convert("UTC")
        observed = min(observed_at, self.as_of)
        first_day = (hourly.bars.index[0].tz_convert(self.tz) - pd.Timedelta(days=1)).date().isoformat()
        last_day = (observed.tz_convert(self.tz) + pd.Timedelta(days=1)).date().isoformat()
        rows = {t: values for t, values in zip(hourly.bars.index, hourly.bars.itertuples(index=False, name=None))}
        columns = ["open", "close", "break_start", "break_end"]
        for session in self.calendar.schedule.loc[first_day:last_day, columns].itertuples(index=False, name=None):
            slots = session_slots(*session)
            for index in range(0, len(slots), 4):
                group = slots[index:index + 4]
                if not group or group[0][0] >= observed:
                    continue
                expected = [(start, end) for start, end in group
                            if start < observed and (end <= observed or self.as_of >= observed_at)]
                bars = []
                for start, end in expected:
                    if start in rows:
                        label = utc_label(end)
                        bars.append(Bar(label, label, *map(float, rows[start]), label, label, end > observed))
                self._hourly.extend(bars)
                if bars and len(bars) == len(expected):
                    self._hour_groups.append((utc_label(group[-1][1]), bars))
                elif expected:
                    self.omitted_periods.add(("4H", utc_label(group[-1][1])))

    def _sample_four_hours(self, start=None, end=None, *, after=False):
        out = []
        for period_end, group in self._hour_groups:
            native = self._native_four.get(period_end)
            if native:
                opened = utc_label(pd.Timestamp(period_end) - pd.Timedelta(hours=4))
                if (not start or start <= opened) and (not end or period_end <= end):
                    out.append(native)
                    continue
            if not group:
                continue
            if (self.always_open and native is None and len(group) < 4
                    and pd.Timestamp(period_end) <= self.hourly_observed):
                continue
            if (start and period_end < start) or (end and group[0].time > end):
                continue
            if start or end:
                group = [b for b in group if (not start or b.time > start or (not after and b.time == start))
                         and (not end or b.time <= end)]
            if not group:
                continue
            high, low = max(group, key=lambda b: b.high), min(group, key=lambda b: b.low)
            if self.extended:
                forming = pd.Timestamp(period_end) > self.hourly_observed or (end is not None and end < period_end)
            else:
                forming = group[-1].is_forming or group[-1].time != period_end
            sources = {b.source for b in group}
            source = next(iter(sources)) if len(sources) == 1 else "mixed"
            out.append(Bar(period_end, period_end, group[0].open, high.high, low.low, group[-1].close,
                           sum(b.volume for b in group), high.high_on, low.low_on,
                           forming, source))
        return out

    def session_close(self, label: str) -> str:
        if len(label) > 10:
            return label
        return utc_label(self.sessions.loc[pd.Timestamp(label)])

    def hour_anchor(self, label: str, price: float, kind: int) -> str:
        if len(label) > 10:
            return label
        end = self.session_close(label)
        hours = self.hour_prices.loc[(self.hour_prices.index >= label) & (self.hour_prices.index <= end)]
        if self.extended:
            opening = self.calendar.schedule.at[pd.Timestamp(label), "open"]
            first_clean_end = utc_label(opening.ceil("h") + pd.Timedelta(hours=1))
            # A regular daily extreme cannot be assigned to a premarket or mixed hour.
            proxy_times = {b.time for b in self._hourly if b.source == "futures_proxy"}
            hours = hours.loc[(hours.index >= first_clean_end) & ~hours.index.isin(proxy_times)]
        if self.always_open and hours.empty:
            hours = self.four_prices.loc[(self.four_prices.index > label + "T00:00:00Z") & (self.four_prices.index <= end)]
        if not hours.empty:
            candidates = hours.high if kind > 0 else hours.low
            match = candidates.idxmax() if kind > 0 else candidates.idxmin()
            if abs(candidates.loc[match] - price) <= max(.02, abs(price) * .00005):
                return match
        # Daily and intraday adjustments may differ. Carry the exact daily price
        # and use the session close when the hour of the extreme cannot be verified.
        return end

    def sample_after(self, level: str, start: str, end: str | None = None) -> list[Bar]:
        if level == "4H":
            return self._sample_four_hours(start, end, after=True)
        if level == "1H":
            return [b for b in self._hourly if b.time > start and (end is None or b.time <= end)]
        idx = self.daily.index.searchsorted(start, side="right")
        return self.sample(level, self.daily.index[idx].date().isoformat(), end) if idx < len(self.daily) else []

    def price_slice(self, level: str, start: str, end=None, *, closed_only=False):
        if level not in HOURLY_LEVELS:
            subset = self.daily.loc[start:end].iloc[1:]
            return subset.loc[:self.final_closed_session] if closed_only else subset
        start = self.session_close(start)
        latest = next((b.time for b in reversed(self.frames[level]) if not closed_only or not b.is_forming), None)
        if latest is None:
            return self.intraday_prices(level).iloc[:0]
        end = min(end, latest) if end else latest
        prices = self.intraday_prices(level)
        return prices.loc[(prices.index > start) & (prices.index <= end)]

    def intraday_prices(self, level):
        return self.four_prices if level == "4H" else self.hour_prices

    def sample(self, level: str, start: str | None = None, end: str | None = None) -> list[Bar]:
        data = self.daily if start is None and end is None else self.daily.loc[start:end]
        if level == "1D":
            out = []
            for t, row in zip(data.index, data.itertuples(index=False, name=None)):
                label = t.date().isoformat()
                closed_on = self.session_close(label) if self.always_open else None
                out.append(Bar(label, label, *map(float, row), label, label, t > self.final_closed_session,
                               confirmed_on=closed_on))
            return out
        resampler = data.resample(self.frequencies[level])
        # Offsets encode the same right-labelled bins as resample, including holiday Fridays.
        ends = self.period_ends[level]
        mainland = self.calendar.name == "XSHG"
        cutoff = min(self.final_closed_session, pd.Timestamp(end)) if end and mainland else self.final_closed_session
        out = []
        for endpoint, group in resampler:
            if group.empty:
                continue
            first, last = group.index[0], group.index[-1]
            scheduled = ends.loc[endpoint]
            label = last.date().isoformat()
            incomplete = scheduled > cutoff
            if not mainland:
                incomplete = incomplete or last < scheduled
                if last < scheduled <= cutoff and last < data.index[-1]:
                    self.omitted_periods.add((level, endpoint.date().isoformat()))
                    continue
                expected = self.sessions.loc[first:last].index
                if not group.index.equals(expected):
                    self.omitted_periods.add((level, endpoint.date().isoformat()))
                    continue
            # Suspensions don't move the date on which the market closes the period.
            confirmed_on = scheduled.date().isoformat() if mainland and last < scheduled else None
            if self.always_open:
                confirmed_on = utc_label(self.sessions.loc[scheduled])
            out.append(Bar(label, endpoint.date().isoformat(), float(group.open.iloc[0]),
                           float(group.high.max()), float(group.low.min()), float(group.close.iloc[-1]),
                           float(group.volume.sum()), group.high.idxmax().date().isoformat(),
                           group.low.idxmin().date().isoformat(), bool(incomplete), confirmed_on=confirmed_on))
        return out

    def _extended_equity_hour(self, date, hour):
        if hour == 20:
            return False
        if hour >= 21:
            return (date + pd.Timedelta(days=1)) in self.sessions.index
        if date not in self.sessions.index:
            return False
        if hour < 4:
            return True
        close = self.sessions.loc[date].tz_convert(NY)
        return hour < min(20, close.hour + 4)

    def defense_dates(self, level: str, last_bar: Bar, dates: list[str], count: int = 12) -> list[str]:
        if len(dates) >= count or self.calendar.name != "XSHG" or level in HOURLY_LEVELS:
            return dates
        # Positions beyond the published holiday calendar are a drawing aid only.
        last = max(pd.Timestamp(dates[-1] if dates else last_bar.period_end), self.sessions.index[-1])
        guide = pd.date_range(last + pd.Timedelta(days=1), periods=count - len(dates),
                              freq=FREQUENCIES.get(level, "B"))
        return [*dates, *guide.strftime("%Y-%m-%d").tolist()]

    def future_dates(self, level: str, last_bar: Bar, count: int = 12) -> list[str]:
        if level in HOURLY_LEVELS:
            last = pd.Timestamp(last_bar.period_end)
            if self.always_open:
                span = pd.Timedelta(hours=1 if level == "1H" else 4)
                return [utc_label(last + i * span) for i in range(1, count + 1)]
            day = last.tz_convert(self.tz).date().isoformat()
            future = []
            if self.extended:
                if self.calendar.name != "XNYS":
                    step = 1 if level == "1H" else 4
                    for session in self.sessions.loc[day:].index[:20]:
                        for hour in range(step, 25, step):
                            end = (session + pd.Timedelta(hours=hour)).tz_localize(
                                self.tz, nonexistent="shift_forward", ambiguous=False).tz_convert("UTC")
                            if end > last and (not future or future[-1] != utc_label(end)):
                                future.append(utc_label(end))
                            if len(future) >= count:
                                return future
                    return future
                if self.hourly_coverage["overnight"]:
                    step = 1 if level == "1H" else 4
                    for date in pd.date_range(day, periods=14, freq="D"):
                        for hour in range(step, 25, step):
                            if date < HOURS_23_START:
                                allowed = futures_hour(date + pd.Timedelta(hours=hour - 1),
                                                       include_maintenance=True)
                            else:
                                allowed = any(self._extended_equity_hour(date, slot)
                                              for slot in range(hour - step, hour))
                            if not allowed:
                                continue
                            end = (date + pd.Timedelta(hours=hour)).tz_localize(
                                NY, nonexistent="shift_forward", ambiguous=False).tz_convert("UTC")
                            if end > last and (not future or future[-1] != utc_label(end)):
                                future.append(utc_label(end))
                            if len(future) >= count:
                                return future
                    return future
                for session, closing in self.sessions.loc[day:].items():
                    base = session.tz_localize(NY)
                    end_hour = min(20, closing.tz_convert(NY).hour + 4)
                    ends = range(5, end_hour + 1) if level == "1H" else range(8, ((end_hour + 3) // 4) * 4 + 1, 4)
                    for hour in ends:
                        end = (base + pd.Timedelta(hours=hour)).tz_convert("UTC")
                        if end > last:
                            future.append(utc_label(end))
                    if len(future) >= count:
                        return future[:count]
                return future
            columns = ["open", "close", "break_start", "break_end"]
            for session in self.calendar.schedule.loc[day:, columns].itertuples(index=False, name=None):
                slots = session_slots(*session)
                ends = [end for _, end in slots] if level == "1H" else [slots[min(i + 4, len(slots)) - 1][1] for i in range(0, len(slots), 4)]
                future.extend(utc_label(end) for end in ends if end > last)
                if len(future) >= count:
                    return future[:count]
            return future
        label = pd.Timestamp(last_bar.period_end)
        remaining = self.sessions.loc[self.sessions.index > label]
        if level == "1D":
            return remaining.index[:count].strftime("%Y-%m-%d").tolist()
        return [s.index[-1].date().isoformat() for _, s in remaining.resample(self.frequencies[level])
                if not s.empty][:count]
