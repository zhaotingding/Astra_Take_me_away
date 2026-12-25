"""macOS and POSIX platform helpers: data paths, flock single-instance locks,
process-group cleanup, non-activating NSPanel hints, and LaunchAgent login items.
"""
from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import sys
import time

import release
from local_io import write_json_atomic

IS_MACOS = sys.platform == 'darwin'
IS_WINDOWS = os.name == 'nt'
NO_WINDOW_FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

if sys.platform == 'darwin':
    UI_FONT_CSS = '"PingFang SC", ".AppleSystemUIFont", sans-serif'
    LATIN_FONT_CSS = '".AppleSystemUIFont", "PingFang SC", sans-serif'
    MONO_FONT_CSS = '"Menlo", "PingFang SC", monospace'
else:
    UI_FONT_CSS = '"Microsoft YaHei UI", "PingFang SC", ".AppleSystemUIFont", sans-serif'
    LATIN_FONT_CSS = '"Segoe UI", ".AppleSystemUIFont", "PingFang SC", sans-serif'
    MONO_FONT_CSS = '"Consolas", "Menlo", "PingFang SC", monospace'

ACCESSIBILITY_URL = 'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'


def app_data_root(app_id: str | None = None) -> Path:
    """Per-user writable application support root. Never inside the app bundle."""
    name = app_id or release.APP_ID
    if os.name == 'nt':
        return Path(os.environ['LOCALAPPDATA']) / name
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / name
    base = Path(os.environ.get('XDG_DATA_HOME', str(Path.home() / '.local' / 'share')))
    return base / name


def ui_font_family(role: str = 'ui') -> str:
    if sys.platform == 'darwin':
        if role == 'mono':
            return 'Menlo'
        if role == 'latin':
            return '.AppleSystemUIFont'
        return 'PingFang SC'
    if role == 'mono':
        return 'Consolas'
    if role == 'latin':
        return 'Segoe UI'
    return 'Microsoft YaHei UI'


class PosixMutex:
    """Kernel-managed fcntl.flock handle automatically released on process exit."""

    def __init__(self, fd: int, path: Path):
        self.fd = fd
        self.path = path

    def close(self):
        if self.fd is None:
            return
        import fcntl
        fd, self.fd = self.fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _lock_path(name: str) -> Path:
    safe = ''.join(ch if ch.isalnum() or ch in ('-', '_', '.') else '_' for ch in name)
    folder = app_data_root() / 'locks'
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f'{safe}.lock'


def acquire_posix_lock(name: str) -> PosixMutex | None:
    import fcntl
    path = _lock_path(name)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return None
        raise
    try:
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
    except OSError:
        pass
    return PosixMutex(fd, path)


def is_posix_lock_held(name: str) -> bool:
    import fcntl
    path = app_data_root() / 'locks' / (''.join(ch if ch.isalnum() or ch in ('-', '_', '.') else '_' for ch in name) + '.lock')
    if not path.is_file():
        return False
    try:
        fd = os.open(str(path), os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        return exc.errno in (errno.EACCES, errno.EAGAIN)
    else:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


class PosixProcessGroup:
    """Terminate an entire POSIX child session/process group on stop or exit."""

    def __init__(self, process):
        self.process = process
        pid = getattr(process, 'pid', None)
        self.handle = pid if isinstance(pid, int) and pid > 0 else None

    def close(self):
        pgid = self.handle
        if not pgid:
            return
        self.handle = None
        for sig, wait_s in ((signal.SIGTERM, 0.25), (signal.SIGKILL, 0.0)):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                return
            if wait_s and self.process is not None:
                deadline = time.monotonic() + wait_s
                while time.monotonic() < deadline:
                    if self.process.poll() is not None:
                        return
                    time.sleep(0.03)


def configure_macos_overlay(view_ptr: int) -> int | None:
    """Keep Qt.Tool NSPanel visible across Spaces/fullscreen without stealing focus."""
    if sys.platform != 'darwin' or not view_ptr or int(view_ptr) < 0x10000:
        return None
    try:
        objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
        sel_reg = objc.sel_registerName
        sel_reg.argtypes = [ctypes.c_char_p]
        sel_reg.restype = ctypes.c_void_p
        msg_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        if not msg_addr:
            return None

        msg_ptr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
        msg_responds = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
        msg_set_bool = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)(msg_addr)
        msg_set_ulong = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(msg_addr)

        window = msg_ptr(ctypes.c_void_p(int(view_ptr)), sel_reg(b'window'))
        if not window:
            return None
        responds_sel = sel_reg(b'respondsToSelector:')
        for name, flag in ((b'setHidesOnDeactivate:', False),
                           (b'setFloatingPanel:', True),
                           (b'setBecomesKeyOnlyIfNeeded:', True)):
            sel = sel_reg(name)
            if msg_responds(window, responds_sel, sel):
                msg_set_bool(window, sel, flag)
        # CanJoinAllSpaces (1<<0) | Stationary (1<<4) | FullScreenAuxiliary (1<<8)
        beh_sel = sel_reg(b'setCollectionBehavior:')
        if msg_responds(window, responds_sel, beh_sel):
            msg_set_ulong(window, beh_sel, (1 << 0) | (1 << 4) | (1 << 8))
        return int(window)
    except OSError:
        return None


def open_accessibility_settings() -> bool:
    if sys.platform != 'darwin':
        return False
    try:
        subprocess.Popen(['open', ACCESSIBILITY_URL],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def show_startup_error(message: str, title: str = 'Astra Take Me Away'):
    if os.name == 'nt':
        ctypes.windll.user32.MessageBoxW(None, str(message), title, 16)
        return
    if sys.platform == 'darwin':
        script = 'on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical\nend run'
        try:
            subprocess.run(['osascript', '-e', script, title, str(message)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=30, check=False)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    sys.stderr.write(f'{title}: {message}\n')


def login_agent_label() -> str:
    slug = release.APP_ID.lower().replace('_', '-')
    return f'com.zhaotingding.{slug}'


def login_agent_path() -> Path:
    return Path.home() / 'Library' / 'LaunchAgents' / f'{login_agent_label()}.plist'


def login_item_enabled() -> bool:
    return login_agent_path().is_file()


def default_startup_command() -> list[str]:
    if getattr(sys, 'frozen', False):
        return [str(Path(sys.executable).resolve()), '--startup']
    return [str(Path(sys.executable).resolve()),
            str(Path(__file__).with_name('desktop.py').resolve()), '--startup']


def set_login_item(enabled: bool, program_args: list[str] | None = None) -> Path:
    path = login_agent_path()
    if not enabled:
        path.unlink(missing_ok=True)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'Label': login_agent_label(),
        'ProgramArguments': list(program_args or default_startup_command()),
        'RunAtLoad': True,
        'KeepAlive': False,
        'ProcessType': 'Interactive',
    }
    raw = plistlib.dumps(payload, fmt=plistlib.FMT_XML)
    temp = path.with_suffix(f'.{os.getpid()}.tmp')
    try:
        temp.write_bytes(raw)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def mark_pending_probe(reason: str, root: Path | None = None):
    """Persist PendingProbe marker in install-state.ini for macOS installer/updater."""
    target = (root or app_data_root()) / 'install-state.ini'
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(f'.{os.getpid()}.tmp')
    try:
        temp.write_text(f'[General]\nPendingProbe={reason}\n', encoding='utf-8')
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def write_receipt(root: Path, payload: dict):
    write_json_atomic(root / 'instance.json', payload)
