"""Per-user Windows standalone entry. Keep the overlay in the same process as settings."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

import release
from local_io import write_json_atomic
from lifecycle import runtime_dir, stop_watcher
from meter import default_home
from widget_control import WidgetRequests, SHOW_PANEL

ROOT = Path(os.environ['LOCALAPPDATA']) / release.APP_ID
OPEN = release.APP_ID + '-settings'
STOP = release.APP_ID + '-shutdown'


def profile():
    if release.TEST:
        return (ROOT/'home').resolve(), (ROOT/'data').resolve()
    legacy = runtime_dir()
    config = legacy/'config.json'
    if config.is_file():
        cfg = json.loads(config.read_text(encoding='utf-8-sig'))
        if (Path(cfg['plugin_root']).resolve() == (legacy/'astra-watch'/'hud').resolve()
                and (legacy/'astra-watch'/'original-hud.json').is_file()):
            return Path(cfg['codex_home']).resolve(), Path(cfg['data']).resolve()
    return default_home().resolve(), (ROOT/'data').resolve()


def legacy_handoff(data, restore=False):
    old = runtime_dir()
    if release.TEST or data != (old/'data').resolve():
        return
    stop = old/'stop.request'
    if restore:
        if stop.exists() and stop.read_text() == release.APP_ID:
            stop.unlink()
            subprocess.run(['schtasks.exe', '/Run', '/TN', 'CodexUsagePixelMeter'],
                           creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    elif not stop.exists():
        status = old/'data'/'widget-status.json'
        if status.is_file():
            try:
                probe = json.loads(status.read_text(encoding='utf-8')).get('auto_probe', {})
            except ValueError as exc:
                raise RuntimeError('旧版状态文件正在更新，请稍后重试。') from exc
            if probe.get('running') or probe.get('queued'):
                raise RuntimeError('请在旧浮窗完成抽测后重试。')
        try:
            stop_watcher(old)
            stop.write_text(release.APP_ID)
        except Exception:
            stop.unlink(missing_ok=True)
            raise


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(release.APP_ID)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('astra.ico'))))
    home, data = profile()
    ipc = WidgetRequests(home)
    if '--shutdown' in sys.argv:
        if ipc.running():
            ipc.send(STOP, lambda: None)
            for _ in range(100):
                if not ipc.running():
                    return 0
                time.sleep(.05)
            return 2
        return 0
    if '--restore' in sys.argv:
        legacy_handoff(data, restore=True)
        return 0
    legacy_handoff(data)
    background = '--background' in sys.argv
    panel = '--panel' in sys.argv
    if ipc.running():
        if not background:
            ipc.send(SHOW_PANEL if panel else OPEN, lambda: None)
        return 0

    from hud_qt import QtHUDWindow
    from update_panel import Settings, busy
    hud = QtHUDWindow(home=home, data=data)
    if not hud.mutex:
        return 0
    hud.resident = True
    if getattr(sys, 'frozen', False):
        key = rf'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Uninstall\{release.APP_ID}'
        hud.arm_install_probe(QSettings(key, QSettings.Registry32Format))
    hud.settings_dialog = Settings(hud)

    def shutdown():
        if busy(hud):
            hud.show_settings()
            hud.settings_dialog.status.setText('抽测或计分中，暂时无法退出。请稍后重试。')
            return
        QTimer.singleShot(0, hud, hud.close)

    hud.open_requests.actions.update({OPEN: hud.show_settings, STOP: shutdown})
    if panel:
        hud.show_centered_panel()
    elif not background:
        hud.show_settings()
    receipt = dict(version=release.VERSION, pid=os.getpid(), theme=hud.skin, data=str(data),
                   exe=sys.executable, mode=hud.auto_probe.mode)
    write_json_atomic(ROOT/'instance.json', receipt)
    for file in (ROOT/'updates').glob(f'{release.APP_ID}-*-windows-x64.exe'):
        try:
            file.unlink()
        except OSError:
            pass  # The installer may still be exiting.
    if release.TEST:
        from test_driver import observe
        observe(hud, ROOT)
    return app.exec()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        (ROOT/'startup-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        if not {'--shutdown', '--restore'} & set(sys.argv):
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'Astra Take Me Away', 16)
        sys.exit(1)
