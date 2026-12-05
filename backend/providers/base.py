from abc import ABC, abstractmethod

import pandas as pd


class BaseDataProvider(ABC):
    """Normalized input contract. Hourly timestamps denote bar opens."""

    supports_24h = False
    hourly_symbols: frozenset[str] = frozenset()
    calendar = "XNYS"

    def has_hourly(self, symbol: str) -> bool:
        return symbol in self.hourly_symbols

    @abstractmethod
    def fetch_daily(self, symbol: str) -> pd.DataFrame:
        """Return forward-adjusted OHLCV indexed by timezone-naive session dates."""

    def fetch_hourly(self, symbol: str) -> pd.DataFrame | None:
        """Optionally return OHLCV with a timezone-aware index of bar opens."""
        return None
