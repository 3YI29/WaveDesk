"""Desktop and browser frontends for the same localhost service."""
from contextlib import closing
from http.client import HTTPConnection
import json
import logging
import os
from pathlib import Path
import socket
import sys
from threading import Thread
from time import monotonic, sleep

from backend.paths import DATA, configure_runtime

HOST = "127.0.0.1"


class LocalServer:
    def __init__(self, app):
        import uvicorn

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
    def get(path, timeout=5):
        with closing(HTTPConnection(url.removeprefix("http://"), timeout=timeout)) as client:
            client.request("GET", path)
            with client.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError(f"WaveDesk self-test returned HTTP {response.status} for {path}")
                return response.read()

    if json.loads(get("/api/health")).get("app") != "WaveDesk":
        raise RuntimeError("Unexpected HTTP server")
    if not get("/static/app.js"):
        raise RuntimeError("Application static assets are missing")
    if symbol:
        waves = json.loads(get("/api/waves/" + symbol, timeout=90))
        if waves.get("symbol") != symbol or not waves.get("levels", {}).get("1D"):
            raise RuntimeError("No daily data for " + symbol)
        logging.info("%s levels: %s", symbol, ", ".join(waves["levels"]))


def show_windows_message(title, message):
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10030)
        except OSError:
            logging.exception("Could not display the WaveDesk diagnostic dialog")


def launch_browser(url, directory):
    from backend.browser import open_browser

    if not open_browser(url, directory):
        message = f"默认浏览器未能打开。请在启动后 60 秒内，把这个地址粘贴到浏览器：\n\n{url}"
        show_windows_message("WaveDesk 已启动", message)


def run_desktop(directory, args=()):
    from backend.main import create_app
    from backend.session import TabSession
    from backend.updates import ReleaseUpdater, cleanup_update

    session = TabSession(directory)
    app = create_app()
    session.install(app)
    updater = ReleaseUpdater(directory, session.closed.set)
    updater.install_routes(app)
    with LocalServer(app) as server:
        logging.info("WaveDesk available at %s", server.url)
        if args and args[0] == "--self-test":
            smoke_check(server.url, args[1] if len(args) > 1 else None)
            return
        session.arm()
        if len(args) == 2 and args[0] == "--update-ready":
            smoke_check(server.url)
            cleanup_update(directory, Path(args[1]))
        updater.check()
        Thread(target=launch_browser, args=(server.url, directory), daemon=True).start()
        session.wait(server.thread.is_alive, updater.busy)


def main():
    interactive = not sys.argv[1:]
    log_path = DATA / "desktop.log"
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--update-helper":
            from backend.updates import helper_main
            return helper_main(Path(sys.argv[2]))
        configure_runtime()
        logging.basicConfig(filename=log_path, encoding="utf-8", level=logging.INFO)
        if sys.stderr is None:
            sys.stderr = sys.stdout = log_path.open("a", encoding="utf-8")
        run_desktop(DATA, sys.argv[1:])
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        logging.exception("WaveDesk startup failed")
        if interactive:
            hint = ("请完整解压 ZIP 到你有写入权限的目录，再打开 WaveDesk.exe。"
                    if isinstance(error, PermissionError) else "请把下面的错误发给开发者。")
            show_windows_message("WaveDesk 启动失败", f"{hint}\n\n{type(error).__name__}: {error}\n\n日志位置：\n{log_path}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
