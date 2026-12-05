"""Copy this template into your own importable module and fill in the SDK calls."""

from .base import BaseDataProvider
from ..data import HistoryUnavailable


class CustomProvider(BaseDataProvider):
    hourly_symbols = frozenset({"SPY", "QQQ"})
    calendar = "XNYS"
    supports_24h = False

    def fetch_daily(self, symbol):
        # 富途 OpenD：请求 K_DAY，前复权 QFQ；把交易日 time_key 设为日期索引。
        # IBKR：显式选择合约、交易所和币种；核实 ADJUSTED_LAST 的可用性。
        # Polygon.io：聚合日线上游是否提供股息调整要单独核实；不能把仅拆股调整当作全前复权。
        raise HistoryUnavailable("请先在 config.yaml 的 custom.class 配置自己的数据源类。")

    def fetch_hourly(self, symbol):
        # 常规盘按交易所开盘时刻分桶；小时柱以开盘时刻为索引，提前收盘按日历截断。
        # 若供应商返回收盘标签，先转换成正确的开盘时刻；夏令时用 IANA 时区转换。
        # 全时段应按当地整点提供，only when supported 才将 supports_24h 设为 True。
        # 不补空柱，不用未完成柱替换历史数据。引擎按观测时间和柱结束时刻计算 is_forming。
        # SDK 和凭据由使用者自行配置，凭据从环境读取。
        return None
