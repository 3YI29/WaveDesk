"""Resolve the network route lazily, keeping each provider's cache separate."""
from queue import Empty, Queue
from threading import Lock, Thread
from time import monotonic

import requests

from .yahoo_chart import HEADERS, HOSTS
from ..data import HistoryUnavailable
from ..china import cn_symbol
from ..symbols import crypto_symbol

PROBE_SECONDS = 1.5
PROBE_TTL = 300


def yahoo_reachable(proxies):
    """Bound the first-request probe even if system DNS stalls."""
    result = Queue(maxsize=1)

    def request():
        deadline = monotonic() + PROBE_SECONDS
        for host in HOSTS:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            try:
                response = requests.get(f"https://{host}/v8/finance/chart/SPY",
                                        params={"range": "5d", "interval": "1d"},
                                        proxies=proxies, headers=HEADERS, timeout=remaining)
                response.raise_for_status()
                chart = response.json()["chart"]
                if not chart["error"] and chart["result"] and chart["result"][0].get("timestamp"):
                    result.put(True)
                    return
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, AttributeError):
                continue
        result.put(False)

    Thread(target=request, daemon=True, name="WaveDesk Yahoo probe").start()
    try:
        return result.get(timeout=PROBE_SECONDS)
    except Empty:
        return False


class AutoHistoryStore:
    name = "auto"

    def __init__(self, yahoo, domestic):
        self.yahoo = yahoo
        self.domestic = domestic
        self.probe_lock = Lock()
        self.probe_until = 0.0
        self.yahoo_ready = False

    def get(self, symbol, refresh=False, *, include_hourly=True):
        if self.yahoo.crypto is not None and (crypto_symbol(symbol) or symbol.startswith("CRYPTO:")):
            return self.yahoo.get(symbol, refresh=refresh, include_hourly=include_hourly)
        if cn_symbol(symbol) and self.yahoo.a_shares is not None:
            return self.yahoo.get(symbol, refresh=refresh, include_hourly=False)
        with self.probe_lock:
            if monotonic() >= self.probe_until:
                self.yahoo_ready = yahoo_reachable(self.yahoo.provider.proxies)
                self.probe_until = monotonic() + PROBE_TTL
            use_yahoo = self.yahoo_ready
        if use_yahoo:
            try:
                return self.yahoo.get(symbol, refresh=refresh, include_hourly=include_hourly)
            except HistoryUnavailable:
                pass
        try:
            return self.domestic.get(symbol, refresh=refresh)
        except HistoryUnavailable as error:
            try:
                cached = self.yahoo.get(symbol, cache_only=True, include_hourly=include_hourly)
            except HistoryUnavailable:
                raise error from None
            cached.warning = "国内线路暂不可用，正在显示上次保存的 Yahoo 行情。"
            return cached
