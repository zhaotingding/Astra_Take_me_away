"""使用隔离事件验证时间、速度倍率和上下文口径。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from costs import estimate
from hud_model import speed_label
from telemetry import SessionTelemetry
from hud_fixtures import amount, end, obj, raw, snap, start, state
from turn_stats import turn_metrics


class TurnStatsTests(unittest.TestCase):
    def setUp(self):
        self.t = SessionTelemetry('unused', 's1')
        self.t.consume(start())

    def test_sparse_clock_allocation_and_late_events_are_isolated(self):
        from telemetry import TurnRecord
        a, b = TurnRecord(), TurnRecord()
        for key in ('calls', 'names', 'started', 'spans', 'model_spans', 'output_spans'):
            self.assertIsNone(getattr(a.clock, key))
        a.clock.item(dict(type='item_completed', item=dict(type='AgentMessage'),
                          started_at_ms=1000, completed_at_ms=3000))
        self.assertEqual(a.clock.output_spans, {(1000, 3000)})
        self.assertIsNone(a.clock.started)
        self.assertIsNone(b.clock.output_spans)
        a.clock.call('function_call_output', 'late', 4, None)
        a.clock.call('function_call', 'late', 3, None)
        a.start, a.complete, a.duration_ms = 1, True, 4000
        self.assertEqual(a.clock.values(a, 5)['tool_ms'], 1000)
        self.assertIsNone(b.clock.calls)

    def test_exact_request_supersedes_only_fallback_price_samples(self):
        t = self.t
        t.consume(snap())
        row = t.turns['t1']
        t.consume(raw(a={'output_tokens': 3}))
        self.assertEqual(len(row.price_fallback), 1)
        t.consume(raw())
        self.assertFalse(row.price_fallback)
        t.consume(snap(amount(200,40),3))
        self.assertFalse(row.price_fallback)
        self.assertEqual(row.fallback['output_tokens'], 40)
        self.assertEqual(t.outputs, 20)
        self.assertTrue(row.fallback_observed)

    def test_packed_history_accepts_late_tool_return_and_new_output(self):
        t = self.t
        for i in range(24):
            self.message(i*100, i*100+80)
        t.consume(obj('response_item',dict(type='function_call',call_id='late',name='exec'),4))
        t.consume(raw(s=8))
        t.consume(end())
        row = t.turns['t1']
        self.assertIsNone(t.completed_performance('t1')['model_tokens_per_second'])
        self.assertIsInstance(row.clock._packed, bytes)
        t.consume(obj('response_item',dict(type='function_call_output',call_id='late',turn_id='t1'),6))
        self.message(6100,7800)
        self.assertEqual(row.clock.values(row,row.end)['tool_ms'],2000)
        self.assertEqual(len(row.clock.output_spans),25)
        self.assertEqual(row.clock.names['late'],'exec')
        self.assertEqual(t.completed_performance('t1')['output_tokens'],20)
        self.assertEqual(row.clock.values(row,row.end)['tool_ms'],2000)

    def test_completed_timing_stays_packed_and_invalidates_after_late_events(self):
        from unittest.mock import patch
        from turn_stats import TurnClock
        for i in range(24):
            self.message(i*100, i*100+80)
        self.t.consume(obj('response_item',dict(type='function_call',call_id='a'),4))
        self.t.consume(end())
        first = turn_metrics(self.t)
        self.assertIsNone(first['tool_ms'])
        first['tool_ms'] = 1
        clock = self.t.turns['t1'].clock
        self.assertIsInstance(clock._packed, bytes)
        with patch.object(TurnClock, '_restore', side_effect=AssertionError('unnecessary restore')):
            self.assertIsNone(turn_metrics(self.t)['tool_ms'])
        self.t.consume(obj('response_item',dict(type='function_call_output',call_id='a',turn_id='t1'),6))
        self.assertEqual(turn_metrics(self.t)['tool_ms'], 2000)
        self.assertIsInstance(clock._packed, bytes)
        self.t.consume(start('next', 12))
        self.assertIsNone(turn_metrics(self.t)['tool_ms'])
        self.assertEqual(turn_metrics(self.t)['average_ms'], 10000)

    def test_request_index_and_fingerprints_follow_valid_and_late_usage(self):
        t = self.t
        t.consume(raw('a', a={'output_tokens': 2}, system_fingerprint='fp-1'))
        row = t.turns['t1']
        self.assertFalse(row.requests)
        t.consume(raw('a', system_fingerprint='fp-2'))
        t.consume(raw('a', system_fingerprint='fp-1'))
        self.assertEqual(row.requests, {'a'})
        self.assertEqual(row.fingerprints, {'fp-1', 'fp-2'})
        self.assertEqual(len(row.output_samples), 1)
        self.assertFalse(row.unmeasured_requests)

    def message(self, begin_ms, end_ms):
        base = round(self.t.turns['t1'].start * 1000)
        self.t.consume(obj('event_msg', dict(type='item_completed',item=dict(type='AgentMessage'),
                          started_at_ms=base+begin_ms,completed_at_ms=base+end_ms),end_ms/1000))

    def test_batched_tool_arguments_do_not_inflate_the_first_live_sample(self):
        base = self.t.turns['t1'].start
        self.t.consume(obj('response_item',dict(type='function_call',call_id='cmd',
            internal_chat_message_metadata_passthrough=dict(create_time=base+6.982)),7.154))
        self.message(7081,7147)
        self.t.consume(raw(s=7.155,a=amount(o=160)))
        for now in (8,38):
            perf = self.t.performance(now=base+now)
            self.assertIsNone(perf['model_tokens_per_second'])
            self.assertEqual(perf['rate_method'],'calibrating')
            self.assertNotIn('generation_ms',perf)
        # 工具结束时间缺失时，已完成轮次不再借用残缺的生成区间。
        self.t.consume(end(ms=40000,s=40))
        done = self.t.completed_performance('t1')
        self.assertEqual(done['rate_method'],'total')
        self.assertIsNone(done['model_tokens_per_second'])
        self.assertEqual(done['tokens_per_second'],4)

    def test_batched_answer_falls_back_for_display_and_cached_history(self):
        from hud_model import build_hud_snapshot, recent_turn_history
        base = self.t.turns['t1'].start
        self.message(28248,28714)
        self.t.consume(raw(s=28.719,a=amount(o=1008)))
        perf = self.t.performance(now=base+42)
        self.assertEqual(perf['rate_method'],'calibrating')
        self.t.consume(end(ms=29000,s=29))
        for _ in range(2):
            point = recent_turn_history(self.t)[0][0]
            self.assertEqual(point['rate_method'],'non_tool')
            self.assertAlmostEqual(point['rate'],1008/29)
        perf = self.t.performance()
        snap = build_hud_snapshot(thread='s1',tail=self.t,rate=perf['model_tokens_per_second'],
                                  performance=perf)
        self.assertEqual(snap['header']['status_label'],'耗时估算')
        self.assertEqual(snap['turn']['speed_value'],'~34.8')
        self.assertEqual(snap['turn']['estimate_ms'],29000)
        total = build_hud_snapshot(thread='s1',tail=self.t,rate=perf['tokens_per_second'],
                                   rate_mode='total',performance=perf)
        self.assertEqual(total['turn']['speed_value'],'34.8')
        self.assertEqual(total['turn']['sparkline'][0]['basis'],'total')

    def test_delayed_first_batch_uses_matching_increment_and_tool_boundaries(self):
        from hud_model import recent_turn_history, build_hud_snapshot
        from runtime import RuntimeEngine
        from rate_filter import StableRate
        base = self.t.turns['t1'].start
        w = RuntimeEngine()
        w.thread, w.epoch, w.rate_filter, w.display_options = 's1', 1, StableRate(), {}
        self.message(51410,51565)
        self.t.consume(obj('response_item',dict(type='function_call',call_id='cmd'),51.565))
        self.t.consume(raw(s=52.402,a=amount(o=155)))
        w.performance = self.t.performance(now=base+53)
        w.select_rate()
        self.assertIsNone(w.rate)
        snap = build_hud_snapshot(thread='s1',tail=self.t,rate=w.rate,performance=w.performance)
        self.assertEqual(snap['header']['status_label'],'测速校准中')
        self.t.consume(obj('response_item',dict(type='function_call_output',call_id='cmd'),55.378))
        self.message(61700,61900)
        self.t.consume(raw('next',s=62,a=amount(o=152)))
        self.message(85653,85924)
        self.t.consume(raw('last',s=85.966,a=amount(o=611)))
        w.performance = self.t.performance(now=base+94)
        w.select_rate()
        self.assertAlmostEqual(w.rate,763000/30588)
        self.assertEqual(w.performance['estimate_tokens'],763)
        self.assertEqual(w.performance['output_tokens'],918)
        self.t.consume(end(ms=96000,s=96))
        self.assertAlmostEqual(recent_turn_history(self.t)[0][0]['rate'],w.rate)
        self.assertEqual(self.t.performance()['tokens_per_second'],918/96)

    def test_short_but_well_observed_high_speed_is_not_capped(self):
        self.message(20,420)
        self.t.consume(raw(s=.425,a=amount(o=480)))
        self.t.consume(end(ms=430,s=.43))
        perf = self.t.completed_performance('t1')
        self.assertEqual(perf['model_tokens_per_second'],1200)
        self.assertEqual(perf['rate_method'],'generation')

    def test_tiny_paired_subset_cannot_represent_an_entire_turn(self):
        self.message(2000,6000)
        self.t.consume(raw(s=6,a=amount(o=40)))
        self.t.consume(raw('next',s=10,a=amount(o=460)))
        self.t.consume(end(ms=10000,s=10))
        self.assertEqual(self.t.performance()['model_tokens_per_second'],50)

    def test_long_tool_wait_does_not_invalidate_well_timed_output(self):
        self.message(0,2000)
        self.t.consume(raw(s=2,a=amount(o=200)))
        self.t.consume(obj('response_item',dict(type='function_call',call_id='cmd'),2))
        self.t.consume(obj('response_item',dict(type='function_call_output',call_id='cmd'),120))
        self.t.consume(end(ms=120000,s=120))
        perf=self.t.performance()
        self.assertEqual(perf['rate_method'],'generation')
        self.assertEqual(perf['model_tokens_per_second'],100)

    def test_parallel_tool_arguments_can_outlast_non_tool_estimate(self):
        base = self.t.turns['t1'].start
        for key,begin,finish in [('a',0,3),('b',3,9)]:
            self.t.consume(obj('response_item',dict(type='function_call',call_id=key,
                           internal_chat_message_metadata_passthrough=dict(create_time=base+begin)),finish))
            self.t.consume(raw(key,s=finish,a=amount(o=(finish-begin)*50)))
        for key in ('a','b'):
            self.t.consume(obj('response_item',dict(type='function_call_output',call_id=key),10))
        self.t.consume(end(ms=10000,s=10))
        self.assertEqual(self.t.performance()['model_tokens_per_second'],50)

    def test_call_spans_and_nested_events_count_once(self):
        events = [start(), obj('response_item', dict(type='custom_tool_call', call_id='cmd'), 1),
                  obj('response_item', dict(type='function_call', call_id='mcp'), 3),
                  obj('response_item', dict(type='custom_tool_call_output', call_id='cmd'), 5),
                  obj('response_item', dict(type='function_call_output', call_id='mcp'), 6)]
        ms = round(self.t.turns['t1']['start'] * 1000)
        events.append(obj('event_msg', dict(type='item_completed', item=dict(type='CommandExecution'),
                                           started_at_ms=ms+2000, completed_at_ms=ms+4000), 6))
        events.append(end(ms=10000))
        events[-1]['payload']['time_to_first_token_ms'] = 345
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'events.jsonl'
            path.write_text(''.join(json.dumps(e)+'\n' for e in events), encoding='utf-8')
            t = SessionTelemetry(path, 's1').poll()
        result = turn_metrics(t)
        self.assertEqual((result['tool_ms'], result['model_ms'], result['ttft_ms']), (5000, 5000, 345))
        self.assertFalse(result['approximate'])

    def test_live_delay_and_missing_tool_end(self):
        ms = round(self.t.turns['t1']['start'] * 1000)
        self.t.consume(obj('event_msg', dict(type='item_completed', item=dict(type='AgentMessage'),
                                             started_at_ms=ms+250, completed_at_ms=ms+460), 1))
        self.assertEqual(turn_metrics(self.t)['ttft_ms'], 250)
        self.assertTrue(turn_metrics(self.t)['approximate'])
        self.t.consume(obj('response_item', dict(type='function_call', call_id='unpaired'), 2))
        self.t.consume(end(ms=7000))
        self.assertIsNone(turn_metrics(self.t)['tool_ms'])
        self.assertIsNone(turn_metrics(self.t)['model_ms'])

    def test_parallel_waits_exclude_concurrent_model_intervals_and_change_trend_basis(self):
        from hud_model import recent_turn_history
        ms = self.t.turns['t1'].start*1000
        for action, ident, at in [('function_call','a',2),('function_call','b',4),
                                  ('function_call_output','a',6),('function_call_output','b',8)]:
            self.t.consume(obj('response_item',dict(type=action,call_id=ident),at))
        self.t.consume(raw(a=amount(o=200)))
        self.t.consume(end())
        self.assertEqual(self.t.completed_performance('t1')['tokens_per_second'],20)
        self.assertEqual(recent_turn_history(self.t)[0][0]['rate'],50)
        self.assertEqual(recent_turn_history(self.t,rate_mode='total')[0][0]['rate'],20)
        # 迟到的推理事件与工具重叠 1 秒，须补回模型时间并使曲线缓存失效。
        self.t.consume(obj('event_msg',dict(type='item_completed',item=dict(type='Reasoning'),
            started_at_ms=ms+3000,completed_at_ms=ms+4000),4))
        self.assertEqual(turn_metrics(self.t)['tool_ms'],5000)
        self.assertEqual(recent_turn_history(self.t)[0][0]['rate'],40)

    def test_live_wait_freezes_model_rate_and_resumes_without_cross_turn_leak(self):
        from rate_filter import StableRate
        from turn_stats import model_rate
        start_at = self.t.turns['t1'].start
        self.t.consume(obj('response_item',dict(type='function_call',call_id='a',name='exec'),2))
        row = self.t.turns['t1']
        row.elapsed_anchor = None
        for elapsed in (3, 300, 3600):
            stats = row.clock.values(row,start_at+elapsed)
            self.assertTrue(stats['tool_wait'])
            self.assertEqual(stats['tool_names'],['exec'])
            self.assertEqual(model_rate(100,stats),50)
        filt=StableRate()
        running='recorded_lower_bound'
        self.assertEqual(filt.update('a',48,running,now=1,output=100),48)
        self.assertEqual(filt.update('a',50,running,now=8,hold=True,output=100),48)
        self.assertEqual(filt.update('a',50,running,now=9,hold=True,output=101),50)
        self.assertIsNone(filt.update('b',None,running,now=10,hold=True,output=0))
        self.t.consume(obj('response_item',dict(type='function_call_output',call_id='a'),7))
        self.assertFalse(row.clock.values(row,start_at+9)['tool_wait'])
        self.assertEqual(model_rate(100,row.clock.values(row,start_at+9)),25)

    def test_thinking_holds_last_output_sample_but_new_usage_can_lower_the_rate(self):
        from runtime import RuntimeEngine
        from rate_filter import StableRate
        w = RuntimeEngine()
        w.thread, w.epoch, w.rate_filter, w.display_options = 's1', 1, StableRate(), {}
        base = self.t.turns['t1'].start
        def display(seconds, mode='model'):
            w.performance = self.t.performance(now=base+seconds)
            w.display_options['rate_mode'] = mode
            w.select_rate()
            return w.rate
        self.t.consume(obj('response_item', dict(type='function_call', call_id='one'), 2))
        self.t.consume(obj('response_item', dict(type='function_call_output', call_id='one'), 4))
        self.t.consume(raw(s=10,a=amount(o=400)))
        self.assertEqual(display(10),50)
        self.t.consume(obj('response_item',dict(type='function_call',call_id='two'),12))
        self.t.consume(obj('response_item',dict(type='function_call_output',call_id='two'),17))
        self.t.consume(raw(s=18,a=amount(o=400)))  # 同一 response_id 的镜像
        self.assertEqual(display(20),50)
        self.assertEqual(display(40,'total'),10)
        w.rate_filter = StableRate()  # 中途重开
        self.assertEqual(display(40),50)
        self.t.consume(raw(rid='r2',s=47,a=amount(o=400)))
        self.assertEqual(display(49),20)
        self.t.consume(end(ms=57000,s=57))
        self.assertEqual(display(58),16)
        self.t.consume(start('t2',58))
        self.assertIsNone(display(60))

    def test_delayed_snapshot_without_tool_timing_uses_last_output_boundary(self):
        self.t.consume(snap(a=amount(o=20),s=2))
        self.t.consume(snap(a=amount(o=20),s=22))
        base=self.t.turns['t1'].start
        perf=self.t.performance(now=base+40)
        self.assertEqual(perf['tokens_per_second'],.5)
        self.assertEqual(perf['sample_tokens_per_second'],10)
        self.assertIsNone(perf['model_tokens_per_second'])
        self.assertEqual(perf['sample_age_ms'],38000)

    def test_generation_windows_exclude_initial_and_followup_waits(self):
        from hud_model import recent_turn_history
        start_at = self.t.turns['t1'].start
        def window(a,b,kind='AgentMessage'):
            self.t.consume(obj('event_msg',dict(type='item_completed',item=dict(type=kind),
                started_at_ms=round((start_at+a)*1000),completed_at_ms=round((start_at+b)*1000)),b))
        window(26,28)
        self.t.consume(obj('response_item',dict(type='custom_tool_call',call_id='cmd',
            internal_chat_message_metadata_passthrough=dict(create_time=start_at+28)),30))
        self.t.consume(raw(s=31,a=amount(o=300)))
        self.assertAlmostEqual(self.t.performance(now=start_at+31)['model_tokens_per_second'],75)
        self.t.consume(obj('response_item',dict(type='custom_tool_call_output',call_id='cmd'),35))
        window(44,46,'Reasoning')
        window(46,50)
        self.assertAlmostEqual(self.t.performance(now=start_at+50)['model_tokens_per_second'],75)
        self.t.consume(raw('next',s=51,a=amount(o=300)))
        self.t.consume(raw('next',s=52,a=amount(o=300)))
        self.assertEqual(self.t.performance(now=start_at+52)['model_tokens_per_second'],60)
        self.t.consume(obj('event_msg',dict(type='item_completed',item=dict(type='Reasoning'),
            started_at_ms=start_at*1000+52000,completed_at_ms=start_at*1000+52001),53))
        self.t.consume(raw('unpaired',s=53,a=amount(o=209)))
        self.t.consume(end(ms=55000,s=55))
        perf=self.t.performance()
        self.assertEqual((perf['timed_output'],perf['generation_ms']),(600,10000))
        self.assertEqual(perf['model_tokens_per_second'],60)
        self.assertAlmostEqual(perf['tokens_per_second'],809/55)
        self.assertEqual(recent_turn_history(self.t)[0][0]['rate'],60)

    def test_cross_minute_requests_share_one_point_and_deduplicated_cost(self):
        from hud_model import recent_turn_history
        # 两个请求跨过分钟边界。第二条的镜像不能多记费用或给曲线再添一点。
        self.t.consume(obj('turn_context', dict(turn_id='t1', model='gpt-a', service_tier='default'), 1))
        self.t.consume(obj('response_item', dict(type='function_call', call_id='wait'), 5))
        self.t.consume(raw('a', s=5, a=amount(i=1_000_000, c=500_000, o=100_000)))
        self.t.consume(obj('response_item', dict(type='function_call_output', call_id='wait'), 60))
        second = raw('b', s=64, a=amount(i=1_000_000, c=500_000, o=100_000))
        self.t.consume(second)
        self.t.consume(second)
        self.t.consume(end(ms=65000, s=65))
        self.assertEqual(estimate(self.t, state())['turn'], '$16.40')
        self.assertEqual(len(self.t.requests), 2)
        for mode, seconds in [('model', 10), ('total', 65), ('model', 10)]:
            points, count = recent_turn_history(self.t, rate_mode=mode)
            self.assertEqual((count, len(points), points[0]['turn_id']), (1, 1, 't1'))
            self.assertEqual(points[0]['basis'], mode)
            self.assertAlmostEqual(points[0]['rate'], 200000/seconds)
        self.assertEqual(turn_metrics(self.t)['tool_ms'], 55000)

    def test_zero_or_invalid_model_time_falls_back_to_total(self):
        from hud_model import recent_turn_history
        self.t.consume(raw(a=amount(o=200)))
        self.t.consume(obj('response_item',dict(type='function_call',call_id='a'),0))
        self.t.consume(end())
        for finished in (False,True):
            if finished:
                self.t.consume(obj('response_item',dict(type='function_call_output',call_id='a'),10))
            point=recent_turn_history(self.t)[0][0]
            self.assertEqual((point['basis'],point['rate']),('total',20))

    def test_mean_of_last_ten_excludes_running_and_invalid(self):
        for i in range(12):
            self.t.consume(start(str(i), i*3))
            self.t.consume(end(str(i), 1000*(i+1), i*3+2))
        self.t.consume(start('active', 38))
        stats = turn_metrics(self.t)
        self.assertEqual((stats['average_count'], stats['average_ms']), (10, 7500))
        self.t.consume(end('active', 5000, 44, error='aborted'))
        stats = turn_metrics(self.t)
        self.assertEqual((stats['average_count'], stats['average_ms']), (9, 8000))

    def test_active_window_not_cumulative_and_resets_on_compaction(self):
        def window(at, used):
            info = dict(last_token_usage=amount(used-10, 10, 20), total_token_usage=amount(5000, 800),
                        model_context_window=1000)
            self.t.consume(obj('event_msg', dict(type='token_count', info=info), at))
        window(2, 800)
        self.assertEqual(self.t.window_usage['percent'], 80)
        self.t.consume(obj('compacted', {}, 3))
        self.assertIsNone(self.t.window_usage)
        window(4, 200)
        window(2, 800)
        self.assertEqual(self.t.window_usage, dict(used=200, limit=1000, free=800, percent=20,
                                                   cached=20, fresh=170, output=10))
        self.assertEqual(len(self.t.compactions), 1)

    def test_fast_allowance_and_payg_are_separate(self):
        self.t.rate_limits = {'plan_type': 'pro'}
        self.t.consume(obj('turn_context', dict(model='gpt-a', service_tier='priority', turn_id='t1'), 1))
        self.t.consume(raw(s=2))
        cost = estimate(self.t, state())
        self.assertEqual(cost['speed_mode'], dict(tier='fast', included='2.5', payg='2'))
        self.assertEqual(self.t.turn_usage()['output_tokens'], 20)
        changed = raw('other', s=4)
        changed['payload']['service_tier'] = 'default'
        self.t.consume(changed)
        self.assertEqual(estimate(self.t, state())['speed_mode']['tier'], 'mixed')

    def test_speed_is_not_inferred_from_reasoning_effort(self):
        self.t.consume(obj('turn_context', dict(model='gpt-a', effort='high', turn_id='t1'), 1))
        self.t.consume(raw(s=2))
        self.assertEqual(speed_label(estimate(self.t, state())['speed_mode'])[0], '速度档未知')
        self.assertEqual(speed_label(dict(tier='fast', included='2', payg='2'))[0], '快速 · 用量 ×2')
