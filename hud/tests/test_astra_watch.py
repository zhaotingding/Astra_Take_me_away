"""用独立日志记录检查模型与档位归属，全程不调用模型。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra_watch import QUESTION, TARGET, fingerprint_card, watch_turn
from telemetry import SessionTelemetry


class ModelWatchTests(unittest.TestCase):
    def setUp(self):
        self.tail = SessionTelemetry(Path('unused'), 'local')
        self.push(0, 'event_msg', type='task_started')

    def push(self, second, kind='turn_context', **data):
        data.setdefault('turn_id', 'current')
        self.tail.consume(dict(type=kind, payload=data, timestamp=f'2026-11-30T11:22:{second:02d}Z'))

    def record(self, second, model=TARGET, **data):
        data.setdefault('response_id', str(second))
        self.push(second, 'token_usage_record', usage={'input_tokens': 5, 'output_tokens': 4},
                  model=model, **data)

    def state(self):
        return watch_turn(self.tail, self.tail.turn)

    def test_card_distinguishes_settings_from_direct_effort(self):
        self.assertEqual(fingerprint_card(self.state())[0], '模型指纹')
        self.push(1, model=TARGET, effort='high')
        model, level, note, tip = fingerprint_card(self.state())
        self.assertEqual((model, level), ('GPT-6.3 Astra', '推理 高*'))
        self.assertIn('仅本轮设置', note)
        self.record(2)
        self.assertIn('取自当时设置', fingerprint_card(self.state())[3])
        self.record(3, reasoning_effort='high')
        model, level, note, tip = fingerprint_card(self.state())
        self.assertEqual((model, level, note), ('GPT-6.3 Astra', '推理 高', ''))
        self.assertIn(TARGET, tip)
        self.assertIn('High', tip)

    def test_card_keeps_anomaly_paired_with_its_original_settings(self):
        self.push(1, model=TARGET, effort='high')
        self.record(2, model='gpt-6.2-astra', reasoning_effort='medium')
        self.push(3, model=TARGET, effort='max')
        self.record(4, reasoning_effort='max')
        model, level, note, tip = fingerprint_card(self.state())
        self.assertEqual((model, level), ('GPT-6.2 Astra', '推理 中'))
        self.assertEqual(note, '当时设置 · GPT-6.3 Astra · 高')
        self.assertIn('异常请求', tip)
        self.assertNotIn('Max', tip)

    def test_card_shows_latest_pair_after_intentional_change(self):
        self.push(1, model=TARGET, effort='high')
        self.record(2)
        self.push(3, model='gpt-6.2-sol', effort='max')
        self.record(4, model='gpt-6.2-sol', reasoning_effort='max')
        model, level, note, tip = fingerprint_card(self.state())
        self.assertEqual((model, level), ('GPT-6.2 Sol', '推理 Max'))
        self.assertIn('最近请求', note)

    def test_no_assumption_from_default_and_no_carry_between_turns(self):
        self.push(1, model=TARGET, effort='max')
        self.assertEqual(self.state()['state'], 'empty')
        self.record(2)
        self.assertEqual(self.state()['state'], 'aligned')
        self.assertFalse(self.state()['requests'][0]['direct'])
        self.assertIsNone(self.state()['requests'][0]['reasoning'])
        self.push(3, 'event_msg', type='task_started', turn_id='next')
        self.assertEqual(self.state()['count'], 0)
        self.assertEqual(self.state()['settings'], '未记录')

    def test_model_change_survives_return_to_target(self):
        self.push(1, model=TARGET, effort='max')
        self.record(2)
        self.record(2)
        self.record(3, model='gpt-6.2-sol')
        self.record(4)
        self.record(5, thread_id='another', model='foreign')
        self.assertEqual(self.state()['count'], 3)
        self.assertEqual(self.state()['state'], 'mismatch')
        self.push(6, 'event_msg', type='model_reroute', from_model=TARGET, to_model='gpt-6.2-sol')
        self.assertEqual(self.state()['state'], 'reroute')
        self.assertEqual(self.state()['settings'], TARGET)

    def test_persistent_and_explicit_request_effort(self):
        self.push(1, model=TARGET, effort='persistent')
        self.record(2)
        self.assertEqual(self.state()['state'], 'persistent')
        self.record(3, reasoning_effort='high')
        self.assertEqual(self.state()['state'], 'mismatch')
        self.assertTrue(self.state()['requests'][-1]['direct'])

    def test_selected_high_is_the_reference_for_this_turn(self):
        self.push(1, model=TARGET, effort='high')
        self.record(2)
        self.record(3, reasoning_effort='high')
        self.assertEqual(self.state()['state'], 'aligned')
        self.assertEqual(self.state()['setting_effort'], 'High')
        self.record(4, reasoning_effort='max')
        self.assertEqual(self.state()['state'], 'mismatch')
        self.assertTrue(self.state()['requests'][-1]['effort_mismatch'])

    def test_setting_changes_use_time_at_each_request(self):
        self.push(1, model=TARGET, effort='max')
        self.record(2)
        self.push(3, 'event_msg', type='thread_settings_applied', thread_settings={'reasoning_effort': 'medium'})
        self.record(4)
        self.push(5, model=TARGET, effort='max')
        self.record(6)
        self.assertEqual([s['effort'] for s in self.state()['requests']], ['max', 'medium', 'max'])
        self.assertEqual(self.state()['state'], 'changed')

    def test_missing_model_and_conflicting_duplicate(self):
        self.push(1, model=TARGET, effort='max')
        self.record(2, model=None)
        self.assertEqual(self.state()['state'], 'partial')
        self.assertEqual(fingerprint_card(self.state())[0], '模型未记录')
        self.record(2, model=TARGET)
        self.record(2, model='other')
        self.assertEqual(self.state()['state'], 'conflict')
        self.assertEqual(fingerprint_card(self.state())[1], '待核对')

    def test_fingerprint_must_come_from_usage_record(self):
        self.push(1, model=TARGET, effort='max')
        self.push(2, 'event_msg', type='agent_message', message='system_fingerprint=fp_invented')
        self.record(3)
        self.assertFalse(self.state()['fingerprints'])
        self.record(4, system_fingerprint='fp_one')
        self.record(5, system_fingerprint='fp_two')
        self.assertEqual(self.state()['state'], 'fingerprint')

    def test_only_an_exact_numeric_challenge_is_scored(self):
        self.push(1, 'event_msg', type='user_message', message='这是普通对话。')
        self.push(2, 'event_msg', type='task_complete', last_agent_message='4, 8, 3, ' * 100)
        self.assertIsNone(self.state()['number_sample'])
        self.push(3, 'event_msg', type='task_started', turn_id='next')
        self.push(4, 'event_msg', type='user_message', turn_id='next', message=QUESTION.format(n=300))
        self.push(5, 'event_msg', type='task_complete', turn_id='next', last_agent_message='4, 8, 3, ' * 100)
        self.assertEqual(self.state()['number_sample']['expected_count'], 300)
        self.push(6, 'event_msg', type='task_started', turn_id='other')
        self.push(7, 'event_msg', type='user_message', turn_id='other', message=QUESTION.format(n=300))
        self.push(8, 'event_msg', type='task_complete', turn_id='other', last_agent_message='解释文字 ' + '1 ' * 300)
        self.assertIs(self.state()['number_sample'], False)
