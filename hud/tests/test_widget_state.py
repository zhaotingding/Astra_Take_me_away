"""State transitions, without launching or manipulating the desktop."""
from pathlib import Path
import os
import queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runtime import RuntimeEngine, snapshot_caption
from widget_control import WidgetRequests

A='00000001-0000-7000-8000-000000000001'
B='00000002-0000-7000-8000-000000000002'

class WidgetStateTests(unittest.TestCase):
    def test_idle_encoder_release_rechecks_usage_visibility_and_generation(self):
        from context_mix import local_encoder
        from runtime import ENCODER_IDLE_SECONDS

        w = self.widget()
        w.closed = False
        w.log_pool = Mock()
        w._encoder_idle = None
        self.addCleanup(local_encoder.cache_clear)
        self.assertIsNotNone(local_encoder())
        with patch('runtime.time.monotonic') as clock:
            for change in ('text', 'expanded', 'switched', 'closed'):
                clock.return_value = 0
                w._check_idle_encoder(True)
                w._check_idle_encoder(False)
                clock.return_value = ENCODER_IDLE_SECONDS - 1
                w._check_idle_encoder(False)
                w.log_pool.submit.assert_not_called()
                clock.return_value += 1
                w._check_idle_encoder(False)
                w.log_pool.submit.assert_called_once()
                release = w.log_pool.submit.call_args.args[0]
                w.log_pool.reset_mock()
                if change == 'text':
                    local_encoder().encode_ordinary('new')
                elif change == 'expanded':
                    w._check_idle_encoder(True)
                elif change == 'switched':
                    w.epoch += 1
                else:
                    w.closed = True
                release()
                self.assertEqual(local_encoder.cache_info().currsize, 1)

    def test_idle_encoder_preserves_incremental_log_and_snapshot(self):
        import json
        from context_mix import local_encoder
        from hud_fixtures import amount, obj, raw, snap, start
        from telemetry import SessionTelemetry

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        w = RuntimeEngine()
        w._init_runtime_state(home=root/'home', data=root/'data')
        w.draw = Mock()
        self.addCleanup(w.shutdown_background)
        self.addCleanup(local_encoder.cache_clear)
        path = root/'s1.jsonl'

        def append(*events):
            with path.open('a', encoding='utf8') as stream:
                for event in events:
                    if event['payload'].get('type') == 'token_count':
                        event['payload']['info']['model_context_window'] = 2000
                    stream.write(json.dumps(event)+'\n')

        def poll(now, visible=False):
            with patch.object(w, '_needs_context_mix', return_value=visible), \
                    patch('runtime.time.monotonic', return_value=now):
                w.poll_logs_once()
                w.log_pool.submit(lambda: None).result(timeout=10)
                w.pump_queue()
            self.assertIsNone(w.error)

        append(start(), obj('response_item', dict(type='message', role='user',
               content=[dict(type='input_text', text='上文')]), 1), raw(), snap())
        w.sessions = [dict(id='s1', name='test', files=[str(path)])]
        w.bind('s1', manual=True)
        w.log_pool.submit(lambda: None).result(timeout=10)
        w.pump_queue()
        tail = w.tail
        snapshot, offsets = tail.context_mix.snapshot, tail.offsets.copy()
        self.assertIsNotNone(snapshot)
        poll(0)
        poll(100, visible=True)
        poll(110)
        poll(200)
        self.assertEqual(local_encoder.cache_info().currsize, 1)
        poll(500)
        self.assertEqual(local_encoder.cache_info().currsize, 0)
        poll(501, visible=True)
        self.assertIs(w.tail, tail)
        self.assertIs(tail.context_mix.snapshot, snapshot)
        self.assertEqual(tail.offsets, offsets)
        self.assertEqual(local_encoder.cache_info().currsize, 0)
        append(obj('response_item', dict(type='function_call_output', call_id='a', output='新结果'), 3),
               raw('r2', s=4), snap(amount(i=230), s=5))
        # 即使 Rust 词表尚未加载完，主线程也能拿到新用量，不展示上一批分类。
        from threading import Event
        started, resume = Event(), Event()

        def wait_for_encoder():
            started.set()
            if not resume.wait(5):
                raise AssertionError('encoder stalled')
            return local_encoder()

        with patch('context_mix.local_encoder', side_effect=wait_for_encoder):
            try:
                w.poll_logs_once()
                self.assertTrue(started.wait(5))
                w.pump_queue()
                self.assertTrue(tail.mix_pending)
                self.assertIsNone(w.performance['context_mix'])
                self.assertEqual(w.total, 250)
            finally:
                resume.set()
                w.log_pool.submit(lambda: None).result(timeout=10)
                w.pump_queue()
        self.assertFalse(tail.mix_pending)
        self.assertEqual(w.performance['context_mix'], tail.context_mix.snapshot)
        self.assertEqual(local_encoder.cache_info().currsize, 1)
        reference = SessionTelemetry(path, 's1').poll()
        self.assertEqual(vars(tail.context_mix), vars(reference.context_mix))
        self.assertEqual(tail.totals, reference.totals)
        self.assertEqual(tail.offsets, reference.offsets)

    def test_live_initialization_does_not_open_report_database(self):
        with tempfile.TemporaryDirectory() as folder:
            w = RuntimeEngine()
            root = Path(folder)
            w._init_runtime_state(home=root/'home', data=root/'data')
            w.initialize(w.catalog_cache)
            self.assertFalse((w.meter.data/'usage.sqlite3').exists())
            self.assertEqual([item[1][1] for item in w.q.queue], ['catalog', 'sessions'])

    def test_atomic_status_heartbeat_and_failed_replace_recovery(self):
        import json
        from local_io import StatusWriter
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'widget-status.json'
            writer = StatusWriter(path)
            status = dict(updated_at=0, nested=dict(count=1))
            with patch('local_io.time.monotonic', side_effect=[0, 1, 20, 21, 22]):
                writer.write(status)
                status['updated_at'] = 1
                writer.write(status)
                self.assertEqual(json.loads(path.read_text())['updated_at'], 0)
                status['updated_at'] = 20
                writer.write(status)
                self.assertEqual(json.loads(path.read_text())['updated_at'], 20)
                status['nested']['count'] += 1
                with patch.object(Path, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
                    writer.write(status)
                self.assertEqual(json.loads(path.read_text())['nested']['count'], 1)
                self.assertEqual(list(path.parent.iterdir()), [path])
                writer.write(status)
                self.assertEqual(json.loads(path.read_text())['nested']['count'], 2)

    def test_snapshot_caption_stays_at_last_valid_observation(self):
        from datetime import datetime
        at = datetime(2026, 12, 21, 14, 9, 14).timestamp()
        w = self.widget()
        w.account_boundary = SimpleNamespace(not_before=at-60)
        w.last_quota_observation = None
        w.tail = SimpleNamespace(rate_limits_at=at, rate_limits=dict(
            primary=dict(window_minutes=10080, used_percent=18, resets_at=at+86400)))
        with patch('runtime.time.time', return_value=at+25):
            w.refresh_official()
            self.assertEqual(w.quota_caption, '本地快照 · 14:09:14')
        w.tail.rate_limits_at = at-10
        with patch('runtime.time.time', return_value=at+3600):
            w.refresh_official()
            self.assertEqual(w.quota_caption, '本地快照 · 14:09:14')
        self.assertEqual(snapshot_caption(at, at+86400), '本地快照 · 12-21 14:09:14')
        with patch('runtime.time.time', return_value=at+86401):
            w.refresh_official()
            self.assertEqual(w.quota_caption, '等待快照')

    def test_reconnect_without_a_new_chat_keeps_verified_readings_visible(self):
        w = self.widget()
        w.thread = w.load_target = w.confirmed_thread = A
        w.sessions = [dict(id=A, name='同一个对话')]
        w.host = dict(hwnd=1, headers=['同一个对话'])
        w.loading, w.follow = False, True
        w.ipc = dict(connected=True, ids=[A])
        for connected in (False, False, True, False):
            w.q.put(('ipc', dict(connected=connected, ids=[])))
            w.pump_queue()
            self.assertFalse(w.loading)
            self.assertEqual(w.confirmed_thread, A)
        w.q.put(('ipc', dict(connected=True, ids=[B])))
        w.q.put(('polled', (w.epoch, 'late old data')))
        w.pump_queue()
        self.assertTrue(w.loading)
        self.assertIsNone(w.confirmed_thread)

    def test_losing_the_only_ipc_evidence_requires_a_fresh_route(self):
        w = self.widget()
        w.thread = w.load_target = w.confirmed_thread = A
        w.host, w.sessions = dict(hwnd=1, headers=[]), []
        w.loading = False
        w.ipc = dict(connected=True, ids=[A])
        w.accept_ipc(dict(connected=False, ids=[]))
        self.assertTrue(w.loading)
        self.assertIsNone(w.confirmed_thread)

    def widget(self):
        w=RuntimeEngine()
        w.performance = {}
        w.route_status = ''
        w.durable_sessions = {}
        w._remote_title = ''
        w.composer_clicked=False
        w._ui_hide=Mock(wraps=w._ui_hide);w.q=queue.Queue();w.epoch=2;w.tails={};w.tail=None
        w.current_view=None;w.last_composer_reading=None;w.reconnecting_thread=None
        w.follow=True;w.confirmed_thread=B;w.loading=True;w.error=None
        w.selector=None;w.app_active=True
        w.drag_end=Mock()
        w.draw=lambda:None;w.accept_tail=lambda tail:setattr(w,'tail',tail)
        return w

    def test_durable_clears_readings_and_late_results_then_local_recovers(self):
        from routing import DURABLE
        from hud_model import classify_feedback
        w = self.widget()
        w.thread = w.load_target = w.confirmed_thread = A
        w.host, w.sessions = dict(hwnd=1), [dict(id=A,name='Local')]
        w.ipc = dict(connected=True,ids=[A])
        w.tail, w.rate, w.cost, w.windows = 'previous', 43.9, {'turn':'$5'}, [dict(window_minutes=300)]
        w.loading = False
        w.last_composer_reading = (A,'43.9 tok/s')
        old = w.epoch
        w.accept_ipc(dict(connected=True,ids=[],durable_ids=[B]))
        w._route_frame(dict(hwnd=1,document_title='Remote'))
        self.assertIsNone(w.rate)
        self.assertIsNone(w.cost)
        self.assertIsNone(w.tail)
        self.assertIsNone(w.thread)
        self.assertEqual(w.durable_sessions[B],'Remote')
        self.assertEqual(w.windows,[dict(window_minutes=300)])
        w.q.put(('loaded',(old,A,'stale')))
        w.pump_queue()
        self.assertIsNone(w.tail)
        w.loading_since = 1
        self.assertEqual(w.read_message(),DURABLE)
        self.assertEqual(classify_feedback(None,None,True,1,w.route_status,None,None,now=100)['level'],'source')
        self.assertEqual(w.composer_readout({}),('暂无用量','',False))
        w.bind = Mock()
        w.sessions.append(dict(id=B,name='Remote'))
        w.accept_ipc(dict(connected=False,ids=[]))
        for _ in range(2):
            w._route_frame(dict(hwnd=1,document_title='Remote'))
        w.bind.assert_not_called()
        self.assertEqual(w.read_message(),DURABLE)
        w.accept_ipc(dict(connected=True,ids=[A]))
        for i in range(2):
            w._route_frame(dict(hwnd=1,document_title='Local'))
        w.bind.assert_called_once_with(A)

    def test_manual_pin_is_not_replaced_by_remote_broadcast(self):
        w = self.widget()
        w.follow = False
        w.ipc = dict(connected=True,ids=[A])
        w.thread = w.load_target = A
        w.tail = 'loaded'
        w.accept_ipc(dict(connected=True,ids=[],durable_ids=[B]))
        w._route_frame(dict(hwnd=1,document_title='Remote'))
        self.assertEqual(w.thread,A)
        self.assertEqual(w.tail,'loaded')

    def test_inline_values_belong_to_the_chat_that_is_reconnecting(self):
        w = self.widget()
        w.thread = w.confirmed_thread = w.load_target = A
        w.loading = False
        w.host = dict(hwnd=1, headers=[])
        w.ipc = dict(connected=True, ids=[A])
        w.sessions = [dict(id=A, name='甲'), dict(id=B, name='乙')]
        snap = dict(turn={'speed_value':'41.2'}, lowest_quota={'pace_label':'正常用'})
        self.assertEqual(w.composer_readout(snap), ('41.2 tok/s', '正常用', False))
        w.accept_ipc(dict(connected=False, ids=[]))
        self.assertTrue(w.loading)  # Details still require a confirmed route.
        snap['turn']['speed_value'] = '--'
        snap['lowest_quota'] = None
        self.assertEqual(w.composer_readout(snap), ('41.2 tok/s', '', True))
        snap['lowest_quota'] = {'pace_label':'正常用'}
        w.accept_ipc(dict(connected=True, ids=[A]))
        self.assertEqual(w.composer_readout(snap), ('41.2 tok/s', '正常用', True))
        w.tail = SimpleNamespace(prompt='')
        w._route_frame(w.host)
        snap['turn']['speed_value'] = '45.0'
        snap['lowest_quota'] = {'pace_label':'慢点用'}
        self.assertEqual(w.composer_readout(snap), ('45.0 tok/s', '慢点用', False))
        w.accept_ipc(dict(connected=False, ids=[]))
        w.accept_ipc(dict(connected=True, ids=[B]))
        self.assertEqual(w.composer_readout(snap), ('读取中', '慢点用', True))

    def test_inline_drops_cached_values_on_a_different_header_during_reconnect(self):
        w = self.widget()
        w.thread = w.confirmed_thread = w.load_target = A
        w.loading, w.proposed = False, None
        w.host = dict(hwnd=1, headers=['甲'])
        w.sessions = [dict(id=A, name='甲'), dict(id=B, name='乙')]
        w.ipc = dict(connected=True, ids=[A])
        snap = dict(turn={'speed_value':'37.0'}, session={'total_text':'6.01M'})
        w.composer_readout(snap)
        w.accept_ipc(dict(connected=False, ids=[]))
        w._route_frame(dict(hwnd=1, headers=['乙']))
        self.assertEqual(w.composer_readout(snap), ('读取中', '', True))
        w.q.put(('polled', (w.epoch, 'late old data')))
        w.pump_queue()
        self.assertEqual(w.composer_readout(snap), ('读取中', '', True))

    def test_new_local_usage_restores_a_verified_chat_even_if_ipc_stays_offline(self):
        w = self.widget()
        w.thread = w.confirmed_thread = w.load_target = A
        w.loading, w.total = False, 100
        w.host = dict(hwnd=1, headers=['甲'])
        w.sessions = [dict(id=A,name='甲')]
        w.ipc = dict(connected=True, ids=[A])
        snap = dict(turn={'speed_value':'25.0'}, session={'total_text':'100'})
        w.composer_readout(snap)
        w.accept_ipc(dict(connected=False, ids=[]))
        w.sync_performance = Mock()
        tail = SimpleNamespace(session=A, turn='t1', last_exact=None, totals={'total_tokens':100})
        RuntimeEngine.accept_tail(w, tail)
        self.assertEqual(w.composer_readout(snap), ('25.0 tok/s', '', True))
        tail.totals['total_tokens'] = 160
        RuntimeEngine.accept_tail(w, tail)
        snap['session']['total_text'] = '160'
        self.assertEqual(w.composer_readout(snap), ('25.0 tok/s', '', False))
    def test_mcp_reuses_widget_across_data_directories_and_receives_its_pid(self):
        with tempfile.TemporaryDirectory() as tmp, patch('widget_control.runtime_dir',return_value=Path(tmp)):
            home = Path(tmp) / 'home'
            sender, owner = WidgetRequests(home), WidgetRequests(home)
            select, start = Mock(), Mock()
            with patch.object(sender, 'running', return_value=True), patch('widget_control.time.sleep', side_effect=lambda _: owner.receive(select)):
                self.assertEqual(sender.send(B, start), (os.getpid(), False))
            start.assert_not_called()
            select.assert_called_once_with(B)
            self.assertEqual(list(owner.folder.iterdir()), [])

    def test_explicit_open_resumes_follow_without_showing_an_unconfirmed_chat(self):
        w = self.widget()
        w.follow = False
        w.thread = w.load_target = w.confirmed_thread = A
        w.bind = Mock()
        w.open_requested_thread(B)
        self.assertTrue(w.follow)
        self.assertTrue(w.loading)
        self.assertIsNone(w.confirmed_thread)
        w.bind.assert_called_once_with(B)
    def test_late_previous_chat_load_cannot_replace_new_chat(self):
        w=self.widget();w.q.put(('loaded',(1,A,'old')));w.q.put(('loaded',(2,B,'new')));w.pump_queue()
        self.assertEqual(w.tail,'new');self.assertFalse(w.loading);self.assertNotIn(A,w.tails)
    def test_catalog_results_from_previous_account_cannot_restore_stale_sessions(self):
        w=self.widget();w.catalog_cache=object();w.sessions=[];w.catalog_busy=True;w.notice=None
        previous=object()
        w.q.put(('catalog_event',(previous,'catalog',[dict(id=A,files=[])])))
        w.q.put(('catalog_event',(previous,'catalog_done',None)))
        w.pump_queue()
        self.assertEqual(w.sessions,[]);self.assertTrue(w.catalog_busy)
    def test_loaded_data_stays_hidden_until_current_route_is_confirmed(self):
        w=self.widget();w.confirmed_thread=None;w.q.put(('loaded',(2,B,'new')));w.pump_queue()
        self.assertTrue(w.loading);self.assertEqual(w.tail,'new')
    def test_late_poll_and_error_do_not_pollute_new_chat(self):
        w=self.widget();w.q.put(('polled',(1,'old')));w.q.put(('load_error',(1,'old failure')));w.pump_queue()
        self.assertIsNone(w.tail);self.assertIsNone(w.error)
    def test_unique_document_confirms_second_frame_but_alias_and_conflict_wait(self):
        for title, connected, ids, immediate in [('乙', False, [], True), ('乙', True, [], False),
                                                ('乙', True, [B], True), ('乙', True, [A], False),
                                                ('旧乙', False, [], False)]:
            with self.subTest(title=title, ids=ids):
                w = self.widget()
                w.thread = w.load_target = w.confirmed_thread = A
                w.sessions = [dict(id=A, name='甲'), dict(id=B, name='乙', aliases=['旧乙'])]
                w.ipc = dict(connected=connected, ids=ids)
                w.proposed = None
                w.bind = Mock()
                w._route_frame(dict(hwnd=1, document_title=title))
                w.bind.assert_not_called()
                self.assertIsNone(w.confirmed_thread)
                w._route_frame(dict(hwnd=1, document_title=title))
                if immediate:
                    w.bind.assert_called_once_with(B)
                    self.assertEqual(w.confirmed_thread, B)
                else:
                    w.bind.assert_not_called()
                    self.assertIsNone(w.confirmed_thread)

    def test_single_stale_frame_never_binds_previous_document(self):
        w = self.widget()
        w.proposed = None
        w.thread = w.load_target = w.confirmed_thread = A
        w.sessions = [dict(id=A,name='甲'),dict(id=B,name='乙')]
        w.ipc = dict(connected=False,ids=[])
        w.bind = Mock()
        for title in ('乙','甲','乙','','乙'):
            w._route_frame(dict(hwnd=1,document_title=title))
        w.bind.assert_not_called()
        w._route_frame(dict(hwnd=1,document_title='乙'))
        w.bind.assert_called_once_with(B)

    def test_switch_keeps_window_visible_and_waits_for_stable_identity(self):
        w=self.widget();w.sessions=[dict(id=A,name='甲'),dict(id=B,name='乙')]
        w.ipc=dict(connected=True,ids=[A]);w.visible=True;w.host=None;w.manual=False;w.selector=None
        w.load_target=A;w.thread=A;w.proposed=None;w.proposed_at=0;w.proposed_samples=0
        w.position=lambda frame:None;w.bind=lambda ident:setattr(w,'load_target',ident)
        frame=dict(is_codex=True,headers=['乙'],title='Codex',pid=123,hwnd=99)
        data=dict(frames=[frame],foreground_pid=123)
        w.accept_frames(data);self.assertTrue(w.loading);self.assertEqual(w.load_target,A)
        w.proposed_at-=.3;w.accept_frames(data)
        self.assertEqual(w.load_target,B);w._ui_hide.assert_not_called();self.assertTrue(w.visible)
    def test_same_process_two_native_windows_use_foreground_handle(self):
        w=self.widget();w.sessions=[];w.ipc=dict(connected=False,ids=[]);w.visible=True
        w.host=dict(hwnd=98);w.manual=True;w.follow=False;w.position=lambda frame:None
        frames=[dict(is_codex=True,pid=123,hwnd=h) for h in (98,99)]
        w.accept_frames(dict(frames=frames,foreground_pid=123,foreground_hwnd=99))
        self.assertEqual(w.host['hwnd'],99);self.assertFalse(w.manual);w._ui_hide.assert_not_called()
    def test_hidden_startup_resolves_sole_host_when_widget_has_focus(self):
        w=self.widget();w.sessions=[];w.ipc=dict(connected=False,ids=[]);w.visible=False
        w.host=None;w.manual=False;w.follow=False;w.position=lambda frame:None
        frame=dict(is_codex=True,pid=123,hwnd=99)
        w.accept_frames(dict(frames=[frame],foreground_pid=os.getpid(),foreground_hwnd=100))
        self.assertEqual(w.host['hwnd'],99);self.assertTrue(w.visible)

    def background_read(self):
        w = self.widget()
        w.thread = w.load_target = A
        w.confirmed_thread = None
        w.host, w.visible, w.tail = None, False, None
        w.route_source, w.route_status = '等待窗口', '正在识别当前对话'
        w.sessions = [dict(id=A, name='甲'), dict(id=B, name='乙', aliases=['甲'])]
        w.bind = Mock()
        w._ui_show = Mock()
        frame = dict(is_codex=True, pid=123, hwnd=99, document_title='甲')
        packet = dict(frames=[frame], targets=1, foreground_pid=4321, foreground_hwnd=77)
        return w, packet

    def test_background_document_can_confirm_before_or_after_the_requested_log_loads(self):
        for log_first in (True, False):
            with self.subTest(log_first=log_first):
                w, packet = self.background_read()
                if log_first:
                    w.q.put(('loaded', (w.epoch, A, 'log A')))
                    w.pump_queue()
                    self.assertTrue(w.loading)
                w.accept_frames(packet)
                if not log_first:
                    self.assertTrue(w.loading)
                    w.q.put(('loaded', (w.epoch, A, 'log A')))
                    w.pump_queue()
                self.assertEqual((w.thread, w.confirmed_thread, w.tail), (A, A, 'log A'))
                self.assertFalse(w.loading)
                self.assertFalse(w.app_active)
                self.assertFalse(w.visible)
                self.assertIsNone(w.host)
                w._ui_show.assert_not_called()
                w.bind.assert_not_called()

    def test_background_confirmation_expires_without_one_unique_current_document(self):
        w, packet = self.background_read()
        w.tail = 'log A'
        frame = packet['frames'][0]
        for change in (dict(frames=[dict(frame, document_title='乙')]),
                       dict(frames=[dict(frame, document_title='Codex', headers=['甲'])]),
                       dict(targets=2), dict(failures=['other window']), dict(minimized=1)):
            with self.subTest(change=change):
                w.accept_frames(packet)
                self.assertEqual(w.confirmed_thread, A)
                w.accept_frames(dict(packet, **change))
                self.assertIsNone(w.confirmed_thread)
                self.assertTrue(w.loading)
        w.sessions[0].update(name='新标题', aliases=['甲'])
        w.accept_frames(packet)
        self.assertIsNone(w.confirmed_thread)
        w.sessions[0]['name'] = w.sessions[1]['name'] = '甲'
        w.accept_frames(packet)
        self.assertIsNone(w.confirmed_thread)
        self.assertIn('同名对话', w.read_message())
        self.assertEqual(w.thread, A)
        w.bind.assert_not_called()

    def test_background_confirmation_keeps_a_real_log_error(self):
        w, packet = self.background_read()
        w.error, w.tail = '日志读取失败 · PermissionError', 'older data'
        w.accept_frames(packet)
        self.assertEqual(w.confirmed_thread, A)
        self.assertTrue(w.loading)
        self.assertIn('暂时无法打开日志', w.read_message())

    def test_account_reset_discards_prior_routing_counts_and_quotas(self):
        w=self.widget();w.views={('old',):A};w.tails={A:'old'};w.sessions=[dict(id=A)]
        w.follow=False;panel=Mock();w.selector=panel
        w.windows=[dict(remaining_percent=99)];w.meter=SimpleNamespace(home=Path('unused'))
        with patch('runtime.threading.Thread') as worker:w.reset_account()
        self.assertEqual(w.epoch,3);self.assertEqual(w.views,{});self.assertEqual(w.windows,[])
        self.assertIsNone(w.tail);self.assertIsNone(w.thread);self.assertTrue(w.loading)
        self.assertEqual(w.ipc['ids'],[]);worker.return_value.start.assert_called_once()
        self.assertTrue(w.follow);self.assertIsNone(w.selector);panel.destroy.assert_called_once()
    def test_manual_binding_keeps_loaded_data_across_host_windows(self):
        w=self.widget();w.follow=False;w.loading=False;w.tail='loaded'
        w.visible=True;w.host=dict(hwnd=98);w.manual=True;w.position=lambda frame:None
        frame=dict(is_codex=True,pid=123,hwnd=99)
        data=dict(frames=[frame],foreground_pid=123,foreground_hwnd=99)
        for _ in range(3):w.accept_frames(data)
        self.assertEqual(w.host['hwnd'],99);self.assertFalse(w.loading);self.assertEqual(w.tail,'loaded')
    def test_manual_binding_retries_transient_read_failures(self):
        w=self.widget();w.follow=False;w.error='temporary read failure';w.retry_at=10;w.load_target=A
        w.visible=True;w.host=dict(hwnd=99);w.position=lambda frame:None;w.bind=Mock()
        frame=dict(is_codex=True,pid=123,hwnd=99)
        data=dict(frames=[frame],foreground_pid=123,foreground_hwnd=99)
        with patch('runtime.time.monotonic',return_value=9):w.accept_frames(data)
        w.bind.assert_not_called()
        with patch('runtime.time.monotonic',return_value=10):w.accept_frames(data)
        w.bind.assert_called_once_with(A,manual=True)
    def test_selecting_loaded_thread_closes_picker_and_clears_route_loading(self):
        w=self.widget();w.load_target=A;w.tail='loaded';panel=Mock();w.selector=panel
        w.bind(A,manual=True)
        self.assertFalse(w.follow);self.assertFalse(w.loading);self.assertIsNone(w.selector)
        self.assertEqual(w.tail,'loaded');panel.destroy.assert_called_once()


class QtPickerTests(unittest.TestCase):
    def test_durable_search_separate_from_local_including_alias_and_invalid_snapshot(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        from hud_qt import QtHUDWindow
        import json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/'summary.json'
            source.write_text(json.dumps([dict(hostId='durable', id=A, alias='DemoProject', title='',
                                               model='example', reasoningEffort='medium',
                                               turn=dict(startedAt=1700000000,durationMs=12345))]))
            with patch.dict(os.environ,ASTRA_DURABLE_SNAPSHOT=str(source)):
                w = QtHUDWindow(home=root/'home',data=root/'data',start_services=False)
                try:
                    w.sessions=[dict(id=A,name='DemoProject',aliases=['Original'],project='LocalFolder')]
                    w.choose()
                    picker=w.selector
                    picker._search.setText('DemoProject')
                    self.assertEqual(picker._list.count(),2)
                    item=picker._list.item(1)
                    self.assertEqual(item.data(Qt.UserRole),'durable/'+A)
                    with patch.object(w,'bind') as bind:
                        picker._pick_item(item)
                        app.processEvents()
                        self.assertIn('example', picker._details.text())
                        self.assertIn('12.3s', picker._details.text())
                        self.assertIn('2023', picker._details.text())
                        self.assertIn('历史快照', picker._details.text())
                        bind.assert_not_called()
                    for term in ['localfolder','original', 'durable']:
                        picker._search.setText(term)
                        self.assertEqual(picker._list.count(),1)
                        self.assertTrue(picker._list.item(0).data(Qt.UserRole))
                    source.write_bytes(b'['+b' '*262144+b']')
                    picker._load_snapshot(source)
                    self.assertFalse(picker._snapshot)
                    self.assertIn('256 KiB',picker._details.text())
                    picker._search.setText('LocalFolder')
                    self.assertEqual(picker._list.item(0).data(Qt.UserRole),A)
                    w.durable_sessions[B]='Remote'
                    with patch('runtime.threading.Thread'):
                        w.reset_account()
                    self.assertFalse(w.durable_sessions)
                    self.assertIsNone(w.selector)
                finally:
                    w.close()
                    w.meter.db.close()
                    w.deleteLater()
                    app.processEvents()

    def test_qt_picker_reorders_safely_filters_empty_queries_and_closes_on_account_reset(self):
        import importlib.util
        if not importlib.util.find_spec('PySide6'):
            self.skipTest('PySide6 not installed')
        from PySide6.QtCore import QEvent, QLocale, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')):
                w = QtHUDWindow(home=root / 'home', data=root / 'data', start_services=False)
            try:
                w.sessions = [dict(id=A, name='甲对话'), dict(id=B, name='乙对话')]
                w.thread = A
                w.follow = True
                w.show_overlay()
                app.processEvents()

                # 打开后即便后台目录重排，点击首项仍按该行锁定的会话 ID 绑定
                w.choose()
                picker = w.selector
                self.assertIsNotNone(picker)
                self.assertEqual(picker._list.count(), 2)
                self.assertIn('当前', picker._list.item(0).text())
                w.sessions = [dict(id=B, name='乙对话'), dict(id=A, name='甲对话')]
                with patch.object(w, 'bind') as bind:
                    picker._pick_item(picker._list.item(0))
                    app.processEvents()
                    bind.assert_called_once_with(A, manual=True)
                self.assertIsNone(w.selector)

                # 搜索无匹配时占位项不可选中，目录突发新增也不会被空项误点选中
                w.follow = False
                w.choose()
                picker = w.selector
                self.assertIn('恢复自动跟随', picker._follow_btn.text())
                picker._search.setText('不存在的标题')
                app.processEvents()
                self.assertEqual(picker._list.count(), 1)
                empty_item = picker._list.item(0)
                self.assertEqual(empty_item.flags(), Qt.NoItemFlags)
                w.sessions.append(dict(id='00000003-0000-7000-8000-000000000003', name='新会话'))
                with patch.object(w, 'bind') as bind:
                    picker._pick_item(empty_item)
                    app.processEvents()
                    bind.assert_not_called()
                QTest.keyClick(picker, Qt.Key_Escape)
                app.processEvents()
                self.assertIsNone(w.selector)

                # 切换账号重置状态时自动关闭正在打开的 Qt 对话选择器
                w.choose()
                self.assertIsNotNone(w.selector)
                with patch('runtime.threading.Thread'):
                    w.reset_account()
                app.processEvents()
                self.assertIsNone(w.selector)
                self.assertTrue(w.follow)
            finally:
                w._ui_close_selector()
                w.meter.db.close()
                w.close()
                w.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)


class TkPickerTests(unittest.TestCase):
    def widget(self):
        from tk_hud import Widget
        w = Widget.__new__(Widget)
        w.root = Mock()
        w.show_overlay = Mock()
        w.selector = None
        return w

    def test_picker_uses_displayed_ids_after_catalog_reorders(self):
        w=self.widget();w.sessions=[dict(id=A,name='甲'),dict(id=B,name='乙')];w.bind=Mock()
        with patch('tk_hud.tk.Toplevel') as panel,patch('tk_hud.tk.Label'),patch('tk_hud.ttk.Combobox') as combo,patch('tk_hud.ttk.Button') as button:
            combo.return_value.current.return_value=0
            w.choose()
            panel.return_value.transient.assert_called_once_with(w.root)
            select=button.call_args.kwargs['command']
            w.sessions=[dict(id=B,name='乙'),dict(id=A,name='甲')]
            select()
            w.bind.assert_called_once_with(A,manual=True)
    def test_empty_picker_cannot_select_newly_discovered_thread(self):
        w=self.widget();w.sessions=[];w.bind=Mock()
        with patch('tk_hud.tk.Toplevel'),patch('tk_hud.tk.Label'),patch('tk_hud.ttk.Combobox') as combo,patch('tk_hud.ttk.Button') as button:
            combo.return_value.current.return_value=-1
            w.choose();w.sessions=[dict(id=A,name='甲')]
            button.call_args.kwargs['command']()
            w.bind.assert_not_called()

if __name__=='__main__':unittest.main()
