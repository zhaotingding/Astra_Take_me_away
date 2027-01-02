"""Per-user Windows standalone entry. Keep the overlay in the same process as settings."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

# 打包自检使用随包运行时，离线验证更新器依赖，不触碰用户配置或现有实例。
if __name__ == '__main__' and sys.argv[1:] == ['--check-https']:
    try:
        import ssl
        from urllib.request import HTTPSHandler
        HTTPSHandler(context=ssl.create_default_context())
    except (ImportError, OSError):
        sys.exit(1)
    sys.exit(0)

# 子任务必须在读取桌面配置和创建单实例锁之前退出。
if __name__ == '__main__' and sys.argv[1:2] in (['--run-dubias'], ['--run-bank']):
    try:
        if sys.argv[1] == '--run-dubias':
            import worker
            worker.main(Path(__file__).resolve().parents[1]/'dubias'/'runtime')
        else:
            import modelbank_pipe
            modelbank_pipe.main()
    except Exception:
        # 父进程根据退出码和结构化报告诊断，避免弹出含路径的异常。
        sys.exit(1)
    sys.exit(0)

import release
from local_io import write_json_atomic
from native_window import create_mutex
from lifecycle import runtime_dir, stop_watcher
from widget_control import WidgetRequests, SHOW_PANEL

ROOT = Path(os.environ['LOCALAPPDATA']) / release.APP_ID
OPEN = release.APP_ID + '-settings'
STOP = release.APP_ID + '-shutdown'
PREVIEW = release.APP_ID + '-preview-cosmos'
OCEAN_PREVIEW = release.APP_ID + '-preview-ocean'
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
        code = subprocess.call([*command, '--background'], creationflags=subprocess.CREATE_NO_WINDOW)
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
    preview = next((name for name in ('cosmos','ocean') if '--preview-'+name in sys.argv), None)
    if ipc.running():
        if not background:
            action = {'cosmos': PREVIEW, 'ocean': OCEAN_PREVIEW}.get(preview, SHOW_PANEL if panel else OPEN)
            ipc.send(action, lambda: None)
        return 0

    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(release.APP_ID)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('astra.ico'))))
    from hud_qt import QtHUDWindow
    from update_panel import Settings, busy
    if getattr(sys, 'frozen', False):
        import steam_material
        steam_material.configure_cache(ROOT/'cache'/'steam', release.STEAM_ART)
    hud = QtHUDWindow(home=home, data=data)
    hud.desktop_profile = profile
    if not hud.mutex:
        return 0
    hud.resident = True
    if not release.TEST:
        hud.resume_scene_palette()
        app.aboutToQuit.connect(hud.release_scene_palette)
    if getattr(sys, 'frozen', False):
        key = rf'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Uninstall\{release.APP_ID}'
        hud.arm_install_probe(QSettings(key, QSettings.Registry32Format))
    hud.settings_dialog = Settings(hud, defer_controls=background)

    def shutdown():
        if busy(hud):
            hud.show_settings()
            hud.ui.set(hud.settings_dialog.status, '抽测或计分中，暂时无法退出。请稍后重试。')
            return
        QTimer.singleShot(0, hud, hud.close)

    hud.open_requests.actions.update({OPEN: hud.show_settings, STOP: shutdown,
                                      PREVIEW: lambda: hud.set_global_view('cosmos'),
                                      OCEAN_PREVIEW: lambda: hud.set_global_view('ocean')})
    if preview:
        hud.set_global_view(preview)
    elif panel:
        hud.show_centered_panel()
    elif not background:
        hud.show_settings()
    receipt = dict(version=release.VERSION, pid=os.getpid(), theme=hud.skin, data=str(data),
                   exe=sys.executable, mode=hud.auto_probe.mode)
    write_json_atomic(ROOT/'instance.json', receipt)
    # 回滚重启时保留尚未装上的新版，重试时由下载器重新验签、校验文件。
    staged = list((ROOT/'updates').glob(f'{release.APP_ID}-*-windows-x64.exe'))
    if staged:
        from packaging.version import Version
        for file in staged:
            target = file.name.removeprefix(release.APP_ID+'-').removesuffix('-windows-x64.exe').split('-to-')[-1]
            if not (release.STABLE_VERSION.fullmatch(target) or release.BETA_VERSION.fullmatch(target)):
                continue
            if Version(target) > Version(release.VERSION):
                continue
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
        if not {'--shutdown', '--restore', '--startup', '--background'} & set(sys.argv):
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'Astra Take Me Away', 16)
        sys.exit(1)
