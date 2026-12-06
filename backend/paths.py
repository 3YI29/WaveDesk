"""Application-owned storage stays under the portable project directory."""
import os
from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
def data_directory(root, platform, frozen, home):
    if frozen and platform == "darwin":
        return home / "Library" / "Application Support" / "WaveDesk"
    return root / "data"


DATA = data_directory(ROOT, sys.platform, getattr(sys, "frozen", False), Path.home())
EXPORTS = DATA / "exports"
WEBVIEW_CACHE = DATA / "webview2_cache"
YF_CACHE = DATA / "yf_cache"


def configure_runtime():
    scratch = DATA / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = str(scratch)
    tempfile.tempdir = str(scratch)
