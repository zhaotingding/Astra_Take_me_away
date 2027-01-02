"""Run two real test installers on a private loopback channel. No release uploads."""
import argparse
from contextlib import contextmanager
import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import winreg

from packaging.version import Version

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'hud'))
import release

APP = release.APP_ID + '-Test'
ROOT = Path(os.environ['LOCALAPPDATA'])/APP
DEST = Path(os.environ['LOCALAPPDATA'])/'Programs'/APP
EXE = DEST/'app'/'AstraHUD.exe'
DIST = Path(os.environ.get('ASTRA_TEST_DIST', Path(__file__).resolve().parent/'dist'/'test')).resolve()
REG = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\' + APP
MANIFEST = release.MANIFEST
OLD, NEW = None, None


def version_key(value):
    if not (release.STABLE_VERSION.fullmatch(value) or release.BETA_VERSION.fullmatch(value)):
        raise ValueError(f'Invalid test version: {value}')
    return Version(value)


def previous_release(new):
    tags = subprocess.check_output(['git', 'tag', '--merged', 'HEAD', '--list', 'v*'],
                                   cwd=Path(__file__).parent, text=True)
    older = [t[1:] for t in tags.splitlines() if re.fullmatch(r'v\d+\.\d+\.\d+', t)
             and version_key(t[1:]) < version_key(new)]
    if not older:
        raise ValueError('No previous release tag found. Specify --old explicitly.')
    return max(older, key=version_key)


def package(version):
    return DIST/version/f'{APP}-{version}-windows-x64.exe'


def check_package(version):
    path = package(version)
    data = json.loads((path.parent/MANIFEST).read_text(encoding='utf-8'))['release']
    if (data['version'], data['file'], data['repo']) != (version, path.name, release.REPOSITORY):
        raise ValueError(f'Unexpected test manifest: {path.parent}')
    with path.open('rb') as file:
        if path.stat().st_size != data['size'] or hashlib.file_digest(file, 'sha256').hexdigest() != data['sha256']:
            raise ValueError(f'Corrupt test installer: {path}')


class Channel(BaseHTTPRequestHandler):
    mode = 'bad_signature'
    downloads = []
    delta = None
    assets = []
    stable_version = None
    dedicated_only = False

    def do_GET(self):
        beta = release.BETA_VERSION.fullmatch(NEW)
        if beta and self.path == '/releases?per_page=30':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps([dict(tag_name='v'+NEW, prerelease=True, draft=False,
                target_commitish='Beta', assets=[dict(name=name) for name in self.assets])]).encode())
            return
        stable = self.path in ('/releases/latest/download/'+MANIFEST, '/releases/channel/stable.json')
        if beta and self.path == '/releases/channel/beta.json':
            self.path = f'/releases/download/v{NEW}/'+MANIFEST
        if stable or (beta and self.path == f'/releases/download/v{NEW}/'+MANIFEST):
            data = json.loads((DIST / (self.stable_version if stable and beta else NEW) / MANIFEST).read_text())
            if self.mode == 'bad_signature':
                signature = data['signature']
                data['signature'] = ('B' if signature[0] == 'A' else 'A') + signature[1:]
            body = json.dumps(data).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
        elif self.path in {f'/releases/download/v{NEW}/'+name for name in self.assets if name.endswith('.exe')}:
            name = self.path.rsplit('/', 1)[1]
            Channel.downloads.append(name)
            if self.mode == 'offline':
                self.send_error(503)
                return
            self.send_response(200)
            self.end_headers()
            with (DIST/NEW/name).open('rb') as file:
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
    # Check the real silent installer, including entries often hidden by Explorer.
    # NSIS expects the unquoted /D= argument last, including when it contains spaces.
    # 纯增量内测版不能新装。先装它支持的正式版，再用兼容增量还原起测版本。
    old_item = json.loads((DIST/OLD/MANIFEST).read_text())['release']
    seed = OLD
    if old_item.get('delta_only'):
        seed = next(v for v in old_item['compat_from'] if release.STABLE_VERSION.fullmatch(v))
        check_package(seed)
    command = f'"{package(seed)}" /S /D={DEST}'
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
    if seed != OLD:
        subprocess.run([str(package(OLD)), '/S'], check=True)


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


