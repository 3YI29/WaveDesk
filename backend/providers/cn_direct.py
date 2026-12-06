"""Direct, daily-only US quotes from Eastmoney and Tencent Finance."""
import re
from time import monotonic

import pandas as pd
import requests

from .base import BaseDataProvider
from .yahoo_chart import HEADERS
from ..bars import NY
from ..data import HistoryUnavailable, normalize

EASTMONEY = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get"
EXCHANGE_MARKETS = {"OQ": 105, "N": 106, "AM": 107}
KNOWN_EXCHANGES = dict.fromkeys(("SPY", "DIA", "IWM", "DRAM"), "AM") | dict.fromkeys(
    ("QQQ", "NVDA", "AAPL"), "OQ")
KNOWN_FUNDS = {"SPY", "QQQ", "DIA", "IWM", "DRAM"}
FEED_ERRORS = (requests.RequestException, ValueError, TypeError, KeyError, IndexError, AttributeError)
PAGE_SIZE = 1000


def eastmoney_rows(session, symbol):
    exchange = KNOWN_EXCHANGES.get(symbol)
    markets = (EXCHANGE_MARKETS[exchange],) if exchange else tuple(EXCHANGE_MARKETS.values())
    for market in markets:
        response = session.get(EASTMONEY, params={
            "secid": f"{market}.{symbol}", "klt": 101, "fqt": 1, "beg": "19000101", "end": "20500101",
            "lmt": 18000, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56",
            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
        }, timeout=2, headers={"Referer": "https://quote.eastmoney.com/"})
        response.raise_for_status()
        data = response.json().get("data")
        if data and data["code"].upper() == symbol and int(data["market"]) == market and data.get("klines"):
            return [row.split(",") for row in data["klines"]]
    raise ValueError("东方财富未返回匹配标的的前复权日线。")


def tencent_symbol(session, symbol):
    # Prefer the exchange reported by Tencent over a guessed suffix: tickers can be reused.
    response = session.get(f"https://qt.gtimg.cn/q=us{symbol}", timeout=2)
    response.raise_for_status()
    code = response.content.decode("gb18030").split("~")[2]
    if not re.fullmatch(re.escape(symbol) + r"\.(?:OQ|N|AM)", code):
        raise ValueError("腾讯未返回匹配的美股市场代码。")
    return "us" + code


def tencent_page(session, code, end, adjustment):
    response = session.get(TENCENT, params={"param": f"{code},day,,{end},{PAGE_SIZE},{adjustment}"},
                           timeout=2, headers={"Referer": "https://gu.qq.com/"})
    response.raise_for_status()
    payload = response.json()
    if payload["code"] != 0 or not isinstance(payload["data"], dict):
        raise ValueError("腾讯未返回日线。")
    result = payload["data"][code]
    if adjustment + "day" in result:
        return result[adjustment + "day"], True
    return result["day"], False


def tencent_rows(session, symbol):
    code = tencent_symbol(session, symbol)
    rows = {}
    end = ""
    deadline = monotonic() + 8
    for _ in range(20):
        if monotonic() >= deadline:
            raise ValueError("腾讯历史日线分页超时。")
        page, adjusted = tencent_page(session, code, end, "qfq")
        if not page:
            break
        if not adjusted:
            # Newly listed symbols with no corporate action may return plain 'day'.
            # Accept it only when the backward-adjusted request agrees as well.
            other, _ = tencent_page(session, code, end, "hfq")
            if [r[:6] for r in page] != [r[:6] for r in other]:
                raise ValueError("腾讯未提供一致的前复权行情。")
        page = [r[:6] for r in page]
        if end and (page[-1][0] != end or page[-1] != rows[end]):
            raise ValueError("腾讯历史分页价格或日期无法对齐。")
        rows.update((r[0], r) for r in page)
        earlier = page[0][0]
        if earlier == end or len(page) < PAGE_SIZE:
            break
        end = earlier
    return list(rows.values())


def daily_frame(rows, symbol, source):
    columns = ["time", "open", "close", "high", "low", "volume"]
    frame = pd.DataFrame(rows, columns=columns)
    frame.index = pd.to_datetime(frame.pop("time"), format="%Y-%m-%d")
    frame = normalize(frame).loc[:pd.Timestamp.now(tz=NY).date().isoformat()]
    if frame.empty:
        raise ValueError("该标的没有有效日线。")
    frame.attrs.update(asset_type="ETF" if symbol in KNOWN_FUNDS else "UNKNOWN", source_detail=source)
    return frame


class ChinaDirectProvider(BaseDataProvider):
    def fetch_daily(self, symbol):
        if not re.fullmatch(r"[A-Z][A-Z0-9]*(?:\.[A-Z])?", symbol):
            raise HistoryUnavailable("国内直连仅支持美股代码，例如 SPY、QQQ 或 DRAM。")
        with requests.Session() as session:
            session.trust_env = False
            session.headers.update(HEADERS)
            try:
                return daily_frame(eastmoney_rows(session, symbol), symbol, "东方财富")
            except FEED_ERRORS:
                try:
                    return daily_frame(tencent_rows(session, symbol), symbol, "腾讯财经")
                except FEED_ERRORS as exc:
                    raise HistoryUnavailable(
                        f"国内直连暂时没有 {symbol} 的前复权日线。请稍后刷新，或切换 Yahoo、CSV 数据源。"
                    ) from exc
