"""The real Codex process and user settings are never touched in these tests."""
from concurrent.futures import Future
import json
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from hud_qt import QtHUDWindow
from scene_restart import APP_ID, BACKUP, CodexProcess, PaletteChange, UnsafeFocus, _is_quit
from scene_restart import quit_codex as original_quit


SOURCE = (b'\xef\xbb\xbf[desktop]\r\nappearanceTheme = "system" # original\r\n'
          b'[desktop.appearanceDarkChromeTheme]\r\nsurface = "#123456"  # custom\r\n'
          b'opaqueWindows = false\r\ncontrast = 53\r\n[desktop.appearanceLightChromeTheme]\r\n'
          b'ink = "#008899"\r\n[other]\r\nexample = "private"\r\n')


class PaletteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root/'config.toml'
        self.config.write_bytes(SOURCE)
        self.backup = self.root/BACKUP

    def change(self, theme):
        return PaletteChange(self.root, self.root, theme)

    def test_round_trip_both_palettes_preserves_original_and_unrelated_edits(self):
        for scene, mode, surface in [('cosmos','dark','#000003'),('ocean','light','#D5F7FC'),('cosmos','dark','#000003')]:
            self.change(scene).commit()
            raw = self.config.read_bytes()
            desktop = tomllib.loads(raw.decode('utf-8-sig'))['desktop']
            self.assertEqual(desktop['appearanceTheme'],mode)
            palette = desktop['appearance'+mode.title()+'ChromeTheme']
            self.assertEqual(palette['surface'],surface)
            self.assertEqual(palette['contrast'],60 if mode=='dark' else 45)
            self.assertIs(palette['opaqueWindows'],True)
            self.assertNotIn(b'private',self.backup.read_bytes())
            self.assertEqual(json.loads(self.backup.read_bytes())['appearanceDarkChromeTheme']['contrast'],53)
        restore = self.change(None)
        self.config.write_bytes(raw.replace(b'private',b'edited'))
        restore.commit()
        self.assertEqual(self.config.read_bytes(),SOURCE.replace(b'private',b'edited'))
        self.assertFalse(self.backup.exists())

    def test_legacy_backup_does_not_reset_contrast_until_that_palette_is_applied(self):
        old = dict(surface='#123456',ink=None,accent=None,accentSource=None,opaqueWindows=False)
        saved = dict(appearanceTheme='system',appearanceDarkChromeTheme=old,
                     appearanceLightChromeTheme=dict(old,surface=None,ink='#008899',opaqueWindows=None))
        original = SOURCE.replace(b'contrast = 53',b'contrast = 53 # dark').replace(
            b'ink =',b'contrast = 71 # light\r\nink =').replace(
            b'[desktop]',b'[desktop]\r\naccessibilityHighContrast = true')
        for apply in (False,True):
            self.config.write_bytes(original.replace(b'#123456',b'#000003'))
            self.backup.write_text(json.dumps(saved),'utf8')
            if apply:
                self.change('ocean').commit()
                after = json.loads(self.backup.read_bytes())
                self.assertEqual(after['appearanceDarkChromeTheme'],old)
                self.assertEqual(after['appearanceLightChromeTheme']['contrast'],71)
                self.assertIn(b'contrast = 45 # light',self.config.read_bytes())
                self.assertIn(b'accessibilityHighContrast = true',self.config.read_bytes())
            self.change(None).commit()
            self.assertEqual(self.config.read_bytes(),original)

    def test_bad_contrast_rejected_before_exit(self):
        for value in (b'true',b'"60"',b'-1',b'101'):
            self.config.write_bytes(SOURCE.replace(b'53',value))
            with self.assertRaises(ValueError):
                self.change('cosmos')
            self.assertFalse(self.backup.exists())

    def test_ocean_replaces_legacy_blue_accent_and_restores_original(self):
        self.change('ocean').commit()
        old = self.config.read_bytes().replace(
            b'#0B3E64',b'#0D2A3F').replace(b'#26BD76',b'#065C8C')
        self.config.write_bytes(old)
        PaletteChange(self.root,self.root,'ocean',automatic=True).commit()
        for color in (b'#D5F7FC',b'#0B3E64',b'#26BD76'):
            self.assertIn(color,self.config.read_bytes())
        self.change(None).commit()
        self.assertEqual(self.config.read_bytes(),SOURCE)

    def test_new_sections_and_missing_mode_are_reversible(self):
        self.config.write_bytes(b'example = 1')
        self.change('cosmos').commit()
        self.change(None).commit()
        restored = tomllib.loads(self.config.read_text('utf-8'))
        self.assertEqual(restored['example'],1)
        self.assertNotIn('appearanceTheme',restored['desktop'])
        self.assertFalse(restored['desktop']['appearanceDarkChromeTheme'])

    def test_corrupt_or_unexpected_backup_never_applied(self):
        for raw in (b'',b'[]',b'{"appearanceTheme":"light","unrelated":"bad"}'):
            self.backup.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.change(None)
            self.assertEqual(self.config.read_bytes(),SOURCE)

    def test_backup_failure_and_changed_backup_preserve_config(self):
        change = self.change('cosmos')
        with patch('scene_restart.write_json_atomic',side_effect=OSError), self.assertRaises(OSError):
            change.commit()
        self.backup.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            change.commit()
        self.assertEqual(self.config.read_bytes(),SOURCE)

    def test_invalid_or_ambiguous_config_is_rejected(self):
        for raw in (b'[bad',b'desktop = {appearanceTheme="light"}',b'[desktop]\nappearanceTheme=3'):
            self.config.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.change('cosmos')
            self.assertEqual(self.config.read_bytes(),raw)
            self.assertFalse(self.backup.exists())

    def test_fresh_config_writes_required_codex_chrome_subtables_and_restores_cleanly(self):
        fresh = b'[desktop]\r\nappearanceTheme = "system"\r\n'
        self.config.write_bytes(fresh)
        for scene, table in (('cosmos', 'appearanceDarkChromeTheme'), ('ocean', 'appearanceLightChromeTheme')):
            change = PaletteChange(self.root, self.root, scene, automatic=True)
            change.commit()
            self.assertEqual(change.differences(), [])
            chrome = tomllib.loads(self.config.read_text('utf-8-sig'))['desktop'][table]
            self.assertIs(chrome['opaqueWindows'], True)
            self.assertIsInstance(chrome.get('fonts'), dict)
            semantic = chrome.get('semanticColors')
            self.assertIsInstance(semantic, dict)
            self.assertEqual(set(semantic), {'diffAdded', 'diffRemoved', 'skill'})
            for color in semantic.values():
                self.assertRegex(color, r'^#[0-9a-fA-F]{6}$')
        PaletteChange(self.root, self.root, None, automatic=True).commit()
        restored = tomllib.loads(self.config.read_text('utf-8-sig'))['desktop']
        self.assertEqual(restored['appearanceTheme'], 'system')
        self.assertNotIn('fonts', restored['appearanceDarkChromeTheme'])
        self.assertNotIn('semanticColors', restored['appearanceDarkChromeTheme'])
        self.assertNotIn('fonts', restored['appearanceLightChromeTheme'])
        self.assertNotIn('semanticColors', restored['appearanceLightChromeTheme'])
        self.assertFalse(self.backup.exists())

    def test_existing_and_later_edited_fonts_or_semantic_colors_are_preserved(self):
        custom = (b'[desktop]\r\nappearanceTheme = "system"\r\n'
                  b'[desktop.appearanceDarkChromeTheme]\r\nsurface = "#181818"\r\n'
                  b'[desktop.appearanceDarkChromeTheme.fonts]\r\nui = "Inter"\r\n'
                  b'[desktop.appearanceDarkChromeTheme.semanticColors]\r\n'
                  b'diffAdded = "#112233"\r\ndiffRemoved = "#445566"\r\nskill = "#778899"\r\n')
        self.config.write_bytes(custom)
        PaletteChange(self.root, self.root, 'cosmos', automatic=True).commit()
        chrome = tomllib.loads(self.config.read_text('utf-8'))['desktop']['appearanceDarkChromeTheme']
        self.assertEqual(chrome['fonts'], {'ui': 'Inter'})
        self.assertEqual(chrome['semanticColors'], {'diffAdded': '#112233', 'diffRemoved': '#445566', 'skill': '#778899'})
        PaletteChange(self.root, self.root, None, automatic=True).commit()
        self.assertEqual(self.config.read_bytes(), custom)

        # 未自定义过的机器应用后，若用户后来改了字体或某项语义色，且 Codex 将其余色值小写化，恢复时应保留用户改动。
        self.config.write_bytes(b'[desktop]\r\nappearanceTheme = "system"\r\n')
        PaletteChange(self.root, self.root, 'cosmos', automatic=True).commit()
        edited = self.config.read_bytes().replace(
            b'[desktop.appearanceDarkChromeTheme.fonts]\r\n',
            b'[desktop.appearanceDarkChromeTheme.fonts]\r\nui = "Segoe UI"\r\n',
        ).replace(b'#40C977', b'#00ff00').replace(b'#FA423E', b'#fa423e').replace(b'#AD7BF9', b'#ad7bf9')
        self.config.write_bytes(edited)
        PaletteChange(self.root, self.root, None, automatic=True).commit()
        after = tomllib.loads(self.config.read_text('utf-8'))['desktop']['appearanceDarkChromeTheme']
        self.assertEqual(after['fonts'], {'ui': 'Segoe UI'})
        self.assertEqual(after['semanticColors'], {'diffAdded': '#00ff00'})
        self.assertFalse(self.backup.exists())

    def test_v142_backup_without_subtables_recovers_and_upgrades_cleanly(self):
        self.config.write_bytes(
            b'[desktop]\r\nappearanceTheme = "dark"\r\n'
            b'[desktop.appearanceDarkChromeTheme]\r\nopaqueWindows = true\r\n'
            b'accentSource = "custom"\r\ncontrast = 60\r\naccent = "#339CFF"\r\n'
            b'ink = "#FFFFFF"\r\nsurface = "#000003"\r\n'
        )
        v142_backup = {
            'appearanceTheme': None,
            'appearanceDarkChromeTheme': {k: None for k in ('surface', 'ink', 'accent', 'accentSource', 'opaqueWindows', 'contrast')},
            '_astra': {
                'path': str(self.config.resolve()),
                'applied': {
                    'appearanceTheme': 'dark',
                    'appearanceDarkChromeTheme': {
                        'surface': '#000003', 'ink': '#FFFFFF', 'accent': '#339CFF',
                        'contrast': 60, 'accentSource': 'custom', 'opaqueWindows': True,
                    },
                },
            },
        }
        self.backup.write_text(json.dumps(v142_backup), 'utf-8')
        PaletteChange(self.root, self.root, None, automatic=True).commit()
        self.assertFalse(self.backup.exists())
        PaletteChange(self.root, self.root, 'cosmos', automatic=True).commit()
        chrome = tomllib.loads(self.config.read_text('utf-8'))['desktop']['appearanceDarkChromeTheme']
        self.assertEqual(chrome['fonts'], {})
        self.assertEqual(set(chrome['semanticColors']), {'diffAdded', 'diffRemoved', 'skill'})


