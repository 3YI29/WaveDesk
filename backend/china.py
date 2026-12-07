"""Public, forward-adjusted daily quotes for Shanghai and Shenzhen stocks."""
import re
from time import monotonic

import pandas as pd
import requests

TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
EASTMONEY = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
ERRORS = (requests.RequestException, ValueError, KeyError, TypeError, IndexError)
PAGE_SIZE = 640


def cn_symbol(value):
    """Return one cache key for a bare code, vendor prefix, or exchange suffix."""
    value = value.strip().upper()
    match = re.fullmatch(r"(?:(SH|SZ))?([0-9]{6})(?:\.(SS|SH|SZ))?", value)
    if not match:
        return None
    prefix, code, suffix = match.groups()
    venue = "SH" if code.startswith("6") else "SZ" if code.startswith(("00", "30")) else None
    if not venue or any(("SH" if item == "SS" else item) != venue for item in (prefix, suffix) if item):
        return None
    return f"{code}.{'SS' if venue == 'SH' else 'SZ'}"


def _tencent_page(session, code, end, adjust, timeout):
    response = session.get(TENCENT, params={"param": f"{code},day,,{end},{PAGE_SIZE},{adjust}"},
                           headers={"Referer": "https://gu.qq.com/"}, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if payload["code"] != 0:
        raise ValueError("腾讯未返回行情")
    item = payload["data"][code]
    adjusted = adjust + "day" in item
    page = item[adjust + "day"] if adjusted else item.get("day", [])
    return [tuple(row[:6]) for row in page], adjusted


def _tencent_rows(session, code):
    end, history = "", {}
    deadline = monotonic() + 12
    for _ in range(20):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ValueError("腾讯历史行情分页超时")
        page, adjusted = _tencent_page(session, code, end, "qfq", min(3, remaining))
        if not page:
            break
        if not adjusted:
            comparable, _ = _tencent_page(session, code, end, "hfq", min(3, max(.1, deadline-monotonic())))
            if page != comparable:
                raise ValueError("腾讯前复权数据无法核对")
        # An inclusive boundary permits comparison on a shared date. Verify the
        # four prices before joining snapshots, in case an adjustment just changed.
        if end and (page[-1][0] != end or page[-1][1:5] != history[end][1:5]):
            raise ValueError("腾讯历史行情分页未对齐")
        history.update((row[0], row) for row in page)
        earlier = page[0][0]
        if len(page) < PAGE_SIZE or earlier == end:
            break
        end = earlier
    return list(history.values())


def _eastmoney_rows(session, code, sh):
    response = session.get(EASTMONEY, params={
        "secid": f"{int(sh)}.{code}", "klt": 101, "fqt": 1, "beg": "19900101", "end": "20500101",
        "lmt": 18000, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56",
        "ut": "fa5fd1943c7b386f172d6893dbfba10b",
    }, headers={"Referer": "https://quote.eastmoney.com/"}, timeout=3)
    response.raise_for_status()
    data = response.json()["data"]
    if data["code"] != code or int(data["market"]) != int(sh):
        raise ValueError("东方财富返回的代码不匹配")
    return [row.split(",") for row in data["klines"]]


def china_daily(symbol):
    code, venue = symbol.split(".")
    sh = venue == "SS"
    with requests.Session() as session:
        session.trust_env = False
        session.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        routes = (
            ("腾讯财经", lambda: _tencent_rows(session, ("sh" if sh else "sz") + code)),
            ("东方财富", lambda: _eastmoney_rows(session, code, sh)),
        )
        for name, fetch in routes:
            try:
                data = pd.DataFrame(fetch(), columns=["time", "open", "close", "high", "low", "volume"])
                data.index = pd.to_datetime(data.pop("time"), format="%Y-%m-%d")
                data = data.apply(pd.to_numeric, errors="coerce")
                if data["close"].gt(0).any():
                    data.attrs.update(asset_type="EQUITY", source_detail=name)
                    return data
            except ERRORS:
                continue
    raise ValueError(f"暂未取得 {code} 的 A 股前复权日线，请核对股票代码或稍后刷新。")