def check_launcher(pid, version):
    # 以目标完整清单判断入口，旧包回滚时仍应由 AstraHUD 自身监管。
    inventory = DIST/version/'work'/'files.tsv'
    if not inventory.is_file():
        return
    native = any(row.endswith('\tAstraLauncher.exe') for row in inventory.read_text('utf8').splitlines())
    expected = EXE.with_name('AstraLauncher.exe') if native else EXE
    assert expected.is_file()
    if native:
        assert (EXE.parent/'licenses/RustLauncher.txt').stat().st_size > 0
    command = """
    $ErrorActionPreference = 'Stop'
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ASTRA_TEST_LINK)
    $hud = Get-CimInstance Win32_Process -Filter "ProcessId=$env:ASTRA_TEST_PID"
    $owner = Get-Process -Id $hud.ParentProcessId
    if ($link.TargetPath -ne $env:ASTRA_TEST_OWNER -or $link.Arguments -ne '--startup' -or
        $owner.Path -ne $env:ASTRA_TEST_OWNER) { throw 'Wrong startup link or supervisor' }
    """
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                   env=dict(os.environ, ASTRA_TEST_LINK=str(DEST/'Startup.lnk'),
                            ASTRA_TEST_OWNER=str(expected), ASTRA_TEST_PID=str(pid)),
                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=20, check=True)
    print('PASS startup shortcut and live supervisor:', expected.name, flush=True)


def recovery_matrix(upgraded_theme):
    """Run only against disposable, separately built -Test packages."""
    incoming, backup = DEST/'.incoming', DEST/'.rollback'
    control = shell_path(28)/(APP+'.setup-state')
    trace = ROOT/'recovery.log'
    prefs = ROOT/'data'/'ui-settings.json'
    old = snapshot()
    old_files = {p.relative_to(DEST):hashlib.sha256(p.read_bytes()).digest()
                 for p in (DEST/'app').rglob('*') if p.is_file()}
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
        for rel, expected in old_files.items():
            assert hashlib.sha256((DEST/rel).read_bytes()).digest() == expected, rel
        assert user_file.read_bytes() == b'user data' and not backup.exists()

    def launch(version, previous):
        state = wait('instance.json', lambda s: s['version'] == version and s['pid'] != previous, 60)
        # 回滚必须恢复旧版选中的森林。重试成功后按与正常升级相同的规则读取旧偏好。
        theme = 'forest' if version == OLD else upgraded_theme
        assert state['theme'] == theme and Path(state['exe']) == EXE
        wait('state.json', lambda s: s['pid'] == state['pid'] and s['language'] == 'en' and s['theme'] == theme)
        assert hashlib.sha256(prefs.read_bytes()).hexdigest() == old[0][str(prefs)]
        return state['pid']

    first = json.loads((ROOT/'instance.json').read_text())['pid']
    for directory in (incoming, backup):
        directory.mkdir()
        marker = directory/'not-from-setup.txt'
        with marker.open('xb') as stream:
            stream.write(b'keep')
        status(run(), 26)
        assert marker.read_bytes() == b'keep' and not control.exists()
        marker.unlink()
        directory.rmdir()
        unchanged()
    print('PASS unknown .incoming and .rollback left untouched')
    # 进度文件短暂被只读句柄占用时必须重试，并真正走到停止故障点。
    offset = len(trace.read_text()) if trace.exists() else 0
    p = run('stop')
    until(control.exists)
    with deny_rename(control):
        until(lambda: 'replace attempt=1 ' in trace.read_text()[offset:])
    status(p, 20)
    assert 'TEST: stop' in trace.read_text()[offset:]
    unchanged()
    print('PASS 21 journal lock retried, stop refused, original installation unchanged')
    with deny_rename(DEST/'app'):
        status(run(), 21)
    unchanged()
    assert 'move app attempt=20' in trace.read_text()
    print('PASS 22 backup blocked by real handle')
    with deny_rename(DEST/'Uninstall.exe'):
        status(run(), 23)
    unchanged()
    print('PASS 23 locked uninstaller prevented metadata replacement')
    offset = len(trace.read_text())
    with deny_rename(DEST/'Uninstall.exe'):
        p = run('registered')
        until(lambda: 'replace attempt=1 ' in trace.read_text()[offset:])
    # 解锁后必须完成登记，随后由故障注入触发回滚，不能用任意失败冒充通过。
    status(p, 23)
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
    status(run('stop'), 20)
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
        status(p, 22)
        held = time.monotonic() - start
        assert held >= 5 and 'move .incoming attempt=20' in trace.read_text()
        unchanged()
        previous = launch(OLD, previous)
        print('PASS 18/19 held %.2fs, previous version restarted, full snapshot unchanged' % held)
    # 新版写出回执后故障，必须停止新版两个进程并恢复旧启动入口。
    if (DIST/NEW/'work'/'dist'/'AstraHUD'/'AstraLauncher.exe').is_file():
        offset = len(trace.read_text())
        status(run('launched', auto=True), 23)
        assert 'TEST: launched' in trace.read_text()[offset:]
        unchanged()
        previous = launch(OLD, previous)
        check_launcher(previous, OLD)
        print('PASS restored previous supervisor after new HUD receipt', flush=True)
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
    restarted = launch(NEW, current)
    check_launcher(restarted, NEW)
    assert not control.exists() and not backup.exists() and not incoming.exists()
    assert list(DEST.glob('.astra-preserved-*')) == [notes[0].parent]
    print('PASS 17/28 transient lock retried, obsolete files removed, user data retained', flush=True)


