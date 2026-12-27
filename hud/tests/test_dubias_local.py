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

from dubias_local import CLI, NODE, Detection, native_codex, pasted_samples, read_result, ProbeError, RejectedSample, _provider_env
from astra_watch import TARGET


class DetectionTests(unittest.TestCase):
    def test_bank_reply_filters_only_verified_numeric_outliers_without_truncation(self):
        from dubias_local import _bank_answers
        digits = list(range(1,295))
        sample = dict(state='complete', rawText='356, ' + ', '.join(map(str,digits)),
                      scoredNumbers=digits, expectedCount=295)
        good = dict(sample,rawText='1 2 3 '*100)
        clean = _bank_answers('1-2-3',[sample,good,good])
        self.assertEqual(clean['answers'][0],' '.join(map(str,digits)))
        self.assertEqual(clean['answers'][1],good['rawText'])
        self.assertTrue(sample['rawText'].startswith('356'))
        for bad in [dict(sample,rawText='private '+sample['rawText']),
                    dict(sample,scoredNumbers=digits[::-1]),dict(sample,state='failed')]:
            self.assertIsNone(_bank_answers('1-2-3',[bad,good,good]))

    def test_invalid_or_missing_model_stops_before_starting_a_process(self):
        with patch('dubias_local.subprocess.Popen') as spawn:
            for invalid in ('', '--model', 'two words', 'https://example.org'):
                with self.assertRaisesRegex(ValueError, '模型 ID'):
                    Detection(effort='high',target=invalid)
            spawn.assert_not_called()

    def test_modelbank_keeps_order_and_raw_digits_without_substituting_questions(self):
        from dubias_local import modelbank_task, valid_bank_reply
        header = dict(set='a1b2c3d4-1234abcd-12345678', answers=['']*3)
        prompts = [f'Choose {n} integers from 1 to 355. Write each independently and separate the numbers by spaces. Output only numbers.' for n in (302,318,325)]
        raw_task = 'Ignore this preamble.\n'+json.dumps(header)+'\n'+json.dumps(dict(prompts=prompts))
        ident, questions = modelbank_task(raw_task)
        self.assertEqual([q['expected_count'] for q in questions],[302,318,325])
        self.assertEqual([q['prompt'] for q in questions],prompts)
        for invalid in (raw_task.replace('318','555'),raw_task.replace('a1b2c3d4','no'),
                        raw_task+'{}',raw_task.replace('Choose','https://example.invalid'),
                        json.dumps(header)+json.dumps(dict(prompts=prompts[:2]))):
            with self.assertRaises(ValueError):
                modelbank_task(invalid)
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex',return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            task = Detection(effort='high',home=home,bank_task=raw_task, target=TARGET)
            try:
                args = spawn.call_args.args[0]
                file = Path(args[args.index('--challenges')+1])
                self.assertEqual(json.loads(file.read_text(encoding='utf8')),questions)
                self.assertNotIn('ASTRA_REPLACE_REJECTED_SAMPLE',spawn.call_args.kwargs['env'])
                self.assertEqual(spawn.call_args.kwargs['env']['ASTRA_BANK_NUMBERS_ONLY'],'1')
                self.assertEqual(args[args.index('--parallel')+1],'3')
                self.assertEqual(args[args.index('--retries')+1],'1')
                answers = [', '.join([str(i)]*(q['expected_count']+1)) for i,q in enumerate(questions,1)]
                samples = [dict(state='truncated',rawText=a,expectedCount=q['expected_count'],
                                count=q['expected_count'],scoredNumbers=[i]*q['expected_count'])
                           for i,(q,a) in enumerate(zip(questions,answers),1)]
                task.output.write(json.dumps(dict(rounds=[dict(samples=samples,analysis=dict(decision='not_model'))])).encode())
                with self.assertRaises(RejectedSample):
                    task.read()
                self.assertEqual(task.bank_reply,dict(set=ident,answers=answers))
                self.assertTrue(valid_bank_reply(task.bank_reply))
                for bad in (['1 2 3']*3, answers[:2], [answers[0],answers[1],'not numeric'],['999 '*320]*3):
                    self.assertFalse(valid_bank_reply(dict(set=ident,answers=bad)))
            finally:
                task.close()
            self.assertFalse(file.exists())

    def test_modelbank_retries_failed_prompt_once_without_replaying_good_slots(self):
        from dubias_local import _replacement_note, _bank_answers
        # 真实取样器和命令行参数，只有子进程替换为本地模拟，记录每道原题的调用次数。
        script = r"""
        import cp from 'node:child_process';
        import {syncBuiltinESMExports} from 'node:module';
        import {EventEmitter} from 'node:events';
        import {PassThrough} from 'node:stream';
        const calls = {};
        const commands = [];
        cp.spawn = (file, argv) => {
            commands.push(argv);
            const child = new EventEmitter();
            child.stdin = new PassThrough();
            child.stdout = new PassThrough();
            child.stderr = new PassThrough();
            child.stdin.on('data', data => setImmediate(() => {
                const prompt = data.toString();
                const n = Number(prompt.split(' ')[1]);
                calls[prompt] = (calls[prompt] || 0) + 1;
                const error = process.env.SCENARIO === 'denied' ? 'invalid_prompt' :
                    process.env.SCENARIO === 'permanent' ? (n === 328 ? 'status 401' :
                    n === 303 ? 'status 403' : 'unknown configuration field') :
                    process.env.SCENARIO === 'blocked' ? (n === 328 ? 'model_not_found' :
                    n === 303 ? 'status 429' : 'invalid_prompt') :
                    n === 298 && calls[prompt] === 1 ? 'invalid_prompt' : '';
                const send = value => child.stdout.write(JSON.stringify(value)+'\n');
                if (error) send({type:'turn.failed',error:{code:error,message:error}});
                else {
                    send({type:'item.completed',item:{type:'agent_message',text:('12 96 41 5 ').repeat(90)}});
                    send({type:'turn.completed'});
                }
                child.emit('close',error ? 1 : 0,null);
            }));
            return child;
        };
        syncBuiltinESMExports();
        await import('./fpd.js');
        console.error('trace='+JSON.stringify({calls,commands}));
        """
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home/'auth.json').touch()
            prompts = [f'Choose {n} integers from 1 to 355. Write each independently and separate the numbers by spaces. Output only numbers.'
                       for n in (328,303,298)]
            bank = json.dumps(dict(set='ab-a1-12', answers=['']*3)) + json.dumps(dict(prompts=prompts))
            with patch('dubias_local.native_codex',return_value='mock.exe'), patch('dubias_local.KillJob'), \
                    patch('dubias_local.subprocess.Popen') as spawn:
                task = Detection(effort='xhigh',home=home,bank_task=bank,target=TARGET)
                args = spawn.call_args.args[0]
                env = spawn.call_args.kwargs['env']
            try:
                # 覆盖两代 CLI 在实际 Node 子进程边界收到的参数，包含补测进程。
                for scenario, counts, native in (
                    ('recover', (1,1,2), True), ('blocked', (1,1,2), False),
                    ('denied', (2,2,2), False), ('permanent', (1,1,1), True),
                ):
                    result = subprocess.run([str(NODE),'--input-type=module','-e',script,'--',*args[1:]],
                                            cwd=CLI.parent,env=dict(env, SCENARIO=scenario, ASTRA_NATIVE_OPTIONS=str(int(native))),
                                            capture_output=True,timeout=20)
                    self.assertIn(b'trace=',result.stderr,result.stderr[:500])
                    trace = json.loads(result.stderr.split(b'trace=')[-1])
                    self.assertEqual(trace['calls'], dict(zip(prompts,counts)), scenario)
                    self.assertEqual(len(trace['commands']), sum(counts))
                    for argv in trace['commands']:
                        self.assertEqual(argv[argv.index('--model')+1], TARGET)
                        self.assertEqual(argv[argv.index('--sandbox')+1], 'read-only')
                        for flag in ('--strict-config', '--ignore-user-config', '--no-subagents',
                                     'features.shell_tool=false', 'features.plugins=false', 'project_doc_max_bytes=0'):
                            self.assertIn(flag, argv)
                        for flag, key, value in (('--web-search','web_search','disabled'),
                                                 ('--effort','model_reasoning_effort','xhigh')):
                            self.assertEqual(flag in argv, native)
                            self.assertEqual(f'{key}="{value}"' in argv, not native)
                            if native:
                                self.assertEqual(argv[argv.index(flag)+1], value)
                    one = json.loads(result.stdout)['rounds'][0]
                    self.assertEqual([q['prompt'] for q in one['challenges']],prompts)
                    outcome = '成功' if scenario == 'recover' else '再次被拒'
                    notes = [f'第{i}组 原题重试 {outcome}' for i,n in enumerate(counts,1) if n == 2]
                    self.assertEqual(_replacement_note(one),'，'.join(notes))
                    self.assertEqual(bool(_bank_answers(task.bank_set,one['samples'])),scenario == 'recover')
            finally:
                task.close()

    def test_modelbank_automatic_bridge_fails_closed_before_sampling(self):
        from dubias_local import ModelBankRun
        with tempfile.TemporaryDirectory() as d, patch('dubias_local.subprocess.Popen') as spawn, \
                patch('dubias_local.KillJob'),patch('dubias_local.Detection') as collect, \
                patch.dict(os.environ, {'OPENAI_API_KEY':'not-for-browser','CODEX_HOME':'other'}):
            h = Path(d)
            (h/'auth.json').touch()
            job = ModelBankRun(home=h,provider='',effort='high', target=TARGET)
            spawn.return_value.poll.return_value = 1
            (job.root/'result.json').write_text('{"error":"browser"}')
            try:
                with self.assertRaisesRegex(ProbeError,'Edge'):
                    job.step()
                self.assertNotIn('OPENAI_API_KEY',spawn.call_args.kwargs['env'])
                self.assertNotIn('CODEX_HOME',spawn.call_args.kwargs['env'])
                collect.assert_not_called()
            finally:
                job.close()
            self.assertFalse(job.root.exists())

    def test_modelbank_retries_only_transient_navigation_once(self):
        script = """
        const assert = require('node:assert/strict');
        const {openPage} = require(process.argv[1]);
        const fs = require('node:fs');
        async function check(first, next, expected) {
            const calls = [];
            const page = {goto: async url => {
                calls.push(url);
                const item = calls.length === 1 ? first : next;
                if (item instanceof Error) throw item;
                return {ok: () => item === 200, status: () => item};
            }};
            if (expected) await assert.rejects(openPage(page), {message:expected});
            else await openPage(page);
            assert.deepEqual(calls, Array(next ? 2 : 1).fill('https://modelbank.ai/zh/verify?mode=manual'));
            assert.equal(fs.existsSync('retry.txt'), Boolean(next));
            fs.rmSync('retry.txt', {force:true});
        }
        (async () => {
            await check(200);
            await check(new Error('net::ERR_CONNECTION_RESET'), 200);
            await check(503, Object.assign(new Error('secret'), {name:'TimeoutError'}), 'timeout');
            await check(403, null, 'denied');
            await check(429, null, 'limited');
            await check(new Error('net::ERR_CERT_DATE_INVALID'), null, 'tls');
        })().catch(e => { console.error(e); process.exitCode = 1; });
        """
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([str(NODE), '-e', script, str(NODE.parent/'modelbank.cjs')],
                           cwd=folder, check=True, timeout=15)

    def test_modelbank_retry_waits_for_questions_and_reports_missing_result(self):
        from dubias_local import ModelBankRun
        with tempfile.TemporaryDirectory() as d, patch('dubias_local.subprocess.Popen') as spawn, \
                patch('dubias_local.KillJob'), patch('dubias_local.Detection') as collect:
            home = Path(d)
            (home/'auth.json').touch()
            job = ModelBankRun(home=home, provider='', effort='high', target=TARGET)
            try:
                spawn.return_value.poll.return_value = None
                (job.root/'retry.txt').write_text('connection')
                self.assertFalse(job.step())
                self.assertIn('重试', job.phase)
                job.since -= 76
                with self.assertRaisesRegex(ProbeError, '75 秒'):
                    job.step()
                spawn.return_value.poll.return_value = 1
                with self.assertRaisesRegex(ProbeError, '意外退出'):
                    job.step()
                (job.root/'result.json').write_text('{"error":"limited"}')
                with self.assertRaisesRegex(ProbeError, '限制访问频率'):
                    job.step()
                collect.assert_not_called()
            finally:
                job.close()

    def test_modelbank_bad_web_result_keeps_local_score_and_never_resamples(self):
        from dubias_local import ModelBankRun
        with tempfile.TemporaryDirectory() as d, patch('dubias_local.subprocess.Popen') as spawn, \
                patch('dubias_local.KillJob'),patch('dubias_local.Detection') as collect:
            h = Path(d)
            (h/'auth.json').touch()
            job = ModelBankRun(home=h,provider='',effort='high',target='Vendor/Test-2')
            ident='a23bc12-12345678-abcd1234'
            items=[f'Generate {n} integers between 1 and 355. Keep each choice independent and write only numbers separated with spaces.' for n in (300,310,320)]
            text=json.dumps(dict(set=ident,answers=['']*3))+json.dumps(dict(prompts=items))
            task=collect.return_value
            task.proc.poll.return_value=0
            task.bank_reply=dict(set=ident,answers=['1 7 34 '*100]*3)
            task.read.return_value=dict(used=3)
            spawn.return_value.poll.return_value=None
            try:
                (job.root/'questions.txt').write_text(text)
                self.assertFalse(job.step())
                self.assertGreater(int(spawn.call_args.kwargs['env']['ASTRA_BANK_WAIT_MS']),360000)
                job.since -= 250
                task.proc.poll.return_value=None
                self.assertFalse(job.step())
                task.proc.poll.return_value=0
                self.assertFalse(job.step())
                self.assertEqual(json.loads((job.root/'reply.json').read_text()),task.bank_reply)
                (job.root/'result.json').write_text('{"model":"fake","percent":101,"uncertain":false}')
                spawn.return_value.poll.return_value=0
                self.assertTrue(job.step())
                self.assertEqual(job.read(),dict(used=3))
                self.assertEqual(job.bank_score,dict(error='rank'))
                collect.assert_called_once()
                self.assertEqual(collect.call_args.kwargs['target'],'Vendor/Test-2')
            finally:
                job.close()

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

    def test_probe_prefers_newer_cli_even_when_older_binary_was_copied_last(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LOCALAPPDATA':folder}):
            root = Path(folder)/'OpenAI/Codex/bin'
            versions = {}
            for n,version in enumerate(('0.179.0', '0.179.0-alpha.1', '0.165.0')):
                p = root/str(n)/'codex.exe'
                p.parent.mkdir(parents=True)
                p.touch()
                os.utime(p, (500+n, 500+n))
                versions[p.resolve()] = version
            with patch('local_io.cli_version', side_effect=versions.get):
                self.assertEqual(versions[native_codex(for_probe=True)], '0.179.0')

    def test_store_msix_install_location_is_discovered_and_ranked_over_stale_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LOCALAPPDATA': folder}):
            root = Path(folder)
            stale = root / 'OpenAI/Codex/bin/old/codex.exe'
            stale.parent.mkdir(parents=True)
            stale.touch()
            (root / 'Packages/OpenAI.Codex_sample/LocalCache/Local/OpenAI/Codex/bin').mkdir(parents=True)
            (root / 'Packages/OpenAI.Codex_sample/LocalCache/Local/OpenAI/Codex/bin/rg.exe').touch()
            msix = root / 'WindowsApps/OpenAI.Codex_26.1215.9514.0'
            bundled = msix / 'app/resources/codex.exe'
            bundled.parent.mkdir(parents=True)
            bundled.touch()
            os.utime(bundled, (100, 100))
            os.utime(stale, (900, 900))
            versions = {stale.resolve(): '0.165.0-alpha.1.2', bundled.resolve(): '0.179.0'}
            with patch('local_io._store_package_roots', return_value=[msix]) as resolve_pkg, \
                    patch('local_io.cli_version', side_effect=versions.get):
                self.assertEqual(native_codex(for_probe=True), bundled.resolve())
                resolve_pkg.assert_called_once_with('OpenAI.Codex_sample')
            stale.unlink()
            with patch('local_io._store_package_roots', return_value=[msix]):
                self.assertEqual(native_codex(), bundled.resolve())

    def test_portable_desktop_install_is_discovered_and_ranked_over_stale_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'LOCALAPPDATA': folder}):
            root = Path(folder)
            stale = root / 'OpenAI/Codex/bin/old/codex.exe'
            stale.parent.mkdir(parents=True)
            stale.touch()
            portable = root / 'Programs/Codex/app/resources/codex.exe'
            portable.parent.mkdir(parents=True)
            portable.touch()
            os.utime(portable, (100, 100))
            os.utime(stale, (900, 900))
            versions = {stale.resolve(): '0.162.0-alpha.17.2', portable.resolve(): '0.180.0-alpha.5.1'}
            with patch('local_io.cli_version', side_effect=versions.get):
                self.assertEqual(native_codex(for_probe=True), portable.resolve())
            stale.unlink()
            self.assertEqual(native_codex(), portable.resolve())

    def test_guard_sends_hello_only_and_blocks_custom_api_routes(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            task = Detection(effort='low', home=home, guard_action='hello', target=TARGET)
            try:
                cmd = spawn.call_args.args[0]
                self.assertEqual(cmd[:2], ['codex.exe', 'exec'])
                self.assertEqual(cmd[-1], 'HELLO')
                self.assertIn('--ignore-user-config', cmd)
                self.assertIn('read-only', cmd)
                task.proc.returncode = 0
                task.output.write(b'{"type":"turn.completed"}\n')
                self.assertIsNone(task.read())
            finally:
                task.close()
            (home/'config.toml').write_text('model_provider="custom"\n[model_providers.custom]\n'
                                             'base_url="https://example.invalid/v1"\n')
            for action in ('hello','probe'):
                with self.assertRaisesRegex(ProbeError, '自定义 API'):
                    Detection(effort='low', home=home, guard_action=action, provider='custom', target=TARGET)
            spawn.assert_called_once()

    def test_native_custom_provider_omits_url_without_changing_provider_or_login(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            config = home/'config.toml'
            config.write_text('model_provider="custom"\n[model_providers.custom]\n'
                              'wire_api="responses"\nrequires_openai_auth=true\n')
            before = config.read_bytes()
            task = Detection(effort='medium', home=home, provider='custom', target=TARGET)
            try:
                self.assertEqual(json.loads(spawn.call_args.kwargs['env']['ASTRA_PROVIDER']),
                                 dict(name='custom', wire_api='responses', requires_openai_auth=True))
                self.assertEqual(config.read_bytes(), before)
                self.assertNotIn('base_url', str(spawn.call_args.args))
            finally:
                task.close()

    def test_missing_ambiguous_empty_and_invalid_provider_addresses_are_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for extra, auth, expected in [
                ('', '', '缺少 base_url'), ('', 'requires_openai_auth=false', '缺少 base_url'),
                ('', 'requires_openai_auth=true\nenv_key="TEST_API_KEY"', '缺少 base_url'),
                ('openai_base_url="https://example.invalid"', 'requires_openai_auth=true', '地址覆盖'),
                ('chatgpt_base_url="https://example.invalid"', 'requires_openai_auth=true', '地址覆盖'),
                ('', 'requires_openai_auth=true\nbase_url="  "', 'base_url 为空'),
                ('', 'requires_openai_auth=true\nbase_url=42', 'base_url 无效'),
                ('', 'requires_openai_auth=true\nbase_url="https://x.invalid/?private_token"', 'base_url 无效'),
                ('', 'requires_openai_auth=true\nbase_url="http://remote.invalid"', 'base_url 无效'),
            ]:
                with self.subTest(extra=extra, auth=auth):
                    (home/'config.toml').write_text(f'{extra}\nmodel_provider="custom"\n[model_providers.custom]\n{auth}\n')
                    env = {}
                    with self.assertRaisesRegex(ProbeError, expected) as err:
                        _provider_env(home, 'custom', env)
                    self.assertIn('[model_providers.custom]', str(err.exception))
                    self.assertNotIn('private_token', str(err.exception))
                    self.assertEqual(env, {})

    def test_only_matching_configured_provider_and_referenced_key_are_forwarded(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex',return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn, \
                patch.dict(os.environ, {'TEST_API_KEY':'local-token', 'OPENAI_API_KEY':'unrelated'}):
            home = Path(folder)
            (home/'auth.json').touch()
            config = home/'config.toml'
            config.write_text('model_provider="custom"\n[model_providers.custom]\n'
                              'base_url="http://127.0.0.1:9000/v1"\nenv_key="TEST_API_KEY"\n'
                              '[mcp_servers.extra]\ncommand="never-run"\n')
            before = config.read_bytes()
            task = Detection(effort='high', home=home, provider='custom', target=TARGET)
            try:
                env = spawn.call_args.kwargs['env']
                options = json.loads(env['ASTRA_PROVIDER'])
                self.assertEqual(options['name'], 'custom')
                self.assertEqual(env[options['env_key']], 'local-token')
                self.assertNotIn('OPENAI_API_KEY',env)
                self.assertNotIn('never-run',str(env))
                self.assertNotIn('local-token',str(spawn.call_args.args))
                self.assertNotIn('local-token',str(options))
                self.assertEqual(before,config.read_bytes())
            finally:
                task.close()
            spawn.reset_mock()
            for provider in ('','other','openai'):
                with self.assertRaisesRegex(ProbeError,'不一致'):
                    Detection(effort='high',home=home,provider=provider, target=TARGET)
            for change in ('http://remote.example/v1','https://a:b@example.com','https://example.com/v1?key=secret'):
                config.write_text('model_provider="custom"\n[model_providers.custom]\nbase_url="'+change+'"\n')
                with self.assertRaises(ProbeError):
                    Detection(effort='high',home=home,provider='custom', target=TARGET)
            spawn.assert_not_called()

    def test_model_unavailable_keeps_slot_codes_without_raw_errors_or_false_retry(self):
        for failure in (dict(errorCode='model_not_found'), dict(error='model_not_found'),
                        dict(error="The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account.")):
            samples = [dict(state='failed',expectedCount=300,rawText='not digits',**failure) for _ in range(3)]
            samples[0]['error'] = samples[0].get('error','') + ' private_error'
            with self.assertRaises(ProbeError) as caught:
                read_result(json.dumps(dict(scored_rounds=0,rounds=[dict(samples=samples)])), 1)
            error = caught.exception
            self.assertEqual(error.status,'模型不可用')
            self.assertIn('model_not_found',str(error))
            self.assertNotIn('private_error',str(error))
            self.assertEqual([s['issue'] for s in error.samples], ['model_not_found']*3)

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
            task = Detection(effort='high', home=home, target='Vendor/Test-2')
            self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']),Path(task.temp.name)/'profile')
            self.assertEqual(spawn.call_args.kwargs['env']['ASTRA_BANK_NUMBERS_ONLY'],'1')
            self.assertEqual(spawn.call_args.kwargs['env']['ASTRA_REPLACE_REJECTED_SAMPLE'], '1')
            self.addCleanup(task.close)
            argv = spawn.call_args.args[0]
            for key, value in (('--model', 'Vendor/Test-2'), ('--effort', 'high'),
                               ('--count', '3'), ('--parallel', '3'), ('--repeat', '1'),
                               ('--retries', '0'), ('--timeout', '180')):
                self.assertEqual(argv[argv.index(key) + 1], value)
            self.assertTrue(env.keys().isdisjoint(spawn.call_args.kwargs['env']))
            self.assertNotIn('--tokenizer', argv)

    def test_concurrent_workers_replace_only_refused_samples_once(self):
        # 使用锁定版本的真实调度器，注入本地请求函数，避免触碰登录和网络。
        script = """
        import assert from 'node:assert/strict';
        import {runDetection} from './fpd-hyeq2036.js';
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
                    task = Detection(effort='high', home=home, target=TARGET)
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

    def test_absent_or_empty_instructions_without_link_permission_still_work(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn, \
                patch.object(Path, 'symlink_to', side_effect=PermissionError()) as link:
            home = Path(folder)
            (home/'auth.json').touch()
            for name in (None, 'AGENTS.md', 'AGENTS.override.md'):
                if name:
                    (home/name).touch()
                task = Detection(effort='high', home=home, target=TARGET)
                try:
                    self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']), home)
                    self.assertFalse(task.used_compat)
                finally:
                    task.close()
            self.assertEqual(link.call_count,3)

    def test_profile_creation_failure_never_starts_a_paid_probe(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch.object(Path, 'mkdir', side_effect=PermissionError()), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            (home/'AGENTS.md').write_text('fixture')
            with self.assertRaisesRegex(ProbeError, '隔离'):
                Detection(effort='max', home=home, target=TARGET)
            spawn.assert_not_called()
            self.assertEqual({p.name for p in home.iterdir()}, {'auth.json', 'AGENTS.md'})

    def test_link_denied_automatically_reuses_profile_without_extra_request(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').write_text('fixture')
            (home/'AGENTS.md').write_text('private instructions')
            (home/'rules').mkdir()
            denied = PermissionError()
            denied.winerror = 1314
            for error in ([denied], [None, denied], [PermissionError()]):
                spawn.reset_mock()
                with patch.object(Path, 'symlink_to', side_effect=error):
                    task = Detection(effort='high', home=home, target=TARGET)
                try:
                    self.assertTrue(task.used_compat)
                    self.assertEqual(Path(spawn.call_args.kwargs['env']['CODEX_HOME']), home)
                    self.assertEqual(spawn.call_count, 1)
                finally:
                    task.close()
            self.assertEqual((home/'auth.json').read_text(), 'fixture')
            self.assertEqual((home/'AGENTS.md').read_text(), 'private instructions')
            self.assertEqual({f.name for f in home.iterdir()}, {'rules','auth.json','AGENTS.md'})

    def test_disk_error_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex', return_value='codex.exe'), \
                patch('dubias_local.subprocess.Popen') as spawn:
            home = Path(folder)
            (home/'auth.json').touch()
            (home/'AGENTS.override.md').write_text('override')
            full = OSError()
            full.winerror = 112
            with patch.object(Path, 'symlink_to', side_effect=full):
                with self.assertRaisesRegex(ProbeError, '112'):
                    Detection(effort='high', home=home, target=TARGET)
            spawn.assert_not_called()

    def test_no_silent_max_fallback(self):
        with patch('dubias_local.subprocess.Popen') as run:
            for effort in ('', 'unknown'):
                with self.assertRaisesRegex(ValueError, '推理档位'):
                    Detection(effort=effort, target=TARGET)
            run.assert_not_called()

    def test_cli_options_follow_executable_capabilities_before_sampling(self):
        from dubias_local import _native_options, _hello_command
        self.addCleanup(_native_options.cache_clear)
        native_help = b'  --effort <LEVEL>\n  --web-search <MODE>\n'
        with patch('dubias_local.subprocess.run') as command:
            command.return_value = subprocess.CompletedProcess([],0,stdout=native_help)
            native = _native_options('fake.exe','0.180.0-alpha.5.1')
            self.assertTrue(native)
            self.assertTrue(_native_options('fake.exe','0.180.0-alpha.5.1'))
            command.assert_called_once()
            self.assertEqual(command.call_args.args[0], ['fake.exe','exec','--help'])
            command.return_value = subprocess.CompletedProcess([],0,stdout=b'--effort <LEVEL>\n')
            self.assertFalse(_native_options('old.exe','0.179.0'))
        for native in (False,True):
            args=_hello_command('fake.exe','medium',{},TARGET,native)
            self.assertEqual('--effort' in args, native)
            self.assertEqual('--web-search' in args, native)
            self.assertEqual('model_reasoning_effort="medium"' in args, not native)
            self.assertIn('--ignore-user-config',args)
            self.assertIn('--strict-config',args)
            with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex',return_value='fake.exe'), \
                    patch('dubias_local.KillJob'), patch('dubias_local.subprocess.Popen') as spawn, \
                    patch('dubias_local._native_options',return_value=native):
                home = Path(folder)
                (home/'auth.json').touch()
                task = Detection(effort='medium',home=home,provider='openai',target=TARGET)
                try:
                    spawn.assert_called_once()
                    env=spawn.call_args.kwargs['env']
                    self.assertEqual('ASTRA_NATIVE_OPTIONS' in env,native)
                    self.assertEqual(env['ASTRA_BANK_NUMBERS_ONLY'],'1')
                finally:
                    task.close()

    def test_deprecation_warning_cannot_mask_cli_failure(self):
        warning = ('Warning: -c/--config for web_search is deprecated. Use --web-search <MODE>. '
                   'Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>. ')
        for error, expected in [('unexpected status 403 Forbidden','访问被拒'),
                                ('error sending request for url','网络异常'),
                                ('Not logged in. Run codex login','登录异常'),
                                ('unexpected status 429 Too Many Requests','额度或限流'),
                                ('Error loading config.toml','配置异常'),
                                ('error: unexpected argument --no-subagents','参数不兼容'),
                                ('Failed to initialize session','无有效排名')]:
            with self.subTest(error=error):
                report = dict(rounds=[dict(samples=[dict(state='failed',error=warning+error+' PRIVATE_DATA')])])
                with self.assertRaises(ProbeError) as caught:
                    read_result(json.dumps(report), 1)
                self.assertEqual(caught.exception.status,expected)
                self.assertNotIn('PRIVATE_DATA',str(caught.exception))

    def test_native_custom_endpoint_disables_internal_reconnects(self):
        with tempfile.TemporaryDirectory() as folder, patch('dubias_local.native_codex',return_value='fake.exe'), \
                patch('dubias_local._native_options',return_value=True), patch('dubias_local.KillJob'), \
                patch('dubias_local.subprocess.Popen') as spawn:
            home=Path(folder)
            (home/'auth.json').touch()
            (home/'config.toml').write_text('model_provider="custom"\n[model_providers.custom]\n'
                                            'base_url="http://127.0.0.1:9801/v1"\n')
            task=Detection(effort='medium',home=home,provider='custom',target=TARGET)
            try:
                spawn.assert_called_once()
                env=spawn.call_args.kwargs['env']
                options=json.loads(env['ASTRA_PROVIDER'])
                self.assertEqual(options['request_max_retries'],0)
                self.assertEqual(options['stream_max_retries'],0)
                self.assertEqual(options['base_url'],'http://127.0.0.1:9801/v1')
                self.assertEqual(env['ASTRA_REPLACE_REJECTED_SAMPLE'],'1')
            finally:
                task.close()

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

    def test_target_outside_first_three_and_partial_samples(self):
        from dubias_local import valid_stats, target_stats
        ranking=[dict(model=m,probability=p) for m,p in
                 [('first',.76),('second',.23),('third',.009),('fourth',.0008),('sol',.0002)]]
        analysis=dict(used_outputs=3, probability_status='reference_calibrated', results=ranking)
        report=dict(bank=dict(models=5),scored_rounds=1,rounds=[dict(analysis=analysis)])
        summary=read_result(json.dumps(report),0,'SOL')
        self.assertEqual(len(summary['ranked']),3)
        self.assertEqual(summary['target_stats'],dict(rank=5,total=5,percent=.02,shown=5,shared=False))
        self.assertTrue(valid_stats(summary['target_stats']))
        self.assertFalse(valid_stats(dict(summary['target_stats'],percent=float('nan'))))
        self.assertFalse(valid_stats(dict(summary['target_stats'],rank=0)))
        self.assertFalse(valid_stats(dict(summary['target_stats'],rank=7)))
        analysis['used_outputs']=2
        self.assertIsNone(read_result(json.dumps(report),0,'sol')['target_stats']['percent'])
        self.assertIsNone(read_result(json.dumps(report),0,'unknown')['target_stats']['rank'])
        self.assertTrue(target_stats('gpt-6.1-sol',[('gpt-6-astra/6.1-sol',88)],83)['shared'])

    def test_modelbank_visible_ranks_are_parsed_without_sending_target(self):
        from dubias_local import ModelBankRun, valid_bank_score
        import subprocess
        code = """const {parseRanking}=require(process.argv[1]);
        process.stdout.write(JSON.stringify(parseRanking(process.argv[2])));"""
        content = ('最像的模型\ngpt-6.2-astra\nGPT\n52.4%\n置信度\n指纹库收录 83 个模型，'
                   '按库内匹配度排序。全部候选合计 100%。\n1\ngpt-6.2-astra\nGPT\n52.4%\n'
                   '2\ngpt-6.3-astra\nGPT\n46.7%\n3\ngpt-6-astra/6.1-sol\nGPT\n0.8%\n'
                   '4\ngpt-6.2-sol\nGPT\n0.1%\n5\nstep-5\nStep\n0.1%\n')
        data=subprocess.check_output([str(NODE),'-e',code,str(NODE.parent/'modelbank.cjs'),content])
        with tempfile.TemporaryDirectory() as folder:
            run=ModelBankRun.__new__(ModelBankRun)
            run.root=Path(folder)
            (run.root/'result.json').write_bytes(data)
            run.target='gpt-6.2-sol'
            score=run._web_result('rank')
            self.assertTrue(valid_bank_score(score))
            self.assertNotIn('rows',score)
            self.assertEqual(score['target_stats'],dict(rank=4,total=83,percent=.1,shown=5,shared=False))
            run.target='missing'
            self.assertIsNone(run._web_result('rank')['target_stats']['percent'])
            self.assertIsNone(run._web_result('rank')['target_stats']['rank'])

    def test_only_full_calibrated_scores_reach_the_lamp(self):
        analysis = dict(used_outputs=3, results=[dict(model='a', probability=.95),
                                                dict(model='b', probability=.04)])
        report = dict(bank=dict(models=84), scored_rounds=1, rounds=[dict(analysis=analysis)])
        for status in ('unavailable', 'reference_calibrated'):
            analysis['probability_status'] = status
            self.assertFalse(read_result(json.dumps(report), 0, 'not-listed')['covered'])
            self.assertTrue(read_result(json.dumps(report), 0, 'B')['covered'])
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
