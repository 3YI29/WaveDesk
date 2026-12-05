# WaveDesk

WaveDesk 是一个运行在本机的纯波浪看盘工具。用季线、月线、周线和日线从大到小看走势，数据源提供可靠小时行情时还可以细看 4H 和 1H。首页的示例是 SPY、QQQ、DIA 和 IWM。

- 已确认的拐点按收盘后可用的数据计算。正在走的柱和待确认摆动会单独标示。
- 主图可以同时看大一级主浪和当前周期的小浪，并提供 7 档斐波那契标尺。
- 三种走势方案分别展示条件、目标区和防守线。灵敏度可以在精细、标准、宏观之间切换。
- 右上角可导出高清 PNG，结果保存到项目内的 `data/exports/`。

## 3 分钟快速上手

1. 下载源码，准备 Windows、Python 3.10 或以上版本，以及 Microsoft Edge WebView2 Runtime。
2. 已有 `WaveDesk.lnk` 就双击启动。刚下载源码时先运行 `创建快捷方式.bat` 生成它，也可直接双击 `WaveDesk.vbs`，或运行 `start_wave_desk.bat` 打开本地网页版。首次运行会自动安装依赖，默认使用 Yahoo 行情。
3. 在顶部切换标的。`1`–`6` 依次对应季、月、周、日、4H、1H，小时数据可用时才会打开相应周期。`F` 聚焦当前浪，`R` 刷新，右上角相机导出高清图。

看盘时先看右侧的多级串联，确定大方向和防守线。再看主图的大浪套小浪和斐波那契黄金分割区，最后对照右下角三套方案。浪标太密或太少，就点「参数设置」，切换精细、标准或宏观。

开发者可用 `python -m pip install -r requirements-dev.txt` 安装测试依赖，再执行 `python -m pytest`。测试使用合成行情，无需联网。

## 不用富途 OpenD，怎么看 SPY 和 QQQ 的夜盘

默认 Yahoo 模式无需券商账号。程序优先用 ETF 自己的报价，在美东 `20:00–04:00` 等缺少报价的时段，用 `ES=F` 对应 SPY、`NQ=F` 对应 QQQ。它用同一时刻已经收盘的 ETF 与期货价格算出比值，再换算后续期货价格，尽量接上 ETF 的价格尺度。

默认已开启这项补齐，4H 和 1H 会显示数据源能覆盖的全天时段。映射柱是期货代理价，休市、维护或上游缺报价时留空。只想看 Yahoo 提供的 ETF 行情，可在 `config.yaml` 把 `yahoo.enable_futures_overnight` 改为 `false`，然后重启。

## 接入自己的数据源

在 `config.yaml` 设置 `provider`，或用环境变量 `WAVEDESK_PROVIDER` 覆盖。每种数据源使用独立缓存，均位于项目的 `data/`。

| 数据源 | 配置方式 |
| --- | --- |
| `yahoo` | 默认使用 Yahoo Finance 的前复权日线。可在 `yahoo.hourly_symbols` 指定使用小时线的美股标的，期货代理由 `enable_futures_overnight` 控制。 |
| `csv` | 把 `代码_1d.csv` 和可选的 `代码_1h.csv` 放进 `data/csv/`，例如 `00700.HK_1d.csv` 或 `BTC-USD_1h.csv`。在 `csv.calendar` 选择标的所属交易日历，例如 `XNYS`、`XHKG`、`XSHG`、`CMES` 或 `24/7`。一次运行使用一个 CSV 日历配置。 |
| `custom` | 参考 `backend/providers/custom_template.py`，继承 `BaseDataProvider`，再把 `custom.class` 或 `WAVEDESK_CUSTOM_PROVIDER` 设置为自己的 `module:Class`。模板列出富途 OpenD、IBKR 与 Polygon 接入时的注意点。SDK 和凭据由用户提供。 |

### 换成券商提供的 23 小时原生夜盘

随美股交易场所陆续推进 23/5，有夜盘行情权限的用户可以接入 IBKR、Polygon、Alpaca 或富途 OpenD 等来源。先确认所用接口覆盖对应 ETF 的夜盘历史。把 [数据源模板](backend/providers/custom_template.py) 接到自己的 API，再在 `config.yaml` 选 `custom` 并填入类名。已有本地行情文件时可改选 `csv`。切换后，图表直接读入供应商返回的 ETF 柱，实际覆盖以该来源为准。后续版本会继续扩展数据源接入。 [Nasdaq 23/5 说明](https://www.nasdaq.com/docs/nasdaq-global-trading-hours-faqs-for-issuers)

CSV 使用 UTF-8，列名为 `time,open,high,low,close,volume`。

```csv
time,open,high,low,close,volume
2026-11-25,101.0,104.5,100.0,103.0,420000
```

日线 `time` 是交易日日期，OHLC 应由数据源统一进行前复权。小时线 `time` 是柱的开盘时间，必须提供 `Z` 或明确的 UTC 偏移，例如 `2026-11-25T09:30:00-05:00`。常规盘按交易日历的开盘、午休与收盘分桶。数据已对齐当地整点且确有延长时段覆盖时，可将 `supports_24h` 设为 `true`。缺失的时段留空，软件根据观测时钟与柱结束时刻标识未完结柱。Yahoo 的跨午夜代理行情、供应商复权版本和缓存更新都可能影响比较。

## 许可与用途

项目代码采用 MIT License。前端所含的 Lightweight Charts 和字体保留各自的许可，详见 `frontend/vendor/`。

本工具仅供历史数据结构研究和学习参考，不构成任何投资建议。波浪划分、目标位与防守线反映所用数据和模型口径，实盘成交和风险由使用者自行判断。下载与再分发数据须遵守对应行情源的许可和条款。
