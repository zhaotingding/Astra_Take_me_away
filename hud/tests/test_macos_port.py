"""macOS port contracts: independent 0.1.0 channel, standalone panel, Accessibility diagnostics,
handover frame routing/composer geometry, LaunchAgent login items, and trusted Codex CLI discovery.
"""
from __future__ import annotations

import base64
import importlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HUD_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HUD_DIR))

from composer import free_composer_slot
from local_io import _macho_arch_score, _macos_desktop_codex
import macos_platform
from macos_updater import current_app_bundle
import release
from routing import resolve_thread
import runtime
from ui_language import Language
import updates


class MacOSReleaseChannelTests(unittest.TestCase):
    def test_independent_versions_and_isolated_release_urls(self):
        self.assertEqual(release.MACOS_VERSION, '0.1.0')
        self.assertEqual(release.WINDOWS_VERSION, '1.2.6')
        self.assertEqual(
            release.manifest_url(platform_name='win32'),
            f'{release.BASE}/latest/download/astra-windows-x64.json',
        )
        self.assertEqual(
            release.manifest_url(platform_name='darwin', machine='arm64'),
            f'{release.BASE}/download/macos-latest/astra-macos-arm64.json',
        )
        self.assertEqual(
            release.manifest_url(platform_name='darwin', machine='x86_64'),
            f'{release.BASE}/download/macos-latest/astra-macos-x64.json',
        )
        dmg = release.filename('0.1.0', platform_name='darwin', machine='arm64')
        self.assertEqual(dmg, 'Astra_Take_me_away-0.1.0-macos-arm64.dmg')
        self.assertEqual(
            release.download_url('0.1.0', dmg, platform_name='darwin'),
            f'{release.BASE}/download/macos-v0.1.0/{dmg}',
        )

    def test_windows_build_regex_substitutions_remain_compatible(self):
        raw = (HUD_DIR / 'release.py').read_text(encoding='utf-8')
        for name, value in [('TEST', True), ('PUBLIC_KEY', 'abc='), ('VERSION', '0.9.9')]:
            raw, count = re.subn(rf'^{name} = .*$', f'{name} = {value!r}', raw, flags=re.M)
            self.assertEqual(count, 1, f'Expected exactly one top-level assignment for {name}')

    def test_macos_verify_accepts_newer_same_arch_dmg_and_rejects_cross_platform(self):
        signer = Ed25519PrivateKey.generate()
        pub = base64.b64encode(signer.public_key().public_bytes_raw()).decode('ascii')

        def signed(version, file_name):
            item = dict(version=version, repo=release.REPOSITORY, file=file_name, size=4096, sha256='a' * 64)
            sig = base64.b64encode(signer.sign(updates.canonical(item))).decode('ascii')
            return json.dumps(dict(release=item, signature=sig))

        with patch.object(sys, 'platform', 'darwin'), \
                patch('platform.machine', return_value='arm64'), \
                patch.object(release, 'PUBLIC_KEY', pub), \
                patch.object(release, 'VERSION', '0.1.0'):
            self.assertIsNone(updates.verify(signed('0.1.0', 'Astra_Take_me_away-0.1.0-macos-arm64.dmg')))
            accepted = updates.verify(signed('0.1.1', 'Astra_Take_me_away-0.1.1-macos-arm64.dmg'))
            self.assertEqual(accepted['version'], '0.1.1')
            # Reject Windows EXE or Intel x64 DMG on Apple Silicon macOS
            for wrong_file in (
                'Astra_Take_me_away-1.2.7-windows-x64.exe',
                'Astra_Take_me_away-0.1.1-macos-x64.dmg',
            ):
                with self.assertRaisesRegex(ValueError, '平台不匹配'):
                    updates.verify(signed('0.1.1', wrong_file))