@unittest.skipUnless(os.name=='nt','Windows quit request')
class QuitCommandTests(unittest.TestCase):
    def setUp(self):
        # Never touch the live desktop: the UIA menu invocation is replaced by a mock.
        self.process = CodexProcess.__new__(CodexProcess)
        self.process.hwnd = ctypes.c_void_p(123)
        self.process.pid = 456
        self.process.handle = 789
        self.process.cancelled = threading.Event()
        self.process.kernel = Mock()
        self.process.kernel.WaitForSingleObject.return_value = 258
        user = self.user = self.process.user = Mock()
        def owner(hwnd, pid):
            pid._obj.value = 456
            return 42
        user.GetWindowThreadProcessId.side_effect = owner
        user.IsWindowVisible.return_value = True
        user.IsIconic.return_value = False
        user.IsWindowEnabled.return_value = True
        self.quit = self.enterContext(patch('scene_restart.quit_codex', return_value=True))

    def test_quit_invokes_the_application_menu_without_synthetic_keys(self):
        future = self.process.request_exit(time.monotonic()+20)
        self.assertTrue(future.result(timeout=2))
        self.quit.assert_called_once()
        self.assertEqual(self.quit.call_args.args[:2],(123,456))
        for name in ('SendInput','PostMessageW','SetForegroundWindow','GetForegroundWindow','GetAsyncKeyState'):
            getattr(self.user, name).assert_not_called()

    def test_missing_menu_item_fails_without_closing_the_window_or_retrying(self):
        self.quit.return_value = False
        self.assertFalse(self.process.request_exit(time.monotonic()+20).result(timeout=2))
        self.quit.assert_called_once()
        self.user.PostMessageW.assert_not_called()

    def test_minimized_disabled_or_foreign_window_never_invokes_the_menu(self):
        self.user.IsIconic.return_value = True
        with self.assertRaises(UnsafeFocus):
            self.process.request_exit(time.monotonic()+20)
        self.user.IsIconic.return_value = False
        self.user.IsWindowEnabled.return_value = False
        with self.assertRaises(UnsafeFocus):
            self.process.request_exit(time.monotonic()+20)
        self.user.IsWindowEnabled.return_value = True
        self.user.GetWindowThreadProcessId.side_effect = lambda hwnd, pid: (setattr(pid._obj, 'value', 999), 42)[1]
        with self.assertRaises(OSError):
            self.process.request_exit(time.monotonic()+20)
        self.quit.assert_not_called()

    def test_exited_process_is_rejected_before_invoking_the_menu(self):
        self.process.kernel.WaitForSingleObject.return_value = 0
        with self.assertRaises(OSError):
            self.process.request_exit(time.monotonic()+20)
        self.quit.assert_not_called()

    def test_blocked_menu_search_is_async_and_cannot_invoke_after_cancel(self):
        gate = threading.Event()
        def blocked(hwnd, pid, allowed):
            gate.wait(3)
            return allowed()
        self.quit.side_effect = blocked
        result = self.process.request_exit(time.monotonic()+20)
        try:
            self.assertFalse(result.done())
            self.process.close()
        finally:
            gate.set()
        self.assertFalse(result.result(timeout=2))

    def test_preflight_failure_does_not_touch_menu(self):
        import scene_restart
        # 走实际工作线程，避免 Qt 主线程已初始化的 COM 单元影响预检。
        self.quit.side_effect = original_quit
        with patch.object(scene_restart,'_check_launch_target',side_effect=OSError) as check, \
                patch.object(scene_restart,'_create_uia') as create:
            with self.assertRaises(OSError):
                self.process.request_exit(time.monotonic()+20).result(timeout=3)
            check.assert_called_once()
            create.assert_not_called()