def uninstall_test():
    """Only remove this run's registered test application. Preserve the private profile."""
    until(setup_finished)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as key:
        location = Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve()
    if location != DEST.resolve() or (DEST/'app'/'AstraHUD.exe').resolve() != EXE:
        raise RuntimeError('Unexpected test installation location')
    prefs = ROOT/'data'/'ui-settings.json'
    before = prefs.read_bytes()
    subprocess.run([str(DEST/'Uninstall.exe'), '/S'], check=True, timeout=90)
    until(lambda: not EXE.exists() and not (DEST/'astra.ini').exists())
    until(setup_finished)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG):
            raise AssertionError('Test uninstall registration still present')
    except FileNotFoundError:
        pass
    assert prefs.read_bytes() == before
    assert not EXE.with_name('AstraLauncher.exe').exists() and not (DEST/'Startup.lnk').exists()
    assert not any((shell_path(n)/(APP+'.lnk')).exists() for n in (2, 16))
    print('PASS test uninstall removed registration and shortcuts, preferences intact')


def main():
    global DEST, EXE, ROOT, OLD, NEW
    parser = argparse.ArgumentParser()
    parser.add_argument('--old', help='Source version (default: previous stable tag)')
    parser.add_argument('--new', default=release.VERSION, help='Target version (default: current HUD version)')
    parser.add_argument('--uninstall', action='store_true', help='Uninstall the test instance after a successful run')
    parser.add_argument('--recovery', action='store_true', help='Run destructive failure cases only in a new test root')
    parser.add_argument('--missing-base', action='store_true', help='Simulate a missing runtime file in a fresh delta test')
    parser.add_argument('--missing-registration', action='store_true', help='Exercise repair in an isolated test profile')
    parser.add_argument('--stale-registration', action='store_true', help='Exercise a stale desktop version during a delta upgrade')
    parser.add_argument('--root', type=Path, help='New test directory for both program and test data')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Checks require Python assertions enabled')
    try:
        NEW = args.new
        version_key(NEW)
        OLD = args.old or previous_release(NEW)
        if version_key(OLD) >= version_key(NEW):
            parser.error('Expected --old < --new')
        for version in (OLD, NEW):
            check_package(version)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(f'Test installers: {OLD} -> {NEW} in {DIST}', flush=True)
    if args.recovery and not args.root:
        parser.error('--recovery requires --root')
    item = json.loads((DIST/NEW/MANIFEST).read_text())['release']
    Channel.assets = [f.name for f in (DIST/NEW).iterdir() if f.is_file()]
    if release.BETA_VERSION.fullmatch(NEW):
        Channel.stable_version = max((p.name for p in DIST.iterdir() if release.STABLE_VERSION.fullmatch(p.name)
                                      and version_key(p.name) <= version_key(OLD) and (p/MANIFEST).is_file()),
                                     key=version_key)
        # 新客户端的回环源刻意不提供标准文件名，确保真正覆盖纯增量发现流程。
        Channel.dedicated_only = item.get('delta_only') and version_key(OLD) >= Version('1.4.1-beta.3')
        if Channel.dedicated_only:
            Channel.assets.remove(package(NEW).name)
    # 复现实装旧客户端的选择。beta.2 起识别多来源，beta.3 起不再回退到兼容包。
    delta = item.get('delta')
    if version_key(OLD) >= Version('1.4.1-beta.2') and item.get('deltas'):
        delta = next((d for d in item['deltas'] if d['from'] == OLD), None)
    if (delta and delta['from'] == OLD and version_key(OLD) >= Version('1.3.0')
            and (delta['size'] < item['size'] or version_key(OLD) >= Version('1.4.1-beta.3'))):
        Channel.delta = f'{APP}-delta-{OLD}-to-{NEW}-windows-x64.exe'
        assert delta['file'] == Channel.delta
        path = DIST/NEW/Channel.delta
        assert path.stat().st_size == delta['size'] and hashlib.sha256(path.read_bytes()).hexdigest() == delta['sha256']
    if args.missing_base and (not args.root or args.recovery or not Channel.delta or item.get('delta_only')):
        parser.error('--missing-base requires an isolated upgrade with a matching delta')
    if args.missing_registration and (not args.root or args.recovery or args.missing_base):
        parser.error('--missing-registration requires a separate test root')
    if args.stale_registration and (not args.root or not Channel.delta or args.recovery
                                    or args.missing_base or args.missing_registration):
        parser.error('--stale-registration requires a separate test root and a matching delta')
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
    with ThreadingHTTPServer(('127.0.0.1',49261), Channel) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            exercise(args.recovery, server, args.missing_base, args.missing_registration, args.stale_registration)
        finally:
            server.shutdown()
    if args.uninstall:
        uninstall_test()
    else:
        print('PASS. Installed test profile retained for manual wizard checks.', flush=True)


