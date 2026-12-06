"""Keep the loopback service alive while at least one browser tab is connected."""
import json
from os import getpid
from threading import Event, Lock
from time import monotonic

from fastapi import HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse


def same_origin(connection):
    origin = f"http://127.0.0.1:{connection.scope['server'][1]}"
    return (connection.headers.get("origin") == origin
            and connection.headers.get("host") == origin.removeprefix("http://"))


class TabSession:
    def __init__(self, directory, *, idle_timeout=10, startup_timeout=60, clock=monotonic):
        self.path = directory / "state.json"
        self.idle_timeout = idle_timeout
        self.startup_timeout = startup_timeout
        self.clock = clock
        self.lock = Lock()
        self.settings_lock = Lock()
        self.closed = Event()
        self.tabs = 0
        self.deadline = None

    def arm(self):
        with self.lock:
            if self.deadline is None:
                self.deadline = self.clock() + self.startup_timeout

    def expired(self):
        with self.lock:
            if self.tabs == 0 and self.deadline is not None and self.clock() >= self.deadline:
                self.closed.set()
            return self.closed.is_set()

    def wait(self, is_alive, hold=lambda: False):
        while is_alive() and not self.closed.is_set() and (hold() or not self.expired()):
            self.closed.wait(.1)

    def preferences(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")).get("preferences", {})
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def install(self, app):
        @app.get("/api/session", include_in_schema=False)
        def status():
            return JSONResponse({"preferences": self.preferences()}, headers={"Cache-Control": "no-store"})

        @app.put("/api/session/preferences", include_in_schema=False)
        def preferences(request: Request, data: dict):
            if not same_origin(request):
                raise HTTPException(403, "仅供 WaveDesk 页面保存设置。")
            payload = json.dumps({"preferences": data}, ensure_ascii=False)
            if len(payload.encode("utf-8")) > 16_000:
                raise HTTPException(413, "设置超出大小限制。")
            with self.settings_lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.path.with_suffix(f".{getpid()}.tmp")
                temporary.write_text(payload, encoding="utf-8")
                temporary.replace(self.path)
            return {"saved": True}

        @app.websocket("/api/session/tab")
        async def tab(socket: WebSocket):
            with self.lock:
                accepted = same_origin(socket) and not self.closed.is_set()
                if accepted:
                    self.tabs += 1
            if not accepted:
                await socket.close(code=1008)
                return
            try:
                await socket.accept()
                # Uvicorn sends protocol heartbeats. The browser answers even
                # when background tabs have their JavaScript timers throttled.
                async for _ in socket.iter_text():
                    pass
            finally:
                with self.lock:
                    self.tabs -= 1
                    if not self.tabs:
                        self.deadline = self.clock() + self.idle_timeout

        @app.post("/api/shutdown", include_in_schema=False)
        def shutdown(request: Request):
            if not same_origin(request):
                raise HTTPException(403, "仅供 WaveDesk 页面退出服务。")
            self.closed.set()
            return {"stopped": True}
