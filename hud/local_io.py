"""Local files shared by the HUD, the offline CLI, and the logon watcher."""

import ctypes
from copy import deepcopy
from functools import lru_cache
import json
import re
import subprocess
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


def write_json_atomic(path, value):
    """Keep the previous file intact until a complete replacement is closed."""
    path = Path(path)
    stream = NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=path.parent, prefix=path.name + '.', suffix='.tmp', delete=False
    )
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False)
        # Windows 上短暂的共享冲突也可能报访问被拒。只重试已完整写入的同一份文件。
        for delay in (0.005, 0.010, 0.020, None):
            try:
                temp.replace(path)
                break
            except OSError as exc:
                if delay is None or getattr(exc, 'winerror', None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
    finally:
        temp.unlink(missing_ok=True)


class StatusWriter:
    """Write changes immediately and refresh an unchanged heartbeat every 20 s."""

    def __init__(self, path):
        self.path = path
        self.previous = None
        self.next_heartbeat = 0

    def write(self, status):
        now = time.monotonic()
        # 嵌套用量可能原地更新。只在成功落盘时保存独立副本，空闲心跳直接比较。
        content = {k: v for k, v in status.items() if k != 'updated_at'}
        if content == self.previous and now < self.next_heartbeat:
            return
        write_json_atomic(self.path, status)
        self.previous = deepcopy(content)
        self.next_heartbeat = now + 20


@lru_cache(maxsize=32)
def _version(path, modified):
    try:
        info = subprocess.run([str(path), '--version'], capture_output=True, timeout=2,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return ''
    match = re.search(rb'\b(\d+\.\d+\.\d+(?:-[\w.]+)?)\b', info.stdout)
    return match[1].decode('ascii') if match else ''


def cli_version(path):
    path = Path(path)
    return _version(path, path.stat().st_mtime_ns) if path.is_file() else ''


def _store_package_roots(family):
    """Resolve installed MSIX package roots for a Windows Store package family."""
    if os.name != 'nt':
        return []
    try:
        kernel32 = ctypes.WinDLL('kernel32')
        find = kernel32.FindPackagesByPackageFamily
        find.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_wchar),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        find.restype = ctypes.c_int32
        get_path = kernel32.GetPackagePathByFullName
        get_path.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_wchar)]
        get_path.restype = ctypes.c_int32
    except (AttributeError, OSError):
        return []
    count = ctypes.c_uint32(0)
    buf_len = ctypes.c_uint32(0)
    # PACKAGE_FILTER_HEAD (0x10) returns main installed packages for the current user.
    if find(family, 0x10, ctypes.byref(count), None, ctypes.byref(buf_len), None, None) != 122 or not count.value or not buf_len.value:
        return []
    names = (ctypes.c_wchar_p * count.value)()
    buf = ctypes.create_unicode_buffer(buf_len.value)
    if find(family, 0x10, ctypes.byref(count), names, ctypes.byref(buf_len), buf, None) != 0:
        return []
    roots = []
    for i in range(count.value):
        full = names[i]
        if not full:
            continue
        plen = ctypes.c_uint32(0)
        if get_path(full, ctypes.byref(plen), None) != 122 or not plen.value:
            continue
        pbuf = ctypes.create_unicode_buffer(plen.value)
        if get_path(full, ctypes.byref(plen), pbuf) == 0 and pbuf.value:
            roots.append(Path(pbuf.value))
    return roots


# Only the native window collector supplies this hint. Never read it from a chat or saved settings.
_desktop_image = None


def observe_desktop(image):
    global _desktop_image
    _desktop_image = image


def _running_desktop_cli(image):
    if not image:
        return None
    try:
        desktop = Path(image)
        if not desktop.is_absolute() or desktop.drive.startswith('\\\\') or desktop.name.lower() not in ('codex.exe', 'chatgpt.exe'):
            return None
        desktop = desktop.resolve(strict=True)
        folder = desktop.parent
        resources = folder/'resources'
        cli = (resources/'codex.exe').resolve(strict=True)
        if (not desktop.is_file() or not cli.is_file() or cli.parent != resources
                or cli.drive.startswith('\\\\') or cli == desktop):
            return None
        # Only accept a bundled CLI from a desktop app layout, not a neighbouring executable.
        if (resources/'app.asar').is_file():
            return cli
        for root in (folder, folder.parent):
            manifest = root/'AppxManifest.xml'
            if manifest.is_file():
                with manifest.open('rb') as stream:
                    if re.search(rb'<Identity\b[^>]*\bName\s*=\s*"OpenAI\.Codex"', stream.read(4096), re.I):
                        return cli
    except (OSError, RuntimeError, ValueError):
        return None


def _portable_codex_candidates(base):
    """Discover unpacked/portable desktop Codex CLI binaries under LOCALAPPDATA."""
    candidates = []
    for install_root in (base / 'Programs' / 'Codex', base / 'Programs' / 'OpenAI' / 'Codex'):
        try:
            resolved_root = install_root.resolve()
        except OSError:
            continue
        for relative in (('app', 'resources', 'codex.exe'), ('resources', 'codex.exe')):
            try:
                exe = resolved_root.joinpath(*relative).resolve()
            except OSError:
                continue
            if exe.is_relative_to(resolved_root) and exe.is_file():
                candidates.append(exe)
    return candidates


def desktop_codex(*, for_probe=False):
    """Only native executables in desktop installation directories, never PATH."""
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        raise FileNotFoundError('缺少本机应用目录')
    base = Path(local)
    packages = [p for p in (base / 'Packages').glob('OpenAI.Codex_*') if p.is_dir()]
    roots = [base, *(p / 'LocalCache' / 'Local' for p in packages)]
    candidates = []
    for root in roots:
        folder = (root / 'OpenAI' / 'Codex' / 'bin').resolve()
        for path in folder.glob('*/codex.exe'):
            resolved = path.resolve()
            if resolved.is_relative_to(folder) and resolved.is_file():
                candidates.append(resolved)
    for pkg in packages:
        for install_root in _store_package_roots(pkg.name):
            try:
                resolved_root = install_root.resolve()
                exe = (resolved_root / 'app' / 'resources' / 'codex.exe').resolve()
            except OSError:
                continue
            if exe.is_relative_to(resolved_root) and exe.is_file():
                candidates.append(exe)
    candidates.extend(_portable_codex_candidates(base))
    running = _running_desktop_cli(_desktop_image)
    if running:
        candidates.append(running)
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        raise FileNotFoundError('找不到桌面版 Codex CLI')
    # 桌面缓存可能同时保留多个版本，旧文件复制时间更晚不等于 CLI 更新。
    def rank(path):
        version = cli_version(path) if for_probe else ''
        numbers = tuple(int(n) for n in re.findall(r'[0-9]+', version.split('-')[0]))
        return numbers, '-' not in version, path == running, path.stat().st_mtime_ns
    return max(candidates, key=rank)
