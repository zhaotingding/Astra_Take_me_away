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
from test_costs import state
from test_telemetry import amount, end, obj, raw, start
from turn_stats import turn_metrics


class TurnStatsTests(unittest.TestCase):
    def setUp(self):
        self.t = SessionTelemetry('unused', 's1')
        self.t.consume(start())

    def test_first_turn_live_trace_rolls_and_resets_without_fabricating_gaps(self):
        from hud_model import display_options
        t = self.t
        trace = t.live_trend
        row = t.turns['t1']
        def poll(second, output, rate=None, tool=False):
            trace.observe(row, dict(turn_id='t1', output_tokens=output, model_tokens_per_second=rate,
                                    tokens_per_second=output/second if output else None,
                                    timing=dict(elapsed_ms=second*1000, tool_wait=tool)))
        poll(2,0)
        self.assertEqual(trace.series(60,'model'),[])
        poll(3,120,40)
        poll(3,121,40.3)
        poll(4,121,40.3,True)
        poll(5,0)
        poll(6,200,44)
        pts = trace.series(60,'model')
        self.assertEqual([p['rate'] for p in pts], [40.3,40.3,None,44])
        self.assertTrue(pts[1]['held'] and pts[1]['tool'])
        self.assertFalse(pts[2]['valid'])
        self.assertEqual(trace.series(60,'total')[1]['rate'],121/4)
        for second in range(7,420):
            poll(second,second*50,50)
        self.assertEqual(len(trace.points),301)
        for span in (30,60,120,300):
            points=trace.series(span,'model')
            self.assertEqual((points[0]['second'],points[-1]['second']),(419-span,419))
        trace.observe(row,dict(turn_id='t2'))
        self.assertFalse(trace.points)
        self.assertNotIn('trend_seconds', display_options({'trend_seconds': '30'}))
        self.assertNotIn('ring_color', display_options({'ring_color':'invalid'}))

    def test_reopen_single_completed_turn_restores_measured_points(self):
        t = self.t
        row = t.turns['t1']
        ms = round(row.start*1000)
        for second, amount_out in [(7,100),(11,120)]:
            t.consume(obj('event_msg',dict(type='item_completed',item=dict(type='AgentMessage'),
                           started_at_ms=ms+(second-2)*1000,completed_at_ms=ms+second*1000),second))
            t.consume(raw('r'+str(second),s=second,a=amount(o=amount_out)))
        t.consume(end(ms=11000,s=11))
        perf = t.performance()
        perf['timing'] = turn_metrics(t)
        t.live_trend.observe(row,perf)
        self.assertEqual([p['rate'] for p in t.live_trend.series(60,'model')],[50,55])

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
        from test_telemetry import snap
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
