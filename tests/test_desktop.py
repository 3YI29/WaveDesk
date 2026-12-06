"""Verify portable paths, browser fallback, and localhost server lifetime."""
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from websockets.sync.client import connect

import pytest

import desktop_app as desktop
from backend import browser
from backend.main import app, create_app
from backend.paths import data_directory
from backend.session import TabSession


@pytest.mark.parametrize(("platform", "frozen", "parts"), [
    ("win32", True, ("安装程序", "WaveDesk", "data")),
    ("linux", True, ("安装程序", "WaveDesk", "data")),
    ("darwin", False, ("安装程序", "WaveDesk", "data")),
    ("darwin", True, ("Library", "Application Support", "WaveDesk")),
])
def test_data_paths(tmp_path, platform, frozen, parts):
    root = tmp_path / "安装程序" / "WaveDesk"
    assert data_directory(root, platform, frozen, tmp_path) == tmp_path.joinpath(*parts)


@pytest.mark.parametrize("mode", ["default", "auto", "chrome"])
def test_browser_selection(monkeypatch, tmp_path, mode):
    directory = tmp_path / "安装程序"
    directory.mkdir()
    (directory / "config.yaml").write_text(f"app_browser: {mode}", encoding="utf-8")
    chrome = directory / "chrome"
    chrome.touch()
    url = "http://127.0.0.1:8765"
    calls = []
    monkeypatch.delenv("WAVEDESK_NO_BROWSER", raising=False)
    monkeypatch.setattr(browser.webbrowser, "open", lambda url: calls.append(url) or True)
    monkeypatch.setattr(browser, "chromium_browsers", lambda: iter([chrome]))
    monkeypatch.setattr(browser, "start_external", lambda args: calls.append(args))
    browser.open_browser(url, directory)
    assert calls == ([[str(chrome), url]] if mode == "chrome" else [url])


def test_multiple_browser_tabs_keep_service_alive(tmp_path):
    session = TabSession(tmp_path, idle_timeout=.15)
    session.arm()
    app = create_app()
    session.install(app)
    with desktop.LocalServer(app) as server:
        url = server.url.replace("http:", "ws:") + "/api/session/tab"
        with connect(url, origin=server.url):
            with connect(url, origin=server.url):
                pass
            assert session.tabs == 1
            assert not session.expired()
        watcher = Thread(target=session.wait, args=(server.thread.is_alive,), daemon=True)
        watcher.start()
        watcher.join(2)
        assert session.closed.is_set()
    assert not server.thread.is_alive()


def test_shutdown_requires_local_origin_and_closes_open_tabs(tmp_path):
    session = TabSession(tmp_path)
    app = create_app()
    session.install(app)
    with desktop.LocalServer(app) as server:
        with connect(server.url.replace("http:", "ws:") + "/api/session/tab",
                     origin=server.url):
            stop = server.url + "/api/shutdown"
            request = Request(stop, method="POST", headers={"Origin": "https://example.org"})
            with pytest.raises(HTTPError) as exc:
                urlopen(request, timeout=2)
            assert exc.value.code == 403
            assert not session.closed.is_set()
            request = Request(stop, method="POST", headers={"Origin": server.url})
            with urlopen(request, timeout=2) as response:
                assert response.status == 200
            assert session.closed.is_set()
    assert not server.thread.is_alive()


def test_bundle_smoke_path():
    with desktop.LocalServer(app) as server:
        desktop.smoke_check(server.url)