class CodexMenuLabelTests(unittest.TestCase):
    def test_quit_requires_a_unique_menu_item_under_file(self):
        import scene_restart as sr
        def find(parent, kind, scope=None):
            return {('root',sr._MENU_BAR):['bar'], ('bar',sr._MENU_ITEM):['File'],
                    ('root',sr._MENU_ITEM):['Ctrl+Q shortcut help'],
                    ('File',sr._MENU_ITEM):items}.get((parent,kind),[])
        with patch.object(sr,'_expand',return_value=True), patch.object(sr,'_collapse'), \
                patch.object(sr,'_element_name',side_effect=lambda e:e), patch.object(sr.time,'sleep'), \
                patch.object(sr,'_invoke',return_value=True) as invoke:
            for items in (['Exit full screen'],['Quit ChatGPT','Quit Codex']):
                self.assertFalse(sr._quit_from_file('root',find,lambda:True))
            invoke.assert_not_called()
            items = ['Exit full screen','Quit ChatGPT Ctrl+Q']
            self.assertTrue(sr._quit_from_file('root',find,lambda:True))
            self.assertEqual(invoke.call_args.args[0],items[1])

    def test_disabled_hidden_foreign_or_non_menu_controls_are_rejected(self):
        import scene_restart as sr
        for fields in ([9,50011,1,0],[1,50000,1,0],[1,50011,0,0],[1,50011,1,1]):
            with patch.object(sr,'_integer',side_effect=fields):
                self.assertFalse(sr._usable(1,1,sr._MENU_ITEM))

    def test_only_the_quit_item_is_selected(self):
        for label in ('退出 ChatGPT Ctrl+Q', 'Quit ChatGPT Ctrl+Q'):
            self.assertTrue(_is_quit(label))
        for label in ('退出登录', 'Log out', '关闭 Ctrl+W', 'Close', '新建窗口',
                      'Exit full screen', 'Quit review', 'Ctrl+Q shortcut help',
                      '退出 全屏', '退出登录 Ctrl+Q', 'Quit unrelated app Ctrl+Q'):
            self.assertFalse(_is_quit(label))


