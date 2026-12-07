# WaveDesk

WaveDesk 是一个运行在本机的纯波浪看盘工具。用季线、月线、周线和日线从大到小看走势，数据源提供可靠小时行情时还可以细看 4H 和 1H。首页的示例是 SPY、QQQ、DIA 和 IWM。

直接输入沪深股票的 6 位代码，例如 `600519`（贵州茅台）或 `000001`（平安银行），即可看季、月、周、日四级波浪。内置线路优先用腾讯财经前复权日线，东方财富备用，行情单独缓存。图表按北京时间 15:00 和沪深交易日历确认日线，价格显示人民币。若使用 `csv` 或 `custom`，仍以选定的数据文件或插件为准。

输入 `BTC`、`ETH`、`SOL` 或 `PEPE` 可以看对应的 USDT 现货。其他币种可输入 `WIF-USDT` 或 `CRYPTO:WIF`。同名美股用 `US:` 明确指定，例如 `US:BTC`。内置行情优先用 Binance，失败时整套切到 OKX，同一图表的数据始终来自同一家交易所。两家均使用免密钥的公开行情，复用 `proxy` 配置。

币圈图表按 UTC 运行，周末照常。日线从交易所可用的最早日期开始，4H 最多取 730 天，1H 最多取 365 天。`auto` 和 `cn_direct` 都允许加密币使用六个周期，Yahoo 的连通情况只影响美股。交易所没有上线对应 USDT 现货或暂时缺报价时，界面会提示或显示已有行情。缺原生 4H 柱时，可用同一交易所已有的 1H 柱合成。

新币会按季 → 月 → 周 → 日 → 4H → 1H 逐级挑选起算周期。日线或 4H 独立起算需要至少 20 根已收盘柱和 2 个确认拐点。1H 未满 20 根时先显示 K 线，等有可确认结构再显示浪标与推演。必要时会自动加载小时行情，直接打开能开始数浪的周期。

- 已确认的拐点按收盘后可用的数据计算。正在走的柱和待确认摆动会单独标示。
- 反转门槛按相对波动计算。沪深个股停牌时，周、月、季线仍用当期实际交易数据合成。大周期尚未收盘时，破位可继续看红色防守路径；超出已公布交易日历的横轴日期仅作示意。
- 主图可以同时看大一级主浪和当前周期的小浪，并提供 7 档斐波那契标尺。
- 三种走势方案分别展示条件、目标区和防守线。灵敏度可以在精细、标准、宏观之间切换。
- 右上角可导出高清 PNG，结果保存到项目内的 `data/exports/`。

## 3 分钟快速上手

