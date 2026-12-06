import hashlib
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from backend import updates
from backend.main import create_app
from backend.portable_update import MANIFEST, apply_files, unpack


def test_release_names_numeric_versions_and_digest():
    name = "WaveDesk-1.0.10-Windows-x64.zip"
    payload = {"tag_name": "v1.0.10", "assets": [{"name": name, "size": 1000, "digest": "sha256:" + "a" * 64}]}
    release = updates.newer_release(payload, "v1.0.9", "Windows-x64.zip")
    assert release["tag"] == "v1.0.10"
    assert release["asset"]["name"] == name
    assert release["asset"]["url"].endswith(f"/v1.0.10/{name}")
    assert updates.newer_release(payload, "v1.0.10", "Windows-x64.zip") is None
    assert updates.newer_release({**payload, "prerelease": True}, "v1.0.9", None) is None
    assert updates.newer_release({**payload, "assets": []}, "v1.0.9", "Windows-x64.zip")["asset"] is None


def test_offline_check_leaves_local_server_responsive(tmp_path, monkeypatch):
    complete = Event()
    entered = Event()

    def blocked(*args, **kwargs):
        assert kwargs["timeout"] == 2
        entered.set()
        complete.wait(8)
        raise OSError("offline")

    monkeypatch.setattr(updates.requests, "get", blocked)
    manager = updates.ReleaseUpdater(tmp_path, lambda: None)
    app = create_app()
    manager.install_routes(app)
    manager.check()
    assert entered.wait(2)
    try:
        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
            assert "tag" not in client.get("/api/update").json()
            assert client.post("/api/update", headers={"Origin": "https://example.org"}).status_code == 403
    finally:
        complete.set()


def test_download_validates_size_and_sha256(tmp_path, monkeypatch):
    payload = b"test archive bytes"
    expected = hashlib.sha256(payload).hexdigest()

    class Response:
        url = "https://release-assets.githubusercontent.com/download"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, _size):
            yield payload

    monkeypatch.setattr(updates.requests, "get", lambda *a, **kw: Response())
    asset = dict(url="https://github.com/3YI29/WaveDesk/releases/download/v1/test.zip",
                 size=len(payload), sha256=expected)
    updates.download(asset, tmp_path / "verified.zip", {})
    assert (tmp_path / "verified.zip").read_bytes() == payload
    with pytest.raises(ValueError, match="校验"):
        updates.download({**asset, "sha256": "0" * 64}, tmp_path / "bad.zip", {})


@pytest.mark.parametrize("entry", ["WaveDesk/../../outside", "/WaveDesk/a", "WaveDesk/file:stream"])
def test_update_archive_refuses_unsafe_paths(tmp_path, entry):
    archive = tmp_path / "rejected.zip"
    with ZipFile(archive, "w") as package:
        package.writestr(entry, "not valid")
    with pytest.raises(ValueError, match="路径"):
        unpack(archive, tmp_path / "staged")
    assert not (tmp_path / "outside").exists()


def tree(root, files):
    root.mkdir()
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / MANIFEST).write_text(json.dumps({"files": list(files)}), encoding="utf-8")


@pytest.mark.parametrize("fails", [False, True])
def test_portable_replacement_preserves_settings_and_rolls_back(tmp_path, fails):
    install, staged = tmp_path / "安装程序", tmp_path / "new"
    initial = {"WaveDesk.exe": "old", "unused.dll": "old library", "frontend/app.js": "old JS"}
    tree(install, initial)
    tree(staged, {"WaveDesk.exe": "new", "frontend/app.js": "new JS", "new.dll": "new library"})
    (install / "config.yaml").write_text("proxy: custom", encoding="utf-8")
    (staged / "config.yaml").write_text("provider: auto", encoding="utf-8")
    (install / "data").mkdir()
    (install / "data/quotes.db").write_bytes(b"user cache")
    (install / "notes.txt").write_bytes(b"user file")

    def launch():
        assert (install / "WaveDesk.exe").read_text(encoding="utf-8") == "new"
        if fails:
            raise RuntimeError("startup failed")

    if fails:
        with pytest.raises(RuntimeError, match="startup failed"):
            apply_files(install, staged, "win32", launch)
        assert all((install / name).read_text(encoding="utf-8") == text for name, text in initial.items())
        assert not (install / "new.dll").exists()
    else:
        apply_files(install, staged, "win32", launch)
        assert (install / "WaveDesk.exe").read_text(encoding="utf-8") == "new"
        assert not (install / "unused.dll").exists()
    assert (install / "config.yaml").read_text(encoding="utf-8") == "proxy: custom"
    assert (install / "data/quotes.db").read_bytes() == b"user cache"
    assert (install / "notes.txt").read_bytes() == b"user file"