@unittest.skipUnless(os.name=='nt','Windows global themes')
class RestartTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        w = self.w = QtHUDWindow(home=root/'home',data=root/'data',start_services=False)
        w.meter.home.mkdir(exist_ok=True)
        self.config = w.meter.home/'config.toml'
        self.config.write_bytes(SOURCE)
        self.backup = w.meter.data/BACKUP
        w.resident = True
        w.host = dict(hwnd=1,pid=1)
        self.proc = self.enterContext(patch('scene_restart.CodexProcess')).return_value
        self.proc.request_exit.return_value = Future()
        self.proc.request_exit.return_value.set_result(True)
        self.launch = self.enterContext(patch('scene_restart.os.startfile'))
        self.job = w.scene_restart

    def tearDown(self):
        self.w.close()
        self.w.meter.db.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def sample(self, color, **edges):
        self.w._scene_host = self.w.host['hwnd']
        self.w._surface_task = Future()
        sample = {'正文':color,'左侧':color,'顶部':color,**edges} if self.job.checking else color
        self.w._surface_task.set_result(sample)
        self.w._theme_check_at = float('inf')
        self.w._check_scene_background(self.w.host)

    def click(self, label):
        dialog = self.w.palette_dialog
        self.assertTrue(dialog.isVisible())
        button = next(b for b in dialog.findChildren(QPushButton) if b.text()==self.w.ui(label))
        QTest.mouseClick(button, Qt.LeftButton)

    def status_menu(self):
        menu = self.w._build_context_menu()
        themes = next(a.menu() for a in menu.actions() if a.text()==self.w.ui('外观主题'))
        scenes = next(a.menu() for a in themes.actions() if a.text()==self.w.ui('Codex 全局主题'))
        labels = [a.text() for a in scenes.actions() if not a.isEnabled()]
        menu.deleteLater()
        return labels

    def select_theme(self, label):
        menu = self.w._build_context_menu()
        themes = next(a.menu() for a in menu.actions() if a.text()==self.w.ui('外观主题'))
        scenes = next(a.menu() for a in themes.actions() if a.text()==self.w.ui('Codex 全局主题'))
        next(a for a in scenes.actions() if a.text()==self.w.ui(label)).trigger()
        menu.deleteLater()

    def press_restart_dialog(self, label):
        dialog = self.w.restart_dialog
        self.assertTrue(dialog.isVisible())
        buttons = {b.text():b for b in dialog.findChildren(QPushButton)}
        self.assertEqual(set(buttons),{self.w.ui('稍后'),self.w.ui('重启 Codex')})
        QTest.mouseClick(buttons[self.w.ui(label)],Qt.LeftButton)

    def test_restart_checkbox_remembers_opt_out_and_tracks_the_menu(self):
        from skins import read_preferences
        from hud_model import display_options
        self.assertNotIn('scene_transparent', display_options({}))
        self.select_theme('星空典藏')
        box = self.w.restart_dialog.transparent_box
        self.assertEqual(box.text(), self.w.ui('浮窗背景透明'))
        self.assertTrue(box.isChecked())
        QTest.mouseClick(box, Qt.LeftButton)
        self.assertFalse(box.isChecked())
        self.assertFalse(read_preferences(self.w.preferences_path)['display']['scene_transparent'])
        self.press_restart_dialog('稍后')
        self.select_theme('关闭')
        self.select_theme('海洋世界')
        box = self.w.restart_dialog.transparent_box
        self.assertFalse(box.isChecked())
        self.select_theme('浮窗背景透明')
        self.assertTrue(box.isChecked())
        self.press_restart_dialog('稍后')
        self.assertTrue(read_preferences(self.w.preferences_path)['display']['scene_transparent'])
        self.proc.request_exit.assert_not_called()
        self.launch.assert_not_called()

    def test_restart_button_does_not_reset_transparency(self):
        from skins import read_preferences
        self.select_theme('海洋世界')
        self.assertTrue(self.w.restart_dialog.transparent_box.isChecked())
        QTest.mouseClick(self.w.restart_dialog.transparent_box, Qt.LeftButton)
        self.press_restart_dialog('重启 Codex')
        self.proc.request_exit.assert_called_once()
        self.assertFalse(read_preferences(self.w.preferences_path)['display']['scene_transparent'])

    def test_both_menu_choices_and_reselect_offer_once_but_never_auto_quit(self):
        for label in ('星空典藏','星空典藏','海洋世界','海洋世界'):
            self.select_theme(label)
            self.press_restart_dialog('稍后')
            self.sample('#FFFFFF')
            self.assertFalse(self.w.restart_dialog.isVisible())
            self.assertIsNone(self.w.palette_dialog)
        self.select_theme('关闭')
        self.assertIsNone(self.w.restart_dialog)
        self.assertEqual(self.config.read_bytes(),SOURCE)
        self.proc.request_exit.assert_not_called()
        self.launch.assert_not_called()

    def test_confirm_waits_for_exit_then_reopens_once_and_stays_silent(self):
        self.select_theme('星空典藏')
        dialog = self.w.restart_dialog
        self.proc.exited.return_value = False
        self.press_restart_dialog('重启 Codex')
        self.proc.request_exit.assert_called_once_with(self.job.deadline)
        self.assertFalse(dialog.isVisible())
        self.job.poll()
        self.launch.assert_not_called()
        self.select_theme('海洋世界')
        self.assertEqual(self.w.global_theme,'cosmos')
        self.config.write_bytes(SOURCE.replace(b'private',b'edited'))
        self.proc.exited.return_value = True
        self.job.poll()
        self.job.poll()
        self.launch.assert_called_once_with('shell:AppsFolder\\'+APP_ID)
        self.assertIn(b'#000003',self.config.read_bytes())
        self.assertIn(b'edited',self.config.read_bytes())
        self.w.host = dict(pid=2,hwnd=2)
        self.job.follow(2)
        self.job.check_started -= 46
        self.sample('#000003',顶部=None)
        self.assertIsNone(self.w.palette_dialog)
        self.assertFalse(dialog.isVisible())

    def test_restart_never_targets_a_different_window_or_multiple_windows(self):
        self.select_theme('海洋世界')
        self.w.host = dict(pid=2,hwnd=2)
        self.press_restart_dialog('重启 Codex')
        self.w.host = dict(pid=1,hwnd=1)
        self.w.capture_diagnostic['targets'] = 2
        self.press_restart_dialog('重启 Codex')
        self.proc.request_exit.assert_not_called()
        self.launch.assert_not_called()

    def test_menu_timeout_does_not_launch_or_leave_a_pending_process(self):
        self.select_theme('海洋世界')
        self.proc.request_exit.return_value = Future()
        self.press_restart_dialog('重启 Codex')
        self.job.poll()
        self.proc.exited.assert_not_called()
        self.job.deadline = 0
        self.job.poll()
        self.proc.close.assert_called_once()
        self.launch.assert_not_called()
        self.assertFalse(self.job.timer.isActive())

    def test_restart_timeout_does_not_repeat_request_or_dialog(self):
        self.select_theme('海洋世界')
        self.proc.exited.return_value = False
        self.press_restart_dialog('重启 Codex')
        self.job.deadline = 0
        self.job.poll()
        self.proc.request_exit.assert_called_once()
        self.assertFalse(self.job.timer.isActive())
        self.assertIsNone(self.w.palette_dialog)
        self.assertFalse(self.w.restart_dialog.isVisible())
        self.launch.assert_not_called()

    def test_switch_and_restore_show_restart_only_in_menu(self):
        for scene,previous,target in [('cosmos','#D5F7FC','#000003'),('ocean','#000003','#D5F7FC')]:
            self.w.set_global_view(scene,interactive=True)
            self.assertIn(target.encode(),self.config.read_bytes())
            self.sample(previous)
            self.assertIn(self.w.ui('重启 Codex 后生效'),self.status_menu())
            self.assertIsNone(self.w.palette_dialog)
            self.sample(target)
            self.assertIn(self.w.ui('已匹配'),self.status_menu())
        self.w.set_global_view('off',interactive=True)
        self.assertIsNone(self.w.palette_dialog)
        self.assertIn(self.w.ui('重启 Codex 后生效'),self.status_menu())
        self.w.host = dict(hwnd=2,pid=2)
        self.assertNotIn(self.w.ui('重启 Codex 后生效'),self.status_menu())
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.config.read_bytes(),SOURCE)
        self.launch.assert_not_called()

    def test_close_preserves_manual_edits_and_original_mode_for_both_palettes(self):
        for scene in ('cosmos','ocean','cosmos'):
            self.w.set_global_view(scene,interactive=True)
            self.assertIsNone(self.w.palette_dialog)
        self.config.write_bytes(self.config.read_bytes().replace(
            b'contrast = 45',b'contrast = 56').replace(b'private',b'edited'))
        self.w.close(manual=True)
        self.assertFalse(self.backup.exists())
        doc = tomllib.loads(self.config.read_text('utf-8-sig'))
        self.assertEqual(doc['desktop']['appearanceTheme'],'system')
        self.assertEqual(doc['desktop']['appearanceLightChromeTheme']['contrast'],56)
        self.assertEqual(doc['desktop']['appearanceDarkChromeTheme']['surface'],'#123456')
        self.assertEqual(doc['other']['example'],'edited')
        self.launch.assert_not_called()

    def test_resume_and_abandoned_session_recovery(self):
        self.w.resume_scene_palette()
        self.assertFalse(self.backup.exists())
        self.w.set_global_view('ocean',interactive=True)
        self.assertIsNone(self.w.palette_dialog)
        self.w.release_scene_palette()
        self.assertEqual(self.config.read_bytes(),SOURCE)
        self.w.resume_scene_palette()
        self.assertIn(b'#D5F7FC',self.config.read_bytes())
        self.job.managed=False
        self.w.display_options.pop('manage_scene_palette')
        self.w.resume_scene_palette()
        self.assertEqual(self.config.read_bytes(),SOURCE)
        self.assertFalse(self.backup.exists())

    def test_existing_manual_palette_is_restored_on_exit_without_upgrade_write(self):
        PaletteChange(self.w.meter.home,self.w.meter.data,'cosmos').commit()
        before = self.config.read_bytes()
        self.w.resume_scene_palette()
        self.assertEqual(before,self.config.read_bytes())
        self.w.close()
        self.assertEqual(SOURCE,self.config.read_bytes())
        self.assertFalse(self.backup.exists())

    def test_test_build_and_busy_desktop_never_write_or_draw_a_second_layer(self):
        with patch('hud_qt.release.TEST',True):
            self.assertIsNone(self.w._create_global_view())
            self.w.set_global_view('cosmos',interactive=True)
            self.assertFalse(self.w._claim_scene())
            with patch.object(self.w,'show_overlay') as show:
                self.w._ui_show()
                show.assert_not_called()
        self.w._scene_services = True
        with patch('hud_qt.create_mutex',return_value=None):
            self.w.set_global_view('cosmos',interactive=True)
            self.assertEqual(self.w.global_theme,'ocean')
            self.assertFalse(self.backup.exists())
            self.assertEqual(self.config.read_bytes(),SOURCE)
        self.launch.assert_not_called()

    def test_saved_sky_on_light_and_ocean_on_dark_keep_one_scene_while_waiting(self):
        from global_ocean import OceanFrame
        from global_cosmos import SkyFrame
        bounds = dict(x=-3800,y=0,width=960,height=610)
        self.w.host.update(bounds)
        for scene,previous,target,layer in (('cosmos','#D5F7FC','#000003',OceanFrame),
                                             ('ocean','#000003','#D5F7FC',SkyFrame)):
            self.w.visible = self.w.app_active = False
            self.w.set_global_view(scene)
            self.w.resume_scene_palette()
            self.assertIn(target.encode(), self.config.read_bytes())
            self.assertTrue(self.job.managed)
            self.w.visible = self.w.app_active = True
            self.sample(previous)
            self.assertIsNone(self.w.palette_dialog)
            with patch('hud_qt.client_frame',return_value=bounds), \
                    patch.object(layer,'sync',autospec=True) as old, \
                    patch.object(self.w.global_view,'sync') as new:
                self.w._sync_global_view()
                self.assertIsInstance(self.w._waiting_view,layer)
                old.assert_called_once()
                new.assert_not_called()
                self.assertEqual(self.w.global_theme,scene)
                self.sample(target)
                self.w._sync_global_view()
                self.assertIsNone(self.w._waiting_view)
                new.assert_called_once()
            self.w.release_scene_palette()
            self.assertEqual(self.config.read_bytes(),SOURCE)

    def test_profile_change_and_invalid_config_fail_without_switching(self):
        self.w.desktop_profile=lambda: (self.w.meter.home.parent,self.w.meter.data)
        self.w.set_global_view('cosmos',interactive=True)
        self.assertEqual(self.w.global_theme,'ocean')
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.config.read_bytes(),SOURCE)
        self.w.desktop_profile=None
        self.config.write_bytes(b'[bad')
        self.w.set_global_view('cosmos',interactive=True)
        self.assertEqual(self.w.global_theme,'ocean')
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.config.read_bytes(),b'[bad')

    def test_manual_details_only_apply_colors_and_never_restart(self):
        self.w.set_global_view('cosmos',interactive=True)
        self.sample('#FFFFFF')
        self.assertIsNone(self.w.palette_dialog)
        self.w._show_scene_palette()
        self.assertTrue(self.w.palette_dialog.isVisible())
        self.click('应用配色')
        self.assertIsNone(self.w.palette_dialog)
        self.launch.assert_not_called()

    def restart_for_verification(self,scene):
        self.w.set_global_view(scene,interactive=True)
        self.w.host = dict(pid=2,hwnd=2)
        self.w.visible = self.w.app_active = True
        self.job.follow(2)
        self.assertTrue(self.job.checking)
        self.job.check_started -= 12

    def test_manual_restart_rechecks_only_new_process(self):
        self.w.set_global_view('cosmos',interactive=True)
        self.job.follow(1)
        self.assertFalse(self.job.checking)
        self.w.host = dict(pid=2,hwnd=2)
        self.job.follow(2)
        self.sample('#000003')
        self.assertTrue(self.job.checking)
        self.job.check_started -= 12
        self.sample('#000003')
        self.sample('#000003')
        self.assertFalse(self.job.checking)
        self.assertFalse(self.job.problem)
        self.assertIsNone(self.w.palette_dialog)
        self.launch.assert_not_called()

    def test_rewritten_settings_win_over_matching_pixels(self):
        self.restart_for_verification('cosmos')
        self.config.write_bytes(self.config.read_bytes().replace(b'contrast = 60',b'contrast = 31')
                                .replace(b'opaqueWindows = true',b'opaqueWindows = false'))
        self.sample('#000003')
        self.sample('#000003')
        self.assertIn('对比度',self.job.problem)
        self.assertIn('窗口透明',self.job.problem)
        self.assertNotIn('private',self.job.problem)
        self.assertTrue(self.backup.exists())

    def test_matching_chat_does_not_hide_gray_edges(self):
        self.restart_for_verification('cosmos')
        for _ in range(3):
            self.sample('#000105',左侧='#1C1C1E',顶部='#1B1C1F')
        self.assertIn('正文已匹配',self.job.problem)
        self.assertIn('左侧 #1C1C1E',self.job.problem)
        self.assertIn('顶部 #1B1C1F',self.job.problem)
        self.launch.assert_not_called()

    def test_unstable_samples_after_restart_never_prompt_or_report_failure(self):
        self.restart_for_verification('ocean')
        for _ in range(3):
            self.sample('#D6F7FB',左侧=None)
        self.assertTrue(self.job.checking)
        self.w.visible = False
        self.job.check_started -= 46
        self.sample('#D6F7FB',顶部=None)
        self.w.visible = True
        self.sample('#D6F7FB')
        self.assertFalse(self.job.checking)
        self.assertFalse(self.job.problem)
        self.assertEqual(self.w._scene_status(),'已匹配')
        self.assertIsNone(self.w.palette_dialog)
        self.launch.assert_not_called()

    def test_bad_colors_are_diagnosed_only_on_request(self):
        self.restart_for_verification('ocean')
        for _ in range(3):
            self.sample('#FFFFFF')
        self.assertIn('正文', self.job.problem)
        self.assertIsNone(self.w.palette_dialog)
        self.assertIn(self.w.ui('配色需检查'),self.status_menu())
        self.w._show_scene_palette()
        self.assertTrue(self.w.palette_dialog.isVisible())
        self.click('关闭')
        self.launch.assert_not_called()

    def test_startup_and_return_to_foreground_do_not_prompt(self):
        self.w.display_options['manage_scene_palette']=True
        self.w.resume_scene_palette()
        for i in range(4):
            self.w.host=dict(pid=1,hwnd=i+1)
            self.sample('#000003')
            self.assertIsNone(self.w.palette_dialog)
            self.assertIsNone(self.w.restart_dialog)
        self.launch.assert_not_called()
