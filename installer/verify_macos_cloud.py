"""End-to-end Apple Silicon macOS verification on isolated synthetic data (zero model calls):
1. Live WindowServer handshake with native AstraCaptureMac binary.
2. Cocoa Qt HUD rendering, standalone A -> B -> A session switching, 4 views, Settings & screenshots.
3. Two-version .dmg loopback verification (0.0.9 -> 0.1.0): single-instance, bad signature,
   offline download, SHA-256 mismatch, and transactional in-app upgrade preserving user settings.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HUD = ROOT / 'hud'
sys.path.insert(0, str(HUD))

APP = 'Astra_Take_me_away-Test'
APP_BUNDLE_NAME = 'Astra Take Me Away Test.app'
OLD, NEW = '0.0.9', '0.1.0'


def cmd_out(args: list[str]) -> str:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)
        return res.stdout.strip()
    except Exception as exc:
        return f'unavailable ({exc})'


def write_synthetic_session(sessions_dir: Path, session_id: str, title: str,
                            in_tok: int, cached_tok: int, out_tok: int, reason_tok: int,
                            dur_sec: float, rem_5h: int, rem_7d: int):
    now_dt = datetime.now(timezone.utc) - timedelta(seconds=30)
    end_dt = now_dt + timedelta(seconds=dur_sec)
    day_dir = sessions_dir / now_dt.strftime('%Y') / now_dt.strftime('%m') / now_dt.strftime('%d')
    day_dir.mkdir(parents=True, exist_ok=True)
    rollout = day_dir / f"rollout-{now_dt.strftime('%Y-%m-%dT%H-%M-%S')}-{session_id}.jsonl"
    t0 = now_dt.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    t1 = end_dt.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    reset_5h = int(end_dt.timestamp()) + 3 * 3600
    reset_7d = int(end_dt.timestamp()) + 5 * 86400
    usage_obj = {
        'input_tokens': in_tok, 'cached_input_tokens': cached_tok,
        'output_tokens': out_tok, 'reasoning_output_tokens': reason_tok,
        'total_tokens': in_tok + out_tok,
    }
    records = [
        {'timestamp': t0, 'type': 'session_meta', 'payload': {'id': session_id, 'cwd': '/Users/demo/project'}},
        {'timestamp': t0, 'type': 'turn_context', 'payload': {'turn_id': 'turn-1', 'model': 'gpt-5.2', 'effort': 'high', 'cwd': '/Users/demo/project'}},
        {'timestamp': t0, 'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': 'turn-1'}},
        {'timestamp': t1, 'type': 'token_usage_record', 'payload': {
            'thread_id': session_id, 'turn_id': 'turn-1', 'response_id': f'resp-{session_id[:6]}',
            'model': 'gpt-5.2',
            'usage': usage_obj,
            'turn_token_usage': usage_obj,
            'thread_token_usage': usage_obj,
        }},
        {'timestamp': t1, 'type': 'event_msg', 'payload': {
            'type': 'token_count',
            'info': {
                'model_context_window': 272000,
                'total_token_usage': usage_obj,
                'last_token_usage': usage_obj,
            },
            'rate_limits': {
                'limit_id': 'codex',
                'plan_type': 'pro',
                'primary': {'used_percent': 100 - rem_5h, 'window_minutes': 300, 'resets_at': reset_5h},
                'secondary': {'used_percent': 100 - rem_7d, 'window_minutes': 10080, 'resets_at': reset_7d},
            },
        }},
        {'timestamp': t1, 'type': 'event_msg', 'payload': {
            'type': 'task_complete', 'turn_id': 'turn-1',
            'duration_ms': int(round(dur_sec * 1000)), 'time_to_first_token_ms': 420,
        }},
    ]
    rollout.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in records) + '\n', encoding='utf-8')
    return {'id': session_id, 'thread_name': title, 'updated_at': t1}


def verify_native_collector(capture_bin: Path) -> dict:
    proc = subprocess.Popen(
        [str(capture_bin), str(os.getpid())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8',
    )
    try:
        line1 = proc.stdout.readline()
        if not line1:
            raise RuntimeError('AstraCaptureMac produced no stdout frame: ' + proc.stderr.read())
        frame1 = json.loads(line1)
        for key in ('at', 'foreground_hwnd', 'foreground_pid', 'targets', 'minimized', 'failures', 'frames'):
            if key not in frame1:
                raise AssertionError(f'Missing collector key: {key}')
        proc.stdin.write('basic composer\n')
        proc.stdin.flush()
        line2 = proc.stdout.readline()
        frame2 = json.loads(line2)
        proc.stdin.close()
        code = proc.wait(timeout=5)
        if code != 0:
            raise AssertionError(f'Expected AstraCaptureMac clean exit 0, got {code}')
        return {
            'first_frame_keys': sorted(frame1.keys()),
            'failures': frame1.get('failures'),
            'foreground_pid': frame1.get('foreground_pid'),
            'second_frame_ok': isinstance(frame2.get('frames'), list),
            'exit_code': code,
        }
    finally:
        if proc.poll() is None:
            proc.kill()


def verify_cocoa_hud_and_screenshots(screenshots_dir: Path) -> dict:
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    from PySide6.QtWidgets import QApplication
    import PySide6
    from hud_qt import QtHUDWindow
    from update_panel import Settings

    app = QApplication.instance() or QApplication([])
    id_a = '11111111-2222-4333-8444-aaaaaaaaaaaa'
    id_b = '22222222-3333-4444-8555-bbbbbbbbbbbb'

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        home = base / 'codex-home'
        data = base / 'astra-data'
        sessions_dir = home / 'sessions'
        (home).mkdir(parents=True)
        (home / 'auth.json').write_text('{"tokens":{"account_id":"synthetic-demo"}}', encoding='utf-8')
        idx_a = write_synthetic_session(sessions_dir, id_a, 'macOS 独立面板会话 Alpha', 14200, 9600, 420, 140, 8.4, 84, 91)
        idx_b = write_synthetic_session(sessions_dir, id_b, 'macOS 独立面板会话 Beta', 52000, 41000, 960, 320, 10.0, 62, 78)
        (home / 'session_index.jsonl').write_text(
            json.dumps(idx_a, ensure_ascii=False) + '\n' + json.dumps(idx_b, ensure_ascii=False) + '\n',
            encoding='utf-8',
        )

        # Ensure automatic probe is off during UI verification.
        data.mkdir(parents=True)
        (data / 'astra-auto.json').write_text('{"daily":false,"new_chat":false,"random":false}', encoding='utf-8')

        hud = QtHUDWindow(home=home, data=data, start_services=False, standalone=True)
        try:
            hud.set_skin('obsidian')
            hud.set_language('zh')
            hud.initialize(hud.catalog_cache)
            hud.pump_queue()
            hud.request_quota_refresh(manual=False)
            deadline = time.monotonic() + 5.0
            while hud.official_busy and time.monotonic() < deadline:
                app.processEvents()
                hud.pump_queue()
                time.sleep(0.05)

            app.processEvents()
            hud.repaint()
            assert hud.isVisible() and hud.standalone_panel and hud.host is None
            assert hud.grab().save(str(screenshots_dir / '01-standalone-initial-macos.png'))

            def bind_and_wait(target_id: str):
                hud.bind(target_id, manual=True)
                until = time.monotonic() + 8.0
                while time.monotonic() < until:
                    app.processEvents()
                    hud.pump_queue()
                    if hud.thread == target_id and not hud.loading and hud.tail is not None:
                        return
                    time.sleep(0.05)
                raise TimeoutError(f'Timed out loading {target_id}')

            # Manual A -> B -> A switching verification
            bind_and_wait(id_a)
            total_a = hud.total
            rate_a = round(hud.rate or 0, 1)
            assert total_a == 14620, f'Unexpected Alpha total: {total_a}'
            hud.draw()
            app.processEvents()
            hud.repaint()
            assert hud.grab().save(str(screenshots_dir / '02-standalone-alpha-expanded.png'))

            bind_and_wait(id_b)
            total_b = hud.total
            rate_b = round(hud.rate or 0, 1)
            assert total_b == 52960, f'Unexpected Beta total: {total_b}'
            assert total_b != total_a
            hud.draw()
            app.processEvents()
            hud.repaint()
            assert hud.grab().save(str(screenshots_dir / '03-standalone-beta-expanded.png'))

            bind_and_wait(id_a)
            assert hud.total == total_a

            # Views & themes screenshots on real macOS font & QPainter stack
            hud.set_view_mode('compact')
            hud._morph_anim.setCurrentTime(hud._morph_anim.duration())
            app.processEvents()
            hud.repaint()
            assert hud.grab().save(str(screenshots_dir / '04-view-compact-macos.png'))

            hud.set_view_mode('floating')
            hud._morph_anim.setCurrentTime(hud._morph_anim.duration())
            app.processEvents()
            hud.repaint()
            assert hud.grab().save(str(screenshots_dir / '05-view-pill-macos.png'))

            hud.set_view_mode('expanded')
            hud._morph_anim.setCurrentTime(hud._morph_anim.duration())
            hud.set_skin('frosted')
            app.processEvents()
            hud.repaint()
            assert hud.grab().save(str(screenshots_dir / '06-theme-frosted-macos.png'))
            hud.set_skin('obsidian')

            # Accessibility denied diagnostic & Settings dialog (ZH + EN)
            hud.accept_frames({'targets': 1, 'minimized': 0, 'failures': ['accessibility_denied'], 'frames': []})
            assert hud.visible, 'Standalone HUD must remain visible when Accessibility is not yet granted'
            dlg = Settings(hud)
            hud.settings_dialog = dlg
            dlg.present()
            app.processEvents()
            dlg.repaint()
            assert '辅助功能' in dlg.capture_title.text()
            assert not dlg.open_ax.isHidden()
            assert dlg.capture_help.height() >= dlg.capture_help.heightForWidth(dlg.capture_help.width())
            assert dlg.grab().save(str(screenshots_dir / '07-settings-macos-zh.png'))

            hud.set_language('en')
            app.processEvents()
            dlg.repaint()
            assert 'Accessibility' in dlg.capture_title.text()
            assert dlg.capture_help.height() >= dlg.capture_help.heightForWidth(dlg.capture_help.width())
            assert dlg.grab().save(str(screenshots_dir / '08-settings-macos-en.png'))
            dlg.close()
            hud.settings_dialog = None

            return {
                'qpa_platform': app.platformName(),
                'pyside6_version': PySide6.__version__,
                'alpha_total_tokens': total_a,
                'alpha_rate_tok_s': rate_a,
                'beta_total_tokens': total_b,
                'beta_rate_tok_s': rate_b,
                'screenshots': sorted(p.name for p in screenshots_dir.glob('*.png')),
            }
        finally:
            hud.close()


def verify_two_package_dmg_upgrade(dist_root: Path, arch: str) -> dict:
    manifest_name = f'astra-macos-{arch}.json'
    old_dmg = dist_root / f'{OLD}-{arch}' / f'{APP}-{OLD}-macos-{arch}.dmg'
    new_dir = dist_root / f'{NEW}-{arch}'
    new_dmg = new_dir / f'{APP}-{NEW}-macos-{arch}.dmg'
    new_manifest = new_dir / manifest_name
    for f in (old_dmg, new_dmg, new_manifest):
        if not f.is_file():
            raise FileNotFoundError(f'Missing built macOS test artifact: {f}')

    with new_dmg.open('rb') as stream:
        dmg_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
    dmg_size = new_dmg.stat().st_size

    class LoopbackChannel(BaseHTTPRequestHandler):
        mode = 'bad_signature'
        downloads = 0

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == f'/releases/download/macos-latest/{manifest_name}':
                data = json.loads(new_manifest.read_text(encoding='utf-8'))
                if self.mode == 'bad_signature':
                    data['release']['version'] = '0.2.0'
                body = json.dumps(data).encode('utf-8')
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            elif self.path == f'/releases/download/macos-v{NEW}/{new_dmg.name}':
                LoopbackChannel.downloads += 1
                if self.mode == 'offline':
                    self.send_error(503)
                    return
                self.send_response(200)
                self.end_headers()
                with new_dmg.open('rb') as handle:
                    if self.mode == 'bad_hash':
                        handle.read(1)
                        self.wfile.write(b'!')
                    shutil.copyfileobj(handle, self.wfile, length=1024 ** 2)
            else:
                self.send_error(404)

    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp)
        fake_home = sandbox / 'home'
        install_dir = sandbox / 'Applications'
        mnt = sandbox / 'mnt'
        fake_home.mkdir(parents=True)
        install_dir.mkdir(parents=True)
        mnt.mkdir(parents=True)

        app_support = fake_home / 'Library' / 'Application Support' / APP
        data_dir = app_support / 'data'
        data_dir.mkdir(parents=True)
        (data_dir / 'astra-auto.json').write_text('{"daily":false,"new_chat":false,"random":false}', encoding='utf-8')

        # 1. Install 0.0.9 from DMG just like dragging to Applications
        subprocess.run(['hdiutil', 'attach', str(old_dmg), '-nobrowse', '-readonly', '-mountpoint', str(mnt), '-quiet'], check=True)
        try:
            installed_app = install_dir / APP_BUNDLE_NAME
            subprocess.run(['ditto', str(mnt / APP_BUNDLE_NAME), str(installed_app)], check=True)
        finally:
            subprocess.run(['hdiutil', 'detach', str(mnt), '-force', '-quiet'], check=False)

        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(installed_app)], check=True)
        exe = installed_app / 'Contents' / 'MacOS' / 'AstraHUD'

        env = dict(os.environ, HOME=str(fake_home))
        server = ThreadingHTTPServer(('127.0.0.1', 49261), LoopbackChannel)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = None
        try:
            def wait_json(name: str, predicate, timeout=45.0):
                end = time.monotonic() + timeout
                last = None
                while time.monotonic() < end:
                    if proc is not None:
                        proc.poll()
                    try:
                        last = json.loads((app_support / name).read_text(encoding='utf-8'))
                        if predicate(last):
                            return last
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.2)
                err_log = app_support / 'startup-error.log'
                extra = f'\nstartup-error.log:\n{err_log.read_text(encoding="utf-8")}' if err_log.is_file() else ''
                raise RuntimeError(f'Timeout waiting for {name}; last={last}{extra}')

            def click(action: str):
                tmp_click = app_support / 'click.tmp'
                tmp_click.write_text(action, encoding='utf-8')
                tmp_click.replace(app_support / 'click.txt')

            # 2. Launch 0.0.9 with bad signature on channel
            proc = subprocess.Popen([str(exe)], env=env)
            inst_old = wait_json('instance.json', lambda d: d.get('version') == OLD)
            st0 = wait_json(
                'state.json',
                lambda d: not d.get('working') and (
                    '签名' in d.get('status', '') or 'Invalid signature' in d.get('status', '')
                ),
            )
            assert st0['encoder'] and st0['dubias'] and st0['qt_only'] and st0['offline_rates']
            assert LoopbackChannel.downloads == 0

            # 3. Verify single-instance guard on duplicate launch
            dup = subprocess.run([str(exe)], env=env, timeout=15)
            assert dup.returncode == 0
            inst_after_dup = json.loads((app_support / 'instance.json').read_text(encoding='utf-8'))
            assert inst_after_dup['pid'] == inst_old['pid'], 'Duplicate launch must reuse existing instance'

            # 4. Change theme in 0.0.9 so upgrade preservation is verified
            initial_theme = st0['theme']
            click('theme')
            st_theme = wait_json('state.json', lambda d: d.get('theme') != initial_theme)
            chosen_theme = st_theme['theme']

            # 5. Valid manifest -> discover v0.1.0, then verify offline & SHA-256 mismatch fail closed
            LoopbackChannel.mode = 'offline'
            click('refresh')
            wait_json('state.json', lambda d: not d.get('working') and d.get('installer') is True
                      and (d.get('available') or {}).get('version') == NEW)
            click('install')
            wait_json(
                'state.json',
                lambda d: not d.get('working') and (
                    '下载失败' in d.get('status', '') or 'Download failed' in d.get('status', '')
                ),
            )

            LoopbackChannel.mode = 'bad_hash'
            click('install')
            wait_json('state.json', lambda d: not d.get('working') and 'SHA-256' in d.get('status', ''))
            assert proc.poll() is None, '0.0.9 must remain alive when download/hash fails'

            # 6. Perform real one-click in-app DMG upgrade 0.0.9 -> 0.1.0
            LoopbackChannel.mode = 'ok'
            click('install')
            inst_new = wait_json('instance.json', lambda d: d.get('version') == NEW and d.get('pid') != inst_old['pid'], timeout=60.0)
            st_new = wait_json(
                'state.json',
                lambda d: d.get('theme') == chosen_theme and not d.get('working') and (
                    '最新' in d.get('status', '') or 'Up to date' in d.get('status', '')
                ),
                timeout=45.0,
            )
            assert st_new['encoder'] and st_new['dubias'] and st_new['qt_only']
            ini_path = app_support / 'install-state.ini'
            ini_text = ini_path.read_text(encoding='utf-8') if ini_path.is_file() else ''
            assert 'PendingProbe=update' not in ini_text, 'PendingProbe must be consumed once on startup'

            # 7. Clean shutdown of upgraded 0.1.0 app
            shut = subprocess.run([str(exe), '--shutdown'], env=env, timeout=15)
            assert shut.returncode == 0
            return {
                'old_version': OLD,
                'new_version': inst_new['version'],
                'single_instance_reused_pid': inst_old['pid'],
                'upgraded_pid': inst_new['pid'],
                'preserved_theme': st_new['theme'],
                'pending_probe_cleared': True,
                'bad_signature_blocked': True,
                'offline_blocked': True,
                'sha256_mismatch_blocked': True,
                'dmg_file': new_dmg.name,
                'dmg_size_bytes': dmg_size,
                'dmg_size_mb': round(dmg_size / (1024 * 1024), 2),
                'dmg_sha256': dmg_sha256,
            }
        finally:
            server.shutdown()
            subprocess.run([str(exe), '--shutdown'], env=env, timeout=10, check=False)
            if proc and proc.poll() is None:
                proc.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts-dir', type=Path, required=True)
    parser.add_argument('--dist-root', type=Path, default=HERE / 'dist' / 'test-macos')
    parser.add_argument('--capture-bin', type=Path, required=True)
    parser.add_argument('--arch', default='arm64')
    args = parser.parse_args()

    out = args.artifacts_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)

    env_info = {
        'machine': platform.machine(),
        'cpu_brand': cmd_out(['sysctl', '-n', 'machdep.cpu.brand_string']),
        'macos_product_version': cmd_out(['sw_vers', '-productVersion']),
        'macos_build_version': cmd_out(['sw_vers', '-buildVersion']),
        'python_version': platform.python_version(),
        'node_version': cmd_out([str(ROOT / 'dubias' / 'node'), '--version']),
    }
    print('1/3 Verifying native Swift collector against macOS WindowServer...', flush=True)
    collector_report = verify_native_collector(args.capture_bin)
    print('Collector OK:', collector_report, flush=True)

    print('2/3 Verifying Cocoa Qt HUD, A->B->A switching, 4 views & capturing screenshots...', flush=True)
    ui_report = verify_cocoa_hud_and_screenshots(out / 'screenshots')
    print('Cocoa UI OK:', ui_report, flush=True)

    print('3/3 Verifying packaged .dmg single-instance, signature/SHA-256 guards & 0.0.9->0.1.0 live upgrade...', flush=True)
    upgrade_report = verify_two_package_dmg_upgrade(args.dist_root.resolve(), args.arch)
    print('DMG Upgrade OK:', upgrade_report, flush=True)

    summary = {
        'environment': env_info,
        'native_collector': collector_report,
        'cocoa_hud_verification': ui_report,
        'dmg_loopback_upgrade': upgrade_report,
    }
    (out / 'macos-cloud-report.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')

    md = [
        '# Astra Take Me Away · macOS 0.1.0 Apple Silicon 云端实测报告',
        '',
        f"- **芯片与架构**：`{env_info['cpu_brand']}` (`{env_info['machine']}`)",
        f"- **系统版本**：macOS `{env_info['macos_product_version']}` (`{env_info['macos_build_version']}`)",
        f"- **运行时**：Python `{env_info['python_version']}` · PySide6 `{ui_report['pyside6_version']}` (`QPA={ui_report['qpa_platform']}`) · Node `{env_info['node_version']}`",
        f"- **安装包产物**：`{upgrade_report['dmg_file']}`（`{upgrade_report['dmg_size_mb']} MB` / `{upgrade_report['dmg_size_bytes']}` bytes）",
        f"- **SHA-256**：`{upgrade_report['dmg_sha256']}`",
        '',
        '## 验证通过项',
        f"1. **原生采集器进程握手**：`AstraCaptureMac` 实连 WindowServer 输出合法帧并随 stdin 关闭正常退出（退出码 `{collector_report['exit_code']}`，未授权诊断 `{collector_report['failures']}`）。",
        f"2. **独立面板与 A→B→A 防串会话**：Cocoa 原生渲染正常，Alpha（`{ui_report['alpha_total_tokens']}` tokens）↔ Beta（`{ui_report['beta_total_tokens']}` tokens）切换无交叉覆盖，已导出 `{len(ui_report['screenshots'])}` 张真机截图。",
        f"3. **双包 DMG 安装、单实例与事务升级（`{OLD} → {NEW}`）**：`codesign --verify --deep --strict` 通过；重复启动复用实例 PID `{upgrade_report['single_instance_reused_pid']}`；错误签名、断网下载、SHA-256 篡改全部拦截且原实例存活；一键升级成功切换至 `v{upgrade_report['new_version']}`（PID `{upgrade_report['upgraded_pid']}`）并保留原主题 `{upgrade_report['preserved_theme']}`。",
    ]
    (out / 'macos-cloud-report.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    shutil.copy2(
        args.dist_root.resolve() / f'{NEW}-{args.arch}' / f'astra-macos-{args.arch}.json',
        out / f'astra-macos-{args.arch}.json',
    )
    print('ALL MACOS CLOUD VERIFICATIONS PASSED.', flush=True)


if __name__ == '__main__':
    main()
