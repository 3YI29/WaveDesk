"""Provider-independent OHLCV validation and local cache."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock

import numpy as np
import pandas as pd

from .bars import NY, calendar
from .china import cn_symbol
from .symbols import crypto_symbol

FIELDS = ("open", "high", "low", "close", "volume")
QUICK = ("SPY", "QQQ", "DIA", "IWM")


class HistoryUnavailable(Exception):
    pass


def symbol_of(value: str) -> str:
    value = value.strip().upper()
    if len(value) > 32 or not re.fullmatch(r"(?:(?:CRYPTO|US):)?[A-Z0-9]+(?:[.=-][A-Z0-9]+)*", value):
        raise ValueError("请输入有效代码，例如 QQQ、600519 或 BTC-USDT。")
    return cn_symbol(value) or value


@dataclass
class History:
    symbol: str
    daily: pd.DataFrame
    observed_at: datetime
    asset_type: str
    source: str = ""
    cached: bool = False
    warning: str | None = None
    hourly: "HourlyHistory | None" = None
    hourly_warning: str | None = None
    calendar: str = "XNYS"
    hourly_enabled: bool = False
    source_detail: str | None = None


@dataclass
class HourlyHistory:
    bars: pd.DataFrame
    observed_at: datetime
    cached: bool = False
    extended: bool = False
    sources: dict | None = None
    four_hours: pd.DataFrame | None = None
    four_observed_at: datetime | None = None
    default_source: str = "yahoo_etf"


def outside_regular(index: pd.DatetimeIndex, interval: str):
    if index.empty:
        return np.zeros(0, dtype=bool)
    dates = index.tz_convert(NY).tz_localize(None).normalize()
    schedule = calendar(dates.min().year - 1, dates.max().year + 1).schedule.reindex(dates)
    return ((index + pd.Timedelta(interval) <= schedule["open"].array)
            | (index >= schedule["close"].array) | schedule["open"].isna().to_numpy())


def normalize(frame: pd.DataFrame, hourly: bool = False, interval: str = "1h",
              *, clean_extended: bool = False) -> pd.DataFrame:
    data = frame.copy()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    data.columns = data.columns.str.lower()
    data = data.loc[:, list(FIELDS)].apply(pd.to_numeric, errors="coerce")
    idx = pd.DatetimeIndex(data.index)
    if hourly:
        if idx.tz is None:
            raise ValueError("小时行情缺少时区。")
        idx = idx.tz_convert("UTC")
    elif idx.tz is not None:
        idx = idx.tz_convert("America/New_York").tz_localize(None)
    data.index = idx if hourly else idx.normalize()
    data = data[~data.index.duplicated(keep="last")].sort_index()
    data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=list(FIELDS[:4]))
    body_top = data[["open", "close"]].max(axis=1)
    body_bottom = data[["open", "close"]].min(axis=1)
    valid = (data[list(FIELDS[:4])] > 0).all(axis=1)
    # Rounded adjusted quotes can differ in the last binary digit.
    valid &= data.high.ge(body_top - 1e-8) & data.low.le(body_bottom + 1e-8) & data.high.ge(data.low)
    data = data.loc[valid].copy()
    if hourly and clean_extended:
        body_top, body_bottom = body_top[valid], body_bottom[valid]
        eligible = data.volume.eq(0) & outside_regular(data.index, interval)
        threshold = np.maximum(data.close * .008, 3 * (body_top - body_bottom))
        data["high"] = data.high.mask(eligible & (data.high - body_top > threshold), body_top)
        data["low"] = data.low.mask(eligible & (body_bottom - data.low > threshold), body_bottom)
    data["volume"] = data.volume.fillna(0).clip(lower=0)
    return data


class HistoryStore:
    """Cache separate daily/hourly entries. The configuration selects a separate database."""

    def __init__(self, path: Path, provider, *, name=None, a_shares=None):
        self.path, self.provider = path, provider
        self.name = name or type(provider).__name__
        self.a_shares = a_shares
        self.crypto = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS quotes(
                symbol TEXT, kind TEXT, observed TEXT, bars TEXT, metadata TEXT,
                PRIMARY KEY(symbol, kind))""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=12)

    def _read(self, symbol, kind):
        with closing(self.connect()) as db:
            row = db.execute("SELECT observed, bars, metadata FROM quotes WHERE symbol=? AND kind=?",
                             (symbol, kind)).fetchone()
        if row is None:
            return None
        observation, packed, meta = row
        serialized = json.loads(packed)
        bars = pd.DataFrame(serialized["data"], columns=FIELDS,
                            index=pd.to_datetime(serialized["index"], utc=kind == "1h"))
        return bars, datetime.fromisoformat(observation), json.loads(meta)

    def _get(self, symbol, kind, refresh=False, cache_only=False):
        if not refresh:
            cached = self._read(symbol, kind)
            if cached is not None:
                return (*cached, True, None)
        with self.lock:
            cached = self._read(symbol, kind)
            if cached is not None and not refresh:
                return (*cached, True, None)
            if cache_only:
                raise HistoryUnavailable(f"{symbol} 暂无 {self.name} 缓存。")
            fetch = self.provider.fetch_daily if kind == "1d" else self.provider.fetch_hourly
            try:
                observed = datetime.now(timezone.utc)
                raw = fetch(symbol.removeprefix("US:"))
                if raw is None:
                    return None
                bars = normalize(raw, hourly=kind == "1h")
                if bars.empty:
                    raise HistoryUnavailable(f"{symbol} 暂无有效行情。")
            except HistoryUnavailable as exc:
                if cached is not None:
                    return (*cached, True, str(exc) + " 正在显示上次保存的行情。")
                raise
            sources = raw.attrs.get("sources", {})
            metadata = {"asset_type": str(raw.attrs.get("asset_type", "UNKNOWN")).upper(),
                        "warning": raw.attrs.get("warning"),
                        "sources": {timestamp.isoformat(): source for timestamp, source in sources.items()}}
            if kind == "1h" and cached is not None and self.name == "yahoo":
                old_bars, old_observed, old_meta = cached
                for stamp, source in sources.items():
                    previous_source = old_meta["sources"].get(stamp.isoformat())
                    if (source == "futures_proxy" and previous_source == "yahoo_etf"
                            and stamp in bars.index and stamp in old_bars.index
                            and stamp + pd.Timedelta(hours=1) <= old_observed):
                        bars.loc[stamp] = old_bars.loc[stamp]
                        metadata["sources"][stamp.isoformat()] = previous_source
            if "source_detail" in raw.attrs:
                metadata["source_detail"] = raw.attrs["source_detail"]
            with closing(self.connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO quotes VALUES(?,?,?,?,?)",
                           (symbol, kind, observed.isoformat(),
                            bars.to_json(orient="split", date_format="iso", double_precision=15),
                            json.dumps(metadata, ensure_ascii=False)))
            return bars, observed, metadata, False, None

    def get(self, symbol, refresh=False, *, cache_only=False, include_hourly=True):
        symbol = symbol_of(symbol)
        spot = crypto_symbol(symbol) if self.crypto is not None else None
        if spot:
            return self.crypto.get(spot, refresh=refresh, cache_only=cache_only, include_hourly=include_hourly)
        if symbol.startswith("CRYPTO:") and self.crypto is not None:
            raise ValueError("加密代码请用 BTC、BTC-USDT 或 CRYPTO:BTC 这样的写法。")
        if self.a_shares is not None and cn_symbol(symbol):
            return self.a_shares.get(symbol, refresh=refresh, cache_only=cache_only, include_hourly=False)
        bars, observed, meta, cached, warning = self._get(symbol, "1d", refresh, cache_only)
        history = History(symbol, bars, observed, meta["asset_type"], self.name, cached, warning,
                          calendar="XSHG" if cn_symbol(symbol) else self.provider.calendar,
                          hourly_enabled=self.provider.has_hourly(symbol.removeprefix("US:")),
                          source_detail=meta.get("source_detail"))
        if history.hourly_enabled and include_hourly:
            try:
                record = self._get(symbol, "1h", refresh, cache_only)
            except HistoryUnavailable as exc:
                history.hourly_warning = str(exc)
                return history
            if record:
                hours, observed, meta, cached, warning = record
                sources = {pd.Timestamp(key): value for key, value in meta["sources"].items()}
                if not sources:
                    sources = dict.fromkeys(hours.index, self.name)
                history.hourly = HourlyHistory(hours, observed, cached, self.provider.supports_24h, sources)
                history.hourly_warning = warning or meta["warning"]
        return history
