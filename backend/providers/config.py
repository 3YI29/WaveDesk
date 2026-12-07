"""Select a data provider at process startup."""

from hashlib import sha256
from importlib import import_module
import json
import os

import yaml

from .base import BaseDataProvider
from ..data import HistoryStore, symbol_of
from ..paths import DATA, ROOT


def cached_store(data_root, name, provider, options):
    identity = sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()[:12]
    return HistoryStore(data_root / f"quotes_{name}_{identity}.sqlite3", provider, name=name)


def enable_other_markets(store, data_root, proxy):
    from .cn_a import ChinaAProvider
    from .crypto import CryptoStore
    from .yahoo_chart import yahoo_proxies
    store.a_shares = cached_store(data_root, "cn_a", ChinaAProvider(), {})
    store.crypto = CryptoStore(data_root / "quotes_crypto.sqlite3", yahoo_proxies(proxy))
    return store


def create_store(config_path=None, data_root=DATA):
    if config_path is None:
        override = data_root / "config.yaml"
        config_path = override if override.is_file() else ROOT / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    config = config or {}
    selection = os.environ.get("WAVEDESK_PROVIDER", config.get("provider", "auto")).strip().lower()
    aliases = {"custom_template": "custom"}
    selection = aliases.get(selection, selection)
    if selection not in {"auto", "yahoo", "cn_direct", "csv", "custom"}:
        raise ValueError("数据源只能选 auto、yahoo、cn_direct、csv 或 custom。")
    options = config.get(selection, {})
    proxy = (config.get("proxy") or "").strip()
    if selection in {"yahoo", "auto"}:
        from .yahoo import YahooProvider
        yahoo_options = config.get("yahoo", {})
        requested = yahoo_options.get("hourly_symbols", "all_us")
        # Recognize the default shipped before 1.0.7, including installations
        # whose config.yaml was intentionally kept by the updater.
        unrestricted = requested == "all_us" or requested == ["SPY", "QQQ"]
        provider = YahooProvider(hourly_symbols=None if unrestricted else tuple(map(symbol_of, requested)),
                                 enable_futures_overnight=yahoo_options.get("enable_futures_overnight", True) is True,
                                 proxy=proxy)
        cache_options = {**yahoo_options, "hourly_symbols": ["SPY", "QQQ"]} if requested == "all_us" and "hourly_symbols" in yahoo_options else yahoo_options
        yahoo = enable_other_markets(cached_store(data_root, "yahoo", provider, cache_options), data_root, proxy)
        if selection == "yahoo":
            return yahoo
        from .auto import AutoHistoryStore
        from .cn_direct import ChinaDirectProvider
        return AutoHistoryStore(yahoo, cached_store(data_root, "cn_direct", ChinaDirectProvider(), {}))
    elif selection == "cn_direct":
        from .cn_direct import ChinaDirectProvider
        return enable_other_markets(cached_store(data_root, selection, ChinaDirectProvider(), options), data_root, proxy)
    elif selection == "csv":
        from .csv import CSVProvider
        provider = CSVProvider(data_root / "csv", calendar=options.get("calendar", "XNYS"),
                               supports_24h=options.get("supports_24h", False) is True)
    else:
        target = os.environ.get("WAVEDESK_CUSTOM_PROVIDER", options.get("class", "backend.providers.custom_template:CustomProvider"))
        module, separator, class_name = target.partition(":")
        if not separator or not module or not class_name:
            raise ValueError("custom.class 格式为 module:Class。")
        provider_class = getattr(import_module(module), class_name)
        if not isinstance(provider_class, type) or not issubclass(provider_class, BaseDataProvider):
            raise ValueError("自定义数据源须继承 BaseDataProvider。")
        provider = provider_class()
        options = {**options, "class": target}
    return cached_store(data_root, selection, provider, options)
