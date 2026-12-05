"""Native Windows shell. The desktop and web modes use the same ASGI app."""
import ctypes
import json
import logging
import os
from pathlib import Path
import socket
import sys
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

import uvicorn
from backend.paths import DATA, ROOT, WEBVIEW_CACHE, configure_runtime

TITLE = "WaveDesk · 六级串联数浪"
ICON = ROOT / "frontend" / "wavedesk.ico"
MIN_SIZE = (900, 560)
HOST = "127.0.0.1"


class LocalServer:
    def __init__(self, app):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.listener.bind((HOST, 0))
            port = self.listener.getsockname()[1]
            self.url = f"http://{HOST}:{port}"
            self.server = uvicorn.Server(uvicorn.Config(
                app, host=HOST, port=port, log_config=None, access_log=False,
                timeout_graceful_shutdown=3,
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


class StateFile:
    def __init__(self, directory: Path):
        self.path = directory / "state.json"
        self.lock = Lock()

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def write(self, key, value):
        with self.lock:
            data = self.read()
            data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)


class DesktopBridge:
    def __init__(self, url, state):
        self._origin = urlsplit(url).netloc
        self._state = state
        self._window = None

    def _local(self):
        top = urlsplit(self._window.get_current_url() or "")
        if (top.scheme, top.netloc) != ("http", self._origin):
            raise PermissionError("桌面功能仅供本地 WaveDesk 页面调用。")

    def load_preferences(self):
        self._local()
        return self._state.read().get("preferences", {})

    def save_preferences(self, preferences):
        self._local()
        if not isinstance(preferences, dict) or len(json.dumps(preferences)) > 16_000:
            raise ValueError("自选与界面设置超出大小限制。")
        self._state.write("preferences", preferences)

def restore_geometry(raw, screens):
    if not isinstance(raw, dict):
        return {}
    dims = [raw.get(k) for k in ("x", "y", "width", "height")]
    if not all(type(i) is int for i in dims):
        return {}
    x, y, w, h = dims
    for screen in screens:
        if screen.X <= x < screen.Right - 100 and screen.Y <= y < screen.Bottom - 32:
            return dict(x=x, y=y, width=max(MIN_SIZE[0], min(w, screen.Width)),
                        height=max(MIN_SIZE[1], min(h, screen.Height)))
    return {}


def run_desktop(directory: Path):
    os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(WEBVIEW_CACHE)
    import webview
    from backend.main import app

    # The loopback origin changes each time the app starts.
    state = StateFile(directory)
    saved = state.read().get("window", {})
    with LocalServer(app) as server:
        bridge = DesktopBridge(server.url, state)
        window = webview.create_window(
            TITLE, server.url + "/?desktop=1", width=1440, height=900, min_size=MIN_SIZE,
            js_api=bridge, text_select=False,
        )
        bridge._window = window

        def prepare():
            from System.Drawing import Icon, Rectangle
            from System.Windows.Forms import FormWindowState, Screen

            form = window.native
            form.Icon = Icon(str(ICON))
            form.ShowIcon = True
            geometry = restore_geometry(saved, [s.WorkingArea for s in Screen.AllScreens])
            if geometry:
                form.Bounds = Rectangle(*(geometry[k] for k in ("x", "y", "width", "height")))
            if geometry and saved.get("maximized") is True:
                form.WindowState = FormWindowState.Maximized

        def remember(sender, event):
            from System.Windows.Forms import FormWindowState
            maximized = sender.WindowState == FormWindowState.Maximized
            rect = sender.Bounds if sender.WindowState == FormWindowState.Normal else sender.RestoreBounds
            try:
                state.write("window", dict(x=int(rect.X), y=int(rect.Y), width=int(rect.Width),
                                           height=int(rect.Height), maximized=maximized))
            except OSError:
                logging.exception("Unable to save window geometry")

        def configure_native():
            from webview.platforms.winforms import renderer
            if renderer != "edgechromium":
                window.destroy()
                ctypes.windll.user32.MessageBoxW(None, "请先安装 Microsoft Edge WebView2 Runtime。", TITLE, 0x10)
                return
            prepare()
            window.native.FormClosing += remember

        window.events.before_show += configure_native
        webview.start(gui="edgechromium", private_mode=False,
                      storage_path=str(WEBVIEW_CACHE), debug=False)


def main():
    directory = DATA
    try:
        configure_runtime()
        logging.basicConfig(filename=directory / "desktop.log", encoding="utf-8", level=logging.WARNING)
        # pythonw provides no stdio, while native dependencies may still write diagnostics.
        if sys.stderr is None:
            sys.stderr = sys.stdout = (directory / "desktop.log").open("a", encoding="utf-8")
        run_desktop(directory)
    except Exception as exc:
        logging.exception("WaveDesk desktop startup failed")
        ctypes.windll.user32.MessageBoxW(None, f"{exc}\n\n详情见 {directory / 'desktop.log'}", TITLE, 0x10)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
