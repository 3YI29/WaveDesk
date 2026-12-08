"""WaveDesk's localhost JSON API and static app."""
import base64
import binascii
from datetime import datetime, timedelta, timezone
from itertools import count

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .data import HistoryUnavailable, QUICK, symbol_of
from .prices import price_decimals
from .providers.config import create_store
from .engine import PRESETS, analyze
from .gravity import GravityOptions, gravity_settings
from .paths import DATA, EXPORTS, ROOT

AUTO_REFRESH_AGE = timedelta(minutes=15)


class ChartExport(BaseModel):
    filename: str = Field(max_length=120, pattern=r"^WaveDesk_[A-Za-z0-9_-]+\.png$")
    png: str = Field(max_length=32_000_000)


def settings(
    preset: str = Query("standard", pattern="^(fine|standard|macro)$"),
    k3m: float | None = Query(None, ge=.2, le=8),
    k1m: float | None = Query(None, ge=.2, le=8),
    k1w: float | None = Query(None, ge=.2, le=8),
    k1d: float | None = Query(None, ge=.2, le=8),
    k4h: float | None = Query(None, ge=.2, le=8),
    k1h: float | None = Query(None, ge=.2, le=8),
    min_gap: int | None = Query(None, ge=1, le=20),
    etf_overlap: bool = False,
    gravity: GravityOptions = Depends(gravity_settings),
):
    factors, gap = PRESETS[preset]
    overrides = {"3M": k3m, "1M": k1m, "1W": k1w, "1D": k1d, "4H": k4h, "1H": k1h}
    factors = {level: value if value is not None else factors[level] for level, value in overrides.items()}
    return dict(factors=factors, gap=min_gap or gap, allow_etf_overlap=etf_overlap, gravity=gravity)


def create_app(store=None, clock=lambda: datetime.now(timezone.utc)):
    app = FastAPI(title="WaveDesk")
    store = store if store is not None else create_store()
    app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(ROOT / "frontend" / "index.html")

    @app.get("/api/health")
    def health():
        return {"app": "WaveDesk", "symbols": QUICK}

    @app.post("/api/export/chart")
    def export_chart(payload: ChartExport, request: Request):
        if request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "仅供 WaveDesk 页面导出。")
        try:
            blob = base64.b64decode(payload.png, validate=True)
        except binascii.Error as exc:
            raise HTTPException(400, "无法读取 PNG。") from exc
        if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(400, "无法读取 PNG。")
        EXPORTS.mkdir(parents=True, exist_ok=True)
        for serial in count(1):
            path = EXPORTS / (payload.filename if serial == 1 else f"{payload.filename[:-4]}_{serial}.png")
            try:
                with path.open("xb") as file:
                    file.write(blob)
                return {"path": str(path)}
            except FileExistsError:
                continue

    def calculate(symbol, config, refresh=False, if_stale=False, hourly=True):
        try:
            history = store.get(symbol_of(symbol), refresh=refresh and not if_stale, include_hourly=hourly)
            now = clock()
            age = AUTO_REFRESH_AGE
            stale = now - history.observed_at > age
            if history.hourly is not None:
                stale = stale or now - history.hourly.observed_at > age
            elif hourly and history.hourly_enabled:
                stale = True
            if refresh and if_stale and stale:
                history = store.get(history.symbol, refresh=True, include_hourly=hourly)
                now = clock()
            data = analyze(history, now, **config)
            data["auto_refresh_due"] = history.source in {"yahoo", "cn_direct", "cn_a", "crypto"} and stale and not refresh
            if history.source == "crypto":
                data.update(currency="USDT", price_precision=price_decimals(data["latest_close"]),
                            source=f"{history.source_detail} 现货 · 24/7", source_note="UTC 全天行情")
            if history.calendar == "XSHG":
                data["currency"] = "CNY"
            if history.source == "cn_a":
                data["source"] = f"{history.source_detail} · A 股前复权日线"
                data["source_note"] = "沪深 A 股 · 季 / 月 / 周 / 日"
            if not hourly and history.hourly_enabled:
                data["hourly_deferred"] = True
            if history.source == "cn_direct":
                line = history.source_detail or "国内数据源"
                unavailable = "已自动跳过 4H/1H" if store.name == "auto" else "仅提供日线以上"
                data["source_note"] = f"国内直连 · {line}日线（{unavailable}）"
            return data
        except HistoryUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/waves/{symbol}")
    def waves(symbol: str, hourly: bool = True, config=Depends(settings)):
        return calculate(symbol, config, hourly=hourly)

    @app.post("/api/waves/{symbol}/refresh")
    def refresh(symbol: str, if_stale: bool = False, hourly: bool = True, config=Depends(settings)):
        return calculate(symbol, config, refresh=True, if_stale=if_stale, hourly=hourly)

    return app


app = create_app()
