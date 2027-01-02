from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from accounts import AccountBoundary,display_windows,read_local_limits,snapshot
from hud_model import build_hud_snapshot
from meter import read_official

RAW=dict(limit_id='codex',primary=dict(used_percent=20,window_minutes=300,resets_at=10000),secondary=dict(used_percent=30,window_minutes=10080,resets_at=20000))
class AccountTests(unittest.TestCase):
    def test_identity_transport_retries_only_before_read_and_cleans_owned_logs(self):
        import os
        import subprocess
        from unittest.mock import MagicMock
        from accounts import account_key, auth_signature, read_account_key
        account = dict(account=dict(type='chatgpt'), userId='user',
                       workspaceRouting=dict(chatgptAccountId='workspace'))
        init = b'{"id":1,"result":{}}\n'
        reply = json.dumps(dict(id=2, result=account)).encode()
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            marker = home/'auth.json'
            marker.touch()
            for case in ('ok', 'legacy', 'ended', 'login_changed', 'invalid', 'expired'):
                children = []
                logs = []
                def start(command, **kwargs):
                    child = MagicMock()
                    child.__enter__.return_value = child
                    children.append(child)
                    self.assertEqual(kwargs['creationflags'], subprocess.DETACHED_PROCESS)
                    self.assertEqual(kwargs['env']['TOKIO_WORKER_THREADS'], '1')
                    self.assertEqual(kwargs['env']['CODEX_HOME'], str(home))
                    if len(children) == 1:
                        self.assertEqual(command[4], '--log-dir')
                        logs.append(Path(command[5]))
                        self.assertTrue(logs[-1].is_dir())
                    else:
                        self.assertEqual(command, ['codex.exe','app-server','--listen','stdio://'])
                    def lines():
                        if len(children) == 1 and case in ('legacy', 'expired'):
                            if case == 'expired':
                                clock.return_value += 12
                            return
                        yield init
                        yield init
                        if case == 'ended':
                            return
                        if case == 'login_changed':
                            marker.write_text('different')
                        yield b'{"id":2,"result":{}}' if case == 'invalid' else reply
                    child.stdout = lines()
                    return child
                with self.subTest(case=case), patch('accounts.desktop_codex', return_value='codex.exe'), \
                        patch('accounts.subprocess.Popen', side_effect=start), patch('accounts.threading.Timer'), \
                        patch.dict(os.environ, TOKIO_WORKER_THREADS='12'), \
                        patch('accounts.time.monotonic', return_value=100) as clock:
                    result = read_account_key(home, auth_signature(home))
                    self.assertEqual(result, account_key(account) if case in ('ok','legacy') else None)
                    self.assertEqual(len(children), 2 if case == 'legacy' else 1)
                    reads = [json.loads(call.args[0]) for p in children for call in p.stdin.write.call_args_list
                             if json.loads(call.args[0])['method'] == 'account/read']
                    self.assertEqual([r['params'] for r in reads], [] if case == 'expired' else [dict(refreshToken=False)])
                    self.assertEqual(os.environ['TOKIO_WORKER_THREADS'], '12')
                    self.assertFalse(logs[0].exists())

    def test_quota_scan_includes_a_resumed_chat_in_an_old_directory(self):
        from accounts import recent_limit_events
        import os
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for year in ('2025', '2026'):
                (home / 'sessions' / year).mkdir(parents=True)
            for index in range(30):
                path = home / 'sessions' / '2026' / f'{index}.jsonl'
                path.touch()
                os.utime(path, (100, 100))
            resumed = home / 'sessions' / '2025' / 'chat.jsonl'
            event = dict(type='event_msg', timestamp='2026-12-24T11:00:00Z',
                         payload=dict(type='token_count', rate_limits=RAW))
            resumed.write_text(json.dumps(event) + '\n')
            self.assertEqual([limits for limits, _ in recent_limit_events(home)], [RAW])

    def test_quota_tail_cache_tracks_append_and_removal(self):
        from accounts import recent_limit_events
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            path = home/'sessions'/'test.jsonl'
            path.parent.mkdir()
            event = dict(type='event_msg', timestamp='2026-12-24T11:00:00Z',
                         payload=dict(type='token_count', rate_limits=RAW))
            path.write_text(json.dumps(event)+'\n')
            cache = {}
            first = list(recent_limit_events(home, cache=cache))
            self.assertEqual(len(first), 1)
            with patch.object(Path, 'open', side_effect=AssertionError('reopened unchanged tail')):
                self.assertEqual(list(recent_limit_events(home, cache=cache)), first)
            with path.open('a') as stream:
                stream.write(json.dumps(event)+'\n')
            self.assertEqual(list(recent_limit_events(home, cache=cache)), first*2)
            path.unlink()
            self.assertEqual(list(recent_limit_events(home, cache=cache)), [])
            self.assertFalse(cache)

    def test_plus_windows_update_independently_and_expired_readings_stay_expired(self):
        from accounts import QuotaReadings
        readings = QuotaReadings()
        now = 10005
        readings.observe(dict(RAW, plan_type='plus'), 9999, 0, now)
        self.assertTrue(readings.display(now)[0][0]['pending'])
        readings.observe(dict(plan_type='plus', primary=dict(RAW['secondary'],used_percent=15)), 10004, 0, now)
        readings.observe(dict(plan_type='plus', secondary=dict(RAW['primary'],used_percent=2,resets_at=28000)), 10002, 0, now)
        rows, stamp = readings.display(now)
        self.assertEqual([row['remaining_percent'] for row in rows], [98,85])
        self.assertEqual(stamp, 10004)
        self.assertEqual([row['observed_at'] for row in rows], [10002,10004])
        readings.observe(dict(RAW,plan_type='plus'),10005,0,now)
        self.assertEqual(readings.display(now)[0][0]['remaining_percent'], 98)
        readings.observe(dict(RAW,plan_type='plus'),9999,0,now)
        self.assertEqual(readings.display(now)[0][0]['remaining_percent'], 98)
        readings.observe(dict(plan_type='pro',primary=RAW['secondary']),10005,0,now)
        self.assertEqual([row['window_minutes'] for row in readings.display(now)[0]], [10080])

    def test_recovery_respects_login_bucket_and_snapshot_dates(self):
        from accounts import QuotaReadings
        readings = QuotaReadings()
        weekly = dict(plan_type='plus', secondary=RAW['secondary'])
        readings.observe(weekly, 10001, 10000, 10003)
        for at, bucket in [(9999,'codex'),(20000,'codex'),(10002,'other')]:
            readings.observe(dict(plan_type='plus',limit_id=bucket,
                                  primary=dict(RAW['primary'],resets_at=28000)), at, 10000, 10003)
        rows, stamp = readings.display(10003)
        self.assertTrue(rows[0]['pending'])
        self.assertIsNone(rows[0]['remaining_percent'])
        self.assertEqual(stamp, 10001)

    def test_plus_clock_order_follows_period_not_primary(self):
        raw = dict(planType='Plus', primary=RAW['secondary'], secondary=RAW['primary'])
        bucket = snapshot(raw, 9000, 0, 9100)['limits'][0]
        rows = display_windows(bucket)
        quotas = build_hud_snapshot(windows=rows, now_wall=9100)['quotas']
        self.assertEqual([q['label'] for q in quotas], ['5 小时额度', '7 天额度'])
        self.assertEqual([q['remaining_percent'] for q in quotas], [80, 70])
        self.assertEqual([q['clock_text'] for q in quotas], ['15m0s', '3h1m'])
        self.assertEqual(quotas[0]['time_left_percent'], 5)
        self.assertAlmostEqual(quotas[1]['time_left_percent'], 10900/604800*100)

    def test_plus_partial_snapshot_only_valid_quota_affects_alerts(self):
        raw = dict(RAW, plan_type='plus')
        bucket = snapshot(raw, 9999, 0, 10001, allow_last_observation=True)['limits'][0]
        snap = build_hud_snapshot(windows=display_windows(bucket), now_wall=10001)
        missing, weekly = snap['quotas']
        self.assertEqual(len(bucket['windows']), 1)
        self.assertEqual((missing['reset_text'], missing['clock_text'], missing['remaining_text']), ('等新快照','—','未知'))
        self.assertIsNone(missing['time_left_percent'])
        self.assertEqual(snap['lowest_quota'], weekly)
        self.assertEqual(weekly['remaining_percent'], 70)
        short = dict(plan_type='plus', primary=RAW['primary'])
        rows = display_windows(snapshot(short, 9000, 0, 9100)['limits'][0])
        self.assertEqual([w['remaining_percent'] for w in rows], [80, None])
        self.assertEqual(display_windows(None), [])

    def test_pro_and_other_buckets_do_not_gain_an_extra_clock(self):
        for plan, limit in [('pro','codex'), ('plus','other'), (None,'codex')]:
            raw = dict(plan_type=plan, limit_id=limit, primary=RAW['secondary'])
            bucket = snapshot(raw, 9000, 0, 9100)['limits'][0]
            self.assertEqual([w['window_minutes'] for w in display_windows(bucket)], [10080])

    def test_detail_panel_can_show_a_dated_reading_only_for_unexpired_windows_of_this_login(self):
        recent = snapshot(RAW, 9999, 0, 10001, allow_last_observation=True)
        self.assertEqual([w['window_minutes'] for w in recent['limits'][0]['windows']], [10080])
        older = snapshot(RAW, 9999, 0, 11000, allow_last_observation=True)
        self.assertEqual(older['observed_at'], recent['observed_at'])
        self.assertIsNone(snapshot(RAW, 9999, 0, 20000, allow_last_observation=True))
        self.assertIsNone(snapshot(RAW, 9999, 10000, 11000, allow_last_observation=True))
        undated = dict(primary=dict(used_percent=20, window_minutes=300))
        self.assertIsNone(snapshot(undated, 1000, 0, 2000, allow_last_observation=True))
    def test_credential_change_invalidation_without_reading_auth_contents(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'auth.json';p.write_text('fake A');b=AccountBoundary(d)
            with patch.object(Path,'open',side_effect=AssertionError('credentials must never be opened')):
                self.assertFalse(b.poll(100))
            p.write_text('fake account B longer')
            with patch.object(Path,'open',side_effect=AssertionError('credentials must never be opened')):
                self.assertTrue(b.poll(200));self.assertEqual(b.generation,1)
            self.assertIsNone(snapshot(RAW,100,b.not_before,300))
    def test_signed_out_and_stale_reset_unknown_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            b=AccountBoundary(d);self.assertIsNone(snapshot(RAW,100,b.not_before,200))
        self.assertIsNone(snapshot(RAW,100,0,800))
        self.assertIsNone(snapshot(RAW,9999,0,10001))
        self.assertIsNone(snapshot(RAW,200,300,400))
    def test_valid_snapshot_is_labeled_and_subsets_unchanged(self):
        r=snapshot(RAW,100,50,200)
        self.assertFalse(r['live']);self.assertEqual(r['limits'][0]['windows'][0]['remaining_percent'],80)
        self.assertIsNone(r['usage'])
    def test_rate_limit_percent_invalid_not_clamped(self):
        raw=dict(primary=dict(used_percent=120,window_minutes=300))
        self.assertIsNone(snapshot(raw,100,0,101))
    def test_offline_account_tool_never_spawns_server_or_binds_socket(self):
        import os,time
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);(home/'auth.json').write_text('fake');now=time.time()
            os.utime(home/'auth.json',(now-100,now-100))
            folder=home/'sessions';folder.mkdir()
            raw=dict(primary=dict(used_percent=45,window_minutes=300,resets_at=now+1000))
            event=dict(type='event_msg',timestamp=datetime.fromtimestamp(now-10,timezone.utc).isoformat(),payload=dict(type='token_count',rate_limits=raw))
            (folder/'a.jsonl').write_text(json.dumps(event)+'\n',encoding='utf-8')
            with patch('subprocess.Popen',side_effect=AssertionError('no subprocess')),patch('socket.socket',side_effect=AssertionError('no sockets')):
                r=read_official(home)
            self.assertFalse(r['live']);self.assertEqual(r['limits'][0]['windows'][0]['remaining_percent'],55)
            os.utime(home/'auth.json',(now+1,now+1))
            self.assertIsNone(read_local_limits(home,now+2)['limits'])

if __name__=='__main__':unittest.main()
