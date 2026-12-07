"""Keyless Binance and OKX spot candles, cached by venue and UTC interval."""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from threading import Lock
from time import sleep

import pandas as pd
import requests

from ..data import FIELDS, History, HistoryUnavailable, HourlyHistory, normalize

BINANCE = ("https://data-api.binance.vision", "https://api.binance.com")
OKX = "https://www.okx.com"
OKX_BARS = {"1d": "1Dutc", "4h": "4H", "1h": "1H"}
FREQUENCY = {"1d": "1D", "4h": "4h", "1h": "1h"}
WINDOW = {"1h": 365, "4h": 730}
VENUES = ("Binance", "OKX")


def timestamp_ms(stamp):
    return pd.Timestamp(stamp).value // 1_000_000


def json_response(session, url, params):
    result = session.get(url, params=params, timeout=(3, 6))
    result.raise_for_status()
    return result.json()


def binance_page(session, symbol, interval, start, end):
    for host in BINANCE:
        try:
            rows = json_response(session, host + "/api/v3/klines", dict(
                symbol=symbol.replace("-", ""), interval=interval, startTime=start, endTime=end, limit=1000))
            if not isinstance(rows, list):
                raise HistoryUnavailable("Binance 未返回该交易对的 K 线。")
            return rows
        except requests.HTTPError as error:
            if error.response.status_code in {400, 418, 429, 451}:
                break
        except (requests.RequestException, ValueError):
            continue
    raise HistoryUnavailable("Binance 现货接口暂不可用。")


def binance_rows(session, symbol, interval, start, end):
    rows = []
    step = pd.Timedelta(FREQUENCY[interval]).value // 1_000_000
    while start <= end:
        page = binance_page(session, symbol, interval, start, end)
        if not page:
            break
        final = int(page[-1][0])
        if final < start:
            raise HistoryUnavailable("Binance 分页没有前进。")
        rows.extend(row for row in page if start <= int(row[0]) <= end)
        start = final + step
        if len(page) < 1000:
            break
    return rows


def okx_rows(session, symbol, interval, start, end):
    # The OKX cursor is exclusive and pages backwards from the latest candle.
    rows = []
    cursor = None
    for _ in range(120):
        params = dict(instId=symbol, bar=OKX_BARS[interval], limit=300)
        route = "candles" if cursor is None else "history-candles"
        if cursor is not None:
            params["after"] = cursor
            sleep(.11)  # Leave room under the public history endpoint's IP limit.
        result = json_response(session, f"{OKX}/api/v5/market/{route}", params)
        if result.get("code") != "0" or not isinstance(result.get("data"), list):
            raise HistoryUnavailable("OKX 未返回该交易对的 K 线。")
        page = result["data"]
        if not page:
            return rows
        oldest = min(int(row[0]) for row in page)
        if cursor is not None and oldest >= cursor:
            raise HistoryUnavailable("OKX 分页没有前进。")
        rows.extend(row for row in page if start <= int(row[0]) <= end)
        if oldest <= start:
            return rows
        cursor = oldest
    raise HistoryUnavailable("OKX 历史行情超出分页范围。")


def candle_frame(rows, interval, now, *, okx=False):
    frequency = FREQUENCY[interval]
    duration = pd.Timedelta(frequency)
    records = {}
    for row in rows:
        opened = pd.Timestamp(int(row[0]), unit="ms", tz="UTC")
        if opened > now or opened != opened.floor(frequency):
            continue
        if okx and row[8] != "1" and opened + duration <= now:
            continue
        records[opened] = row[1:6]
    times = pd.DatetimeIndex(records, tz="UTC")
    # Crypto daily files contain UTC labels, not New York session dates.
    frame = pd.DataFrame(records.values(), columns=FIELDS,
                         index=times.tz_localize(None) if interval == "1d" else times)
    return normalize(frame, hourly=interval != "1d", clean_extended=False)


