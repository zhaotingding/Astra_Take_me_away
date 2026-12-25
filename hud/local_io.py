"""Local files shared by the HUD, the offline CLI, and the logon watcher."""

import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import struct
import subprocess
import sys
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


def _macho_arch_score(path: Path, machine: str | None = None) -> int:
    """Return 2 for native arch, 1 for Rosetta x86_64 on arm64 or script, 0 for incompatible."""
    host = (machine or platform.machine()).lower()
    want_arm = host in ('arm64', 'aarch64')
    CPU_X86_64 = 0x01000007
    CPU_ARM64 = 0x0100000C
    try:
        with path.open('rb') as stream:
            head = stream.read(512)
    except OSError:
        return 0
    if len(head) < 4:
        return 0
    if head.startswith(b'#!'):
        return 1
    magic_be = struct.unpack('>I', head[:4])[0]
    magic_le = struct.unpack('<I', head[:4])[0]
    cputypes = set()
    if magic_le == 0xFEEDFACF and len(head) >= 8:
        cputypes.add(struct.unpack('<I', head[4:8])[0])
    elif magic_be == 0xFEEDFACF and len(head) >= 8:
        cputypes.add(struct.unpack('>I', head[4:8])[0])
    elif magic_be == 0xCAFEBABE and len(head) >= 8:
        count = struct.unpack('>I', head[4:8])[0]
        for idx in range(min(count, 8)):
            off = 8 + idx * 20
            if off + 4 <= len(head):
                cputypes.add(struct.unpack('>I', head[off:off + 4])[0])
    else:
        return 0
    if want_arm:
        if CPU_ARM64 in cputypes:
            return 2
        if CPU_X86_64 in cputypes:
            return 1
        return 0
    return 2 if CPU_X86_64 in cputypes else 0


def _exact_case_codex(path: Path, forbidden_name: str = '') -> bool:
    try:
        names = set(os.listdir(path.parent))
    except OSError:
        return False
    if path.name not in names:
        return False
    if forbidden_name and path.name == forbidden_name:
        return False
    return True


def _is_world_writable(st) -> bool:
    return os.name != 'nt' and bool(st.st_mode & 0o002)


def _macos_desktop_codex(*, for_probe=False, bundles=None, support_roots=None, machine=None):
    """Locate trusted Codex CLI inside macOS Codex.app bundles or managed support dirs."""
    if bundles is None:
        bundles = [Path('/Applications/Codex.app'), Path.home() / 'Applications' / 'Codex.app']
    if support_roots is None:
        app_sup = Path.home() / 'Library' / 'Application Support'
        support_roots = [app_sup / 'OpenAI' / 'Codex' / 'bin', app_sup / 'Codex' / 'bin']

    candidates: list[tuple[Path, int]] = []

    for bundle in bundles:
        if not bundle.is_dir() or bundle.is_symlink():
            continue
        try:
            bundle_root = bundle.resolve()
        except OSError:
            continue
        gui_exe = 'Codex'
        plist_path = bundle_root / 'Contents' / 'Info.plist'
        if plist_path.is_file():
            try:
                info = plistlib.loads(plist_path.read_bytes())
                bundle_id = str(info.get('CFBundleIdentifier') or '').lower()
                if bundle_id and bundle_id != 'com.openai.codex' and not bundle_id.startswith('com.openai.codex.'):
                    continue
                if info.get('CFBundleExecutable'):
                    gui_exe = str(info['CFBundleExecutable'])
            except Exception:
                continue
        contents = bundle_root / 'Contents'
        patterns = (
            'Resources/codex',
            'Resources/bin/codex',
            'Resources/*/codex',
            'Resources/*/bin/codex',
            'Resources/app.asar.unpacked/bin/codex',
            'Resources/app.asar.unpacked/*/codex',
            'Helpers/codex',
            'Helpers/*/codex',
            'MacOS/codex',
        )
        for pattern in patterns:
            for item in contents.glob(pattern):
                forbidden = gui_exe if item.parent == (contents / 'MacOS') else ''
                if not _exact_case_codex(item, forbidden):
                    continue
                try:
                    resolved = item.resolve()
                    st = resolved.stat()
                except OSError:
                    continue
                if (not resolved.is_relative_to(bundle_root) or not resolved.is_file()
                        or _is_world_writable(st) or not os.access(resolved, os.X_OK)):
                    continue
                arch = _macho_arch_score(resolved, machine=machine)
                if arch > 0:
                    candidates.append((resolved, arch))

    for folder in support_roots:
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            root_resolved = folder.resolve()
        except OSError:
            continue
        for pattern in ('codex', '*/codex'):
            for item in root_resolved.glob(pattern):
                if not _exact_case_codex(item):
                    continue
                try:
                    resolved = item.resolve()
                    st = resolved.stat()
                except OSError:
                    continue
                if (not resolved.is_relative_to(root_resolved) or not resolved.is_file()
                        or _is_world_writable(st) or not os.access(resolved, os.X_OK)):
                    continue
                arch = _macho_arch_score(resolved, machine=machine)
                if arch > 0:
                    candidates.append((resolved, arch))

    dedup: dict[Path, int] = {}
    for resolved, arch in candidates:
        dedup[resolved] = max(arch, dedup.get(resolved, 0))
    if not dedup:
        raise FileNotFoundError('找不到桌面版 Codex CLI')

    def rank(path: Path):
        version = cli_version(path) if for_probe else ''
        numbers = tuple(int(n) for n in re.findall(r'[0-9]+', version.split('-')[0]))
        return numbers, '-' not in version, dedup[path], path.stat().st_mtime_ns

    return max(dedup, key=rank)


def desktop_codex(*, for_probe=False):
    """Only native executables in desktop installation directories, never PATH."""
    if sys.platform == 'darwin' and 'LOCALAPPDATA' not in os.environ:
        return _macos_desktop_codex(for_probe=for_probe)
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
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        raise FileNotFoundError('找不到桌面版 Codex CLI')
    # 桌面缓存可能同时保留多个版本，旧文件复制时间更晚不等于 CLI 更新。
    def rank(path):
        version = cli_version(path) if for_probe else ''
        numbers = tuple(int(n) for n in re.findall(r'[0-9]+', version.split('-')[0]))
        return numbers, '-' not in version, path.stat().st_mtime_ns
    return max(candidates, key=rank)
