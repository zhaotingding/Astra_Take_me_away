import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desktop
from lifecycle import LifecyclePolicy, Runner, install, runtime_dir
import release
from widget_control import SHOW_PANEL


class StandaloneDesktopTests(unittest.TestCase):
    def test_installed_login_recovers_after_crash_but_honors_shutdown(self):
        with patch('desktop.create_mutex', return_value=1), patch('desktop.time.sleep') as sleep, \
                patch('desktop.subprocess.call', side_effect=[1, 1, 0]) as run:
            self.assertEqual(desktop.launch_resident(), 0)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(run.call_args.args[0][-1], '--background')
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])
        with patch('desktop.create_mutex', return_value=None), patch('desktop.subprocess.call') as run:
            self.assertEqual(desktop.launch_resident(), 0)
            run.assert_not_called()
        with patch('desktop.create_mutex', return_value=1), patch('desktop.time.sleep'), \
                patch('desktop.subprocess.call', return_value=10) as run:
            self.assertEqual(desktop.launch_resident(), 0)
            run.assert_called_once()
        with patch('desktop.create_mutex', return_value=1), patch('desktop.time.sleep'), \
                patch('desktop.subprocess.call', return_value=3) as run:
            self.assertEqual(desktop.launch_resident(), 3)
            self.assertEqual(run.call_count, 4)

    def test_profile_inherits_verified_legacy_config_including_msix_and_isolates_test_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder)
            app_root = local / release.APP_ID
            default_codex = local / 'default-codex'
            default_codex.mkdir()
            # MSIX 商店版重定向目录在缺少直装目录时也能被 runtime_dir 发现
            msix_legacy = local / 'Packages' / 'OpenAI.Codex_abc' / 'LocalCache' / 'Local' / 'CodexUsagePixelMeter'
            (msix_legacy / 'astra-watch' / 'hud').mkdir(parents=True)
            legacy_home = local / 'legacy-home'
            legacy_data = msix_legacy / 'data'
            legacy_home.mkdir()
            legacy_data.mkdir()
            cfg = dict(
                plugin_root=str(msix_legacy / 'astra-watch' / 'hud'),
                codex_home=str(legacy_home),
                data=str(legacy_data),
            )
            (msix_legacy / 'config.json').write_text(json.dumps(cfg), encoding='utf-8-sig')

            with patch.dict(os.environ, LOCALAPPDATA=str(local)), \
                    patch.object(desktop, 'ROOT', app_root), \
                    patch('meter.default_home', return_value=default_codex):
                self.assertEqual(runtime_dir(), msix_legacy.resolve())
                # 缺少 original-hud.json 标记时不采信外部 config.json
                self.assertEqual(desktop.profile(), (default_codex.resolve(), (app_root / 'data').resolve()))

                (msix_legacy / 'astra-watch' / 'original-hud.json').write_text('{}', encoding='utf-8')
                self.assertEqual(desktop.profile(), (legacy_home.resolve(), legacy_data.resolve()))

                with patch.object(release, 'TEST', True):
                    self.assertEqual(desktop.profile(), ((app_root / 'home').resolve(), (app_root / 'data').resolve()))

    def test_legacy_handoff_guards_active_probe_stops_watcher_and_restores_only_own_marker(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / 'CodexUsagePixelMeter'
            data = old / 'data'
            data.mkdir(parents=True)
            status = data / 'widget-status.json'
            stop = old / 'stop.request'

            with patch('desktop.runtime_dir', return_value=old):
                # 旧浮窗状态文件半写或正在抽测时拒绝抢占，且不写 stop.request
                status.write_text('{broken', encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, '正在更新'):
                    desktop.legacy_handoff(data.resolve())
                self.assertFalse(stop.exists())

                status.write_text(json.dumps({'auto_probe': {'running': True}}), encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, '完成抽测'):
                    desktop.legacy_handoff(data.resolve())
                self.assertFalse(stop.exists())

                # stop_watcher 失败时回滚未完成的停止标记
                status.write_text(json.dumps({'auto_probe': {'running': False, 'queued': 0}}), encoding='utf-8')
                with patch('desktop.stop_watcher', side_effect=RuntimeError('watcher stuck')):
                    with self.assertRaisesRegex(RuntimeError, 'watcher stuck'):
                        desktop.legacy_handoff(data.resolve())
                self.assertFalse(stop.exists())

                with patch('desktop.stop_watcher') as stop_old:
                    desktop.legacy_handoff(data.resolve())
                stop_old.assert_called_once_with(old)
                self.assertEqual(stop.read_text(encoding='utf-8'), release.APP_ID)

                # --restore 仅在标记归属本应用时移除并重拉计划任务
                stop.write_text('other-owner', encoding='utf-8')
                with patch('desktop.subprocess.run') as schtasks:
                    desktop.legacy_handoff(data.resolve(), restore=True)
                schtasks.assert_not_called()
                self.assertEqual(stop.read_text(encoding='utf-8'), 'other-owner')

                stop.write_text(release.APP_ID, encoding='utf-8')
                with patch('desktop.subprocess.run') as schtasks:
                    desktop.legacy_handoff(data.resolve(), restore=True)
                self.assertFalse(stop.exists())
                schtasks.assert_called_once()
                self.assertIn('CodexUsagePixelMeter', schtasks.call_args.args[0])

    def test_cli_flags_forward_ipc_and_wait_for_launcher_release_on_shutdown(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / release.APP_ID
            home, data = root / 'home', root / 'data'
            ipc = Mock()
            with patch.object(desktop, 'ROOT', root), \
                    patch('desktop.profile', return_value=(home, data)), \
                    patch('desktop.legacy_handoff'), \
                    patch('desktop.WidgetRequests', return_value=ipc):
                # 已有运行实例时：--background 静默退出，--panel 打开指纹，默认打开设置
                ipc.running.return_value = True
                for argv, expected in [(['desktop.py', '--background'], None),
                                       (['desktop.py', '--panel'], SHOW_PANEL),
                                       (['desktop.py'], desktop.OPEN)]:
                    ipc.send.reset_mock()
                    with patch.object(sys, 'argv', argv):
                        self.assertEqual(desktop.main(), 0)
                    if expected is None:
                        ipc.send.assert_not_called()
                    else:
                        ipc.send.assert_called_once()
                        self.assertEqual(ipc.send.call_args.args[0], expected)

                # --shutdown 只发一次 STOP，等到窗口与登录启动器都释放互斥量后返回 0
                ipc.send.reset_mock()
                ipc.running.side_effect = [True, True, False, False]
                with patch.object(sys, 'argv', ['desktop.py', '--shutdown']), \
                        patch('desktop.create_mutex', side_effect=[None, 1]), \
                        patch('desktop.time.sleep'):
                    self.assertEqual(desktop.main(), 0)
                ipc.send.assert_called_once()
                self.assertEqual(ipc.send.call_args.args[0], desktop.STOP)

                # 超时仍未释放时返回退出码 2
                ipc.running.side_effect = None
                ipc.running.return_value = True
                with patch.object(sys, 'argv', ['desktop.py', '--shutdown']), \
                        patch('desktop.time.sleep'):
                    self.assertEqual(desktop.main(), 2)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_primary_instance_writes_receipt_cleans_updates_and_blocks_busy_shutdown(self):
        from PySide6.QtCore import QEvent, QLocale
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        import update_panel

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / release.APP_ID
            home, data = root / 'home', root / 'data'
            updates_dir = root / 'updates'
            updates_dir.mkdir(parents=True)
            stale_pkg = updates_dir / f'{release.APP_ID}-1.2.8-windows-x64.exe'
            keep_note = updates_dir / 'keep.txt'
            stale_pkg.write_bytes(b'old')
            future_pkg = updates_dir / release.filename('9999.0.0-beta.1')
            future_pkg.write_bytes(b'retry')
            keep_note.write_bytes(b'keep')

            created = []
            real_init = QtHUDWindow.__init__

            def make_offline_hud(win, *args, **kwargs):
                kwargs['start_services'] = False
                real_init(win, *args, **kwargs)
                win.mutex = 1
                win.open_requests = SimpleNamespace(actions={})
                created.append(win)

            class ReuseApp:
                def __new__(cls, *_args):
                    return app

                def __getattr__(self, name):
                    return getattr(QApplication, name)

            ipc = SimpleNamespace(running=lambda: False, send=Mock())
            with patch.object(desktop, 'ROOT', root), \
                    patch('desktop.profile', return_value=(home, data)), \
                    patch('desktop.legacy_handoff'), \
                    patch('desktop.WidgetRequests', return_value=ipc), \
                    patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')), \
                    patch.object(QtHUDWindow, '__init__', make_offline_hud), \
                    patch.object(update_panel.Settings, 'check_if_due'), \
                    patch('PySide6.QtWidgets.QApplication', ReuseApp), \
                    patch.object(app, 'exec', return_value=0), \
                    patch.object(sys, 'argv', ['desktop.py', '--background']):
                self.assertEqual(desktop.main(), 0)

            hud = created[0]
            try:
                hud.settings_dialog.timer.stop()
                self.assertFalse(hud.settings_dialog._controls_ready)
                receipt = json.loads((root / 'instance.json').read_text(encoding='utf-8'))
                self.assertEqual(receipt['version'], release.VERSION)
                self.assertEqual(Path(receipt['data']), data)
                self.assertFalse(stale_pkg.exists())
                self.assertEqual(future_pkg.read_bytes(), b'retry')
                self.assertTrue(keep_note.exists())

                stop_cb = hud.open_requests.actions[desktop.STOP]
                # 抽测排队或进行中时，收到退出请求须拒绝关闭并在设置窗提示
                hud.auto_probe.running = object()
                stop_cb()
                app.processEvents()
                self.assertFalse(hud.closed)
                self.assertTrue(hud.settings_dialog._controls_ready)
                self.assertIn('抽测或计分中', hud.settings_dialog.status.text())

                # 抽测结束后再次请求退出，正常关闭浮窗
                hud.auto_probe.running = None
                stop_cb()
                app.processEvents()
                self.assertTrue(hud.closed)
            finally:
                hud.auto_probe.running = None
                if hud.settings_dialog:
                    hud.settings_dialog.close()
                    hud.settings_dialog.deleteLater()
                hud.meter.db.close()
                hud.close()
                hud.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)


class LegacySupervisorTests(unittest.TestCase):
    """保留旧脚本版计划任务守护器的兼容回归，供升级交接与源码模式核对。"""

    def test_crashed_widget_recovers_with_backoff(self):
        config=dict(plugin_root='.',pythonw='python',data='.')
        r=Runner(config);r.policy.session=True;r.started_at=0
        child=Mock();child.poll.return_value=1;child.returncode=1;r.child=child
        self.assertIsNone(r.step(True,10));self.assertEqual(r.retry_at,12)
        with patch('lifecycle.subprocess.Popen') as start,patch('lifecycle.KillJob'):
            self.assertEqual(r.step(True,12),'restart');start.assert_called_once()
    def test_manual_exit_stays_paused_until_new_desktop_session(self):
        r=Runner(dict(plugin_root='.',pythonw='python',data='.'));r.policy.session=True
        child=Mock();child.poll.return_value=10;child.returncode=10;r.child=child
        self.assertIsNone(r.step(True,0));self.assertTrue(r.paused)
        with patch('lifecycle.subprocess.Popen') as start:
            self.assertIsNone(r.step(True,100));start.assert_not_called()
    def test_launch_once_close_last_window_then_reopen(self):
        p=LifecyclePolicy()
        self.assertIsNone(p.sample(False,0));self.assertEqual(p.sample(True,1),'start')
        self.assertIsNone(p.sample(True,2));self.assertIsNone(p.sample(False,3))
        self.assertIsNone(p.sample(False,4));self.assertEqual(p.sample(False,5),'stop')
        self.assertEqual(p.sample(True,6),'start')
    def test_transient_empty_window_snapshot_does_not_close(self):
        p=LifecyclePolicy();p.sample(True,0);p.sample(False,1)
        self.assertIsNone(p.sample(True,2));self.assertIsNone(p.sample(True,8))

@unittest.skipUnless(os.name=='nt','Windows native child job')
class NativeProcessTests(unittest.TestCase):
    def test_failed_task_registration_keeps_serving_config_and_watcher(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            previous = '{"version":"previous"}'
            (target/'config.json').write_text(previous, encoding='utf-8')
            denied = subprocess.CompletedProcess([], 1, b'', b'access denied')
            with patch('lifecycle.runtime_dir', return_value=target), patch('lifecycle.subprocess.run', return_value=denied), patch('lifecycle.stop_watcher') as stop:
                with self.assertRaisesRegex(RuntimeError, 'access denied'):
                    install(root)
            stop.assert_not_called()
            self.assertEqual((target/'config.json').read_text(encoding='utf-8'), previous)
            self.assertFalse((target/'stop.request').exists())

    def test_real_widget_tree_stops_and_starts_again_without_closing_codex(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);marker=root/'started.json'
            code="""import json,os,subprocess,sys,time
from pathlib import Path
p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])
marker=Path(__file__).with_name('started.json')
tmp=marker.with_suffix('.tmp')
tmp.write_text(json.dumps({'pid':os.getpid(),'worker':p.pid}))
tmp.replace(marker)
time.sleep(120)
"""
            (root/'widget.py').write_text(code,encoding='utf-8')
            runner=Runner(dict(plugin_root=str(root),pythonw=sys.executable,data=str(root)),grace=.1,stop_timeout=.1)
            def started():
                until=time.monotonic()+5
                while not marker.exists() and time.monotonic()<until:time.sleep(.03)
                data=json.loads(marker.read_text())
                self.assertEqual(data['pid'], runner.child.pid)
                marker.unlink()
                return data

            def wait_worker(pid):
                import ctypes
                from ctypes import wintypes
                k=ctypes.WinDLL('kernel32',use_last_error=True);k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
                k.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];k.CloseHandle.argtypes=[wintypes.HANDLE]
                handle=k.OpenProcess(0x100000,False,pid)
                if handle:
                    try:self.assertEqual(k.WaitForSingleObject(handle,2000),0)
                    finally:k.CloseHandle(handle)

            try:
                self.assertEqual(runner.step(True,0),'start')
                first=started();child=runner.child
                self.assertIsNotNone(runner.job.handle)
                runner.step(False,1);self.assertEqual(runner.step(False,2),'stop')
                self.assertIsNotNone(child.poll());self.assertIsNone(runner.child)
                wait_worker(first['worker'])
                self.assertEqual(runner.step(True,3),'start');self.assertNotEqual(runner.child.pid,first['pid'])
                second=started()
            finally:runner.stop()
            # Job 关闭后，第二轮孙进程可能还没释放临时工作目录。
            wait_worker(second['worker'])

if __name__=='__main__':unittest.main()
