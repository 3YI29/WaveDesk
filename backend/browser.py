"""Open the local WaveDesk page in a stand-alone browser window when available."""
import ctypes
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import webbrowser


def chromium_browsers():
    if sys.platform == "win32":
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if folder := os.environ.get(var):
                base = Path(folder)
                yield base / "Microsoft/Edge/Application/msedge.exe"
                yield base / "Google/Chrome/Application/chrome.exe"
        return
    if sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            yield base / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
            yield base / "Google Chrome.app/Contents/MacOS/Google Chrome"
        return
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if executable := shutil.which(name):
            yield Path(executable)


def start_external(args):
    env = os.environ.copy()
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
            return subprocess.Popen(args, env=env)
        finally:
            kernel.SetDllDirectoryW(sys._MEIPASS)
    return subprocess.Popen(args, env=env)


def open_browser(url, profile=None):
    """Return a browser process when we started a dedicated app window."""
    if os.environ.get("WAVEDESK_NO_BROWSER") == "1":
        return None
    if profile is not None:
        for executable in dict.fromkeys(chromium_browsers()):
            if not executable.is_file():
                continue
            try:
                process = start_external([
                    str(executable), f"--user-data-dir={profile}", "--no-first-run",
                    "--no-default-browser-check", f"--app={url}",
                ])
                try:
                    status = process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    return process
                logging.warning("App-mode browser exited during startup (%s): %s", status, executable)
            except OSError:
                logging.exception("Could not start app-mode browser: %s", executable)
    try:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if sys.platform != "win32" and shutil.which(opener):
            start_external([opener, url])
        elif not webbrowser.open(url):
            logging.warning("Open WaveDesk manually at %s", url)
    except (OSError, webbrowser.Error):
        logging.exception("Could not open the default browser; WaveDesk is available at %s", url)
    return None
