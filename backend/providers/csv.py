from pathlib import Path

import pandas as pd

from .base import BaseDataProvider
from ..data import FIELDS, HistoryUnavailable, symbol_of


class CSVProvider(BaseDataProvider):
    def __init__(self, directory: Path, *, calendar="XNYS", supports_24h=False):
        self.directory = directory.resolve()
        self.calendar = calendar
        self.supports_24h = supports_24h

    def _file(self, symbol, interval):
        path = (self.directory / f"{symbol_of(symbol)}_{interval}.csv").resolve()
        if path.parent != self.directory:
            raise ValueError("CSV 必须放在 data/csv 中。")
        return path

    @property
    def hourly_symbols(self):
        return frozenset(path.stem[:-3] for path in self.directory.glob("*_1h.csv"))

    def _read(self, symbol, timeframe):
        path = self._file(symbol, timeframe)
        try:
            rows = pd.read_csv(path, encoding="utf-8-sig")
        except (OSError, UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            raise HistoryUnavailable(f"无法读取 CSV：{path.name}") from exc
        if "time" not in rows or not all(field in rows for field in FIELDS):
            raise ValueError("CSV 必须包含 time,open,high,low,close,volume。")
        labels = rows.pop("time").astype(str)
        if timeframe == "1d":
            if not labels.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all():
                raise ValueError("日线 time 必须是交易日 YYYY-MM-DD。")
            index = pd.to_datetime(labels, format="%Y-%m-%d")
        else:
            if not labels.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$").all():
                raise ValueError("小时线 time 必须包含 Z 或明确的时区偏移。")
            index = pd.to_datetime(labels, format="ISO8601", utc=True)
        return rows.set_index(pd.DatetimeIndex(index))

    def fetch_daily(self, symbol):
        return self._read(symbol, "1d")

    def fetch_hourly(self, symbol):
        return self._read(symbol, "1h") if self._file(symbol, "1h").is_file() else None
