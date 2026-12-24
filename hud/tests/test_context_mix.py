"""分项估算只处理合成日志，在本地证明去重、时间边界和压缩行为。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from context_mix import count_item, local_encoder
from hud_model import context_rows, context_segments, context_tooltip
from telemetry import SessionTelemetry
from test_telemetry import obj, amount, raw


def message(role, tags, text):
    return dict(type='message', role=role,
                content=[dict(type='input_text', text=t) for t in text],
                internal_chat_message_metadata_passthrough=dict(content_item_kinds=tags))


def snapshot(seconds, size=1000):
    last = amount(i=size-10, c=0, o=10)
    return obj('event_msg', dict(type='token_count', info=dict(
        total_token_usage=amount(i=6000), last_token_usage=last, model_context_window=2000)), seconds)


class ContextMixTests(unittest.TestCase):
    def test_multiple_sources_skip_superseded_text_but_keep_history(self):
        from test_telemetry import start, end
        from turn_stats import turn_metrics
        from costs import estimate
        from astra_watch import watch_turn
        before = [start(), obj('turn_context', dict(turn_id='t1', model='gpt-a', effort='high'),1),
                  obj('response_item', dict(type='additional_tools',tools=[dict(name='note')]),1),
                  obj('response_item', message('user', [], ['first question']),2),
                  obj('response_item', dict(type='function_call',call_id='a',arguments='{}'),3),
                  obj('response_item', dict(type='function_call_output',call_id='a',output='old '*4000),4),
                  raw(s=5), end(ms=6000,s=6)]
        after = [obj('compacted',dict(replacement_history=[message('developer',[],['summary'])]),7),
                 obj('response_item',message('user',[],['new']),8),snapshot(9)]
        reference = SessionTelemetry('unused','s1')
        for event in before+after:
            reference.consume(event)
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder)/name for name in ('a.jsonl','b.jsonl')]
            for path,events in zip(paths,(before,after)):
                path.write_text(''.join(json.dumps(event)+'\n' for event in events))
            with patch('telemetry.count_item',wraps=count_item) as count:
                result = SessionTelemetry(paths,'s1').poll()
                self.assertEqual([c.args[0]['type'] for c in count.call_args_list],['additional_tools','message'])
            for extract in (lambda t:t.totals, lambda t:t.context_mix.snapshot, turn_metrics,
                            lambda t:t.turns['t1']['questions'], lambda t:estimate(t,({},set())),
                            lambda t:watch_turn(t,'t1')):
                self.assertEqual(extract(result),extract(reference))

    def test_first_paint_precedes_tokenization_and_preserves_all_boundaries(self):
        events = [
            obj('response_item', dict(type='additional_tools',tools=[dict(name='note')]),1),
            obj('response_item', message('user', [], ['old '*500]),2),
            obj('compacted', dict(replacement_history=[message('developer', [], ['summary'])]),3),
            obj('response_item', message('assistant', [], ['answer']),4),
            raw(s=5), snapshot(6),
            obj('response_item', message('user', [], ['following message']),7),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'test.jsonl'
            path.write_text(''.join(json.dumps(event)+'\n' for event in events))
            reference = SessionTelemetry(path, 's1').poll()
            with patch('telemetry.count_item', side_effect=AssertionError('blocking tokenization')):
                staged = SessionTelemetry(path, 's1').poll(defer_context=True)
            self.assertEqual(staged.totals, reference.totals)
            self.assertEqual(staged.window_usage, reference.window_usage)
            self.assertTrue(staged.mix_pending)
            self.assertIsNone(staged.context_mix.snapshot)
            self.assertTrue(staged.finish_context(lambda: False))
            self.assertFalse(staged.mix_pending)
            self.assertEqual(vars(staged.context_mix), vars(reference.context_mix))
            with path.open('a') as stream:
                stream.write(json.dumps(snapshot(8))+'\n')
            self.assertEqual(vars(staged.poll().context_mix), vars(reference.poll().context_mix))
            self.assertIsNone(SessionTelemetry(path, 's1').poll(defer_context=True, cancelled=lambda:True))
            stale = SessionTelemetry(path, 's1').poll(defer_context=True)
            self.assertFalse(stale.finish_context(lambda: True))
            self.assertIsNone(stale.context_mix.snapshot)

    def test_rank_colors_follow_quantity_and_small_categories_survive(self):
        counts = dict(tools=30, rules=40, system=10, messages=20, other=50)
        ctx = dict(used=150, limit=1000, free=850)
        snap = dict(context_window=ctx, context_mix=dict(counts=counts, overflow=False))
        for dark in (True, False):
            rows = context_rows(snap, dark)
            self.assertEqual([r[0] for r in rows], ['other','rules','tools','messages','system','free'])
            self.assertEqual(len({r[2] for r in rows}), 5)
            self.assertEqual(rows[3][2], rows[4][2])
            segments = context_segments(rows, ctx, 'used', 'free')
            self.assertEqual([(r[0], r[3]) for r in segments],
                             [('other',50), ('rules',40), ('tools',30), ('rest',30), ('free',850)])
            self.assertEqual(sum(r[3] for r in segments), ctx['limit'])
            self.assertIn('2 项', segments[3][1])
        first_color = context_rows(snap)[0][2]
        counts.update(other=10, system=50)
        self.assertEqual(context_rows(snap)[0][0], 'system')
        self.assertEqual(context_rows(snap)[0][2], first_color)

    def test_context_bar_fallback_and_tied_ranks(self):
        ctx = dict(used=60, limit=100, free=40)
        mix = dict(counts=dict(tools=30, messages=30), overflow=False)
        rows = context_rows(dict(context_window=ctx, context_mix=mix))
        self.assertEqual([x[0] for x in context_segments(rows, ctx, 'u', 'f')],
                         ['messages', 'tools', 'free'])
        self.assertEqual(context_segments([], ctx, 'u', 'f'),
                         [('used','已使用','u',60), ('free','剩余空间','f',40)])
        self.assertIn('<0.01%', context_tooltip('rules', '规则', 1, 828400))

    def test_overflow_keeps_top_categories_and_raw_estimates(self):
        ctx = dict(used=55722, limit=258400, free=202678)
        counts = dict(exchange=30000, messages=16800, tools=6600, system=4800, skills=1800)
        raw = counts.copy()
        snap = dict(context_window=ctx, context_mix=dict(counts=counts, overflow=True))
        for dark in (True, False):
            rows = context_rows(snap, dark)
            self.assertEqual([r[-1] for r in rows], [27861, 15602, 6129, 4458, 1672, 202678])
            segments = context_segments(rows, ctx, 'used', 'free')
            self.assertEqual([r[0] for r in segments], ['exchange', 'messages', 'tools', 'rest', 'free'])
            self.assertEqual(sum(r[-1] for r in segments[:-1]), ctx['used'])
            self.assertEqual(segments[-1][-1], ctx['free'])
            self.assertEqual(counts, raw)

    def test_each_fragment_is_classified_by_its_recorded_kind(self):
        self.assertIsNotNone(local_encoder())
        tags = ['model.base_instructions', 'host_skills.instructions', 'agents_md.instructions',
                'tools.deferred_namespaces', 'multi_agent.mode_instructions', 'memories.instructions',
                'current_time.reminder']
        row = message('developer', tags, ['hello']*len(tags))
        row['content'].append(dict(type='input_image', image_url='image_not_text'))
        counts = count_item(row)
        self.assertEqual(counts, dict(system=1, skills=1, rules=1, plugins=1, collaboration=1,
                                      memory=1, runtime=1))
        self.assertEqual(count_item(message('user', ['user.text'], ['hello'])), dict(messages=1))
        self.assertFalse(count_item(dict(type='reasoning', encrypted_content='skip')))

    def test_declarations_and_interaction_are_disjoint(self):
        t = SessionTelemetry('unused', 's1')
        tools = dict(type='additional_tools', tools=[dict(name='functions'), dict(name='mcp__demo')])
        for i in (1, 2):
            t.consume(obj('response_item', tools, i))
        t.consume(obj('response_item', dict(type='custom_tool_call_output', call_id='a',
                                            output=[dict(type='input_text', text='hello')]), 3))
        t.consume(snapshot(4))
        counts = t.context_mix.snapshot['counts']
        expected = count_item(tools)
        self.assertEqual(counts['tools'], expected['tools'])
        self.assertEqual(counts['plugins'], expected['plugins'])
        self.assertEqual(counts['exchange'], 1)
        self.assertEqual(sum(counts.values()), 1000)
        rows = context_rows(dict(context_window=t.window_usage, context_mix=t.context_mix.snapshot))
        self.assertEqual(sum(r[-1] for r in rows), 2000)

    def test_same_item_in_mirrors_and_next_tool_result(self):
        row = message('user', ['user.text'], ['hello'])
        row.update(id='unique')
        next_item = dict(type='function_call_output', output='world', call_id='next')
        seq = [obj('session_meta', dict(id='s1')), obj('response_item', row, 1),
               raw(s=2, a=amount(i=990, o=10)), obj('response_item', next_item, 3), snapshot(4)]
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d)/name for name in ('a.jsonl','b.jsonl')]
            for path in paths:
                path.write_text(''.join(json.dumps(v)+'\n' for v in seq), encoding='utf-8')
            t = SessionTelemetry(paths, 's1').poll()
            self.assertEqual(t.context_mix.snapshot['counts'], {'messages': 1, 'other': 999})
            with paths[0].open('a', encoding='utf-8') as f:
                for entry in (raw('two', s=5, a=amount(i=990, o=10)), snapshot(6)):
                    f.write(json.dumps(entry)+'\n')
            t.poll()
            self.assertEqual(t.context_mix.snapshot['counts'], {'messages': 1, 'exchange': 1, 'other': 998})

    def test_compaction_and_late_replay(self):
        t = SessionTelemetry('unused', 's1')
        original = obj('response_item', message('user', ['user.text'], ['hello world']), 1)
        t.consume(original)
        t.consume(snapshot(2))
        t.consume(obj('compacted', dict(replacement_history=[
            message('developer', ['model.base_instructions'], ['hello'])]), 3))
        self.assertIsNone(t.context_mix.snapshot)
        t.consume(original)
        t.consume(snapshot(4, 200))
        self.assertEqual(t.context_mix.snapshot['counts'], {'system': 1, 'other': 199})

    def test_missing_encoder_never_changes_total_and_overflow_is_flagged(self):
        t = SessionTelemetry('unused', 's1')
        with patch('context_mix.local_encoder', return_value=None):
            t.consume(obj('response_item', message('user', [], ['test']), 1))
            t.consume(snapshot(2, 100))
        self.assertIsNone(t.context_mix.snapshot)
        self.assertEqual(t.window_usage['used'], 100)
        t.consume(obj('response_item', message('user', [], ['hello '*250]), 3))
        t.consume(snapshot(4, 100))
        self.assertTrue(t.context_mix.snapshot['overflow'])
        self.assertNotIn('other', t.context_mix.snapshot['counts'])
        self.assertEqual(t.window_usage['used'], 100)
