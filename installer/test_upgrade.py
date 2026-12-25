"""Run two real test installers on a private loopback channel. No release uploads."""
import argparse
from contextlib import contextmanager
import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import threading
import time
import winreg

APP = 'Astra_Take_me_away-Test'
ROOT = Path(os.environ['LOCALAPPDATA'])/APP
DEST = Path(os.environ['LOCALAPPDATA'])/'Programs'/APP
EXE = DEST/'app'/'AstraHUD.exe'
DIST = Path(os.environ.get('ASTRA_TEST_DIST', Path(__file__).resolve().parent/'dist'/'test')).resolve()
REG = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\' + APP
MANIFEST = 'astra-windows-x64.json'
OLD, NEW = '0.9.9', '1.0.0'


def package(version):
    return DIST/version/f'{APP}-{version}-windows-x64.exe'


class Channel(BaseHTTPRequestHandler):
    mode = 'bad_signature'
    downloads = 0

    def do_GET(self):
        if self.path == '/releases/latest/download/'+MANIFEST:
            data = json.loads((DIST/NEW/MANIFEST).read_text())
            if self.mode == 'bad_signature':
                data['release']['version'] = '1.1.0'
            body = json.dumps(data).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
        elif self.path == f'/releases/download/v{NEW}/'+package(NEW).name:
            Channel.downloads += 1
            if self.mode == 'offline':
                self.send_error(503)
                return
            self.send_response(200)
            self.end_headers()
            with package(NEW).open('rb') as file:
                if self.mode == 'bad_hash':
                    file.read(1)
                    self.wfile.write(b'!')
                shutil.copyfileobj(file, self.wfile, length=1024**2)
        else:
            self.send_error(404)


def wait(file, condition, seconds=40):
    end = time.time() + seconds
    current = None
    while time.time() < end:
        try:
            current = json.loads((ROOT/file).read_text())
            if condition(current):
                print(current, flush=True)
                return current
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    raise RuntimeError((file, current))


def click(name):
    path = ROOT/'click.tmp'
    path.write_text(name)
    path.replace(ROOT/'click.txt')


def install_into_empty_directory():
    # Both test versions are built from this checkout. Exercise the real silent
    # installer before the update, including entries often hidden by Explorer.
    # NSIS expects the unquoted /D= argument last, including when it contains spaces.
    command = f'"{package(OLD)}" /S /D={DEST}'
    DEST.mkdir(parents=True)
    child = DEST/'空文件夹'
    child.mkdir()
    result = subprocess.run(command)
    assert result.returncode == 5 and list(DEST.iterdir()) == [child] and child.is_dir()
    child.rmdir()

    marker = DEST/'测试 文件'
    with marker.open('xb') as stream:
        stream.write(b'keep')
    for attribute in (stat.FILE_ATTRIBUTE_NORMAL, stat.FILE_ATTRIBUTE_HIDDEN, stat.FILE_ATTRIBUTE_SYSTEM):
        if not ctypes.windll.kernel32.SetFileAttributesW(str(marker), attribute):
            raise ctypes.WinError()
        result = subprocess.run(command)
        assert result.returncode == 5 and list(DEST.iterdir()) == [marker]
        assert marker.read_bytes() == b'keep'
    marker.unlink()

    assert not any(DEST.iterdir())
    subprocess.run(command, check=True)
    assert EXE.is_file()


def until(condition, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.05)
    raise TimeoutError(condition)


@contextmanager
def deny_rename(directory):
    """A real directory handle with FILE_SHARE_READ | WRITE but no DELETE."""
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateFileW.restype = ctypes.c_void_p
    handle = api.CreateFileW(str(directory), 0x80000000, 3, None, 3, 0x02000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        api.CloseHandle(ctypes.c_void_p(handle))


def shell_path(csidl):
    path = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, path):
        raise OSError('Could not resolve Windows shell folder')
    return Path(path.value)


def setup_finished():
    # The new HUD sends its first receipt before setup commits and removes
    # the old files. Wait for cleanup and the installer mutex before uninstall.
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenMutexW.restype = ctypes.c_void_p
    mutex = api.OpenMutexW(0x00100000, False, 'Local\\'+APP+'-Setup')
    if mutex:
        api.CloseHandle(ctypes.c_void_p(mutex))
        return False
    if ctypes.get_last_error() != 2:
        raise ctypes.WinError(ctypes.get_last_error())
    return not (shell_path(28)/(APP+'.setup-state')).exists()


def snapshot():
    paths = [EXE, DEST/'Uninstall.exe', DEST/'astra.ini', DEST/'Startup.lnk',
             ROOT/'data'/'ui-settings.json', shell_path(16)/(APP+'.lnk'), shell_path(2)/(APP+'.lnk')]
    files = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as key:
        values = {name: (value, kind) for name, value, kind in
                  (winreg.EnumValue(key, i) for i in range(winreg.QueryInfoKey(key)[1]))}
    return files, values


