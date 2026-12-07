"""Shanghai and Shenzhen A shares, with their own cache and trading calendar."""
from .base import BaseDataProvider
from ..china import china_daily
from ..data import HistoryUnavailable


class ChinaAProvider(BaseDataProvider):
    calendar = "XSHG"

    def fetch_daily(self, symbol):
        try:
            return china_daily(symbol)
        except ValueError as exc:
            raise HistoryUnavailable(str(exc)) from exc
