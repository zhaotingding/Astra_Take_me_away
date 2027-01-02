"""自动抽检只使用模拟会话和模拟请求，不触发真实 CLI。"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auto_probe import AutoProbe, DesktopTurns, Probe, Turn
from astra_watch import TARGET
from dubias_local import ProbeError, RejectedSample


class AutoProbeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        (self.home / 'sessions').mkdir()
        (self.home / 'auth.json').touch()
        self.db = sqlite3.connect(self.home / 'state_5.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute("""create table threads(
            id, rollout_path, created_at, updated_at, originator, thread_source, archived,
            agent_role, attached_thread_parent_id)""")
        mock = patch('auto_probe.Detection')
        self.detect = mock.start()
        self.addCleanup(mock.stop)
        self.auto = self.make_probe()
        self.now = int(time.time()) - 3

    def make_probe(self, *, demo=False, verify_account=False):
        probe = AutoProbe(self.home, self.home, demo=demo, verify_account=verify_account)
        # 清理按逆序运行。等扫描线程释放 SQLite 句柄后，Windows 才能删除临时目录。
        self.addCleanup(probe.pool.shutdown, wait=True)
        self.addCleanup(probe.close)
        return probe

    def identify(self, auto, user='user', workspace='workspace'):
        from accounts import account_key
        key = account_key(dict(account=dict(type='chatgpt'), userId=user,
                               workspaceRouting=dict(chatgptAccountId=workspace)))
        with patch('auto_probe.read_account_key', return_value=key):
            auto.check_identity()
            auto.identity_check.result(timeout=3)
            auto.check_identity()

    def test_verified_refresh_keeps_guard_and_explicit_auto_choices(self):
        self.auto.configure(True,False,37,daily=True)
        self.auto.configure_guard({300:'hello',10080:'probe'},[],interval=120)
        self.auto.guard.due[300]=time.time()-5
        self.auto.guard.handled[10080]=time.time()-10
        self.auto.guard.save()
        a=self.make_probe(verify_account=True)
        self.assertFalse(a.enabled or a.guard.enabled)
        self.identify(a)
        self.assertTrue(a.enabled and a.guard.enabled)
        old = (a.path.read_bytes(),a.guard.path.read_bytes())
        (self.home/'auth.json').write_text('refreshed')
        a.reset_login()
        self.assertFalse(a.enabled or a.guard.enabled)
        self.assertEqual(old,(a.path.read_bytes(),a.guard.path.read_bytes()))
        self.identify(a)
        self.assertEqual((a.new,a.random,a.percent,a.daily),(True,False,37,True))
        self.assertEqual(a.guard.modes,{300:'hello',10080:'probe'})
        self.assertEqual(a.guard.interval,120)
        self.assertFalse(a.guard.due or a.guard.pending or a.queue)
        self.assertIn(10080,a.guard.handled)
        self.detect.assert_not_called()

    def test_workspace_and_user_changes_do_not_inherit_or_erase_settings(self):
        self.auto.configure(False,False)
        self.auto.configure_guard({300:'hello',10080:'hello'},[],interval=15)
        a=self.make_probe(verify_account=True)
        self.identify(a)
        path,guard=a.path,a.guard.path
        old=path.read_bytes(),guard.read_bytes()
        for i,(user,space) in enumerate([('user','other'),('other','workspace')]):
            (self.home/'auth.json').write_text('new'+str(i))
            a.reset_login()
            self.identify(a,user,space)
            self.assertFalse(a.guard.enabled or a.enabled)
            a.configure(False,True,12)
            a.configure_guard({300:'off',10080:'probe'},[])
            self.assertEqual((path.read_bytes(),guard.read_bytes()),old)
        (self.home/'auth.json').write_text('back')
        restored=self.make_probe(verify_account=True)
        self.identify(restored)
        self.assertFalse(restored.enabled)
        self.assertEqual(restored.guard.modes,{300:'hello',10080:'hello'})
        self.assertEqual(restored.guard.interval,15)
        self.detect.assert_not_called()

    def test_unknown_or_late_identity_cannot_enable_or_overwrite_tasks(self):
        self.auto.configure_guard({300:'off',10080:'hello'},[])
        a=self.make_probe(verify_account=True)
        before=a.path.read_bytes(),a.guard.path.read_bytes()
        self.identify(a,workspace=None)
        a.configure(True,True)
        self.assertFalse(a.configure_guard({300:'off',10080:'off'},[]))
        with patch('auto_probe.read_account_key') as lookup:
            a.check_identity()
            lookup.assert_not_called()
        self.assertTrue(a.identity_pending)
        a.identity_retry=0
        with patch('auto_probe.read_account_key',return_value='a'*64):
            a.check_identity()
            a.identity_check.result(timeout=2)
            (self.home/'auth.json').write_text('other')
            a.check_identity()
        self.assertTrue(a.identity_pending)
        self.assertFalse(a.guard.enabled or a.enabled)
        self.assertEqual(before,(a.path.read_bytes(),a.guard.path.read_bytes()))
        self.detect.assert_not_called()

    def test_unverified_legacy_file_does_not_attach_to_new_login(self):
        self.auto.configure_guard({300:'hello',10080:'hello'},[])
        (self.home/'auth.json').write_text('changed before upgrade')
        a=self.make_probe(verify_account=True)
        self.identify(a)
        self.assertFalse(a.guard.enabled or a.enabled)
        self.assertEqual(json.loads(self.auto.guard.path.read_bytes())['modes']['300'],'hello')

    def create(self, origin='Codex Desktop', source='user', age=1):
        thread = str(uuid4())
        path = self.home / 'sessions' / f'rollout-{thread}.jsonl'
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=thread))) + '\n')
        self.db.execute('insert into threads values(?,?,?,?,?,?,0,null,null)',
                        (thread, str(path), self.now-age, self.now, origin, source))
        self.db.commit()
        return thread, path

    def append(self, path, trigger='composer', age=0, turn=None, effort='high'):
        ident = turn or str(uuid4())
        record = dict(type='event_msg',
                      timestamp=datetime.fromtimestamp(self.now-age, timezone.utc).isoformat(),
                      payload=dict(type='task_started', turn_id=ident,
                                   turn_attribution=dict(turn_trigger=trigger, parent_turn_id=None)))
        with path.open('a') as stream:
            stream.write(json.dumps(record) + '\n')
            if effort:
                stream.write(json.dumps(dict(type='turn_context', payload=dict(turn_id=ident, effort=effort, model=TARGET))) + '\n')
        return ident

    def schedule(self, short='hello', week='off', delay=10):
        self.auto.configure(False, False)
        self.at = int(time.time()) + delay
        rows = [dict(window_minutes=p, resets_at=self.at) for p in (300,10080)]
        self.assertTrue(self.auto.configure_guard({300:short, 10080:week}, rows))
        self.rows = rows

    def fire(self, login=True):
        with patch('auto_probe.guard_subscription', return_value=login):
            self.auto.tick()
            self.auto.guard_check.result(timeout=2)
            self.auto.tick(thread='chat', watch=dict(turn='turn',probe_effort='high',provider='openai', probe_model=TARGET))

    def test_proxy_follows_current_login_and_does_not_change_other_options(self):
        auto = self.auto
        auto.configure(False, True, 100)
        proxy = 'http://127.0.0.1:7897'
        self.assertTrue(auto.set_options('', True, effort='high', proxy=proxy))
        saved = self.make_probe()
        self.assertEqual((saved.proxy, saved.effort_mode, saved.percent), (proxy, 'high', 100))
        saved.consider([Turn('chat', 'turn', time.time()+1, False, 'high', 'openai', TARGET)])
        saved.tick()
        self.assertEqual(self.detect.call_args.kwargs['proxy'], proxy)
        saved.cancel()
        with patch('auto_probe.write_json_atomic', side_effect=PermissionError):
            self.assertFalse(saved.set_options('', True, proxy='system'))
        self.assertEqual(saved.proxy, proxy)
        (self.home/'auth.json').write_text('other')
        saved.reset_login()
        self.assertEqual(saved.proxy, 'codex')
        self.assertNotIn('proxy', saved.connection)

    def test_model_follows_each_turn_before_queueing_and_updates_are_account_bound(self):
        auto = self.auto
        auto.configure(True, True, 100)
        reader = auto.source = DesktopTurns(self.home, self.now - 10)
        thread, path = self.create()
        first = self.append(path, effort=None)
        with path.open('a') as stream:
            context = dict(turn_id=first, collaboration_mode=dict(settings=dict(model='Vendor/Test-1', reasoning_effort='high')))
            stream.write(json.dumps(dict(type='turn_context', payload=context)) + '\n')
        auto.consider(reader.scan())
        self.assertTrue(auto.set_options('other-2', False))
        self.append(path)
        auto.consider(reader.scan())
        self.assertEqual([p.target for p in auto.queue], ['Vendor/Test-1', 'other-2'])
        auto.tick()
        self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target='Vendor/Test-1')
        auto.cancel()
        auto.tick()
        self.assertEqual(self.detect.call_args.kwargs['target'], 'other-2')
        auto.cancel()
        self.assertFalse(auto.set_options('--unsafe', True))
        self.assertFalse(auto.set_options('https://example.org', True))
        saved = self.make_probe()
        self.assertEqual((saved.override, saved.review_enabled), ('other-2', False))
        self.assertTrue(saved.set_options('', True))
        saved.consider([Turn(thread, 'missing', time.time()+1, True, 'high')])
        self.assertFalse(saved.queue)
        self.assertIn('模型 ID', saved.history[0].detail)
        self.assertTrue(saved.set_options('custom', True))
        (self.home/'auth.json').write_text('changed')
        saved.reset_login()
        self.assertEqual(saved.override, '')
        self.assertFalse(saved.enabled)

    def test_only_questionable_or_mismatched_triples_trigger_one_new_original_set(self):
        from auto_probe import REVIEW
        from dubias_local import target_stats
        auto = self.auto
        auto.configure(False, True, 100)
        task = self.detect.return_value
        task.proc.poll.return_value = 0
        task.used_compat = False
        slot = dict(text='1 2 3 '*100, expected_count=300, raw='', issue='')
        with patch('auto_probe.ModelBankRun') as bank:
            web = bank.return_value
            web.step.return_value = True
            web.started, web.used_compat = True, False
            web.bank_reply = dict(set='123-456-789', answers=['4 5 6 '*100]*3)
            for i, (top, score, bank_top, final) in enumerate([
                    ('beta', .97, None, 'match'), ('beta', .724, 'beta', 'match'),
                    ('gamma', .98, 'beta', 'uncertain'), ('gamma', .98, 'gamma', 'mismatch')]):
                task.read.return_value = dict(used=3, ranked=[(top,score),('next',1-score)],samples=[slot]*3)
                auto.consider([Turn('chat', str(i), time.time()+1, False, 'high', 'custom', 'beta')])
                auto.tick()
                auto.tick()
                first = auto.history[0]
                if bank_top:
                    bank.assert_called_once_with(effort='medium', home=self.home, provider='custom', target='beta')
                    other = 'gamma' if bank_top == 'beta' else 'beta'
                    web.read.return_value = dict(used=3, ranked=[(bank_top, .8), (other, .2)],
                        target_stats=target_stats('beta', [(bank_top,80), (other,20)], 89))
                    web.bank_score = dict(model=bank_top, percent=99.1, uncertain=False,
                        target_stats=target_stats('beta', [(bank_top,99.1), (other,.9)], 83))
                    auto.tick()
                    self.assertEqual(auto.history[0].reason, REVIEW)
                    self.assertEqual(auto.history[0].review_of,first.finished_at)
                    self.assertEqual(auto.history[1].samples[0]['text'], slot['text'])
                    self.assertEqual(auto.history[0].bank_reply,web.bank_reply)
                    bank.reset_mock()
                else:
                    bank.assert_not_called()
                self.assertEqual(auto.latest('chat','beta','custom').signal,final)
                self.assertIsNone(auto.latest('chat','other','custom'))
                self.assertIsNone(auto.running)
                self.assertFalse(auto.queue)
            saved = self.make_probe()
            self.assertEqual(saved.history[0].signal, 'mismatch')
            self.assertEqual(saved.history[0].bank_score, web.bank_score)
            self.assertEqual(saved.history[0].review_of, saved.history[1].finished_at)
            self.assertFalse(saved.queue)
            self.assertEqual(self.detect.call_count,4)

    def test_bank_disagreement_coverage_grade_and_status(self):
        from auto_probe import REVIEW
        from dubias_local import target_stats
        t = Turn('chat','t',1,False,'low','openai','sol')
        p = Probe(t, REVIEW, attempts=1, target='sol', initial_signal='uncertain', review_of=1)
        for dubias, web, initial, lamp in [
                ('sol','astra','uncertain','uncertain'), ('astra','sol','uncertain','uncertain'),
                ('sol','sol','mismatch','uncertain'), ('sol','sol','uncertain','match'),
                ('astra','astra','uncertain','likely_mismatch'), ('astra','astra','mismatch','mismatch')]:
            p.initial_signal = initial
            local = [(dubias,.99),('astra' if dubias == 'sol' else 'sol',.01)]
            p.ranked(dict(used=3, ranked=local, target_stats=target_stats('sol',[(m,x*100) for m,x in local],89)))
            p.bank_score = dict(model=web, percent=98.6, uncertain=False,
                target_stats=target_stats('sol',[(web,98.6),('sol' if web == 'astra' else 'astra',1.4)],83))
            self.assertEqual(p.lamp,lamp)
            data = p.snapshot()
            self.assertEqual(data['dubias']['confidence'],.99)
            self.assertAlmostEqual(data['modelbank']['confidence'],.986)
            if lamp == 'uncertain':
                self.assertIsNone(data['confidence'])
                self.assertIn('冲突',p.explanation)
            else:
                self.assertAlmostEqual(data['confidence'],.986)
                self.assertEqual(data['source'],'modelbank')
        for total in (1, 83, None):
            p.bank_score['target_stats'] = target_stats('sol',[('astra',98.6)],total)
            self.assertEqual(p.signal, 'uncertain')
            self.assertIn('收录',p.explanation)
        del p.bank_score['target_stats']
        self.assertEqual(p.signal, 'uncertain')
        p.reason = 'ModelBank 原题'
        p.bank_score['model'] = 'sol'
        self.assertEqual(p.signal,'uncertain')

    def test_case_and_duplicate_timestamps_do_not_change_history(self):
        from dubias_local import target_stats
        t = Turn('chat','t',1,False,'low')
        a = Probe(t, '手动三次', attempts=1, target='missing', finished_at=self.now)
        a.ranked(dict(used=3, ranked=[('sol', .99)], covered=False))
        b = Probe(t, '手动三次', attempts=1, target='Sol', finished_at=self.now)
        b.ranked(dict(used=3, ranked=[('sol', .99)], target_stats=target_stats('Sol',[('sol',99)],89)))
        self.auto.record(a)
        self.auto.record(b)
        self.assertGreater(b.finished_at,a.finished_at)
        saved = self.make_probe()
        self.assertEqual(saved.latest('chat','sol','openai').signal, 'match')
        self.assertEqual(saved.latest('chat','missing','').signal, 'uncertain')
        self.assertIsNone(saved.latest('chat','sol','custom'))
        self.assertEqual(saved.latest('chat','sol').target, 'Sol')
        saved.record(Probe(t,'手动三次',status='模型不可用',target='Sol',attempts=1))
        self.assertIn(('openai','sol'), self.make_probe().paused_providers)
        key = 'gpt-6-astra/6.1-sol'
        self.assertTrue(target_stats(key,[(key,99)],89)['shared'])

    def test_review_failure_preserves_original_and_does_not_loop(self):
        auto = self.auto
        auto.configure(False, False)
        p = Probe(Turn('chat','t',time.time(), False, 'high'), '手动三次', manual=True, attempts=1)
        p.ranked(dict(used=3, ranked=[(TARGET,.724),('other',.276)]))
        with patch('auto_probe.ModelBankRun',side_effect=ProbeError('取题失败','浏览器不可用')) as web:
            auto.record(p, review=True)
            auto.tick()
            auto.tick()
            self.assertEqual(web.call_count,1)
            self.assertEqual(auto.history[0].status,'取题失败')
            self.assertIs(auto.latest('chat'),p)
            self.assertFalse(auto.queue)
            self.assertTrue(auto.set_options('',False))
            other = Probe(p.source, '手动三次', manual=True, attempts=1, target='unknown')
            other.ranked(dict(used=3,ranked=[(TARGET,.99)],covered=False))
            self.assertEqual(other.signal,'uncertain')
            auto.record(other, review=True)
            auto.tick()
            self.assertEqual(web.call_count,1)

    def test_cancel_review_preserves_first_result_without_replay_on_restart(self):
        from auto_probe import REVIEW
        initial = Probe(Turn('chat', 't', time.time(), False, 'high', 'custom', TARGET),
                        '手动三次', manual=True, attempts=1, target=TARGET)
        initial.ranked(dict(used=3, ranked=[('other', .99), (TARGET, .01)]))
        with patch('auto_probe.ModelBankRun') as bank:
            self.auto.record(initial, review=True)
            self.auto.tick()
            self.assertEqual(self.auto.running.reason, REVIEW)
            self.auto.cancel()
            bank.return_value.close.assert_called_once()
            self.assertEqual(self.auto.history[0].status, '已停止')
            self.assertIs(self.auto.latest('chat', TARGET, 'custom'), initial)
            restored = self.make_probe()
            restored.tick()
            self.assertEqual(restored.latest('chat', TARGET, 'custom').finished_at, initial.finished_at)
            self.assertFalse(restored.queue)
            self.assertIsNone(restored.running)
            bank.assert_called_once()
            self.detect.assert_not_called()

    def test_guard_hello_survives_restart_and_keeps_probe_history_clean(self):
        self.assertFalse(self.auto.guard.enabled)
        self.schedule()
        self.auto = self.make_probe()
        with patch('auto_probe.time.time',return_value=self.at+1):
            self.auto.tick(rows=self.rows)
            self.assertIsNone(self.auto.guard_check)
        with patch('auto_probe.time.time',return_value=self.at+2):
            self.auto.tick(manual_busy=True)
            self.assertIsNone(self.auto.guard_check)
            self.fire()
            self.assertTrue(self.auto.sending_hello)
            self.detect.assert_called_once_with(effort='low',provider='openai',home=self.home,guard_action='hello', target=TARGET)
            self.detect.return_value.proc.poll.return_value = 0
            self.detect.return_value.private_profile = None
            self.auto.tick()
            self.assertFalse(self.auto.history)
            self.assertIn('HELLO 已完成', self.auto.guard.message)
            restarted = self.make_probe()
            restarted.tick(rows=self.rows)
            self.assertIsNone(restarted.guard_check)
            self.assertFalse(restarted.guard.due)
            self.detect.assert_called_once()

    def test_guard_coalesces_both_periods_and_refreshes_next_reset(self):
        self.schedule(week='probe')
        with patch('auto_probe.time.time',return_value=self.at+3):
            self.fire()
            task = self.detect.return_value
            task.proc.poll.return_value = 0
            task.private_profile = None
            task.used_compat = False
            task.read.return_value = dict(used=3, ranked=[(TARGET,.98),('other',.02)])
            self.auto.tick()
            self.detect.assert_called_once_with(effort='medium',provider='openai',home=self.home,guard_action='probe', target=TARGET)
            self.assertEqual(self.auto.latest('chat').used,3)
            self.assertIn('额度守护',self.auto.latest('chat').reason)
            self.assertFalse(self.auto.guard.due)
            self.auto.tick(rows=[dict(window_minutes=300,resets_at=self.at+18000)])
            self.assertEqual(self.auto.guard.due,{300:self.at+18000})

    def test_guard_no_send_without_login_or_after_disable_and_expiry(self):
        self.schedule()
        with patch('auto_probe.time.time',return_value=self.at+3):
            self.fire(login=False)
            self.assertFalse(self.auto.guard.due)
            self.assertIn('登录异常', self.auto.guard.message)
        self.schedule(week='probe', delay=100)
        with patch('auto_probe.time.time',return_value=self.at+601):
            self.fire()
            self.assertFalse(self.auto.guard.due)
        self.schedule(delay=1000)
        self.auto.configure_guard({300:'off',10080:'off'},self.rows)
        self.assertFalse(self.auto.guard.due)
        self.schedule(delay=2000)
        (self.home/'auth.json').write_text('changed')
        self.auto.tick()
        self.assertFalse(self.auto.guard.enabled)
        self.detect.assert_not_called()

    def test_guard_no_retroactive_send_and_account_switch_clears_pending_check(self):
        self.schedule(delay=-120)
        self.assertFalse(self.auto.guard.due)
        self.schedule()
        with patch('auto_probe.time.time',return_value=self.at+2), patch('auto_probe.guard_subscription',return_value=True):
            self.auto.tick()
            self.auto.guard_check.result(timeout=2)
            (self.home/'auth.json').write_text('different login')
            self.auto.tick()
            self.assertIsNone(self.auto.guard_check)
            self.assertFalse(self.auto.guard.enabled)
            self.assertFalse(self.make_probe().guard.enabled)
            self.detect.assert_not_called()

    def test_unplanned_full_reset_immediate_once_despite_restart(self):
        self.schedule(delay=8000)
        guard = self.auto.guard
        old = dict(window_minutes=300, resets_at=self.at, remaining_percent=21, observed_at=self.now)
        guard.observe([old], self.now)
        self.assertFalse(guard.ready(self.now))
        now = self.now+30
        reset = dict(old, observed_at=now, remaining_percent=100, resets_at=now+18000)
        with patch('auto_probe.time.time', return_value=now), patch('auto_probe.guard_subscription', return_value=True):
            self.auto.tick(rows=[reset])
            self.auto.guard_check.result(timeout=2)
            self.auto.tick(rows=[reset])
            self.assertTrue(self.auto.sending_hello)
            self.assertEqual(guard.due, {300:now+18000})
            self.detect.assert_called_once()
            self.detect.return_value.proc.poll.return_value = 0
            self.detect.return_value.private_profile = None
            self.auto.tick(rows=[reset])
            restarted = self.make_probe()
            restarted.tick(rows=[reset])
            self.assertFalse(restarted.guard.ready(now))
            self.assertEqual(restarted.guard.due, {300:now+18000})
            self.assertFalse(restarted.guard_check)
            self.detect.assert_called_once()

    def test_partial_refill_only_with_new_cycle_and_ignore_stale_readings(self):
        self.schedule(short='off',week='probe',delay=50000)
        guard = self.auto.guard
        row = dict(window_minutes=10080, resets_at=self.at, remaining_percent=33, observed_at=self.now)
        guard.observe([row], self.now)
        for n, pct in enumerate((32,32,34,31),1):
            guard.observe([dict(row,observed_at=self.now+n,remaining_percent=pct,resets_at=self.at+n)],self.now+n)
        guard.observe([dict(row,observed_at=self.now+1,remaining_percent=100)],self.now+4)
        self.assertFalse(guard.ready(self.now+5))
        fresh = self.now+20
        guard.observe([dict(row,observed_at=fresh,remaining_percent=94,resets_at=fresh+604800)],fresh)
        restarted = self.make_probe().guard
        self.assertEqual(restarted.ready(fresh),(10080,))
        self.assertEqual(restarted.claim(fresh)[1],'probe')
        self.assertEqual(restarted.due,{10080:fresh+604800})
        self.assertIsNone(restarted.claim(fresh+5))

    def test_reset_read_before_timer_preserves_new_deadline_and_merges_other_period(self):
        self.schedule(week='probe')
        guard = self.auto.guard
        now = self.at+1
        new_rows = [dict(window_minutes=p, remaining_percent=100, resets_at=now+p*60, observed_at=now)
                    for p in (300,10080)]
        guard.observe(new_rows,now)
        self.assertEqual(guard.claim(now)[:2],([300,10080],'probe'))
        self.assertIsNone(guard.claim(now+5))
        self.assertEqual(guard.due,{300:now+18000,10080:now+604800})
        self.assertEqual(self.make_probe().guard.due,guard.due)

    def test_refill_without_shift_and_disable_while_waiting(self):
        self.schedule(delay=500)
        now = self.now
        guard = self.auto.guard
        row = dict(window_minutes=300, remaining_percent=70, resets_at=self.at, observed_at=now)
        guard.observe([row],now)
        guard.observe([dict(row,remaining_percent=100,observed_at=now+10)],now+10)
        self.assertEqual(guard.ready(now+10),(300,))
        self.auto.configure_guard({300:'off',10080:'off'},[row],interval=60)
        restarted = self.make_probe().guard
        self.assertEqual(restarted.interval,60)
        self.assertFalse(restarted.ready(self.at+3))
        self.assertFalse(restarted.baseline)
        self.detect.assert_not_called()

    def test_full_refill_at_timer_boundary_not_dispatched_twice(self):
        self.schedule(delay=30)
        guard = self.auto.guard
        row = dict(window_minutes=300, remaining_percent=60, resets_at=self.at, observed_at=self.now)
        guard.observe([row],self.now)
        restored = dict(row,remaining_percent=100,observed_at=self.at-2)
        guard.observe([restored],self.at-2)
        self.assertEqual(guard.claim(self.at-2)[0],[300])
        guard.observe([restored],self.at-1)
        self.assertIsNone(guard.claim(self.at+3))

    def test_guard_write_failure_cannot_dispatch(self):
        self.schedule(short='off',week='probe')
        with patch('auto_probe.time.time',return_value=self.at+3), patch('accounts.write_json_atomic',side_effect=OSError):
            self.fire()
        self.assertFalse(self.auto.guard.enabled)
        self.assertTrue(self.auto.guard.error)
        self.detect.assert_not_called()

    def test_bad_complete_lines_do_not_block_new_turns_or_consume_partial_lines(self):
        reader = DesktopTurns(self.home, self.now - 10)
        _, path = self.create()
        with path.open('ab') as f:
            f.write(b'{"type":"task_started",\xff\n{"type":"event_msg","payload":"task_started"}\n')
        first = self.append(path)
        with path.open('ab') as f:
            f.write(b'{"type":"task_started",')
        self.assertEqual([t.turn for t in reader.scan()], [first])
        offset = reader.offsets[path][1]
        self.assertLess(offset, path.stat().st_size)
        self.assertEqual(reader.scan(), [])
        with path.open('ab') as f:
            f.write(b'\n')
        second = self.append(path)
        self.assertEqual([t.turn for t in reader.scan()], [second])
        self.assertEqual(reader.offsets[path][1], path.stat().st_size)

    def test_recent_candidates_keep_ties_and_ignore_archived_or_background_rows(self):
        self.db.executescript('''
            CREATE INDEX idx_threads_updated_at ON threads(updated_at,id);
            CREATE INDEX idx_threads_archived ON threads(archived);
        ''')
        first, path1 = self.create()
        second, path2 = self.create()
        older, _ = self.create()
        archived, _ = self.create()
        self.create(origin='cli')
        self.create(source='agent')
        self.db.execute('UPDATE threads SET updated_at=? WHERE id=?',(self.now+1,first))
        self.db.execute('UPDATE threads SET updated_at=? WHERE id=?',(self.now-1,older))
        self.db.execute('UPDATE threads SET archived=1 WHERE id=?',(archived,))
        self.db.commit()
        a, b = self.append(path1,age=-1), self.append(path2,age=-1)
        reader = DesktopTurns(self.home, self.now)
        self.assertEqual([i for i,_,_ in reader._desktop_rows()],[first,second])
        self.assertEqual([turn.turn for turn in reader.scan()],[a,b])
        self.assertEqual(reader.scan(),[])
        self.detect.assert_not_called()

    def test_candidate_query_without_rowid_and_without_secondary_index(self):
        self.db.executescript('''
            DROP TABLE threads;
            CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path,created_at,updated_at,
                originator,thread_source,archived,agent_role,attached_thread_parent_id) WITHOUT ROWID;
        ''')
        ident,path = self.create()
        reader = DesktopTurns(self.home,self.now-10)
        self.assertEqual(reader._desktop_rows(),[(ident,path,self.now-1)])
        self.detect.assert_not_called()

    def test_unchanged_index_still_follows_appended_turns_without_sql(self):
        reader = DesktopTurns(self.home, self.now - 10)
        _, path = self.create()
        self.assertEqual(reader.scan(), [])
        turn = self.append(path)
        with patch('auto_probe.sqlite3.connect', side_effect=AssertionError('unchanged index')):
            self.assertEqual([x.turn for x in reader.scan()], [turn])
            self.assertEqual(reader.scan(), [])
        _, another = self.create()
        new_turn = self.append(another)
        self.assertEqual([x.turn for x in reader.scan()], [new_turn])

    def test_wait_for_matching_context_and_skip_unknown(self):
        reader = DesktopTurns(self.home, self.now - 10)
        _, path = self.create()
        turn = self.append(path, effort=None)
        self.assertEqual(reader.scan(), [])
        with patch('auto_probe.time.time', return_value=self.now+115):
            self.assertEqual(reader.scan(), [])
        _, second = self.create()
        self.append(second, turn=turn, effort='max')
        self.assertEqual([t.effort for t in reader.scan()], ['max'])
        with path.open('a') as stream:
            stream.write(json.dumps(dict(type='turn_context', payload=dict(turn_id=turn, effort='high', model=TARGET))) + '\n')
        self.assertEqual([t.effort for t in reader.scan()], ['high'])
        self.append(path, effort=None)
        with patch('auto_probe.time.time', return_value=self.now+181):
            t, = reader.scan()
        self.assertEqual(t.effort, '')
        self.auto.configure(False, True, 100)
        self.auto.consider([Turn('thread', 'id', time.time()+1, False)])
        self.assertEqual(self.auto.history[0].status, '已跳过')
        self.assertFalse(self.auto.queue)
        self.detect.assert_not_called()

    def test_context_before_start_and_delayed_context_only_schedule_once(self):
        auto = self.auto
        self.assertTrue(auto.set_options('', True, effort='follow'))
        auto.configure(False, True, 100)
        reader = auto.source = DesktopTurns(self.home, self.now - 10)
        thread, path = self.create()
        early, late = str(uuid4()),str(uuid4())
        def context(ident, effort):
            with path.open('a') as stream:
                data = dict(turn_id=ident, model='Sol', effort=effort, model_provider='vendor')
                stream.write(json.dumps(dict(type='turn_context',payload=data))+'\n')
        context(early,'low')
        self.assertEqual(reader.scan(), [])
        self.append(path, turn=early, effort=None)
        self.append(path, turn=late, effort=None)
        auto.consider(reader.scan())
        with patch('auto_probe.time.time',return_value=self.now+22):
            self.assertEqual(reader.scan(),[])
            context(late,'high')
            auto.consider(reader.scan())
            context(late,'low')
            self.assertEqual(reader.scan(),[])
        self.assertEqual([(p.source.thread,p.source.turn,p.source.effort,p.source.provider,p.target) for p in auto.queue],
                         [(thread,early,'low','vendor','Sol'),(thread,late,'high','vendor','Sol')])

    def test_first_chat_waits_for_its_effort_across_threads(self):
        auto = self.auto
        auto.configure(False, False, daily=True)
        auto.source = DesktopTurns(self.home, self.now - 10)
        first_thread, path = self.create(age=500)
        first = self.append(path, age=1, effort=None)
        later = self.append(self.create(age=500)[1], effort='low')
        self.assertEqual(auto.source.scan(), [])
        with path.open('a') as stream:
            stream.write(json.dumps(dict(type='turn_context', payload=dict(turn_id=first, effort='high', model=TARGET))) + '\n')
        events = auto.source.scan()
        self.assertEqual([event.turn for event in events], [first, later])
        auto.consider(events)
        self.assertEqual(len(auto.queue), 1)
        self.assertEqual(auto.queue[0].source.thread, first_thread)
        self.assertEqual(auto.queue[0].reason, '每日首轮')
        self.assertEqual(auto.source.scan(), [])

    def test_reader_excludes_retries_agents_cli_and_history(self):
        _, old = self.create(age=500)
        self.append(old, age=200)
        old_turn = self.append(old)
        _, new = self.create()
        self.append(new, 'resume_interrupted_task')
        first = self.append(new)
        self.append(new, 'capacity_retry_automatic')
        second = self.append(new)
        self.append(self.create('codex_exec')[1])
        self.append(self.create(source='agent_created_thread')[1])
        reader = DesktopTurns(self.home, self.now - 10)
        events = reader.scan()
        self.assertEqual({t.turn: t.first for t in events}, {first: True, second: False, old_turn: False})
        self.assertEqual(reader.scan(), [])
        third = self.append(new)
        self.assertEqual([(t.turn, t.first) for t in reader.scan()], [(third, False)])

    def test_restart_does_not_replay_old_rounds(self):
        self.auto.configure(False, False)
        self.auto.tick()
        self.assertIsNone(self.auto.future)
        self.auto.configure(True, True)
        self.append(self.create()[1])
        restored = self.make_probe()
        self.assertTrue(restored.new and restored.random)
        self.assertEqual(restored.source.scan(), [])
        self.detect.assert_not_called()

    def test_effort_is_account_bound_and_frozen_when_queued(self):
        auto = self.auto
        auto.configure(True, True, 37)
        legacy = json.loads(auto.path.read_text())
        legacy.pop('effort')
        for data in (legacy, dict(legacy, effort=['bad'])):
            auto.path.write_text(json.dumps(data))
            self.assertEqual(self.make_probe().effort_mode, 'medium')
        self.assertTrue(auto.set_options('', True, effort='low'))
        trigger = Turn('chat', 'a', time.time()+1, True, 'xhigh', 'custom', 'gpt-6.2-sol')
        auto.consider([trigger])
        self.assertEqual(trigger.effort, 'xhigh')
        self.assertTrue(auto.set_options('another', True, effort='high'))
        auto.tick()
        self.detect.assert_called_once_with(home=self.home, effort='low', provider='custom', target='gpt-6.2-sol')
        auto.cancel()
        auto.queue_install('更新抽检', 'chat', 'b', 'low', model=TARGET)
        self.assertEqual(auto.queue[0].source.effort, 'high')
        with patch('auto_probe.write_json_atomic', side_effect=OSError):
            self.assertFalse(auto.set_options('', False, effort='low'))
        self.assertEqual((auto.effort_mode, auto.override, auto.review_enabled), ('high','another',True))
        self.assertTrue(auto.set_options('', False))
        saved = self.make_probe()
        self.assertEqual((saved.effort_mode, saved.percent, saved.review_enabled), ('high',37,False))
        (self.home/'auth.json').write_text('changed')
        saved.reset_login()
        self.assertEqual(saved.effort_mode, 'medium')
        self.assertFalse(saved.enabled)

    def test_first_launch_defaults_and_persisted_opt_out(self):
        self.assertEqual((self.auto.daily, self.auto.new, self.auto.random, self.auto.percent), (True, True, True, 20))
        self.assertEqual(self.auto.mode, '每日首轮 + 新对话 + 20%')
        self.assertTrue(self.auto.path.exists())
        self.auto.configure(False, False, 37)
        restored = self.make_probe()
        self.assertEqual((restored.mode, restored.percent), ('关闭', 37))
        self.detect.assert_not_called()

    def test_temporary_windows_lock_does_not_undo_opt_out_on_restart(self):
        replace = Path.replace
        attempts = []

        def transient(source, target):
            attempts.append(source)
            if len(attempts) <= 2:
                error = PermissionError('temporary lock')
                error.winerror = 5 if len(attempts) == 1 else 32
                raise error
            return replace(source, target)

        with patch.object(Path, 'replace', transient):
            self.auto.configure(False, False, 37)
        self.assertFalse(self.auto.error)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(set(attempts)), 1)
        restored = self.make_probe()
        self.assertEqual((restored.mode, restored.percent), ('关闭', 37))
        self.detect.assert_not_called()

    def test_persistent_windows_lock_preserves_previous_file_and_reports_failure(self):
        before = self.auto.path.read_bytes()
        error = PermissionError('denied')
        error.winerror = 5
        with patch.object(Path, 'replace', side_effect=error) as replace:
            self.auto.configure(False, False, 37)
        self.assertTrue(self.auto.error)
        self.assertFalse(self.auto.enabled)
        self.assertEqual(replace.call_count, 4)
        self.assertEqual(self.auto.path.read_bytes(), before)
        self.assertFalse(list(self.home.glob('astra-auto.json.*.tmp')))
        self.detect.assert_not_called()

    def test_daily_first_message_in_old_chat_survives_restart_and_resets_at_midnight(self):
        auto = self.auto
        auto.configure(False, False, daily=True)
        midnight = (datetime.now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        before = midnight.timestamp() - 1
        auto.source.since = before - 10
        first = Turn('old', 'one', before, False, 'high', model=TARGET)
        auto.consider([first, first, Turn('second', 'two', before+.1, False, 'low', model=TARGET)])
        self.assertEqual(first.effort, 'high')
        self.assertEqual([(p.source, p.reason) for p in auto.queue],
                         [(Turn('old','one',before,False,'medium',model=TARGET), '每日首轮')])
        auto.tick()
        self.detect.assert_called_once_with(home=self.home, effort='medium', provider='', target=TARGET)
        auto.cancel()
        auto.configure(False, False)
        auto.configure(False, False, daily=True)
        restored = self.make_probe()
        restored.source.since = before
        self.assertEqual(restored.mode, '每日首轮')
        restored.consider([Turn('old', 'three', before+.5, False, 'high', model=TARGET)])
        self.assertFalse(restored.queue)
        restored.consider([Turn('old', 'four', before+1, False, 'medium', model=TARGET),
                           Turn('new', 'five', before+2, True, 'high', model=TARGET)])
        self.assertEqual([p.source.turn for p in restored.queue], ['four'])
        self.assertEqual(restored.last_daily, midnight.date().isoformat())

    def test_daily_shares_new_random_and_install_only_for_same_message(self):
        auto = self.auto
        auto.configure(True, True, 100, daily=True)
        at = time.time()+1
        auto.queue_install('更新抽检', 'old', 'past', 'high', model=TARGET)
        self.assertFalse(auto.last_daily)
        with patch('auto_probe.secrets.randbelow', return_value=0) as draw:
            auto.consider([Turn('new', 'one', at, True, 'high', model=TARGET),
                           Turn('new', 'two', at+1, False, 'high', model=TARGET)])
        self.assertEqual([p.reason for p in auto.queue], ['更新抽检','每日首轮','随机 100%'])
        draw.assert_called_once_with(100)

    def test_install_on_first_message_consumes_daily_trigger(self):
        auto = self.auto
        auto.configure(False, False, daily=True)
        at = time.time()+1
        auto.queue_install('安装抽检','a','one','high', model=TARGET)
        auto.consider([Turn('a','one',at,False,'high', model=TARGET), Turn('b','two',at+1,False,'low', model=TARGET)])
        self.assertEqual([p.reason for p in auto.queue], ['安装抽检'])
        self.assertEqual(auto.last_daily, datetime.fromtimestamp(at).date().isoformat())

    def test_daily_skips_unknown_effort_and_requires_persisted_day(self):
        self.auto.configure(False, False, daily=True)
        at = time.time()+1
        self.auto.consider([Turn('old','none',at,False)])
        self.assertFalse(self.auto.last_daily)
        self.assertEqual(self.auto.history[0].status, '已跳过')
        with patch('auto_probe.write_json_atomic', side_effect=OSError):
            self.auto.consider([Turn('old','error',at+1,False,'low', model=TARGET)])
        self.assertIn('日期保存失败', self.auto.error)
        self.assertFalse(self.auto.queue)
        self.auto.consider([Turn('old','valid',at+2,False,'medium', model=TARGET)])
        self.assertEqual([p.source.turn for p in self.auto.queue], ['valid'])

    def test_legacy_settings_enable_daily_unless_all_off(self):
        saved = json.loads(self.auto.path.read_text())
        del saved['daily'], saved['last_daily'], saved['review']
        for new, random in ((False,False), (True,False), (False,True), (True,True)):
            saved.update(new=new, random=random, percent=37)
            self.auto.path.write_text(json.dumps(saved))
            restored = self.make_probe()
            self.assertEqual((restored.new, restored.random, restored.percent), (new, random, 37))
            self.assertEqual(restored.daily, new or random)
            self.assertEqual(restored.review_enabled, new or random)

    def test_demo_cannot_overwrite_settings_or_start_probes(self):
        self.auto.configure(False, False, 37)
        saved = self.auto.path.read_bytes()
        preview = self.make_probe(demo=True)
        self.assertEqual(preview.mode, '每日首轮 + 新对话 + 20%')
        preview.tick()
        preview.configure(True, True)
        self.assertIsNone(preview.future)
        self.assertEqual(self.auto.path.read_bytes(), saved)
        self.detect.assert_not_called()

    def test_missing_login_and_broken_settings_do_not_start_probes(self):
        self.auto.path.write_text('{', encoding='utf8')
        damaged = self.make_probe()
        self.assertEqual(damaged.mode, '关闭')
        self.assertTrue(damaged.error)
        self.auto.path.unlink()
        (self.home/'auth.json').unlink()
        guest = self.make_probe()
        self.assertEqual(guest.mode, '关闭')
        self.assertFalse(guest.path.exists())
        self.detect.assert_not_called()

    def test_default_percent_once_per_turn_even_after_a_miss(self):
        self.auto.configure(False, True)
        events = [Turn('thread', str(i), time.time()+1, i == 0, 'high', model=TARGET) for i in range(100)]
        with patch('auto_probe.secrets.randbelow', side_effect=range(100)) as draw:
            self.auto.consider(events + events)
        self.assertEqual([call.args for call in draw.call_args_list], [(100,)] * 100)
        self.assertEqual([p.source.turn for p in self.auto.queue], list(map(str, range(20))))

    def test_custom_probability_persists_and_legacy_switches_survive(self):
        for percent in (1, 37, 100):
            self.auto.configure(True, True, percent)
            restored = self.make_probe()
            self.assertEqual(restored.mode, f'新对话 + {percent}%')
            with patch('auto_probe.secrets.randbelow', side_effect=range(100)):
                restored.consider([Turn('t', str(i), time.time()+1, False, 'medium', model=TARGET) for i in range(100)])
            self.assertEqual(len(restored.queue), percent)
        old = json.loads(self.auto.path.read_text())
        del old['percent']
        old['retries'] = 2  # v1.1.0 设置不得触发额外批次
        self.auto.path.write_text(json.dumps(old))
        restored = self.make_probe()
        self.assertEqual(restored.mode, '新对话 + 20%')
        restored.consider([Turn('t', 'old', time.time()+1, True, 'high', model=TARGET)])
        self.detect.return_value.proc.poll.return_value = 0
        self.detect.return_value.read.side_effect = RejectedSample()
        for _ in range(4):
            restored.tick()
        self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target=TARGET)

    def test_new_only_and_mixed_never_double_charge(self):
        self.auto.configure(True, False)
        at = time.time() + 1
        self.auto.consider([Turn('a', '1', at, True, 'high', model=TARGET), Turn('a', '2', at, False, 'high', model=TARGET)])
        self.assertEqual(len(self.auto.queue), 1)
        self.auto.configure(True, True)
        with patch('auto_probe.secrets.randbelow', return_value=0) as draw:
            self.auto.consider([Turn('b', '3', at, True, 'low', model=TARGET), Turn('b', '4', at, False, 'max', model=TARGET)])
        draw.assert_called_once_with(100)
        self.assertEqual([p.reason for p in self.auto.queue], ['新对话', '新对话', '随机 20%'])
        self.auto.configure(False, True)
        self.assertEqual([p.source.turn for p in self.auto.queue], ['4'])
        self.auto.configure(False, False)
        self.assertFalse(self.auto.queue)

    def test_single_dispatch_in_background_and_correct_attribution(self):
        with patch('auto_probe.time.time', return_value=self.now-10):
            self.auto.configure(True, True)
        thread, path = self.create()
        turn = self.append(path)
        self.append(path, turn=turn)
        self.auto.tick()
        self.auto.future.result(timeout=3)
        self.auto.tick(manual_busy=True)
        self.detect.assert_not_called()
        self.auto.tick()
        self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target=TARGET)
        task = self.detect.return_value
        task.proc.poll.return_value = 0
        task.read.return_value = {'used': 3, 'ranked': [(TARGET, .96), ('other', .04)]}
        self.auto.tick()
        self.assertEqual(self.auto.lookup(thread, turn).status, 'gpt-6.3-astra')
        self.assertIsNone(self.auto.lookup('another', turn))
        self.assertEqual(self.detect.call_count, 1)
        task.close.assert_called_once()

    def test_account_change_aborts_and_resets(self):
        self.auto.configure(True, False)
        self.auto.consider([Turn('a', '1', time.time()+1, True, 'high', model=TARGET)])
        self.auto.tick()
        (self.home/'auth.json').write_text('{}')
        self.auto.tick()
        self.detect.return_value.close.assert_called_once()
        self.assertFalse(self.auto.enabled or self.auto.history)
        self.assertIsNone(self.auto.running)

    def test_provider_follows_session_across_scans_and_only_failed_route_pauses(self):
        auto = self.auto
        auto.configure(False, True, 100)
        auto.source = DesktopTurns(self.home, self.now - 10)
        thread, path = self.create()
        path.write_text(json.dumps(dict(type='session_meta',payload=dict(id=thread,model_provider='custom')))+'\n')
        self.assertFalse(auto.source.scan())
        self.append(path)
        auto.consider(auto.source.scan())
        task = self.detect.return_value
        task.proc.poll.return_value = 0
        task.cli_version = '0.179.0'
        task.used_compat = False
        task.read.side_effect = ProbeError('模型不可用', 'model_not_found')
        auto.tick()
        auto.tick()
        self.detect.assert_called_once_with(effort='medium',home=self.home,provider='custom', target=TARGET)
        self.assertIn('线路 custom', auto.history[0].detail)
        self.assertIn('CLI 0.179.0', auto.history[0].detail)
        restored = self.make_probe()
        self.assertEqual(restored.paused_providers, {('custom', TARGET)})
        restored.consider([Turn('a','1',time.time()+1,True,'high','custom', model=TARGET),
                           Turn('b','2',time.time()+2,True,'high','openai', model=TARGET)])
        restored.tick()
        self.assertEqual(self.detect.call_count, 1)
        restored.tick()
        self.detect.assert_called_with(effort='medium',home=self.home,provider='openai', target=TARGET)
        restored.consider([Turn('a','different-model',time.time()+3,True,'high','custom','second')])
        self.assertEqual(restored.queue[-1].target, 'second')
        restored.cancel()
        restored.tick()
        self.detect.assert_called_with(effort='medium',home=self.home,provider='custom',target='second')
        success = Probe(Turn('a','3',time.time(),True,'high','custom', model=TARGET), '手动三次', manual=True, attempts=1)
        success.ranked(dict(used=3,ranked=[(TARGET,.99)]))
        restored.record(success)
        self.assertFalse(restored.paused_providers)

    def test_custom_preflight_failure_records_zero_then_native_default_starts(self):
        from dubias_local import Detection
        self.detect.side_effect = Detection
        auto = self.auto
        config = self.home/'config.toml'
        config.write_text('model_provider="custom"\n[model_providers.custom]\nwire_api="responses"\n')
        with patch('dubias_local.native_codex', return_value='codex.exe'), patch('dubias_local.cli_version', return_value='0.179.0'), \
                patch('dubias_local._native_options', return_value=False), \
                patch('dubias_local.KillJob'), \
                patch('dubias_local.subprocess.Popen') as spawn:
            auto.queue_install('更新抽检', 'a', '1', 'high', 'custom', model=TARGET)
            auto.tick()
            spawn.assert_not_called()
            self.assertEqual(auto.history[0].attempts, 0)
            self.assertIn('缺少 base_url', auto.history[0].detail)
            self.assertIn('0 次', auto.history[0].detail)
            self.assertFalse(auto.paused_providers)
            config.write_text('model_provider="custom"\n[model_providers.custom]\nrequires_openai_auth=true\n')
            auto.queue_install('更新抽检', 'a', '2', 'high', 'custom', model=TARGET)
            auto.tick()
            self.assertEqual(spawn.call_count, 1)
            self.assertNotIn('base_url', json.loads(spawn.call_args.kwargs['env']['ASTRA_PROVIDER']))
            auto.cancel()
            self.assertIn('CLI 按登录方式选择默认地址', auto.history[0].detail)
            self.assertIn('CLI 0.179.0', auto.history[0].detail)

    def test_failure_not_retried_on_reread(self):
        self.auto.configure(True, False)
        event = Turn('a', '1', time.time()+1, True, 'high', model=TARGET)
        self.detect.side_effect = FileNotFoundError()
        self.auto.consider([event])
        self.auto.tick()
        self.auto.consider([event])
        self.auto.tick()
        self.assertEqual(self.auto.lookup('a', '1').status, '启动失败')
        self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target=TARGET)

    def test_install_batch_shares_queued_and_running_turn_then_stops(self):
        auto = self.auto
        auto.configure(True, False)
        auto.consider([Turn('a','id',time.time()+1,True,'high', model=TARGET)])
        auto.queue_install('更新抽检', 'a', 'id', 'high', model=TARGET)
        self.assertEqual([p.reason for p in auto.queue], ['更新抽检'])
        auto.tick()
        auto.queue_install('更新抽检', 'a', 'id', 'high', model=TARGET)
        self.assertFalse(auto.queue)
        auto.configure(False, True)
        self.assertEqual(auto.running.reason, '更新抽检')
        auto.configure(False, False)
        self.assertIsNone(auto.running)
        self.assertEqual(auto.history[0].status, '已停止')
        self.detect.assert_called_once()

    def test_first_and_random_use_same_three_sample_batch_and_keep_effort(self):
        self.assertTrue(self.auto.set_options('', True, effort='follow'))
        self.auto.configure(True, True, 100)
        task = self.detect.return_value
        task.proc.poll.return_value = 0
        task.read.side_effect = [RejectedSample(), {'used': 2, 'ranked': [('winner', None)]}]
        self.auto.consider([Turn('a','1',time.time()+1,True,'high', model=TARGET), Turn('b','2',time.time()+1,False,'max', model=TARGET)])
        for _ in range(4):
            self.auto.tick()
        self.assertEqual([c.kwargs for c in self.detect.call_args_list],
                         [dict(effort='high', home=self.home, provider='', target=TARGET), dict(effort='max', home=self.home, provider='', target=TARGET)])
        self.assertEqual(self.auto.lookup('a','1').status, '样本特征异常')
        self.assertEqual(self.auto.lookup('b','2').signal, 'uncertain')
        self.assertEqual(len(self.auto.history), 2)

    def test_failed_batch_never_dispatches_another(self):
        task = self.detect.return_value
        task.proc.poll.return_value = 0
        for error in (RejectedSample(), ProbeError('额度或限流','限制'), ValueError('invalid')):
            self.detect.reset_mock()
            task.read.side_effect = error
            self.auto.consider([Turn('a',str(uuid4()),time.time()+1,True,'high', model=TARGET)])
            for _ in range(5):
                self.auto.tick()
            self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target=TARGET)
            self.assertEqual(self.auto.history[0].attempts, 1)
            self.assertEqual(self.auto.history[0].status, getattr(error, 'status', '检测异常'))

    def test_isolation_error_is_visible_and_not_retried(self):
        self.detect.side_effect = ProbeError('隔离失败', '未发起请求')
        self.auto.consider([Turn('a','1',time.time()+1,True,'high', model=TARGET)])
        self.auto.tick()
        self.auto.tick()
        self.assertEqual(self.auto.history[0].status, '隔离失败')
        self.assertEqual(self.auto.history[0].attempts, 0)
        self.detect.assert_called_once()

    def test_auto_compat_is_recorded_without_replaying_the_turn(self):
        task = self.detect.return_value
        task.used_compat = True
        task.proc.poll.return_value = 0
        task.read.return_value = dict(used=2, ranked=[(TARGET, None)])
        event = Turn('a','first',time.time()+1,True,'high', model=TARGET)
        self.auto.consider([event])
        self.auto.tick()
        self.auto.consider([event])
        self.auto.tick()
        self.detect.assert_called_once_with(effort='medium', home=self.home, provider='', target=TARGET)
        self.assertIn('AGENTS.md', self.auto.history[0].detail)
        self.assertEqual(self.auto.history[0].attempts, 1)

    def test_three_sample_timeout_and_cancel(self):
        task = self.detect.return_value
        task.proc.poll.return_value = None
        for action in ('已停止', '超时'):
            self.auto.consider([Turn('a',str(uuid4()),time.time()+1,True,'high', model=TARGET)])
            self.auto.tick()
            task.start = time.monotonic() - 385
            self.auto.tick()
            self.assertIsNotNone(self.auto.running)
            if action == '已停止':
                self.auto.cancel()
            else:
                task.start -= 6
            self.auto.tick()
            self.assertEqual(self.auto.history[0].status, action)
            self.assertIsNone(self.auto.running)
        self.assertEqual(self.detect.call_count, 2)

    def test_thresholds_apply_to_both_paths_before_rounding(self):
        for manual in (True, False):
            for used, first, second, expected in (
                    (1, .99, .01, 'uncertain'), (2, .98, .02, 'uncertain'),
                    (3, None, None, 'uncertain'), (3, .99, None, 'match'),
                    (3, .503, .492, 'uncertain'), (3, .698, .297, 'uncertain'),
                    (3, .74999, .25001, 'uncertain'), (3, .75, .25, 'match'),
                    (3, .79, .21, 'match'), (3, .89999, .1, 'match'), (3, .90, .10, 'match'),
                    (3, .95, .05, 'match')):
                for winner in (TARGET, 'gpt-6.2-astra'):
                    p = Probe(Turn('a','1',1,True,'high', model=TARGET), 'test', manual=manual)
                    p.ranked(dict(used=used, ranked=[(winner, first), ('next', second)]))
                    wanted = 'mismatch' if expected == 'match' and winner != TARGET else expected
                    self.assertEqual(p.signal, wanted)
                    if used < 3:
                        self.assertIsNone(p.confidence)

    def test_confidence_grade_uses_unrounded_scores_and_keeps_direction(self):
        for top, second, grade in ((.569999,.070001,''),(.57,.07,'较为可信'),(.749999,.250001,''), (.75,.25,'较为可信'),
                                   (.789933345,.20955123,'较为可信'), (.95,.05,'较为可信'),
                                   (.950001,.049999,'相当可信'), (.995,.004,'相当可信')):
            for lead in (TARGET,'gpt-6.2-astra'):
                p = Probe(Turn('chat','turn',0,True,'high', model=TARGET), '随机 20%')
                p.ranked(dict(used=3, ranked=[(lead,top),('second',second)]))
                if lead != TARGET and grade:
                    self.assertEqual(p.confidence_grade, '较为可信')
                    self.assertEqual(p.verdict, '疑似不一致')
                else:
                    self.assertEqual(p.confidence_grade, grade)
                    self.assertIn(grade, p.verdict)
                self.assertEqual(p.signal, ('match' if lead == TARGET else 'mismatch') if grade else 'uncertain')
                self.assertIn(p.verdict, p.explanation)

    def test_dual_scores_persist_and_shared_reference_is_not_an_identity_match(self):
        from auto_probe import REVIEW
        from dubias_local import target_stats
        p=Probe(Turn('a','t',1,True,'high'),REVIEW,attempts=1,target='sol',review_of=1,initial_signal='uncertain')
        p.ranked(dict(used=3,ranked=[('astra',.75),('sol',.25)],target_stats=target_stats('sol',[('astra',75),('sol',25)],2)))
        p.bank_score=dict(model='astra',percent=98,uncertain=False,target_stats=target_stats('sol',[('astra',98),('sol',2)],2))
        self.auto.record(p)
        saved=self.make_probe().history[0]
        self.assertEqual(saved.target_stats,p.target_stats)
        self.assertEqual(saved.bank_score,p.bank_score)
        self.assertEqual(saved.signal,'mismatch')
        saved.bank_score['target_stats']['shared']=True
        self.assertEqual(saved.signal,'uncertain')

    def test_legacy_winners_have_no_verified_triple(self):
        rows = []
        for manual in (False, True):
            rows.append(dict(source=dict(thread='chat', turn='id', at=1, first=False, effort='high'),
                             reason='旧抽检', winner=TARGET, status=TARGET, retry_limit=1,
                             manual=manual, attempts=1, finished_at=time.time()))
        self.auto.history_path.write_text(json.dumps(dict(login=self.auto.login,records=rows)))
        restored = self.make_probe()
        self.assertIsNone(restored.latest('chat'))
        self.assertEqual([p.signal for p in restored.history], ['idle', 'idle'])
        self.assertEqual([p.used for p in restored.history], [1, None])
        self.assertEqual([p.samples_text for p in restored.history], ['旧版 1 组', '旧版 —'])
        current = Probe(Turn('chat', 'new', 2, False, 'high', model=TARGET), '随机 20%', attempts=1)
        current.ranked({'used': 1, 'ranked': [(TARGET, None)]})
        restored.record(current)
        again = self.make_probe()
        self.assertEqual([p.samples_text for p in again.history], ['1/3', '旧版 1 组', '旧版 —'])
        self.assertEqual(again.latest('chat').signal, 'uncertain')
        self.detect.assert_not_called()

    def test_legacy_single_already_resaved_with_used_field(self):
        row = dict(source=dict(thread='chat', turn='id', at=1, first=False, effort='high'),
                   reason='随机 20%', winner=TARGET, status=TARGET, used=1, attempts=1,
                   detail='单样本排名 · ' + TARGET, finished_at=time.time())
        self.auto.history_path.write_text(json.dumps(dict(login=self.auto.login, records=[row])))
        restored = self.make_probe()
        self.assertIsNone(restored.latest('chat'))
        self.assertEqual(restored.history[0].samples_text, '旧版 1 组')
        self.assertNotIn('1/3', restored.history[0].explanation)
        self.detect.assert_not_called()

    def test_digit_history_keeps_position_and_does_not_mix_accounts(self):
        slots = [dict(text=('11 22 ' * 50).strip(), expected_count=100, raw='', issue=''),
                 dict(text='', expected_count=302, raw='', issue='服务端拒绝'),
                 dict(text=('32 21 ' * 50).strip(), expected_count=100, raw='', issue='')]
        for manual in (True, False):
            p = Probe(Turn('chat', str(manual), time.time(), False, 'high', model=TARGET), '抽检', attempts=1, manual=manual)
            p.ranked(dict(used=2, ranked=[(TARGET, None)], samples=slots))
            self.auto.record(p)
        restored = self.make_probe()
        self.assertEqual([p.samples for p in restored.history], [slots, slots])
        self.assertEqual(restored.latest('chat').signal, 'uncertain')
        (self.home/'auth.json').write_text('different')
        other = self.make_probe()
        self.assertFalse(other.history)
        self.detect.assert_not_called()

    def test_history_round_trip_is_bounded_account_scoped_and_never_dispatches(self):
        for i in range(33):
            probe = Probe(Turn('chat', str(i), time.time(), False, 'high', model=TARGET), '随机 20%', attempts=1)
            probe.ranked({'used': 3, 'ranked': [(TARGET, .98), ('next', .01)], 'rawText': 'NEVER_SAVE_SAMPLE'})
            self.auto.record(probe)
        self.assertNotIn('NEVER_SAVE_SAMPLE', self.auto.history_path.read_text(encoding='utf8'))
        restored = self.make_probe()
        self.assertEqual(len(restored.history), 30)
        self.assertEqual(restored.latest('chat').source.turn, '32')
        self.assertEqual(restored.latest('chat').signal, 'match')
        self.assertEqual(restored.latest('chat').finished_at, self.auto.history[0].finished_at)
        self.assertIsNone(restored.latest('another'))
        self.assertIsNone(restored.lookup('chat', '2'))
        self.assertFalse(restored.queue)
        restored.tick()
        self.detect.assert_not_called()
        (self.home/'auth.json').write_text('different login')
        other = self.make_probe()
        self.assertFalse(other.history)
        self.assertEqual(other.mode, '关闭')
        restored.reset_login()
        self.assertFalse(restored.history)

    def test_last_fingerprint_uses_winner_not_log_status_or_skipped_attempts(self):
        turn = Turn('chat','test',time.time(), False, 'high', model=TARGET)
        probe = Probe(turn, '手动三次', manual=True, attempts=1)
        probe.ranked({'used': 3, 'ranked': [('gpt-6.2-astra', .95), (TARGET, .04)]})
        self.auto.record(probe)
        self.assertEqual(self.auto.latest('chat').signal, 'mismatch')
        self.assertIsNone(self.auto.lookup('chat', 'test'))
        self.auto.record(Probe(turn, '新对话', '已跳过'))
        self.auto.record(Probe(turn, '手动三次', '已停止', manual=True, attempts=1))
        self.assertIs(self.auto.latest('chat'), probe)
        self.auto.record(Probe(turn, '随机 20%', '样本特征异常', attempts=1))
        self.assertEqual(self.auto.latest('chat').signal, 'retry')
        self.assertEqual(Probe(turn, '随机 20%', '配置异常', attempts=1).signal, 'idle')

    def test_broken_history_is_not_a_completed_probe(self):
        self.auto.history_path.write_text('{"records":')
        restored = self.make_probe()
        self.assertTrue(restored.history_error)
        self.assertFalse(restored.history)
        self.detect.assert_not_called()
