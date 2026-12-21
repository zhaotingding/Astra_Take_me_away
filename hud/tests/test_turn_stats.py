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
