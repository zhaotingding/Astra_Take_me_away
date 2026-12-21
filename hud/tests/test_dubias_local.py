"""抽测隔离和计分边界，不发送真实挑战。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dubias_local import Detection, native_codex, pasted_samples, read_result, RejectedSample


class DetectionTests(unittest.TestCase):
    def test_desktop_paths_only_including_store_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LOCALAPPDATA':folder, 'PATH':folder}):
            root = Path(folder)
            (root/'codex.exe').touch()
            with self.assertRaises(FileNotFoundError):
                native_codex()
            store = root/'Packages/OpenAI.Codex_sample/LocalCache/Local/OpenAI/Codex/bin/build/codex.exe'
            store.parent.mkdir(parents=True)
            store.touch()
            self.assertEqual(native_codex(), store.resolve())
            classic = root/'OpenAI/Codex/bin/newer/codex.exe'
            classic.parent.mkdir(parents=True)
            classic.touch()
            os.utime(store, (1000, 1000))
            self.assertEqual(native_codex(), classic.resolve())

    def test_input_accepts_only_numeric_samples(self):
        for bad in ([''], ['1 2'], ['hello ' + '1 ' * 100], ['1 ' * 100 + '356']):
            with self.subTest(sample=bad), self.assertRaises(ValueError):
                pasted_samples(bad)
        data = pasted_samples(['1，2 3,4 ' * 40, ''])
        self.assertEqual(data[0]['expected_count'], 160)

    def test_only_one_round_without_retries_or_inherited_keys(self):
        env = {'API_KEY': 'test', 'CODEX_THREAD_ID': 'caller', 'OPENAI_API_KEY': 'test'}
        with patch.dict(os.environ, env), patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            task = Detection(effort='high')
            self.addCleanup(task.close)
            argv = spawn.call_args.args[0]
            for key, value in (('--model', 'gpt-6.3-astra'), ('--effort', 'high'),
                               ('--count', '3'), ('--parallel', '1'), ('--repeat', '1'), ('--retries', '0')):
                self.assertEqual(argv[argv.index(key) + 1], value)
            self.assertTrue(env.keys().isdisjoint(spawn.call_args.kwargs['env']))
            self.assertNotIn('--tokenizer', argv)

    def test_no_silent_max_fallback(self):
        with patch('dubias_local.subprocess.Popen') as run:
            for effort in ('', 'unknown'):
                with self.assertRaisesRegex(ValueError, '推理档位'):
                    Detection(effort=effort)
            run.assert_not_called()

    def test_unknown_desktop_field_is_reported_before_quota_diagnostics(self):
        detail = 'Error loading config.toml: unknown configuration field `computer_use.windows.always_allowed_app_ids`'
        report = dict(rounds=[dict(samples=[dict(state='failed', error=detail)])], scored_rounds=0)
        with self.assertRaisesRegex(ValueError, 'computer_use.windows.always_allowed_app_ids'):
            read_result(json.dumps(report), 1)

    def test_incomplete_measurement_has_no_percentage(self):
        report = dict(bank=dict(models=84), scored_rounds=1, rounds=[dict(samples=[
            dict(state='complete', count=302), dict(state='failed', count=0), dict(state='truncated', count=299)],
            analysis=dict(used_outputs=2, results=[dict(model='test', probability=.99)]))])
        result = read_result(json.dumps(report), 0)
        self.assertEqual(result['counts'], [302, None, 299])
        self.assertEqual(result['ranked'], [('test', None)])

    def test_only_full_calibrated_scores_reach_the_lamp(self):
        analysis = dict(used_outputs=3, results=[dict(model='a', probability=.95),
                                                dict(model='b', probability=.04)])
        report = dict(bank=dict(models=84), scored_rounds=1, rounds=[dict(analysis=analysis)])
        for status in ('unavailable', 'reference_calibrated'):
            analysis['probability_status'] = status
            ranked = read_result(json.dumps(report), 0)['ranked']
            self.assertEqual(ranked[0][1], .95 if status == 'reference_calibrated' else None)
        analysis['decision'] = 'partial'
        self.assertIsNone(read_result(json.dumps(report), 0)['ranked'][0][1])
        del analysis['decision']
        analysis['results'][0]['probability'] = float('nan')
        with self.assertRaisesRegex(ValueError, '报告'):
            read_result(json.dumps(report), 0)

    def test_local_scoring_rejects_an_ordered_sequence(self):
        samples = pasted_samples([' '.join(map(str, range(1, 301)))])
        task = Detection(samples)
        self.addCleanup(task.close)
        task.proc.wait(timeout=30)
        with self.assertRaisesRegex(RejectedSample, '未出分'):
            task.read()
