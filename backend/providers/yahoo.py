"""Yahoo download, regular-hour alignment and optional causal futures mapping."""
from datetime import datetime, timezone
from threading import Lock

import numpy as np
import pandas as pd
import yfinance as yf

from .base import BaseDataProvider
from .yahoo_chart import NETWORK_HINT, chart_history, yahoo_proxies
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
        raise HistoryUnavailable(f"Yahoo 暂未返回用于重组整点的半小时行情。{NETWORK_HINT}")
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

    def __init__(self, *, hourly_symbols=("SPY", "QQQ"), enable_futures_overnight=False, proxy=""):
        self.hourly_symbols = frozenset(hourly_symbols)
        self.enable_futures_overnight = enable_futures_overnight
        self.proxies = yahoo_proxies(proxy)

    def _history(self, symbol, *, interval, prepost, auto_adjust, **window):
        try:
            network = getattr(getattr(yf, "config", None), "network", None)
            if network is not None:
                network.proxy = self.proxies
            else:
                yf.set_config(proxy=self.proxies)
            ticker = yf.Ticker(symbol)
            bars = ticker.history(interval=interval, auto_adjust=auto_adjust, prepost=prepost,
                                  actions=False, timeout=12, raise_errors=True, **window)
            if normalize(bars, hourly=interval != "1d", interval=interval).empty:
                raise ValueError("yfinance 未返回有效 K 线。")
            if interval == "1d":
                bars.attrs["asset_type"] = ticker.history_metadata.get("instrumentType", "UNKNOWN")
            return bars
        except Exception:
            return chart_history(symbol, self.proxies, interval=interval, prepost=prepost,
                                 auto_adjust=auto_adjust, **window)

    def fetch_daily(self, symbol):
        with YAHOO_LOCK:
            return normalize(self._history(symbol, period="max", interval="1d", auto_adjust=True, prepost=False))

    def fetch_hourly(self, symbol):
        if not self.has_hourly(symbol):
            return None
        observed = pd.Timestamp(datetime.now(timezone.utc))
        with YAHOO_LOCK:
            raw = self._history(symbol, period="730d", interval="1h", auto_adjust=True, prepost=True)
            if (raw.index.tz_convert(NY).minute != 0).any():
                cutoff = observed - pd.Timedelta(days=59)
                halves = self._history(symbol, start=cutoff.to_pydatetime(), end=observed.to_pydatetime(),
                                       interval="30m", auto_adjust=True, prepost=True)
                data = align_extended_hours(raw, halves, observed, start=cutoff)
            else:
                data = normalize(raw, hourly=True, clean_extended=True).loc[:observed]
            futures = None
            if self.enable_futures_overnight and symbol in FUTURES_PROXY:
                try:
                    raw_futures = self._history(FUTURES_PROXY[symbol], period="730d", interval="1h",
                                                prepost=True, auto_adjust=False)
                    futures = normalize(raw_futures, hourly=True).loc[:observed]
                except HistoryUnavailable:
                    data.attrs["warning"] = f"期货夜盘行情暂不可用，缺少的时段留空。{NETWORK_HINT}"
        if data.empty:
            raise HistoryUnavailable(f"{symbol} 暂无有效小时线。{NETWORK_HINT}")
        attrs = data.attrs.copy()
        data, sources = merge_overnight(data, futures, observed)
        data.attrs.update(attrs, sources=sources.to_dict())
        return data
