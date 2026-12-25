"""Run two real test installers on a private loopback channel. No release uploads."""
import ctypes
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
DIST = Path(__file__).resolve().parent/'dist'/'test'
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
    command = [str(package(OLD)), '/S']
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


def main():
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
    server.shutdown()
    print('PASS. Installed test profile retained for manual wizard checks.', flush=True)


if __name__ == '__main__':
    main()
