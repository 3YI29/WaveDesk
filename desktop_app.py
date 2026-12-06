"""Desktop and browser frontends for the same localhost service."""
import json
import logging
import os
import socket
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener

import uvicorn
from backend.browser import open_browser
from backend.paths import DATA, configure_runtime
from backend.session import TabSession

HOST = "127.0.0.1"


class LocalServer:
    def __init__(self, app):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                self.listener.bind((HOST, 8765))
            except OSError:
                self.listener.bind((HOST, 0))
            port = self.listener.getsockname()[1]
            self.url = f"http://{HOST}:{port}"
            self.server = uvicorn.Server(uvicorn.Config(
                app, host=HOST, port=port, log_config=None, access_log=False,
                timeout_graceful_shutdown=3, ws="websockets-sansio",
                ws_ping_interval=2, ws_ping_timeout=5, proxy_headers=False,
            ))
        except BaseException:
            self.listener.close()
            raise
        self.thread = Thread(target=self.server.run, kwargs={"sockets": [self.listener]},
                             daemon=True, name="WaveDesk API")

    def __enter__(self):
        self.thread.start()
        deadline = monotonic() + 12
        while not self.server.started and self.thread.is_alive() and monotonic() < deadline:
            sleep(.025)
        if not self.server.started:
            self.close()
            raise RuntimeError("本地行情服务启动失败。")
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.server.should_exit = True
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            self.server.force_exit = True
            self.thread.join(timeout=1)
        self.listener.close()


def smoke_check(url, symbol=None):
    http = build_opener(ProxyHandler({}))
    with http.open(url + "/api/health", timeout=5) as response:
        if json.load(response).get("app") != "WaveDesk":
            raise RuntimeError("Unexpected HTTP server")
    with http.open(url + "/static/app.js", timeout=5) as response:
        if not response.read(1):
            raise RuntimeError("Application static assets are missing")
    if symbol:
        with http.open(url + "/api/waves/" + symbol, timeout=90) as response:
            waves = json.load(response)
        if waves.get("symbol") != symbol or not waves.get("levels", {}).get("1D"):
            raise RuntimeError("No daily data for " + symbol)
        logging.info("%s levels: %s", symbol, ", ".join(waves["levels"]))


def run_desktop(directory, args=()):
    from backend.main import create_app

    session = TabSession(directory)
    app = create_app()
    session.install(app)
    with LocalServer(app) as server:
        logging.info("WaveDesk available at %s", server.url)
        if args and args[0] == "--self-test":
            smoke_check(server.url, args[1] if len(args) > 1 else None)
            return
        session.arm()
        Thread(target=open_browser, args=(server.url, directory), daemon=True).start()
        session.wait(server.thread.is_alive)


def main():
    try:
        configure_runtime()
        logging.basicConfig(filename=DATA / "desktop.log", encoding="utf-8", level=logging.INFO)
        if sys.stderr is None:
            sys.stderr = sys.stdout = (DATA / "desktop.log").open("a", encoding="utf-8")
        run_desktop(DATA, sys.argv[1:])
    except KeyboardInterrupt:
        return 0
    except Exception:
        logging.exception("WaveDesk startup failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
