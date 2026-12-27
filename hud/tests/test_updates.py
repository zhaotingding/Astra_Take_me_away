"""Exercise the real updater with signed synthetic manifests and local streams."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release
import updates
from release_fixtures import NEXT_MAJOR, NEXT_MINOR, NEXT_PATCH, SignedChannel


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.manifest = SignedChannel(self).manifest

    def test_packaged_versions_and_readme_match_the_application(self):
        hud = Path(release.__file__).parent
        for path in (hud/'plugin.json', hud/'.codex-plugin'/'plugin.json'):
            with self.subTest(path=path):
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['version'], release.VERSION)
        banner = next(s for s in (hud.parent/'README.md').read_text(encoding='utf-8').splitlines()
                      if s.startswith('**Windows x64**'))
        self.assertTrue(banner.endswith(' v' + release.VERSION), banner)
        root_license = (hud.parent/'LICENSE').read_text(encoding='utf-8')
        self.assertTrue(root_license.startswith('MIT License\n'))
        self.assertEqual(root_license, (hud/'LICENSE').read_text(encoding='utf-8'))

    def test_only_newer_stable_builds(self):
        for version in ('0.0.0', release.VERSION):
            self.assertIsNone(updates.verify(self.manifest(version)))
        for version in (NEXT_PATCH, NEXT_MINOR, NEXT_MAJOR):
            with self.subTest(version=version):
                self.assertEqual(updates.verify(self.manifest(version))['version'], version)
        for version in (NEXT_PATCH+'-beta', '2.0', '01.1.0', 'v'+NEXT_MAJOR):
            with self.subTest(version=version), self.assertRaises(ValueError):
                updates.verify(self.manifest(version))

    def test_numeric_version_order_across_digit_boundary(self):
        with patch.object(release, 'VERSION', '1.0.9'):
            self.assertIsNone(updates.verify(self.manifest('1.0.8')))
            self.assertIsNone(updates.verify(self.manifest('1.0.9')))
            self.assertEqual(updates.verify(self.manifest('1.0.10'))['version'], '1.0.10')

    def test_signature_owner_filename_and_size(self):
        tampered = json.loads(self.manifest())
        tampered['release']['version'] = NEXT_MAJOR
        with self.assertRaisesRegex(ValueError, '签名'):
            updates.verify(json.dumps(tampered))
        for fields in [dict(repo='wrong/source'), dict(file='../other.exe'),
                       dict(file=release.filename(NEXT_MINOR)), dict(size=-1), dict(size=0),
                       dict(size=1024**3), dict(sha256='')]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                updates.verify(self.manifest(**fields))

    def test_check_verifies_the_public_channel_before_advertising_an_update(self):
        with patch('updates.urlopen', return_value=BytesIO(self.manifest())) as fetch:
            item = updates.check()
        request = fetch.call_args.args[0]
        self.assertEqual(request.full_url, f'{release.BASE}/latest/download/{release.MANIFEST}')
        self.assertEqual(request.get_header('Cache-control'), 'no-cache')
        self.assertEqual(item['version'], NEXT_PATCH)
        bad = json.loads(self.manifest())
        bad['release']['sha256'] = '0'*64
        with patch('updates.urlopen', return_value=BytesIO(json.dumps(bad).encode())), self.assertRaisesRegex(ValueError, '签名'):
            updates.check()
        with patch('updates.urlopen', return_value=BytesIO(self.manifest(release.VERSION))):
            self.assertIsNone(updates.check())

    def test_delta_is_signed_smaller_and_only_for_exact_installed_version(self):
        from update_panel import download_label
        full = b'full' * 300
        asset = {'from':release.VERSION, 'file':release.delta_filename(release.VERSION, NEXT_PATCH),
                 'size':500, 'sha256':'a'*64}
        manifest = self.manifest(content=full, delta=asset)
        item = updates.verify(manifest)
        self.assertEqual(item['delta'], asset)
        self.assertTrue(download_label(item).startswith('增量更新'))
        with patch.object(release, 'VERSION', '1.0.0'):
            self.assertNotIn('delta', updates.verify(manifest))
        for bad in (None, [], {}, dict(asset, file='../patch.exe'), dict(asset, sha256='bad'),
                    dict(asset, size=True), dict(asset, size=0), dict(asset, size=len(full))):
            with self.subTest(delta=bad):
                fallback = updates.verify(self.manifest(content=full, delta=bad))
                self.assertNotIn('delta', fallback)
                self.assertTrue(download_label(fallback).startswith('完整更新'))
        changed = json.loads(manifest)
        changed['release']['delta']['size'] += 1
        with self.assertRaisesRegex(ValueError, '签名'):
            updates.verify(json.dumps(changed))

    def test_display_size_follows_selected_package(self):
        from update_panel import download_label
        asset = {'from':release.VERSION, 'file':release.delta_filename(release.VERSION, NEXT_PATCH),
                 'size':6_000_000, 'sha256':'a'*64}
        item = updates.verify(self.manifest(size=71_440_000, delta=asset))
        self.assertEqual(download_label(item), '增量更新 6.00 MB')
        self.assertEqual(item['file'], release.filename(NEXT_PATCH))
        item.pop('delta')
        self.assertEqual(download_label(item), '完整更新 71.44 MB')

    def test_check_reports_missing_release_and_preserves_network_failures(self):
        with patch('updates.urlopen', side_effect=HTTPError('local', 404, 'missing', {}, None)), \
                self.assertRaisesRegex(ValueError, '未发布'):
            updates.check()
        for error in (TimeoutError(), HTTPError('local', 503, 'unavailable', {}, None)):
            with self.subTest(error=error), patch('updates.urlopen', side_effect=error), self.assertRaises(type(error)) as failure:
                updates.check()
            self.assertIs(failure.exception, error)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=folder))
        self.payload = b'MZ' + b'x' * (512 * 1024)
        self.item = updates.verify(SignedChannel(self).manifest(content=self.payload))
        self.path = Path(folder)/release.APP_ID/'updates'/self.item['file']
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'previous')

    def test_download_pins_verified_version_and_replaces_only_after_validation(self):
        progress = []
        def observe(percent):
            self.assertEqual(self.path.read_bytes(), b'previous')
            progress.append(percent)
        with patch('updates.urlopen', return_value=BytesIO(self.payload)) as fetch:
            target = updates.download(self.item, observe)
        self.assertEqual(fetch.call_args.args[0], f'{release.BASE}/download/v{NEXT_PATCH}/{self.path.name}')
        self.assertEqual(progress, [99, 100])
        self.assertEqual(target, self.path)
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), self.item['sha256'])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_truncated_oversized_corrupt_and_interrupted_downloads_leave_no_residue(self):
        class Interrupted(BytesIO):
            def read(self, n):
                if self.tell():
                    raise ConnectionResetError('interrupted')
                return super().read(n)
        for stream, error in [(BytesIO(self.payload[:-1]), ValueError),
                              (BytesIO(self.payload+b'!'), ValueError),
                              (BytesIO(b'!'+self.payload[1:]), ValueError),
                              (Interrupted(self.payload), ConnectionResetError)]:
            with self.subTest(error=error, size=len(stream.getvalue())):
                with patch('updates.urlopen', return_value=stream), self.assertRaises(error):
                    updates.download(self.item, lambda _: None)
                self.assertEqual(self.path.read_bytes(), b'previous')
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class TestDriverLoopbackTests(unittest.TestCase):
    """在日常单测中覆盖安装器回环测试驱动，防止设置窗控件变更到打包后才暴露。"""

    def test_only_pre_switch_delta_failure_retries_with_verified_full_package(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from update_panel import Settings, REQUIRE_FULL
        item = updates.verify(SignedChannel(self).manifest(size=71_000_000))
        for code in (REQUIRE_FULL, 8, 2):
            with self.subTest(code=code):
                dialog = Mock()
                dialog.hud = SimpleNamespace(closed=False, auto_probe=SimpleNamespace(running=False, queue=[]),
                                             _watch_dialog=None, update_available=None)
                dialog.installer.poll.return_value = code
                dialog.full_fallback = item
                dialog.use_full.side_effect = lambda: Settings.use_full(dialog)
                Settings.monitor_install(dialog)
                if code == REQUIRE_FULL:
                    dialog.run.assert_called_once_with(item, fallback=True)
                    Settings.monitor_install(dialog)
                    self.assertEqual(dialog.run.call_count, 1)
                else:
                    dialog.run.assert_not_called()
                self.assertIsNone(dialog.full_fallback)
                dialog.finish.assert_called_once()

    def test_loopback_driver_switches_language_theme_and_advertises_verified_update(self):
        import importlib.util
        import time
        if not importlib.util.find_spec('PySide6'):
            self.skipTest('PySide6 not installed')
        from PySide6.QtCore import QEvent, QLocale
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        from update_panel import Settings

        installer_dir = Path(__file__).resolve().parents[2] / 'installer'
        spec = importlib.util.spec_from_file_location('astra_test_driver', installer_dir / 'test_driver.py')
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)

        app = QApplication.instance() or QApplication([])
        channel = SignedChannel(self)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake_capture = root / 'AstraCapture.exe'
            fake_capture.write_bytes(b'MZ')
            with patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')), \
                    patch.object(driver, 'capture_command', return_value=('bundled', [str(fake_capture)])):
                hud = QtHUDWindow(home=root / 'home', data=root / 'data', start_services=False)
                try:
                    hud.resident = True
                    hud.install_reason = '安装抽检'
                    with patch.object(Settings, 'check_if_due'):
                        hud.settings_dialog = Settings(hud)
                    hud.settings_dialog.timer.stop()
                    hud.settings_dialog.show()
                    app.processEvents()
                    driver.observe(hud, root)
                    hud.settings_dialog.poll_state.stop()
                    tick = hud.settings_dialog.poll_state.timeout.emit

                    tick()
                    state = json.loads((root / 'state.json').read_text(encoding='utf-8'))
                    self.assertEqual(state['version'], release.VERSION)
                    self.assertTrue(state['capture'] and state['modelbank'] and state['encoder'] and state['dubias'])
                    self.assertTrue(state['offline_rates'])
                    self.assertEqual(state['pending_probe'], '安装抽检')

                    (root / 'click.txt').write_text('english', encoding='utf-8')
                    tick()
                    (root / 'click.txt').write_text('theme', encoding='utf-8')
                    tick()
                    state = json.loads((root / 'state.json').read_text(encoding='utf-8'))
                    self.assertEqual((state['language'], state['theme']), ('en', 'forest'))

                    with patch('updates.urlopen', return_value=BytesIO(channel.manifest(NEXT_PATCH))):
                        (root / 'click.txt').write_text('refresh', encoding='utf-8')
                        tick()
                        deadline = time.monotonic() + 5
                        while hud.settings_dialog.working and time.monotonic() < deadline:
                            app.processEvents()
                            time.sleep(0.02)
                        app.processEvents()
                        tick()

                    state = json.loads((root / 'state.json').read_text(encoding='utf-8'))
                    self.assertEqual(state['available']['version'], NEXT_PATCH)
                    self.assertTrue(state['installer'])
                    self.assertIn(f'v{NEXT_PATCH}', state['status'])
                finally:
                    if hud.settings_dialog:
                        hud.settings_dialog.close()
                        hud.settings_dialog.deleteLater()
                    hud.meter.db.close()
                    hud.close()
                    hud.deleteLater()
                    app.sendPostedEvents(None, QEvent.DeferredDelete)
