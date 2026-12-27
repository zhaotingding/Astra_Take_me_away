"""Local files shared by the HUD, the offline CLI, and the logon watcher."""

import ctypes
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
        temp.replace(path)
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
        # Nested telemetry dictionaries can change in place between ticks.
        content = json.dumps({k: v for k, v in status.items() if k != 'updated_at'}, ensure_ascii=False)
        if content == self.previous and now < self.next_heartbeat:
            return
        write_json_atomic(self.path, status)
        self.previous = content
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
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        raise FileNotFoundError('找不到桌面版 Codex CLI')
    # 桌面缓存可能同时保留多个版本，旧文件复制时间更晚不等于 CLI 更新。
    def rank(path):
        version = cli_version(path) if for_probe else ''
        numbers = tuple(int(n) for n in re.findall(r'[0-9]+', version.split('-')[0]))
        return numbers, '-' not in version, path.stat().st_mtime_ns
    return max(candidates, key=rank)