def recovery_matrix():
    """Run only against disposable, separately built -Test packages."""
    incoming, backup = DEST/'.incoming', DEST/'.rollback'
    control = shell_path(28)/(APP+'.setup-state')
    trace = ROOT/'recovery.log'
    prefs = ROOT/'data'/'ui-settings.json'
    old = snapshot()
    assert old[1]['InstallLocation'][0] == str(DEST) and old[1]['DisplayVersion'][0] == OLD
    user_file = DEST/'app'/'user-note.txt'
    with user_file.open('xb') as stream:
        stream.write(b'user data')
    (ROOT/'snapshot.json').write_text(json.dumps(old, indent=2), encoding='utf-8')

    def run(fault='', auto=False):
        command = [str(package(NEW)), '/S']
        if auto:
            command.append('/UPDATE')
        return subprocess.Popen(command, env=dict(os.environ, ASTRA_SETUP_FAULT=fault, ASTRA_SETUP_TRACE=str(trace)))

    def status(p, expected):
        rc = p.wait(timeout=150)
        print('setup exit', rc, flush=True)
        assert rc == expected, (rc, expected, trace)

    def unchanged():
        assert snapshot() == old
        assert user_file.read_bytes() == b'user data' and not backup.exists()

    def launch(version, previous):
        state = wait('instance.json', lambda s: s['version'] == version and s['pid'] != previous, 60)
        assert state['theme'] == 'forest' and Path(state['exe']) == EXE
        wait('state.json', lambda s: s['language'] == 'en' and s['theme'] == 'forest')
        assert hashlib.sha256(prefs.read_bytes()).hexdigest() == old[0][str(prefs)]
        return state['pid']

    first = json.loads((ROOT/'instance.json').read_text())['pid']
    for directory in (incoming, backup):
        directory.mkdir()
        marker = directory/'not-from-setup.txt'
        with marker.open('xb') as stream:
            stream.write(b'keep')
        status(run(), 8)
        assert marker.read_bytes() == b'keep' and not control.exists()
        marker.unlink()
        directory.rmdir()
        unchanged()
    print('PASS unknown .incoming and .rollback left untouched')
    status(run('stop'), 8)
    unchanged()
    print('PASS 21 stop refused, original installation unchanged')
    with deny_rename(DEST/'app'):
        status(run(), 8)
    unchanged()
    assert 'move app attempt=20' in trace.read_text()
    print('PASS 22 backup blocked by real handle')
    with deny_rename(DEST/'Uninstall.exe'):
        status(run(), 8)
    unchanged()
    print('PASS 23 locked uninstaller prevented metadata replacement')
    offset = len(trace.read_text())
    with deny_rename(DEST/'Uninstall.exe'):
        p = run('registered')
        until(lambda: 'replace attempt=1 ' in trace.read_text()[offset:])
    # 解锁后必须完成登记，随后由故障注入触发回滚，不能用任意失败冒充通过。
    status(p, 8)
    assert 'TEST: registered' in trace.read_text()[offset:]
    unchanged()
    print('PASS 23 transient file lock retried, registration completed and rolled back')

    p = run('pause-registered')
    until(lambda: 'paused registered' in trace.read_text())
    with deny_rename(DEST/'app'):
        status(p, 8)
        assert control.exists() and (backup/'AstraHUD.exe').is_file()
        assert (backup/'user-note.txt').read_bytes() == b'user data'
    print('PASS 26 recovery deferred with original backup and journal preserved')

    # Terminate only the child we just created. Its test-only pause is after
    # activation, before registration, with no helper performing file moves.
    p = run('interrupt')
    until(lambda: 'recover registering' in trace.read_text() and incoming.exists())
    until(lambda: backup.exists() and EXE.exists() and not incoming.exists())
    assert control.exists() and p.poll() is None
    p.terminate()
    p.wait(timeout=15)
    assert (backup/'AstraHUD.exe').is_file() and control.exists()
    print('Interrupted setup after directory switch')
    status(run('stop'), 8)
    unchanged()
    assert not control.exists()
    print('PASS 27 interrupted swap recovered before Validate')

    proc = subprocess.Popen([str(EXE)])
    previous = launch(OLD, first)
    assert previous == proc.pid
    p = run(auto=True)
    until(incoming.exists)
    start = time.monotonic()
    with deny_rename(incoming):
        status(p, 8)
        held = time.monotonic() - start
        assert held >= 5 and 'move .incoming attempt=20' in trace.read_text()
        unchanged()
        previous = launch(OLD, previous)
        print('PASS 18/19 held %.2fs, previous version restarted, full snapshot unchanged' % held)
    # Deliberately do not delete anything or repair the registry between attempts.
    status(run(auto=True), 0)
    current = launch(NEW, previous)
    assert snapshot()[1]['DisplayVersion'][0] == NEW
    assert not control.exists() and not backup.exists() and not incoming.exists()
    notes = list(DEST.glob('.astra-preserved-*/user-note.txt'))
    assert len(notes) == 1 and notes[0].read_bytes() == b'user data'
    assert list(notes[0].parent.rglob('*')) == notes
    print('PASS 20 direct retry after release, retained only the extra file')

    offset = len(trace.read_text())
    p = run(auto=True)
    until(incoming.exists)
    with deny_rename(incoming):
        until(lambda: 'move .incoming attempt=1 ' in trace.read_text()[offset:])
    status(p, 0)
    launch(NEW, current)
    assert not control.exists() and not backup.exists() and not incoming.exists()
    assert list(DEST.glob('.astra-preserved-*')) == [notes[0].parent]
    print('PASS 17/28 transient lock retried, obsolete files removed, user data retained', flush=True)


