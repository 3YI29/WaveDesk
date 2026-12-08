"""Open the local WaveDesk page using the system browser."""
from contextlib import contextmanager
import ctypes
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Lock
import webbrowser

import yaml

from .paths import ROOT

WINDOWS_DLL_LOCK = Lock()


def chromium_browsers():
    if sys.platform == "win32":
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if folder := os.environ.get(var):
                base = Path(folder)
                yield base / "Google/Chrome/Application/chrome.exe"
        return
    if sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            yield base / "Google Chrome.app/Contents/MacOS/Google Chrome"
        return
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if executable := shutil.which(name):
            yield Path(executable)


@contextmanager
def windows_system_dll_search():
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        yield
        return
    # A system browser must not inherit the bundled Python DLL search path.
    with WINDOWS_DLL_LOCK:
        kernel = ctypes.windll.kernel32
        kernel.SetDllDirectoryW(None)
        try:
            yield
        finally:
            kernel.SetDllDirectoryW(sys._MEIPASS)


def start_external(args, *, env=None, **options):
    env = os.environ.copy() if env is None else env.copy()
    frozen = getattr(sys, "frozen", False)
    if frozen and sys.platform.startswith("linux"):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
    with windows_system_dll_search():
        return subprocess.Popen(args, env=env, **options)


def open_browser(url, directory) -> bool:
    """Use the system browser unless Chrome was explicitly requested."""
    if os.environ.get("WAVEDESK_NO_BROWSER") == "1":
        return True
    try:
        config = directory / "config.yaml"
        if not config.is_file():
            config = ROOT / "config.yaml"
        options = yaml.safe_load(config.read_text(encoding="utf-8")) if config.is_file() else {}
        mode = options.get("app_browser", "default") if isinstance(options, dict) else "default"
    except (OSError, ValueError, yaml.YAMLError):
        logging.exception("Could not read browser preference")
        mode = "default"
    if mode == "chrome":
        for executable in dict.fromkeys(chromium_browsers()):
            if executable.is_file():
                try:
                    start_external([str(executable), url])
                    return True
                except OSError:
                    logging.warning("Could not open %s", executable)
    library_path = os.environ.get("LD_LIBRARY_PATH")
    reset_library_path = getattr(sys, "frozen", False) and sys.platform.startswith("linux")
    if reset_library_path:
        original = os.environ.get("LD_LIBRARY_PATH_ORIG")
        if original is None:
            os.environ.pop("LD_LIBRARY_PATH", None)
        else:
            os.environ["LD_LIBRARY_PATH"] = original
    try:
        with windows_system_dll_search():
            # webbrowser.open() can try Edge when the Windows URL association fails.
            opened = (webbrowser.get("windows-default").open(url) if sys.platform == "win32"
                      else webbrowser.open(url))
        if not opened:
            logging.warning("Open WaveDesk manually at %s", url)
        return bool(opened)
    except (OSError, webbrowser.Error):
        logging.exception("Could not open the default browser; WaveDesk is available at %s", url)
        return False
    finally:
        if reset_library_path:
            if library_path is None:
                os.environ.pop("LD_LIBRARY_PATH", None)
            else:
                os.environ["LD_LIBRARY_PATH"] = library_path
