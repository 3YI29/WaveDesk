"""Application-owned storage stays under the portable project directory."""
import os
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
EXPORTS = DATA / "exports"
WEBVIEW_CACHE = DATA / "webview2_cache"
YF_CACHE = DATA / "yf_cache"


def configure_runtime():
    scratch = DATA / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = str(scratch)
    tempfile.tempdir = str(scratch)
