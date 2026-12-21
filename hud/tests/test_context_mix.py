"""分项估算只处理合成日志，在本地证明去重、时间边界和压缩行为。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from context_mix import count_item, local_encoder
from hud_model import context_rows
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
