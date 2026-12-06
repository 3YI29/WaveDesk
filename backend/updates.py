"""Opt-in desktop updates from the public WaveDesk GitHub release."""
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

import requests
import yaml
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .paths import ROOT
from .portable_update import EXECUTABLES, RestoreFailed, apply_files, installation, read_manifest, start_program, unpack, wait_for_exit
from .providers.yahoo_chart import yahoo_proxies
from .session import same_origin
from .version import VERSION

REPO = "3YI29/WaveDesk"
RELEASES = f"https://github.com/{REPO}/releases"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSETS = {
    ("win32", "amd64"): "Windows-x64.zip",
    ("darwin", "arm64"): "macOS-arm64.zip",
    ("linux", "x86_64"): "Linux-x64.tar.gz",
}
CHECK_SECONDS = 2
MAX_DOWNLOAD = 300 * 1024 * 1024
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": f"WaveDesk/{VERSION[1:]}"}


def version_tuple(value):
    match = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value)
    return tuple(map(int, match.groups())) if match else None


def newer_release(payload, local, suffix):
    tag = payload["tag_name"]
    remote = version_tuple(tag)
    if payload.get("draft") or payload.get("prerelease") or remote is None or remote <= version_tuple(local):
        return None
    name = f"WaveDesk-{tag.removeprefix('v')}-{suffix}"
    asset = next((a for a in payload.get("assets", []) if a.get("name") == name), None)
    if asset:
        digest, size = asset.get("digest") or "", asset.get("size")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or type(size) is not int or not 0 < size <= MAX_DOWNLOAD:
            asset = None
        else:
            asset = {"name": name, "size": size, "sha256": digest[7:],
                     "url": f"{RELEASES}/download/{tag}/{name}"}
    return {"tag": tag, "url": f"{RELEASES}/tag/{tag}", "asset": asset}


def update_proxies(directory):
    for path in (directory / "config.yaml", ROOT / "config.yaml"):
        if path.is_file():
            options = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return yahoo_proxies((options.get("proxy") or "").strip())
    return yahoo_proxies("")


def download(asset, path, proxies):
    actual, digest = 0, sha256()
    deadline = monotonic() + 300
    with requests.get(asset["url"], proxies=proxies, stream=True, timeout=(5, 15)) as response:
        response.raise_for_status()
        final = urlsplit(response.url)
        if final.scheme != "https" or final.hostname not in {
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}:
            raise ValueError("下载地址不属于 GitHub Release。")
        with path.open("xb") as out:
            for chunk in response.iter_content(128 * 1024):
                actual += len(chunk)
                if monotonic() >= deadline:
                    raise OSError("安装包下载超时。")
                if actual > asset["size"]:
                    raise ValueError("安装包大小与发布记录不符。")
                digest.update(chunk)
                out.write(chunk)
    if actual != asset["size"] or digest.hexdigest() != asset["sha256"]:
        raise ValueError("安装包校验失败。")


