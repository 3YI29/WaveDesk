"""Verify archive paths and apply a portable update with rollback."""
import ctypes
from contextlib import contextmanager
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from time import monotonic, sleep
from zipfile import ZipFile

from .browser import start_external

MANIFEST = "wavedesk-program.json"
EXECUTABLES = {
    "win32": "WaveDesk.exe",
    "darwin": "WaveDesk.app/Contents/MacOS/WaveDesk",
    "linux": "WaveDesk",
}
PROTECTED = {"config.yaml", "config.yml", "data"}
MAX_UNPACKED = 900 * 1024 * 1024


def relative(name):
    path = PurePosixPath(name)
    if not path.parts or path.is_absolute() or any(
        p in ("..", ".") or "\\" in p or ":" in p or p.endswith((".", " "))
        for p in path.parts
    ):
        raise ValueError("压缩包包含不安全的文件路径。")
    return path


def link_target(path, target):
    if PurePosixPath(target).is_absolute() or "\\" in target or ":" in target:
        raise ValueError("压缩包包含不安全的链接。")
    resolved = PurePosixPath(posixpath.normpath(posixpath.join(path.parent.as_posix(), target)))
    if not resolved.parts or resolved.parts[0] != "WaveDesk":
        raise ValueError("压缩包链接指向安装包外。")
    return target


def unpack(archive, destination):
    """Extract only the WaveDesk tree without following archive links."""
    seen, links, written = set(), [], 0

    def extract(name, mode, size, reader, *, directory=False, target=None):
        nonlocal written
        name = relative(name)
        if name.parts[0] == "__MACOSX":
            return
        if name.parts[0] != "WaveDesk" or name.as_posix().casefold() in seen:
            raise ValueError("压缩包目录结构有误。")
        seen.add(name.as_posix().casefold())
        path = destination.joinpath(*name.parts)
        if directory:
            path.mkdir(parents=True, exist_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if target is not None:
            links.append((path, link_target(name, target)))
            return
        written += size
        if written > MAX_UNPACKED:
            raise ValueError("解压体积超过限制。")
        with reader() as source, path.open("xb") as out:
            shutil.copyfileobj(source, out)
        path.chmod(mode & 0o777 or 0o644)

    if archive.suffix == ".zip":
        with ZipFile(archive) as package:
            for entry in package.infolist():
                mode = entry.external_attr >> 16
                target = None
                if stat.S_ISLNK(mode):
                    if entry.file_size > 4096:
                        raise ValueError("压缩包链接无效。")
                    target = package.read(entry).decode()
                extract(entry.filename, mode, entry.file_size, lambda: package.open(entry),
                        directory=entry.is_dir(), target=target)
    else:
        with tarfile.open(archive, "r:gz") as package:
            for entry in package:
                if not (entry.isfile() or entry.isdir() or entry.issym()):
                    raise ValueError("压缩包包含不支持的文件类型。")
                extract(entry.name, entry.mode, entry.size, lambda: package.extractfile(entry),
                        directory=entry.isdir(), target=entry.linkname if entry.issym() else None)
    for path, target in links:
        path.symlink_to(target, target_is_directory=(path.parent / target).is_dir())
    root = destination / "WaveDesk"
    for path, _ in links:
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("压缩包链接指向安装包外。")
    return root


def read_manifest(root):
    values = json.loads((root / MANIFEST).read_text(encoding="utf-8"))["files"]
    files = {relative(name).as_posix() for name in values}
    if any(name.split("/")[0].lower() in PROTECTED for name in files):
        raise ValueError("程序清单不能包含用户数据。")
    return files | {MANIFEST}


def installation(executable, platform):
    if platform not in EXECUTABLES:
        return None
    if platform == "darwin":
        app = executable.parents[2]
        return app.parent if app.name == "WaveDesk.app" and app.is_dir() else None
    parent = executable.parent
    return parent if executable.name == EXECUTABLES[platform] and (parent / MANIFEST).is_file() else None


def wait_for_exit(pid, timeout=40):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 87  # The process already exited.
        try:
            return kernel.WaitForSingleObject(handle, int(timeout * 1000)) == 0
        finally:
            kernel.CloseHandle(handle)
    end = monotonic() + timeout
    while monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        sleep(.15)
    return False


def start_program(executable, *args):
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    return start_external([str(executable), *args], env=environment, creationflags=flags,
                          start_new_session=os.name != "nt", cwd=executable.parent,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def copy_entry(source, target):
    if source.is_symlink():
        target.symlink_to(os.readlink(source), target_is_directory=source.is_dir())
    else:
        shutil.copy2(source, target)


class RestoreFailed(OSError):
    pass


@contextmanager
def rollback_workspace(install):
    scratch = Path(tempfile.mkdtemp(prefix=".wavedesk-install-", dir=install))
    try:
        yield scratch
    except RestoreFailed:
        raise  # Keep the rollback copy if the file system prevents restoring it.
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    else:
        shutil.rmtree(scratch, ignore_errors=True)


def apply_files(install, staged, platform, verify_launch):
    """Keep rollback copies on the installation volume until the new service starts."""
    install = install.resolve()
    with rollback_workspace(install) as scratch:
        if platform == "darwin":
            # Preserve the signed app bundle as a unit. User configuration lives beside it
            # or under Application Support, outside the replacement.
            app = install / "WaveDesk.app"
            incoming = scratch / "incoming.app"
            backup = scratch / "previous.app"
            shutil.copytree(staged / app.name, incoming, symlinks=True)
            app.replace(backup)
            try:
                incoming.replace(app)
                verify_launch()
            except Exception:
                try:
                    if app.exists():
                        app.replace(incoming)
                    backup.replace(app)
                except OSError as error:
                    raise RestoreFailed(f"旧版备份仍在 {scratch}") from error
                raise
            return
        new = read_manifest(staged)
        old = read_manifest(install)
        incoming = scratch / "incoming"
        backup = scratch / "backup"
        changed = []
        for name in sorted(new):
            path = incoming / name
            path.parent.mkdir(parents=True, exist_ok=True)
            copy_entry(staged / name, path)
        try:
            for name in sorted(old | new):
                path, saved = install / name, backup / name
                if path.parent.resolve() != path.parent.absolute():
                    raise ValueError("安装目录包含指向外部的链接。")
                if path.is_dir() and not path.is_symlink():
                    raise ValueError("程序文件与现有目录冲突。")
                if name not in old and (path.exists() or path.is_symlink()):
                    raise ValueError("升级文件与用户文件冲突。")
                had_file = path.exists() or path.is_symlink()
                if had_file:
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(saved)
                changed.append((path, saved if had_file else None))
                if name in new:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    (incoming / name).replace(path)
            verify_launch()
        except Exception:
            try:
                for path, saved in reversed(changed):
                    if saved:
                        saved.replace(path)
                    elif path.exists() or path.is_symlink():
                        path.unlink()
            except OSError as error:
                raise RestoreFailed(f"旧版备份仍在 {scratch}") from error
            raise
