"""Yahoo Chart fallback using the same adjustment and interval settings."""
from urllib.parse import quote
from urllib.request import getproxies_environment
from urllib import request

import pandas as pd
import requests

from ..data import FIELDS, HistoryUnavailable, normalize

HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json",
}
NETWORK_HINT = "请检查代理的 TUN 模式，或在 config.yaml 中填写 proxy 后重启。若是限流，请稍后重试。"


def yahoo_proxies(configured):
    if configured:
        return dict.fromkeys(("http", "https"), configured)
    # Python reads ProxyEnable and ProxyServer under HKCU Internet Settings on Windows.
    read_registry = getattr(request, "getproxies_registry", None)
    system = read_registry() if read_registry else {}
    return {key: value for key, value in (system or getproxies_environment()).items()
            if key in ("http", "https", "all")}


def chart_quotes(payload, interval, adjusted):
    chart = payload["chart"]
    if chart["error"] or not chart["result"]:
        raise ValueError("Yahoo Chart 返回空行情或错误。")
    result = chart["result"][0]
    asset_type = result["meta"].get("instrumentType", "UNKNOWN")
    values = result["indicators"]
    index = pd.to_datetime(result["timestamp"], unit="s", utc=True)
    bars = pd.DataFrame(values["quote"][0], index=index, columns=list(FIELDS), dtype=float)
    if adjusted:
        closing = values.get("adjclose")
        if closing:
            adjusted_close = pd.Series(closing[0]["adjclose"], index=index, dtype=float)
            factor = (adjusted_close / bars.close).where(lambda ratio: ratio > 0)
            bars[list(FIELDS[:4])] = bars[list(FIELDS[:4])].mul(factor, axis=0)
        elif interval == "1d" and asset_type in {"ETF", "EQUITY", "MUTUALFUND"}:
            raise ValueError("Yahoo Chart 缺少复权收盘价。")
    bars.attrs["asset_type"] = asset_type
    if interval != "1d":
        # Chart may append a live quote at its exact trade timestamp rather than a bar start.
        bars = bars.loc[bars.index.second == 0]
    return bars


def chart_history(symbol, proxies, *, interval, prepost, auto_adjust, period=None, start=None, end=None):
    params = {"interval": interval, "includePrePost": str(prepost).lower(), "events": "div,splits,capitalGains"}
    if start is not None:
        params.update(period1=int(start.timestamp()), period2=int(end.timestamp()))
    elif period in ("max", "730d"):
        end = int(pd.Timestamp.now(tz="UTC").timestamp())
        # An explicit daily range preserves full history. Some hosts shorten range=max.
        # Leave a small margin inside the server's rolling 730-day hourly boundary.
        lookback = pd.Timedelta(days=99 * 365 if period == "max" else 729,
                               hours=23 if period == "730d" else 0)
        params.update(period1=end - int(lookback.total_seconds()), period2=end)
    else:
        params["range"] = period
    symbol_path = quote(symbol, safe="")
    label = {"1d": "日线", "1h": "小时线", "30m": "半小时线"}[interval]
    last = None
    for host in HOSTS:
        try:
            response = requests.get(f"https://{host}/v8/finance/chart/{symbol_path}", params=params,
                                    proxies=proxies, headers=HEADERS, timeout=10)
            response.raise_for_status()
            bars = chart_quotes(response.json(), interval, auto_adjust)
            if normalize(bars, hourly=interval != "1d", interval=interval).empty:
                raise ValueError("Yahoo Chart 未返回有效 K 线。")
            return bars
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError) as exc:
            last = exc
    raise HistoryUnavailable(f"Yahoo 行情暂时拉取失败或被限流（{symbol} {label}）。{NETWORK_HINT}") from last