def check_stale_registration(process):
    # 只改本次隔离安装的登记。保留旧程序运行，先验证坏文件不会被误当成登记过期。
    assert APP.endswith('-Test') and DEST.parent == ROOT.parents[1]
    stale = '1.4.3-beta.2' if OLD != '1.4.3-beta.2' else '1.4.3-beta.1'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        assert Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve() == DEST
        assert winreg.QueryValueEx(key, 'DisplayVersion')[0] == OLD
        winreg.SetValueEx(key, 'DisplayVersion', 0, winreg.REG_SZ, stale)
    before = snapshot()
    path = DEST/'app'/'使用说明.md'
    original = path.read_bytes()
    try:
        path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        attempt = subprocess.run([str(DIST/NEW/Channel.delta), '/S', '/UPDATE'], timeout=90)
        assert attempt.returncode == 31 and process.poll() is None
        assert snapshot() == before and not (DEST/'.incoming').exists()
    finally:
        path.write_bytes(original)
    print('PASS stale registration and changed old file refused before stopping client', flush=True)


def exercise(recovery, server, missing_base, missing_registration, stale_registration=False):
    install_into_empty_directory()
    process = subprocess.Popen([str(EXE)])
    wait('instance.json', lambda state: state['version'] == OLD and state['pid'] == process.pid)
    state = wait('state.json', lambda s: '签名无效' in s['status'] or 'Invalid signature' in s['status'])
    assert state['encoder'] and state['dubias'] and state['visible']
    seeded = json.loads((DIST/OLD/MANIFEST).read_text())['release'].get('delta_only')
    assert state['pending_probe'] == ('更新抽检' if seeded else '安装抽检')
    assert state['qt_only'] and state['offline_rates']
    click('english')
    wait('state.json', lambda s: s['language'] == 'en' and 'Invalid signature' in s['status'])
    click('theme')
    wait('state.json', lambda s: s['theme'] == 'forest')
    prefs = ROOT/'data'/'ui-settings.json'
    beta = release.BETA_VERSION.fullmatch(NEW)
    if beta:
        assert not state['beta'] and not state['available']
        Channel.mode = 'ok'
        click('join-beta')
        wait('state.json', lambda s: s['beta'] and s['installer'] and not s['working'])
        assert not Channel.downloads
        print('PASS Beta enrollment and signed notification before download')
    before = prefs.read_bytes()
    # An older profile starts in Ocean once. A selection saved by an Ocean-aware version wins.
    expected_theme = 'forest' if json.loads(before).get('ocean_default_applied') is True else 'ocean'
    if recovery:
        server.shutdown()
        recovery_matrix(expected_theme)
        return
    primary = package(NEW).name
    attempts = [Channel.delta] if Channel.delta else []
    if not Channel.dedicated_only:
        attempts.append(primary)
    for mode, failure in [('offline', 'Download failed'), ('bad_hash', 'SHA-256'), ('ok', '')]:
        Channel.mode = mode
        Channel.downloads.clear()
        click('refresh')
        label = 'Beta available' if beta else 'Available'
        offer = wait('state.json', lambda s: s['installer'] and f'{label}: v{NEW}' in s['status']
                     and s['available']['version'] == NEW)
        if Channel.delta:
            assert 'Delta update' in offer['status'] and 'MB' in offer['status']
        assert not Channel.downloads
        if not failure:
            break
        click('install')
        wait('state.json', lambda s: failure in s['status'] and not s['working'])
        assert Channel.downloads == attempts, Channel.downloads
        assert process.poll() is None and not list((ROOT/'updates').iterdir())
    if missing_base:
        # 使用两代打包方式都会复用的离线词表，旧版专用文件本就应被淘汰。
        vocab, = (DEST/'app/context-runtime/encoding').iterdir()
        vocab.rename(ROOT/'held-vocabulary')
    if missing_registration:
        # 只改本轮临时安装的 Test 登记。缺少受保护清单时必须拒绝修复。
        assert APP.endswith('-Test') and DEST.parent == ROOT.parents[1]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            assert Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve() == DEST
            assert winreg.QueryValueEx(key, 'DisplayVersion')[0] == OLD
            for field in ('InstallLocation', 'DisplayVersion'):
                winreg.DeleteValue(key, field)
        inventory = DEST/'app'/'.astra-files'
        inventory.rename(ROOT/'held-inventory')
        try:
            result = subprocess.run([str(package(NEW)), '/S', '/UPDATE'], timeout=90)
            assert result.returncode == 3 and process.poll() is None
            assert 'code=3' in (ROOT/'last-install.ini').read_text()
            assert 'InstallLocation' not in snapshot()[1]
        finally:
            (ROOT/'held-inventory').rename(inventory)
        print('PASS refused missing inventory before stopping old client', flush=True)
    if stale_registration:
        check_stale_registration(process)
    click('install')
    process.wait(timeout=120)
    instance = wait('instance.json', lambda s: s['version'] == NEW and s['pid'] != process.pid, 55)
    assert Path(instance['exe']).resolve() == EXE
    assert instance['theme'] == expected_theme, (instance['theme'], expected_theme)
    assert Path(instance['data']).resolve() == prefs.parent.resolve() and prefs.read_bytes() == before
    print(f'PASS theme: forest -> {expected_theme}, previous preference file unchanged')
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as key:
        assert winreg.QueryValueEx(key, 'DisplayVersion')[0] == NEW
        assert Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve() == DEST
    if missing_registration or stale_registration:
        until(setup_finished)
        assert 'code=0' in (ROOT/'last-install.ini').read_text()
        print('PASS recovered registration from a verified running installation', flush=True)
    state = wait('state.json', lambda s: s.get('pid') == instance['pid'] and s.get('version') == NEW
                 and s['language'] == 'en' and not s['visible']
                 and (('No newer stable or beta' in s['status'] and s['beta']) if beta else 'Up to date' in s['status']))
    assert state['qt_only'] and state['encoder'] and state['dubias'] and state['offline_rates']
    assert state['modelbank'] and state['capture'] and not state['available']
    if 'deferred_settings' in state:
        assert state['deferred_settings']
        print('PASS hidden update check completed before building settings controls', flush=True)
    if (EXE.parent/'_internal/AstraToken.dll').is_file():
        assert state['native_encoder'] and (EXE.parent/'licenses/RustToken.txt').stat().st_size > 0
        print('PASS native o200k_base encoder loaded', flush=True)
        if 'native_order' in state:
            assert state['native_order']
            print('PASS native event order, missing timestamp and equal keys', flush=True)
    if (EXE.parent/'_internal/AstraSky.dll').is_file():
        assert state['native_sky'] and (EXE.parent/'licenses/RustSky.txt').stat().st_size > 0
        print('PASS native sky projection matched Python in the installed package', flush=True)
    if (EXE.parent/'_internal/steam-textures.bin').is_file():
        assert state['materials'] == 6
        print('PASS installed package mapped all six steam textures', flush=True)
    if 'bubbles' in state:
        assert state['bubbles'] and (EXE.parent/'_internal/steam-bubbles.bin').is_file()
        print('PASS all 48 mapped bubble frames matched the original renderer', flush=True)
    if (DEST/'app/dubias/runtime').exists():
        assert not (DEST/'app/dubias/node.exe').exists()
        assert not (DEST/'app/dubias/node_modules').exists()
    assert state['theme'] == expected_theme
    assert state['pending_probe'] == '更新抽检'
    assert Channel.downloads == (attempts if missing_base else attempts[:1]), Channel.downloads
    print('PASS successful transfer:', Channel.downloads)
    until(setup_finished)
    assert not (DEST/'.rollback').exists() and not (DEST/'.incoming').exists()
    check_launcher(instance['pid'], NEW)
    print(f'PASS {OLD} -> {NEW}: signature, download, digest, restart, settings and components', flush=True)


if __name__ == '__main__':
    main()