def main():
    global DEST, EXE, ROOT
    parser = argparse.ArgumentParser()
    parser.add_argument('--recovery', action='store_true', help='Run destructive failure cases only in a new test root')
    parser.add_argument('--root', type=Path, help='New test directory for both program and test data')
    args = parser.parse_args()
    if args.recovery and not args.root:
        parser.error('--recovery requires --root')
    if args.root:
        folder = args.root.resolve()
        folder.mkdir(parents=True)
        os.environ['LOCALAPPDATA'] = str(folder/'profile')
        ROOT, DEST = folder/'profile'/APP, folder/'program'
        EXE = DEST/'app'/'AstraHUD.exe'
    if any((shell_path(n)/(APP+'.lnk')).exists() for n in (2, 16)):
        raise RuntimeError('Existing test shortcuts found')
    if (shell_path(28)/(APP+'.setup-state')).exists():
        raise RuntimeError('An existing test installation needs recovery')
    if DEST.exists() or ROOT.exists():
        raise RuntimeError('Use a clean isolated test profile')
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG):
            raise RuntimeError('A test installation is already registered')
    except FileNotFoundError:
        pass
    server = ThreadingHTTPServer(('127.0.0.1',49261), Channel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    install_into_empty_directory()
    process = subprocess.Popen([str(EXE)])
    wait('instance.json', lambda state: state['version'] == OLD and state['pid'] == process.pid)
    state = wait('state.json', lambda s: '签名无效' in s['status'] or 'Invalid signature' in s['status'])
    assert state['encoder'] and state['dubias'] and state['visible']
    assert state['pending_probe'] == '安装抽检'
    assert state['qt_only'] and state['offline_rates']
    click('english')
    wait('state.json', lambda s: s['language'] == 'en' and 'Invalid signature' in s['status'])
    click('theme')
    wait('state.json', lambda s: s['theme'] == 'forest')
    prefs = ROOT/'data'/'ui-settings.json'
    before = prefs.read_bytes()
    if args.recovery:
        server.shutdown()
        recovery_matrix()
        return
    Channel.mode = 'offline'
    click('refresh')
    wait('state.json', lambda s: s['installer'] and 'Available: v' in s['status'])
    assert Channel.downloads == 0
    click('install')
    wait('state.json', lambda s: 'Download failed' in s['status'])
    Channel.mode = 'bad_hash'
    click('install')
    wait('state.json', lambda s: 'SHA-256' in s['status'])
    assert process.poll() is None and not list((ROOT/'updates').iterdir())
    Channel.mode = 'ok'
    click('install')
    process.wait(timeout=120)
    state = wait('instance.json', lambda s: s['version'] == NEW and s['pid'] != process.pid, 55)
    assert state['theme'] == 'forest' and Path(state['data']).resolve() == prefs.parent.resolve() and prefs.read_bytes() == before
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as key:
        assert winreg.QueryValueEx(key, 'DisplayVersion')[0] == NEW
    state = wait('state.json', lambda s: s['language'] == 'en' and 'Up to date' in s['status'] and not s['visible'])
    assert state['qt_only'] and state['encoder'] and state['dubias'] and state['offline_rates']
    assert state['pending_probe'] == '更新抽检'
    assert Channel.downloads == 3
    until(setup_finished)
    assert not (DEST/'.rollback').exists() and not (DEST/'.incoming').exists()
    server.shutdown()
    print('PASS. Installed test profile retained for manual wizard checks.', flush=True)


if __name__ == '__main__':
    main()
