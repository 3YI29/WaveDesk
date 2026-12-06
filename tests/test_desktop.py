"""Verify portable paths, browser fallback, and localhost server lifetime."""
import subprocess

import pytest

import desktop_app as desktop
from backend import browser
from backend.main import app
from backend.paths import data_directory


@pytest.mark.parametrize(("platform", "frozen", "parts"), [
    ("win32", True, ("安装程序", "WaveDesk", "data")),
    ("linux", True, ("安装程序", "WaveDesk", "data")),
    ("darwin", False, ("安装程序", "WaveDesk", "data")),
    ("darwin", True, ("Library", "Application Support", "WaveDesk")),
])
def test_data_paths(tmp_path, platform, frozen, parts):
    root = tmp_path / "安装程序" / "WaveDesk"
    assert data_directory(root, platform, frozen, tmp_path) == tmp_path.joinpath(*parts)


def test_windows_unicode_path_skips_netfx(monkeypatch, tmp_path):
    # Replace the module's view of OS without changing pathlib's platform detection.
    from types import SimpleNamespace

    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="nt", environ={}))
    monkeypatch.setattr(desktop, "ROOT", tmp_path / "安装程序")
    assert desktop.native_enabled() is False


@pytest.mark.parametrize("error", [ImportError("webview"), RuntimeError("CLR initialization")])
def test_fallback_keeps_live_server(monkeypatch, tmp_path, error):
    monkeypatch.setattr(desktop, "native_enabled", lambda: True)

    def fail(*_args):
        raise error

    class Browser:
        def wait(self):
            desktop.smoke_check(self.url)

    def open_fallback(url, profile):
        assert tmp_path in profile.parents
        assert url.startswith("http://127.0.0.1:")
        fallback = Browser()
        fallback.url = url
        return fallback

    monkeypatch.setattr(desktop, "run_native", fail)
    monkeypatch.setattr(desktop, "open_browser", open_fallback)
    desktop.run_desktop(tmp_path / "安装程序")


def test_app_mode_and_browser_handoff(monkeypatch, tmp_path):
    chrome = tmp_path / "浏览器"
    chrome.touch()
    monkeypatch.setattr(browser, "chromium_browsers", lambda: iter([chrome]))
    monkeypatch.delenv("WAVEDESK_NO_BROWSER", raising=False)

    class Child:
        def wait(self, *, timeout):
            raise subprocess.TimeoutExpired("browser", timeout)

    def start(args):
        assert f"--user-data-dir={tmp_path}" in args
        assert "--app=http://127.0.0.1:8765" in args
        return Child()

    monkeypatch.setattr(browser, "start_external", start)
    assert isinstance(browser.open_browser("http://127.0.0.1:8765", tmp_path), Child)


def test_bundle_smoke_path():
    with desktop.LocalServer(app) as server:
        desktop.smoke_check(server.url)
