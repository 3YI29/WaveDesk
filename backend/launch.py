"""Run the localhost server, then open the browser when health is ready."""
import json
import logging
from socket import create_connection
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

import uvicorn
from .browser import open_browser
from .paths import DATA, configure_runtime

HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}"


def healthy() -> bool:
    try:
        with urlopen(f"{URL}/api/health", timeout=.4) as response:
            return json.load(response).get("app") == "WaveDesk"
    except (OSError, URLError, ValueError):
        return False


def open_when_ready():
    deadline = monotonic() + 20
    while monotonic() < deadline:
        if healthy():
            open_browser(URL)
            return
        sleep(.25)


def main():
    configure_runtime()
    logging.basicConfig(filename=DATA / "web.log", encoding="utf-8", level=logging.INFO)
    try:
        with create_connection((HOST, PORT), timeout=.4):
            occupied = True
    except OSError:
        occupied = False
    if occupied:
        if healthy():
            open_browser(URL)
            return 0
        print(f"Port {PORT} is already in use. Close the other local service before starting WaveDesk.")
        return 1
    print(f"WaveDesk: {URL} (Ctrl+C to stop)")
    Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("backend.main:app", host=HOST, port=PORT, log_config=None, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