class ReleaseUpdater:
    def __init__(self, directory, stop):
        self.directory = directory
        self.stop = stop
        self.lock = Lock()
        self.stage = "checking"
        self.release = None
        self.deadline = monotonic() + CHECK_SECONDS
        self.platform = sys.platform
        self.suffix = ASSETS.get((self.platform, platform.machine().lower()))
        self.install = installation(Path(sys.executable).resolve(), self.platform) if getattr(sys, "frozen", False) else None

    def check(self):
        def worker():
            try:
                response = requests.get(API, headers=HEADERS, proxies=update_proxies(self.directory),
                                        timeout=CHECK_SECONDS)
                response.raise_for_status()
                release = newer_release(response.json(), VERSION, self.suffix)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError):
                release = None
            with self.lock:
                if self.stage == "checking":
                    self.release = release if monotonic() <= self.deadline else None
                    self.stage = "ready"

        self.deadline = monotonic() + CHECK_SECONDS
        Thread(target=worker, daemon=True, name="WaveDesk release check").start()

    def status(self):
        with self.lock:
            if self.stage == "checking" and monotonic() >= self.deadline:
                self.stage = "ready"
            result = {"stage": self.stage}
            if self.release:
                result.update(tag=self.release["tag"], url=self.release["url"],
                              automatic=bool(self.install and self.release["asset"]))
            return result

    def busy(self):
        return self.status()["stage"] in {"downloading", "restarting"}

    def install_routes(self, app):
        @app.get("/api/update", include_in_schema=False)
        def update_status():
            return JSONResponse(self.status(), headers={"Cache-Control": "no-store"})

        @app.post("/api/update", status_code=202, include_in_schema=False)
        def start_update(request: Request):
            if not same_origin(request):
                raise HTTPException(403, "仅供 WaveDesk 页面操作。")
            with self.lock:
                if not self.install or not self.release or not self.release["asset"] or self.stage not in {"ready", "failed"}:
                    raise HTTPException(409, "当前无法自动更新，可以手动打开下载页。")
                self.stage = "downloading"
            Thread(target=self.stage_update, daemon=True, name="WaveDesk download").start()
            return {"stage": "downloading"}

    def stage_update(self):
        job = None
        try:
            asset = self.release["asset"]
            job = Path(mkdtemp(prefix="wavedesk-update-", dir=self.directory / "tmp"))
            archive = job / asset["name"]
            download(asset, archive, update_proxies(self.directory))
            staged = unpack(archive, job / "extracted")
            archive.unlink()
            executable = staged / EXECUTABLES[self.platform]
            if not executable.is_file():
                raise ValueError("安装包缺少 WaveDesk 启动文件。")
            if self.platform != "darwin":
                read_manifest(staged)
            plan = job / "plan.json"
            plan.write_text(json.dumps({"pid": os.getpid(), "install": str(self.install),
                                        "data": str(self.directory)}), encoding="utf-8")
            helper = start_program(executable, "--update-helper", str(plan))
            deadline = monotonic() + 12
            while not (job / "helper-ready").is_file():
                if helper.poll() is not None or monotonic() >= deadline:
                    if helper.poll() is None:
                        helper.terminate()
                        helper.wait(timeout=5)
                    raise OSError("无法启动更新器。")
                sleep(.15)
            with self.lock:
                self.stage = "restarting"
            self.stop()
        except Exception:
            logging.exception("WaveDesk update preparation failed")
            if job:
                shutil.rmtree(job, ignore_errors=True)
            with self.lock:
                self.stage = "failed"


def helper_main(plan):
    job = plan.parent
    info = json.loads(plan.read_text(encoding="utf-8"))
    install, directory = Path(info["install"]), Path(info["data"])
    executable = install / EXECUTABLES[sys.platform]
    (job / "helper-ready").touch()
    if not wait_for_exit(info["pid"]):
        return 1
    ready = job / "ready"

    def verify_launch():
        process = start_program(executable, "--update-ready", str(ready))
        deadline = monotonic() + 20
        while monotonic() < deadline and process.poll() is None:
            if ready.is_file():
                return
            sleep(.15)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        raise OSError("更新后的 WaveDesk 启动失败。")

    try:
        apply_files(install, job / "extracted" / "WaveDesk", sys.platform, verify_launch)
        return 0
    except Exception as exc:
        with (directory / "desktop.log").open("a", encoding="utf-8") as report:
            report.write(f"WaveDesk 更新失败。{exc if isinstance(exc, RestoreFailed) else type(exc).__name__}\n")
        if not isinstance(exc, RestoreFailed):
            start_program(executable)
        return 1
    finally:
        (job / "finished").touch()


def cleanup_update(directory, ready):
    job = ready.parent.resolve()
    if job.parent != (directory / "tmp").resolve() or not job.name.startswith("wavedesk-update-"):
        return
    ready.touch()

    def clean():
        for _ in range(45):
            sleep(1)
            if (job / "finished").exists():
                shutil.rmtree(job, ignore_errors=True)
                if not job.exists():
                    return

    Thread(target=clean, daemon=True, name="WaveDesk update cleanup").start()