1. 打开 [GitHub Releases](https://github.com/3YI29/WaveDesk/releases/latest)，下载与系统匹配的便携包，完整解压到可写目录。
2. Windows x64 打开 `WaveDesk.exe`。Apple Silicon Mac 打开 `WaveDesk.app`。Linux x64 在解压目录运行 `./WaveDesk`。三个便携包均内置 Python，默认自动选择行情线路。
3. 在顶部切换标的。`1`–`6` 依次对应季、月、周、日、4H、1H，小时数据可用时才会打开相应周期。`F` 聚焦当前浪，`R` 刷新，右上角相机导出高清图。

看盘时先看右侧的多级串联，确定大方向和防守线。再看主图的大浪套小浪和斐波那契黄金分割区，最后对照右下角三套方案。浪标太密或太少，就点「参数设置」，切换精细、标准或宏观。

## 便携包与源码启动

| 系统 | 便携包 | 从源码启动 |
| --- | --- | --- |
| Windows x64 | `Windows-x64.zip`。可解压到中文路径。 | 双击 `WaveDesk.vbs` 或运行 `start_wave_desk.bat`。也可运行 `创建快捷方式.bat` 生成桌面快捷方式。 |
| macOS Apple Silicon | `macOS-arm64.zip`。应用数据写入 `~/Library/Application Support/WaveDesk`。 | 先装 Python 3.10+，在项目目录运行 `sh start_wave_desk.sh`。Intel Mac 可用源码方式。 |
| Linux x64 | `Linux-x64.tar.gz`。使用桌面会话和系统浏览器。旧发行版若遇到 glibc 版本不兼容，可使用源码方式。 | 先装 Python 3.10+ 和系统的 venv 组件，在项目目录运行 `sh start_wave_desk.sh`。 |

WaveDesk 不捆绑浏览器内核。双击便携程序或运行源码启动器，会启动本地服务，再用你的系统默认浏览器打开。关闭全部 WaveDesk 标签页后，本地服务会在 10 秒后自行退出。想马上结束，可以点页面顶部的「退出服务」，同次启动打开的所有标签页会一起停止。浏览器尚未打开时，程序最多等 60 秒。

在 `config.yaml` 中，`app_browser: default` 和 `auto` 都使用系统默认浏览器。若希望单独指定 Chrome，可以设置 `app_browser: chrome`。找不到 Chrome 时仍使用默认浏览器。Windows 和 Linux 便携版将日志与缓存放在解压目录的 `data/`。便携版支持在应用数据目录内放置 `config.yaml` 覆盖默认设置。源码启动会创建 `.venv` 并安装 Python 依赖。

macOS 便携包采用构建器的临时签名，尚无 Apple Developer ID 签名与公证。核对来源和校验值后，旧版系统可能支持在 Finder 右键「打开」。若系统提供「仍要打开」，可按 [Apple 官方指南](https://support.apple.com/zh-cn/102445) 对该应用单独确认。Windows 如果连 EXE 本身都被系统策略拦截，请按系统或组织的规则处理。

### 更新 WaveDesk

从 v1.0.6 起，打开 WaveDesk 后会在后台检查 GitHub Release。若有新版，顶部会显示「有新版」。选择「一键自动更新」后才会下载，程序会核对安装包的大小和 SHA-256，再重启。自动更新适用于对应架构的便携版，需要对原安装目录有写权限。

手动更新时，先关闭 WaveDesk，保留原目录的 `data/` 和 `config.yaml`，再用新版替换程序文件。macOS 的用户数据和自定义配置位于 `~/Library/Application Support/WaveDesk`，替换 `.app` 即可。v1.0.5 及以前的版本请先手动升到支持更新的版本。源码启动也可以通过提醒打开下载页。

开发者可用 `python -m pip install -r requirements-dev.txt` 安装测试依赖，再执行 `python -m pytest`。测试使用合成行情，无需联网。

## 不用富途 OpenD，怎么看小时线与夜盘

自动模式选用 Yahoo 时无需券商账号。默认所有美股都可以点开 4H/1H 按需取行情，软件用本地 SQLite 缓存。Yahoo 提供的盘前、盘后和原生夜盘照常显示。美东 23 小时交易按 `21:00–04:00` 识别隔夜时段，`20:00–21:00` 维护留空，跨午夜的 4H 柱仍在 `00:00` 收完。

SPY 和 QQQ 的已结束夜盘小时缺少原生报价时，可分别用 `ES=F` 和 `NQ=F` 补位。换算使用已收盘、同一时刻的 ETF 与期货收盘价之比，已有 ETF 报价优先。其他标的在上游缺报价时留空。只想看原生 ETF 行情，可将 `yahoo.enable_futures_overnight` 设为 `false` 后重启。

### 国内直连与自动切换

默认 `provider: auto`。页面先打开，首次读行情时最多等 1.5 秒探测 Yahoo。Yahoo 不通时尝试东方财富，必要时改用腾讯财经。国内直连仅提供美股前复权日线，用于季、月、周、日四级分析。行情起点和价格口径取决于供应商，可能与 Yahoo 有差异。

可设置 `provider: cn_direct` 固定走国内直连。美股 4H/1H 和夜盘仍需可连通的 Yahoo（可用代理），或能提供对应小时行情的自定义券商数据源。加密币照常走 Binance / OKX 现货线路。

在 `config.yaml` 顶层填入 `proxy: "http://127.0.0.1:7890"`，端口改为代理软件实际使用的端口，然后重启。Windows 留空时优先读取已启用的系统代理。只使用浏览器扩展或自动代理脚本时，可手动填写本地代理地址，或检查代理的 TUN 模式是否覆盖 WaveDesk。macOS 和 Linux 也可使用 `HTTPS_PROXY`。

走 Yahoo 时，首选连接失败会尝试 Yahoo 的两个 Chart 接口。若刷新失败但有本地缓存，图表会继续显示已保存的行情。上游限流时可稍后再试。

## 接入自己的数据源

在 `config.yaml` 设置 `provider`，或用环境变量 `WAVEDESK_PROVIDER` 覆盖。每种数据源使用独立缓存，均位于项目的 `data/`。

| 数据源 | 配置方式 |
| --- | --- |
| `auto` | 默认。优先选择可用的 Yahoo，无法连接时改用国内直连。 |
| `cn_direct` | 东方财富优先、腾讯财经备用。仅提供美国交易日的日线，小时级别停用。 |
| `yahoo` | 固定使用 Yahoo Finance。`yahoo.hourly_symbols: all_us` 默认开放美股小时线，也可填自定义代码列表。期货补位由 `enable_futures_overnight` 控制。 |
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
