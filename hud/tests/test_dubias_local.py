"""抽测隔离和计分边界，不发送真实挑战。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dubias_local import CLI, NODE, Detection, native_codex, pasted_samples, read_result, ProbeError, RejectedSample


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
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            home = Path(folder.name)
            (home/'auth.json').touch()
            task = Detection(effort='high', home=home)
            self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']), home)
            self.assertEqual(spawn.call_args.kwargs['env']['ASTRA_REPLACE_REJECTED_SAMPLE'], '1')
            self.addCleanup(task.close)
            argv = spawn.call_args.args[0]
            for key, value in (('--model', 'gpt-6.3-astra'), ('--effort', 'high'),
                               ('--count', '3'), ('--parallel', '3'), ('--repeat', '1'),
                               ('--retries', '0'), ('--timeout', '180')):
                self.assertEqual(argv[argv.index(key) + 1], value)
            self.assertTrue(env.keys().isdisjoint(spawn.call_args.kwargs['env']))
            self.assertNotIn('--tokenizer', argv)

    def test_concurrent_workers_replace_only_refused_samples_once(self):
        # 使用锁定版本的真实调度器，注入本地请求函数，避免触碰登录和网络。
        script = """
        import assert from 'node:assert/strict';
        import {runDetection} from './fpd-rx6pg6c2.js';
        const options = {codexCli:true, count:3, parallel:3, repeat:1, retries:0};
        for (const rejected of [[], [1], [0,1,2]]) {
            const calls = [];
            const releases = [];
            async function request(_, question) {
                const n = calls.push(question) - 1;
                if (n < 3) await new Promise(resolve => releases.push(resolve));
                return {state:'failed', promptRejected:n >= 3 || rejected.includes(n)};
            }
            const result = runDetection(options, {}, {}, () => {}, new AbortController().signal,
                                        undefined, undefined, request);
            assert.equal(releases.length, 3);
            releases.reverse().forEach(done => done());
            const [round] = (await result).rounds;
            assert.equal(calls.length, 3 + rejected.length);
            for (const [i, question] of round.challenges.entries()) {
                if (rejected.includes(i)) {
                    assert.notEqual(question.languageId, calls[i].languageId);
                    assert.equal(round.samples[i].replacedLanguage, calls[i].languageId);
                } else {
                    assert.equal(question, calls[i]);
                }
            }
        }
        """
        subprocess.run([str(NODE), '--input-type=module', '-e', script], cwd=CLI.parent,
                       env=dict(os.environ, ASTRA_REPLACE_REJECTED_SAMPLE='1'), check=True, timeout=20)

    def test_retry_note_preserves_slot_and_final_score_only(self):
        samples = [dict(state='complete', count=310), dict(state='failed', promptRejected=True,
                   replacedLanguage='it', error='private error'), dict(state='complete', count=320)]
        analysis = dict(used_outputs=2, decision='partial', results=[dict(model='leader')])
        report = dict(bank=dict(models=84), scored_rounds=1, rounds=[dict(samples=samples,
                      analysis=analysis, challenges=[{}, dict(languageId='ja'), {}])])
        result = read_result(json.dumps(report), 0)
        self.assertEqual(result['counts'], [310, None, 320])
        self.assertEqual(result['replacement_note'], '拒绝后换题 · 第2组 it→ja 再次被拒')
        self.assertNotIn('private error', str(result))
        samples[1] = dict(state='complete', count=302, replacedLanguage='it')
        analysis.update(used_outputs=3, decision='full')
        result = read_result(json.dumps(report), 0)
        self.assertEqual(result['counts'], [310, 302, 320])
        self.assertIn('第2组 it→ja 成功', result['replacement_note'])

    def test_only_independent_probes_get_private_instruction_context(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').write_text('fixture')
            (home/'rules').mkdir()
            (home/'rules'/'user.rules').write_text('fixture')
            original = os.environ.get('CODEX_HOME')
            for filename in ('AGENTS.md', 'AGENTS.override.md'):
                with self.subTest(filename=filename):
                    (home/filename).write_text('private instructions')
                    task = Detection(effort='high', home=home)
                    try:
                        isolated = Path(spawn.call_args.kwargs['env']['CODEX_HOME'])
                        self.assertNotEqual(isolated, home)
                        self.assertFalse((isolated/filename).exists())
                        self.assertTrue((isolated/'auth.json').is_symlink())
                        self.assertTrue((isolated/'auth.json').samefile(home/'auth.json'))
                        self.assertTrue((isolated/'rules').samefile(home/'rules'))
                        self.assertEqual(os.environ.get('CODEX_HOME'), original)
                    finally:
                        task.close()
                    self.assertFalse(isolated.exists())
                    self.assertEqual((home/'auth.json').read_text(), 'fixture')
                    self.assertEqual((home/'rules'/'user.rules').read_text(), 'fixture')
                    self.assertEqual((home/filename).read_text(), 'private instructions')
                    (home/filename).unlink()
            task = Detection([dict(text='1 2 3', expected_count=3)])
            self.addCleanup(task.close)
            self.assertNotIn('CODEX_HOME', spawn.call_args.kwargs['env'])

    def test_absent_or_empty_instructions_need_no_link(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn, \
                patch.object(Path, 'symlink_to', side_effect=AssertionError('must not link')) as link:
            home = Path(folder)
            (home/'auth.json').touch()
            for name in (None, 'AGENTS.md', 'AGENTS.override.md'):
                if name:
                    (home/name).touch()
                task = Detection(effort='high', home=home)
                try:
                    self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']), home)
                    self.assertFalse(task.used_compat)
                finally:
                    task.close()
            link.assert_not_called()

    def test_isolation_failure_never_starts_a_paid_probe(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch.object(Path, 'symlink_to', side_effect=PermissionError()), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            (home/'AGENTS.md').write_text('fixture')
            with self.assertRaisesRegex(ProbeError, '隔离'):
                Detection(effort='max', home=home)
            spawn.assert_not_called()
            self.assertEqual({p.name for p in home.iterdir()}, {'auth.json', 'AGENTS.md'})

    def test_link_denied_requires_consent_and_keeps_rules_and_login_intact(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').write_text('fixture')
            (home/'AGENTS.md').write_text('private instructions')
            (home/'rules').mkdir()
            denied = PermissionError()
            denied.winerror = 1314
            for error in ([denied], [None, denied]):
                spawn.reset_mock()
                with patch.object(Path, 'symlink_to', side_effect=error):
                    with self.assertRaisesRegex(ProbeError, 'AGENTS.md.*1314'):
                        Detection(effort='high', home=home)
                spawn.assert_not_called()
                with patch.object(Path, 'symlink_to', side_effect=error):
                    task = Detection(effort='high', home=home, allow_global=True)
                try:
                    self.assertTrue(task.used_compat)
                    self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']), home)
                    self.assertEqual(spawn.call_count, 1)
                finally:
                    task.close()
            self.assertEqual((home/'auth.json').read_text(), 'fixture')
            self.assertEqual((home/'AGENTS.md').read_text(), 'private instructions')
            self.assertEqual({f.name for f in home.iterdir()}, {'rules','auth.json','AGENTS.md'})

    def test_disk_error_does_not_fall_back_even_with_consent(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            (home/'AGENTS.override.md').write_text('override')
            full = OSError()
            full.winerror = 112
            with patch.object(Path, 'symlink_to', side_effect=full):
                with self.assertRaisesRegex(ProbeError, '112'):
                    Detection(effort='high', home=home, allow_global=True)
            spawn.assert_not_called()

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

    def test_record_only_scoring_digits_and_sanitized_numeric_originals(self):
        values = [7, 8, 9] * 100
        text = ' '.join(map(str, values))
        samples = [
            dict(state='truncated', expectedCount=300, count=300, scoredNumbers=values,
                 rawText='358 ' + text + ' 42', transportSessionId='SECRET'),
            dict(state='failed', expectedCount=320, promptRejected=True, error='SECRET'),
            dict(state='complete', expectedCount=330, count=300, scoredNumbers=values,
                 rawText='SECRET ' + text)]
        analysis = dict(used_outputs=2, results=[dict(model='a')])
        report = dict(bank=dict(models=84), scored_rounds=1, rounds=[dict(samples=samples, analysis=analysis)])
        slots = read_result(json.dumps(report), 0)['samples']
        self.assertEqual([s['text'] for s in slots], [text, '', text])
        self.assertEqual(slots[0]['raw'], '358 ' + text + ' 42')
        self.assertEqual(slots[1]['issue'], '服务端拒绝')
        self.assertEqual(slots[2]['expected_count'], 330)
        self.assertNotIn('SECRET', str(slots))
        analysis['decision'] = 'not_model'
        with self.assertRaises(RejectedSample) as error:
            read_result(json.dumps(report), 0)
        self.assertEqual(error.exception.samples, slots)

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
