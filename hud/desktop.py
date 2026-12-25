"""Per-user standalone desktop entry. Keep the overlay in the same process as settings."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

import release
from local_io import write_json_atomic
from macos_platform import NO_WINDOW_FLAGS, app_data_root, show_startup_error
from native_window import create_mutex
from lifecycle import runtime_dir, stop_watcher
from widget_control import OPEN_HUD, SHOW_PANEL, WidgetRequests

ROOT = app_data_root()
OPEN = release.APP_ID + '-settings'
STOP = release.APP_ID + '-shutdown'
LAUNCHER = release.APP_ID + '-launcher'


def profile():
    from meter import default_home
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
    if os.name != 'nt':
        return
    old = runtime_dir()
    if release.TEST or data != (old/'data').resolve():
        return
    stop = old/'stop.request'
    if restore:
        if stop.exists() and stop.read_text() == release.APP_ID:
            stop.unlink()
            subprocess.run(['schtasks.exe', '/Run', '/TN', 'CodexUsagePixelMeter'],
                           creationflags=NO_WINDOW_FLAGS, check=True)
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


def launch_resident():
    # 登录启动器不加载 Qt，也不持有浮窗互斥量。正常退出、安装替换均不重拉。
    if not create_mutex(LAUNCHER):
        return 0
    command = [sys.executable]
    if not getattr(sys, 'frozen', False):
        command.append(str(Path(__file__).resolve()))
    failures = 0
    while True:
        start = time.monotonic()
        code = subprocess.call([*command, '--background'], creationflags=NO_WINDOW_FLAGS)
        if code in (0, 10):
            return 0
        if time.monotonic() - start >= 60:
            failures = 0
        if failures >= 3:
            return code
        time.sleep(2**failures)
        failures += 1


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    if '--startup' in sys.argv:
        return launch_resident()
    home, data = profile()
    ipc = WidgetRequests(home)
    if '--shutdown' in sys.argv:
        # 等待启动器与界面都释放 EXE。退避期间可能刚好没有窗口实例。
        sent = False
        for _ in range(160):
            if ipc.running():
                if not sent:
                    ipc.send(STOP, lambda: None)
                    sent = True
            elif create_mutex(LAUNCHER):
                return 0
            time.sleep(.05)
        return 2
    if '--restore' in sys.argv:
        legacy_handoff(data, restore=True)
        return 0
    legacy_handoff(data)
    background = '--background' in sys.argv
    panel = '--panel' in sys.argv
    standalone = '--standalone' in sys.argv
    if ipc.running():
        if not background:
            target = SHOW_PANEL if panel else (OPEN_HUD if (standalone or sys.platform == 'darwin') else OPEN)
            ipc.send(target, lambda: None)
        return 0

    from PySide6.QtCore import QEvent, QObject, QSettings, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    if os.name == 'nt':
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(release.APP_ID)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    for icon_name in ('astra.icns', 'astra.png', 'astra.ico'):
        icon_path = Path(__file__).with_name(icon_name)
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
            break
    from hud_qt import QtHUDWindow
    from update_panel import Settings, busy
    hud = QtHUDWindow(home=home, data=data)
    if not hud.mutex:
        return 0
    hud.resident = True
    if getattr(sys, 'frozen', False):
        if os.name == 'nt':
            key = rf'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Uninstall\{release.APP_ID}'
            hud.arm_install_probe(QSettings(key, QSettings.Registry32Format))
        elif sys.platform == 'darwin':
            hud.arm_install_probe(QSettings(str(ROOT / 'install-state.ini'), QSettings.IniFormat))
    elif sys.platform == 'darwin' and (ROOT / 'install-state.ini').is_file():
        hud.arm_install_probe(QSettings(str(ROOT / 'install-state.ini'), QSettings.IniFormat))
    hud.settings_dialog = Settings(hud)

    def shutdown():
        if busy(hud):
            hud.show_settings()
            hud.ui.set(hud.settings_dialog.status, '抽测或计分中，暂时无法退出。请稍后重试。')
            return
        QTimer.singleShot(0, hud, hud.close)

    def reopen_hud():
        hud.open_standalone_panel()
        if sys.platform == 'darwin':
            hud.show_settings()

    hud.open_requests.actions.update({OPEN: hud.show_settings, OPEN_HUD: reopen_hud, STOP: shutdown})
    if sys.platform == 'darwin':
        class _ReopenFilter(QObject):
            def eventFilter(self, watched, event):
                if (event.type() == QEvent.ApplicationActivate and not hud.closed
                        and not hud.visible
                        and not (hud.settings_dialog and hud.settings_dialog.isVisible())
                        and not (hud._watch_dialog and hud._watch_dialog.isVisible())):
                    hud.open_standalone_panel()
                return False
        reopen_filter = _ReopenFilter(app)
        app.installEventFilter(reopen_filter)

    if panel:
        hud.show_centered_panel()
    elif standalone:
        hud.open_standalone_panel()
    elif not background:
        if sys.platform == 'darwin':
            hud.open_standalone_panel()
        hud.show_settings()
    receipt = dict(version=release.VERSION, pid=os.getpid(), theme=hud.skin, data=str(data),
                   exe=sys.executable, mode=hud.auto_probe.mode)
    write_json_atomic(ROOT/'instance.json', receipt)
    for pattern in (f'{release.APP_ID}-*-windows-x64.exe', f'{release.APP_ID}-*-macos-*.dmg'):
        for file in (ROOT/'updates').glob(pattern):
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
        try:
            ROOT.mkdir(parents=True, exist_ok=True)
            (ROOT/'startup-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        except OSError:
            pass
        if not {'--shutdown', '--restore', '--startup', '--background'} & set(sys.argv):
            show_startup_error(str(exc), 'Astra Take Me Away')
        sys.exit(1)
