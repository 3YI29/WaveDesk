"""Yahoo download, regular-hour alignment and optional causal futures mapping."""
from datetime import datetime, timezone
from threading import Lock

import numpy as np
import pandas as pd
import yfinance as yf

from .base import BaseDataProvider
from ..bars import NY, futures_hour
from ..data import FIELDS, HistoryUnavailable, normalize, outside_regular
from ..paths import YF_CACHE

FUTURES_PROXY = {"SPY": "ES=F", "QQQ": "NQ=F"}
YAHOO_LOCK = Lock()
yf.set_tz_cache_location(str(YF_CACHE))

def align_extended_hours(hourly, half_hourly, observed, start=None):
    observed = pd.Timestamp(observed).tz_convert("UTC")
    half_hourly = normalize(half_hourly, hourly=True, interval="30m", clean_extended=True).loc[start:observed]
    half_hourly = half_hourly.loc[half_hourly.index.minute.isin((0, 30))]
    if half_hourly.empty:
        raise HistoryUnavailable("Yahoo 暂未返回用于重组整点的半小时行情。")
    fine = half_hourly.resample("h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    # A 09:00 Yahoo row may cover only the last half hour before the 09:30 open.
    # Use an hourly row only in gaps wholly outside the regular session.
    coarse = normalize(hourly, hourly=True, clean_extended=True).loc[fine.index[0]:observed]
    eligible = ((coarse.index.minute == 0) & ~coarse.index.isin(fine.index)
                & outside_regular(coarse.index, "1h"))
    return pd.concat([fine, coarse.loc[eligible]]).sort_index()


def merge_overnight(etf, futures, observed):
    sources = pd.Series("yahoo_etf", index=etf.index, dtype="str")
    # Learn the scale from Yahoo ETF and futures closes at identical timestamps.
    # An anchor is usable only from the next hour and is never set by a proxy or a night bar.
    if futures is not None and not futures.empty:
        matched = etf.close.rename("etf").to_frame().join(futures.close.rename("fut"), how="inner")
        local = matched.index.tz_convert(NY)
        anchors = matched.loc[(local.hour >= 4) & (local.hour < 20)]
        ratio = anchors.etf / anchors.fut
        ratio.index = ratio.index + pd.Timedelta(hours=1)
        ratio = ratio.loc[:observed]
    else:
        ratio = pd.Series(dtype=float)
    if not ratio.empty:
        gaps = futures.loc[~futures.index.isin(etf.index)]
        trading = np.fromiter((futures_hour(t.tz_convert(NY)) for t in gaps.index), dtype=bool)
        gaps = gaps.loc[(gaps.index.minute == 0) & trading]
        factors = ratio.reindex(gaps.index, method="ffill").dropna()
        proxy = gaps.loc[factors.index, list(FIELDS)].copy()
        proxy[list(FIELDS[:4])] = proxy[list(FIELDS[:4])].mul(factors, axis=0)
        proxy["volume"] = 0  # Futures volume is not ETF volume.
        etf = pd.concat([etf, proxy]).sort_index()
        sources = sources.reindex(etf.index)
        sources.loc[proxy.index] = "futures_proxy"
    return etf, sources



class YahooProvider(BaseDataProvider):
    supports_24h = True

    def __init__(self, *, hourly_symbols=("SPY", "QQQ"), enable_futures_overnight=False):
        self.hourly_symbols = frozenset(hourly_symbols)
        self.enable_futures_overnight = enable_futures_overnight

    def fetch_daily(self, symbol):
        with YAHOO_LOCK:
            try:
                ticker = yf.Ticker(symbol)
                raw = ticker.history(period="max", interval="1d", auto_adjust=True, prepost=False,
                                     actions=False, timeout=12, raise_errors=True)
                bars = normalize(raw)
                bars.attrs["asset_type"] = ticker.history_metadata.get("instrumentType", "UNKNOWN")
                return bars
            except Exception as exc:
                raise HistoryUnavailable(f"Yahoo 暂时无法提供 {symbol} 日线。") from exc

    def fetch_hourly(self, symbol):
        if not self.has_hourly(symbol):
            return None
        observed = pd.Timestamp(datetime.now(timezone.utc))
        with YAHOO_LOCK:
            try:
                ticker = yf.Ticker(symbol)
                raw = ticker.history(period="730d", interval="1h", auto_adjust=True, prepost=True,
                                     actions=False, timeout=12, raise_errors=True)
                if (raw.index.tz_convert(NY).minute != 0).any():
                    cutoff = observed - pd.Timedelta(days=59)
                    halves = ticker.history(start=cutoff.to_pydatetime(), end=observed.to_pydatetime(),
                                            interval="30m", auto_adjust=True, prepost=True, actions=False,
                                            timeout=12, raise_errors=True)
                    data = align_extended_hours(raw, halves, observed, start=cutoff)
                else:
                    data = normalize(raw, hourly=True, clean_extended=True).loc[:observed]
            except Exception as exc:
                raise HistoryUnavailable(f"Yahoo 暂时无法提供 {symbol} 小时线。") from exc
            futures = None
            if self.enable_futures_overnight and symbol in FUTURES_PROXY:
                try:
                    raw_futures = yf.Ticker(FUTURES_PROXY[symbol]).history(period="730d", interval="1h",
                        prepost=True, auto_adjust=False, actions=False, timeout=12, raise_errors=True)
                    futures = normalize(raw_futures, hourly=True, clean_extended=False).loc[:observed]
                except Exception:
                    data.attrs["warning"] = "期货夜盘代理暂不可用，缺少的时段留空。"
        if data.empty:
            raise HistoryUnavailable(f"{symbol} 暂无有效小时线。")
        attrs = data.attrs.copy()
        data, sources = merge_overnight(data, futures, observed)
        data.attrs.update(attrs, sources=sources.to_dict())
        return data
