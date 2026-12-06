"""Build a self-contained release archive on the target operating system."""
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {"win32": ("Windows-x64", "amd64", "zip"),
           "darwin": ("macOS-arm64", "arm64", "zip"),
           "linux": ("Linux-x64", "x86_64", "gztar")}


def license_notices(destination):
    output = destination / "third-party-licenses"
    output.mkdir()
    for dist in importlib.metadata.distributions():
        for file in dist.files or ():
            if not any(word in file.name.lower() for word in ("license", "copying", "notice", "copyright")):
                continue
            if not file.parts or not file.parts[0].endswith(".dist-info"):
                continue
            source = dist.locate_file(file)
            if source.is_file():
                target = output / dist.metadata["Name"] / Path(*file.parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
    for directory in (Path(sys.base_prefix), Path(os.__file__).parent):
        for name in ("LICENSE.txt", "LICENSE"):
            source = directory / name
            if source.is_file():
                shutil.copyfile(source, output / "Python-LICENSE.txt")
                return


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def main(tag, output):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][a-zA-Z0-9.-]+)?", tag):
        raise SystemExit("Expected a version tag such as v1.0.1")
    if tag != runpy.run_path(ROOT / "backend" / "version.py")["VERSION"]:
        raise SystemExit("The release tag must match backend/version.py")
    label, arch, archive_type = TARGETS[sys.platform]
    if platform.machine().lower() != arch:
        raise SystemExit(f"{label} requires {arch}; got {platform.machine()}")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    dist = output / "dist"
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--noupx",
        "--name", "WaveDesk", "--distpath", str(dist),
        "--workpath", str(output / "work"), "--specpath", str(output),
        "--add-data", f"{ROOT / 'frontend'}:frontend",
        "--add-data", f"{ROOT / 'config.yaml'}:.",
        "--hidden-import", "uvicorn.protocols.websockets.websockets_sansio_impl",
        "--collect-submodules", "backend.providers",
        "--collect-data", "exchange_calendars", "--collect-data", "tzdata",
    ]
    if sys.platform == "win32":
        args += ["--windowed", "--contents-directory", ".", "--icon", str(ROOT / "frontend/wavedesk.ico")]
    elif sys.platform == "darwin":
        args += ["--windowed", "--target-arch", "arm64", "--osx-bundle-identifier", "io.github.3yi29.wavedesk"]
    else:
        args += ["--contents-directory", "."]
    run(*args, str(ROOT / "desktop_app.py"))

    is_mac = sys.platform == "darwin"
    if is_mac:
        app = dist / "WaveDesk.app"
        executable = app / "Contents/MacOS/WaveDesk"
    else:
        app = dist / "WaveDesk"
        executable = app / ("WaveDesk.exe" if sys.platform == "win32" else "WaveDesk")
    run(str(executable), "--self-test")

    staging = output / "staging" / "WaveDesk"
    staging.mkdir(parents=True, exist_ok=False)
    if is_mac:
        shutil.copytree(app, staging / app.name, symlinks=True)
    else:
        for entry in app.iterdir():
            if entry.name != "data":  # Smoke-test settings never ship.
                shutil.move(str(entry), str(staging / entry.name))
    for name in ("README.md", "LICENSE"):
        shutil.copyfile(ROOT / name, staging / name)
    license_notices(staging)
    if not is_mac:
        # The updater only removes files owned by an earlier release.
        program_files = sorted(p.relative_to(staging).as_posix() for p in staging.rglob("*")
                               if (p.is_file() or p.is_symlink())
                               and p.relative_to(staging).parts[0] not in ("data", "config.yaml", "config.yml"))
        (staging / "wavedesk-program.json").write_text(json.dumps({"files": program_files}), encoding="utf-8")
    archive = output / f"WaveDesk-{tag.removeprefix('v')}-{label}"
    if is_mac:
        run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(staging), str(archive) + ".zip")
    else:
        shutil.make_archive(str(archive), archive_type, staging.parent, staging.name)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
