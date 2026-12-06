"""Select a data provider at process startup."""

from hashlib import sha256
from importlib import import_module
import json
import os

import yaml

from .base import BaseDataProvider
from ..data import HistoryStore, symbol_of
from ..paths import DATA, ROOT


def create_store(config_path=None, data_root=DATA):
    if config_path is None:
        override = data_root / "config.yaml"
        config_path = override if override.is_file() else ROOT / "config.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    config = config or {}
    selection = os.environ.get("WAVEDESK_PROVIDER", config.get("provider", "yahoo")).strip().lower()
    aliases = {"custom_template": "custom"}
    selection = aliases.get(selection, selection)
    if selection not in {"yahoo", "csv", "custom"}:
        raise ValueError("数据源只能选 yahoo、csv 或 custom。")
    options = config.get(selection, {})
    if selection == "yahoo":
        from .yahoo import YahooProvider
        provider = YahooProvider(hourly_symbols=tuple(map(symbol_of, options.get("hourly_symbols", ["SPY", "QQQ"]))),
                                 enable_futures_overnight=options.get("enable_futures_overnight", False) is True,
                                 proxy=(config.get("proxy") or "").strip())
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
    identity = sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()[:12]
    return HistoryStore(data_root / f"quotes_{selection}_{identity}.sqlite3", provider, name=selection)