class CryptoStore:
    def __init__(self, path, proxies):
        self.path, self.proxies = path, proxies
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS crypto_bars (
                    symbol TEXT, venue TEXT, interval TEXT, observed TEXT, data TEXT,
                    PRIMARY KEY (symbol, venue, interval)
                );
                CREATE TABLE IF NOT EXISTS crypto_venue (symbol TEXT PRIMARY KEY, venue TEXT);
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def read(self, symbol, venue, intervals):
        placeholders = ",".join("?" for _ in intervals)
        with closing(self.connect()) as db:
            rows = db.execute(f"""SELECT interval, observed, data FROM crypto_bars
                                  WHERE symbol=? AND venue=? AND interval IN ({placeholders})""",
                              (symbol, venue, *intervals)).fetchall()
        entries = {}
        for interval, observed, text in rows:
            values = json.loads(text)
            index = pd.to_datetime(values["times"], utc=interval != "1d")
            entries[interval] = (pd.DataFrame(values["prices"], index=index, columns=FIELDS),
                                 datetime.fromisoformat(observed))
        return entries

    def preferred(self, symbol):
        with closing(self.connect()) as db:
            row = db.execute("SELECT venue FROM crypto_venue WHERE symbol=?", (symbol,)).fetchone()
        return row[0] if row else None

    def write(self, symbol, venue, changed):
        rows = [(symbol, venue, interval, observed.isoformat(), json.dumps({
            "times": [t.isoformat() for t in bars.index], "prices": bars.to_numpy().tolist(),
        }, separators=(",", ":"))) for interval, (bars, observed) in changed.items()]
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO crypto_bars VALUES (?,?,?,?,?)", rows)
            db.execute("INSERT OR REPLACE INTO crypto_venue VALUES (?,?)", (symbol, venue))

    def fetch(self, session, venue, symbol, interval, existing):
        now = pd.Timestamp.now(tz="UTC")
        retention = now.floor(interval) - pd.Timedelta(days=WINDOW[interval]) if interval in WINDOW else None
        # Re-read the last slot, since its prior snapshot may have been forming.
        start = timestamp_ms(existing.index[-1]) if existing is not None else 0
        if retention is not None:
            start = max(start, timestamp_ms(retention))
        load = binance_rows if venue == "Binance" else okx_rows
        rows = load(session, symbol, interval, start, timestamp_ms(now))
        frame = candle_frame(rows, interval, now, okx=venue == "OKX")
        if frame.empty or (existing is not None and frame.index[-1] < existing.index[-1]):
            raise HistoryUnavailable(f"{venue} 暂无可用的 {symbol} {interval} 行情。")
        if existing is not None:
            # Do not promote an old partial candle to closed if the exchange
            # hasn't confirmed it in the refresh response.
            boundary = pd.Timestamp(start, unit="ms", tz="UTC")
            if interval == "1d":
                boundary = boundary.tz_localize(None)
            frame = pd.concat([existing.loc[existing.index < boundary], frame])
        if retention is not None:
            frame = frame.loc[retention:]
        return frame, now.to_pydatetime()

    def history(self, symbol, venue, entries, cached, warning=None):
        daily, observed = entries["1d"]
        data = History(symbol, daily, observed, "CRYPTO", "crypto", cached, warning,
                       calendar="24/7", hourly_enabled=True, source_detail=venue)
        if "1h" in entries or "4h" in entries:
            empty = pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([], tz="UTC"))
            hours, h1_observed = entries.get("1h", (empty, entries.get("4h", (None, observed))[1]))
            four, h4_observed = entries.get("4h", (None, None))
            data.hourly = HourlyHistory(hours, h1_observed, cached, True, four_hours=four,
                                        four_observed_at=h4_observed, default_source=venue.lower())
        return data

    def get(self, symbol, refresh=False, *, cache_only=False, include_hourly=True):
        intervals = ("1d", "4h", "1h") if include_hourly else ("1d",)
        venue = self.preferred(symbol)
        if venue and not refresh:
            cached = self.read(symbol, venue, intervals)
            if all(interval in cached for interval in intervals):
                return self.history(symbol, venue, cached, True)
        with self.lock:
            venue = self.preferred(symbol)
            fallback = None
            fallback_score = 0
            # Reuse the current venue for an on-demand expansion. A refresh gives
            # Binance another chance and replaces the view as a whole on failover.
            order = (venue, *[item for item in VENUES if item != venue]) if venue and not refresh else VENUES
            for exchange in order:
                entries = self.read(symbol, exchange, intervals)
                changed = {}
                failed = False
                if not cache_only:
                    with requests.Session() as session:
                        session.trust_env = False
                        session.proxies.update(self.proxies)
                        for interval in intervals:
                            if refresh or interval not in entries:
                                try:
                                    existing = entries.get(interval, (None, None))[0]
                                    changed[interval] = self.fetch(session, exchange, symbol, interval, existing)
                                except (HistoryUnavailable, requests.RequestException, ValueError, IndexError, KeyError, TypeError):
                                    failed = True
                    if not failed:
                        self.write(symbol, exchange, changed)
                        return self.history(symbol, exchange, {**entries, **changed}, not changed)
                available = {**entries, **changed}
                score = len(available) * 2 + int(bool(changed))
                if "1d" in available and score > fallback_score:
                    fallback = exchange, available, changed
                    fallback_score = score
            if fallback:
                exchange, available, changed = fallback
                if changed:
                    self.write(symbol, exchange, changed)
                message = ("交易所暂未提供全部周期，已显示可用的现货行情。" if len(available) < len(intervals)
                           else "交易所暂时无法刷新全部周期，已保留可用行情。")
                return self.history(symbol, exchange, available, not changed, message)
        raise HistoryUnavailable(f"Binance 和 OKX 暂无 {symbol} 可用现货行情，请检查代码、代理或稍后重试。")
