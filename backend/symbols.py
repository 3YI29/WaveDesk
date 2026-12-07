"""Keep automatic spot aliases separate from stock and file-provider codes."""
import re

SPOT_ALIASES = frozenset({"BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "SUI", "PEPE"})


def crypto_symbol(value: str) -> str | None:
    value = value.strip().upper()
    force = value.startswith("CRYPTO:")
    code = value.removeprefix("CRYPTO:")
    if code.endswith("USDT"):
        base = code[:-4].removesuffix("-")
    elif force or code in SPOT_ALIASES:
        base = code
    else:
        return None
    return f"{base}-USDT" if re.fullmatch(r"[A-Z0-9]{1,18}", base) else None
