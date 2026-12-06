"""Open the local WaveDesk page in a stand-alone browser window when available."""
import ctypes
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import webbrowser

import yaml

from .paths import ROOT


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


def start_external(args, *, env=None, **options):
    env = os.environ.copy() if env is None else env.copy()
    frozen = getattr(sys, "frozen", False)
    if frozen and sys.platform.startswith("linux"):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
    if frozen and sys.platform == "win32":
        kernel = ctypes.windll.kernel32
        # Browsers must resolve their own DLLs, not the PyInstaller bundle's.
        kernel.SetDllDirectoryW(None)
        try:
            return subprocess.Popen(args, env=env, **options)
        finally:
            kernel.SetDllDirectoryW(sys._MEIPASS)
    return subprocess.Popen(args, env=env, **options)


def open_browser(url, directory):
    """Use the system browser unless Chrome was explicitly requested."""
    if os.environ.get("WAVEDESK_NO_BROWSER") == "1":
        return
    try:
        config = directory / "config.yaml"
        if not config.is_file():
            config = ROOT / "config.yaml"
        options = yaml.safe_load(config.read_text(encoding="utf-8")) if config.is_file() else {}
        mode = (options or {}).get("app_browser", "default")
    except (OSError, ValueError, yaml.YAMLError):
        logging.exception("Could not read browser preference")
        mode = "default"
    if mode == "chrome":
        for executable in dict.fromkeys(chromium_browsers()):
            if executable.is_file():
                try:
                    start_external([str(executable), url])
                    return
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
        if not webbrowser.open(url):
            logging.warning("Open WaveDesk manually at %s", url)
    except (OSError, webbrowser.Error):
        logging.exception("Could not open the default browser; WaveDesk is available at %s", url)
    finally:
        if reset_library_path:
            if library_path is None:
                os.environ.pop("LD_LIBRARY_PATH", None)
            else:
                os.environ["LD_LIBRARY_PATH"] = library_path