class MacOSPlatformAndBundleTests(unittest.TestCase):
    def test_app_data_root_and_desktop_import_do_not_require_localappdata(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            clean_env = {k: v for k, v in os.environ.items() if k != 'LOCALAPPDATA'}
            with patch.dict(os.environ, clean_env, clear=True), \
                    patch.object(sys, 'platform', 'darwin'), \
                    patch.object(os, 'name', 'posix'), \
                    patch('pathlib.Path.home', return_value=fake_home):
                root = macos_platform.app_data_root('Astra_Take_me_away')
                self.assertEqual(root, fake_home / 'Library' / 'Application Support' / 'Astra_Take_me_away')
                import desktop
                importlib.reload(desktop)
                self.assertEqual(desktop.ROOT, root)
            # Reload desktop back to host platform state
            import desktop
            importlib.reload(desktop)

    def test_launch_agent_login_item_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            with patch('pathlib.Path.home', return_value=fake_home):
                self.assertFalse(macos_platform.login_item_enabled())
                plist_file = macos_platform.set_login_item(True, ['/Applications/Astra Take Me Away.app/Contents/MacOS/AstraHUD', '--startup'])
                self.assertTrue(macos_platform.login_item_enabled())
                data = plistlib.loads(plist_file.read_bytes())
                self.assertTrue(data['RunAtLoad'])
                self.assertEqual(data['ProgramArguments'][-1], '--startup')
                macos_platform.set_login_item(False)
                self.assertFalse(macos_platform.login_item_enabled())

    def test_current_app_bundle_resolution(self):
        exe = Path('/Applications/Astra Take Me Away.app/Contents/MacOS/AstraHUD')
        bundle = current_app_bundle(exe)
        self.assertIsNotNone(bundle)
        self.assertEqual(bundle.name, 'Astra Take Me Away.app')
        self.assertIsNone(current_app_bundle(Path('/usr/local/bin/python3')))


class HandoverProtocolAndCodexDiscoveryTests(unittest.TestCase):
    def test_handover_synthetic_frame_routing_and_composer_slot(self):
        sample = {
            'at': 1800000000000, 'foreground_hwnd': 41, 'foreground_pid': 3001,
            'targets': 1, 'minimized': 0, 'failures': [],
            'frames': [{
                'hwnd': 41, 'pid': 3001, 'is_codex': True, 'lightweight': False,
                'title': 'Codex', 'document_title': 'Demo A', 'headers': ['Demo A'],
                'header_keys': [], 'text': '', 'work': [0, 25, 1440, 900],
                'x': 60, 'y': 60, 'width': 1200, 'height': 760,
                'composer_controls': [
                    {'role': 'permission', 'bounds': [280, 730, 390, 758]},
                    {'role': 'model', 'bounds': [830, 730, 980, 758]},
                ],
            }],
        }
        frame = sample['frames'][0]
        ipc_disconnected = {'connected': False, 'ids': []}
        id_a = '11111111-2222-3333-4444-555555555555'
        id_b = '66666666-7777-8888-9999-aaaaaaaaaaaa'
        ident, _ = resolve_thread(frame, [{'id': id_a, 'name': 'Demo A'}], ipc_disconnected)
        self.assertEqual(ident, id_a)
        ambiguous, _ = resolve_thread(
            frame,
            [{'id': id_a, 'name': 'Demo A'}, {'id': id_b, 'name': 'Demo A'}],
            ipc_disconnected,
        )
        self.assertIsNone(ambiguous)
        empty, _ = resolve_thread(frame, [], ipc_disconnected)
        self.assertIsNone(empty)

        self.assertEqual(free_composer_slot(frame['composer_controls']), (390, 730, 830, 758))
        self.assertIsNone(free_composer_slot(frame['composer_controls'][:1]))
        self.assertIsNone(free_composer_slot(frame['composer_controls'][1:]))

    def test_macos_capture_command_modes(self):
        with patch.object(sys, 'platform', 'darwin'):
            with patch.object(sys, 'frozen', True, create=True):
                backend, cmd = runtime.capture_command()
                self.assertEqual(backend, 'macos_bundled')
                self.assertEqual(Path(cmd[0]).name, 'AstraCaptureMac')
            with patch.object(sys, 'frozen', False, create=True):
                backend, cmd = runtime.capture_command()
                self.assertIn(backend, ('macos_swift', 'macos_bundled'))
                if backend == 'macos_swift':
                    self.assertEqual(cmd[0], 'swift')
                    self.assertEqual(Path(cmd[1]).name, 'macos_capture.swift')

    def test_macos_trusted_codex_cli_rejects_gui_exe_and_selects_native_arch(self):
        arm64_header = struct.pack('<II', 0xFEEDFACF, 0x0100000C) + b'\x00' * 32
        x64_header = struct.pack('<II', 0xFEEDFACF, 0x01000007) + b'\x00' * 32
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / 'Codex.app'
            macos_dir = bundle / 'Contents' / 'MacOS'
            res_bin = bundle / 'Contents' / 'Resources' / 'bin'
            macos_dir.mkdir(parents=True)
            res_bin.mkdir(parents=True)
            (bundle / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps({
                'CFBundleIdentifier': 'com.openai.codex',
                'CFBundleExecutable': 'Codex',
            }))
            gui_bin = macos_dir / 'Codex'
            gui_bin.write_bytes(arm64_header)
            os.chmod(gui_bin, 0o755)

            # With only the GUI executable present, CLI lookup must fail even on case-insensitive FS.
            with self.assertRaises(FileNotFoundError):
                _macos_desktop_codex(bundles=[bundle], support_roots=[], machine='arm64')

            cli_x64 = bundle / 'Contents' / 'Resources' / 'codex'
            cli_x64.write_bytes(x64_header)
            os.chmod(cli_x64, 0o755)
            self.assertEqual(_macho_arch_score(cli_x64, 'arm64'), 1)
            self.assertEqual(_macho_arch_score(cli_x64, 'x86_64'), 2)

            cli_arm = res_bin / 'codex'
            cli_arm.write_bytes(arm64_header)
            os.chmod(cli_arm, 0o755)
            self.assertEqual(_macho_arch_score(cli_arm, 'arm64'), 2)
            self.assertEqual(_macho_arch_score(cli_arm, 'x86_64'), 0)

            chosen_arm = _macos_desktop_codex(bundles=[bundle], support_roots=[], machine='arm64')
            self.assertEqual(chosen_arm, cli_arm.resolve())
            chosen_intel = _macos_desktop_codex(bundles=[bundle], support_roots=[], machine='x86_64')
            self.assertEqual(chosen_intel, cli_x64.resolve())

            with patch('local_io._is_world_writable', return_value=True):
                with self.assertRaises(FileNotFoundError):
                    _macos_desktop_codex(bundles=[bundle], support_roots=[], machine='arm64')

    def test_bilingual_macos_diagnostic_strings(self):
        en = Language('en')
        for phrase in (
            '需要辅助功能权限才能自动跟随',
            '打开辅助功能设置',
            '打开独立浮窗',
            '登录时自动启动',
            '未发现本地会话日志',
            '手动模式待选对话',
        ):
            translated = en(phrase)
            self.assertIsNone(re.search(r'[\u3400-\u9fff]', translated), f'Untranslated phrase: {phrase} -> {translated}')


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt tests require PySide6')
class MacOSQtStandaloneAndDiagnosticTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QLocale
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        with patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')):
            self.w = QtHUDWindow(home=root / 'home', data=root / 'data', start_services=False)
        self.addCleanup(self.w.meter.db.close)
        self.addCleanup(self._dispose)

    def _dispose(self):
        from PySide6.QtCore import QEvent
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_standalone_panel_survives_accessibility_denial_and_prevents_stale_ab_overwrite(self):
        from update_panel import Settings
        w = self.w
        a_id = '11111111-1111-4111-8111-111111111111'
        b_id = '22222222-2222-4222-8222-222222222222'

        with patch.object(sys, 'platform', 'darwin'):
            w.open_standalone_panel()
            self.assertTrue(w.visible)
            self.assertTrue(w.standalone_panel)
            self.assertIsNone(w.host)

            # Empty catalog shows missing local log prompt with choose action.
            w._post_route_event('catalog_event', (w.catalog_cache, 'sessions', []))
            w.pump_queue()
            snap_empty = w.hud_snapshot()
            self.assertTrue(snap_empty['feedback']['visible'])
            self.assertEqual(snap_empty['feedback']['action'], 'choose')

            # Accessibility denied does not hide the standalone panel, and Settings shows Mac diagnostics.
            w.accept_frames({
                'targets': 1, 'minimized': 0, 'failures': ['accessibility_denied'], 'frames': [],
            })
            self.assertEqual(w.capture_diagnostic['state'], 'accessibility_denied')
            self.assertTrue(w.visible)
            dlg = Settings(w)
            self.addCleanup(dlg.close)
            dlg.refresh_capture()
            self.assertIn('辅助功能', dlg.capture_title.text())
            self.assertNotIn('PowerShell', dlg.capture_help.text())
            self.assertNotIn('Windows', dlg.capture_help.text())
            self.assertFalse(dlg.open_ax.isHidden())

            # Manual A -> B switching invalidates late async completion from A.
            w.sessions = [
                {'id': a_id, 'name': 'Chat A', 'files': []},
                {'id': b_id, 'name': 'Chat B', 'files': []},
            ]
            with patch.object(w.log_pool, 'submit'):
                w.bind(a_id, manual=True)
                epoch_a = w.epoch
                w.bind(b_id, manual=True)
                epoch_b = w.epoch
            self.assertGreater(epoch_b, epoch_a)

            fake_tail_a = SimpleNamespace(
                session=a_id, turn='t1', last_exact=10, totals={'total_tokens': 111},
                mix_pending=False, active=False, read_warning=None, model='gpt-5',
                observed_output=10, reasoning=2, rate_limits=None, rate_limits_at=None,
                prompt='', snapshot_source='request',
                performance=lambda: {'kind': 'completed_turn', 'tokens_per_second': 30.0, 'turn_id': 't1', 'duration_ms': 1000},
                recent_average=lambda: {},
            )
            fake_tail_b = SimpleNamespace(
                session=b_id, turn='t2', last_exact=20, totals={'total_tokens': 999},
                mix_pending=False, active=False, read_warning=None, model='gpt-5',
                observed_output=20, reasoning=4, rate_limits=None, rate_limits_at=None,
                prompt='', snapshot_source='request',
                performance=lambda: {'kind': 'completed_turn', 'tokens_per_second': 55.0, 'turn_id': 't2', 'duration_ms': 1000},
                recent_average=lambda: {},
            )

            w._post_route_event('loaded', (epoch_b, b_id, fake_tail_b))
            w._post_route_event('loaded', (epoch_a, a_id, fake_tail_a))
            w.pump_queue()
            self.assertEqual(w.thread, b_id)
            self.assertEqual(w.total, 999)
            self.assertFalse(w.loading)

            # Once Accessibility is granted and user resumes auto-follow, foreground frame hands off cleanly.
            w.enable_follow()
            w.accept_frames({
                'foreground_hwnd': 41, 'foreground_pid': 3001, 'targets': 1, 'minimized': 0, 'failures': [],
                'frames': [{
                    'hwnd': 41, 'pid': 3001, 'is_codex': True, 'lightweight': False,
                    'title': 'Codex', 'document_title': 'Chat A', 'headers': ['Chat A'],
                    'header_keys': [], 'text': '', 'work': [0, 25, 1440, 900],
                    'x': 60, 'y': 60, 'width': 1200, 'height': 760,
                }],
            })
            self.assertFalse(w.standalone_panel)
            self.assertEqual(w.host['x'], 60)


if __name__ == '__main__':
    unittest.main()
