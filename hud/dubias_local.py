"""Dubias 独立抽测和手动样本的本地计分。手动与自动共用同一批次设置。"""
import errno
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import tomllib
from urllib.parse import urlsplit

from astra_watch import TARGET, probe_effort
from local_io import cli_version, desktop_codex as native_codex
from lifecycle import KillJob


TOOLS = Path(__file__).resolve().parent.parent / 'dubias'
CLI = TOOLS / 'node_modules' / 'lmfpd' / 'bin' / 'fpd.js'
NODE = TOOLS / 'node.exe'
PROBE_COUNT = 3
REQUEST_TIMEOUT = 180
# 三组并发，每组最多再取一道题，另留启动和计分时间。
BATCH_TIMEOUT = 2 * REQUEST_TIMEOUT + 30


MODEL_BANK_URL = 'https://modelbank.ai/zh/verify?mode=manual&model=' + TARGET
SET_ID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{8}){2}')


def modelbank_task(text):
    """只提取官网离线任务的编号和三道整数题，忽略任务前的操作说明。"""
    if not text or len(text) > 20000:
        raise ValueError('请粘贴官网「精准 · 3 题」的整组任务。')
    try:
        body = text[text.index('{'):]
        header, end = json.JSONDecoder().raw_decode(body)
        payload = json.loads(body[end:].strip())
    except (ValueError, RecursionError):
        raise ValueError('任务格式不符。请复制整组任务或粘贴离线任务全文。') from None
    if (not isinstance(header, dict) or set(header) != {'set', 'answers'}
            or not isinstance(header['set'], str) or not SET_ID.fullmatch(header['set'])
            or header['answers'] != [''] * PROBE_COUNT or not isinstance(payload, dict)
            or set(payload) != {'prompts'} or not isinstance(payload['prompts'], list)
            or len(payload['prompts']) != PROBE_COUNT):
        raise ValueError('需要原始三题任务，不能使用单题、历史回复或其他 JSON。')
    challenges = []
    for i, prompt in enumerate(payload['prompts'], 1):
        if (not isinstance(prompt, str) or not 100 <= len(prompt) <= 1500
                or not all(c.isprintable() or c in '\u00a0\u202f' for c in prompt)
                or re.search(r'[<>{}\\/@=$\x60|]', prompt)):
            raise ValueError(f'第 {i} 题含不支持的字符或格式，未发起请求。')
        numbers = re.findall('[0-9]+', prompt)
        lengths = [n for n in numbers if n not in ('1', '355')]
        if (len(lengths) != 1 or len(lengths[0]) != 3 or not 290 <= int(lengths[0]) <= 340
                or '1' not in numbers or '355' not in numbers):
            raise ValueError(f'第 {i} 题不是可识别的 1 至 355 整数取样题，请到官网重新复制。')
        challenges.append(dict(id=f'modelbank-{i}', prompt=prompt, expected_count=int(lengths[0])))
    return header['set'], challenges


def valid_bank_reply(value):
    if (not isinstance(value, dict) or set(value) != {'set', 'answers'}
            or not isinstance(value['set'], str) or not SET_ID.fullmatch(value['set'])
            or not isinstance(value['answers'], list) or len(value['answers']) != PROBE_COUNT):
        return False
    for answer in value['answers']:
        if (not isinstance(answer, str) or len(answer) > 12000
                or not re.fullmatch(r'[0-9\s,，、\[\];；]+', answer)):
            return False
        digits = re.findall('[0-9]+', answer)
        if not 80 <= len(digits) <= 1000 or not all(len(n) <= 3 and 1 <= int(n) <= 355 for n in digits):
            return False
    return True


def pasted_samples(blocks):
    result = []
    for i, block in enumerate(blocks, 1):
        if not block.strip():
            continue
        if not re.fullmatch(r'[\d\s,，、\[\];；]+', block) or len(block) > 12000:
            raise ValueError(f'样本 {i} 请只粘贴数字序列，去掉说明文字。')
        digits = re.findall(r'\d+', block)
        if not 80 <= len(digits) <= 1000 or any(len(s) > 3 or not 1 <= int(s) <= 355 for s in digits):
            raise ValueError(f'样本 {i} 需含 80 至 1000 个整数，每个在 1 到 355 之间。')
        result.append(dict(text=' '.join(digits), expected_count=len(digits)))
    if not result:
        raise ValueError('请至少粘贴一组数字。')
    return result


class ProbeError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.samples = None


class RejectedSample(ProbeError):
    """本地特征不合格不会触发新的请求。"""
    def __init__(self, note=''):
        super().__init__('样本特征异常', '未出分。相邻数字的变化不符合参考库特征，无法生成排名。' + note)


def _replacement_note(one):
    # 摘要只保留组号、语言及结果，不保留题目、输出或服务端原始错误。
    notes = []
    for i, (sample, question) in enumerate(zip(one.get('samples', []), one.get('challenges', [])), 1):
        before, after = sample.get('replacedLanguage'), question.get('languageId')
        if not before:
            continue
        if not all(isinstance(v, str) and re.fullmatch('[a-z]{2,3}', v) for v in (before, after)):
            raise ValueError
        if sample.get('state') in ('complete', 'truncated'):
            outcome = '成功'
        else:
            outcome = '再次被拒' if sample.get('promptRejected') else '失败'
        notes.append(f'第{i}组 {before}→{after} {outcome}')
    return '拒绝后换题 · ' + '，'.join(notes) if notes else ''


def _model_unavailable(sample):
    if sample.get('errorCode') == 'model_not_found':
        return True
    error = str(sample.get('error', '')).lower()
    return 'model_not_found' in error or 'model is not supported when using codex' in error


def _number_slots(one):
    """保留题号和计分顺序，不把未通过校验的 CLI 文本或错误写入历史。"""
    items = one.get('samples', [])
    if len(items) != PROBE_COUNT or not all('expectedCount' in s for s in items):
        return None
    slots = []
    for item in items:
        expected = item['expectedCount']
        if type(expected) is not int or not 1 <= expected <= 1000:
            return None
        text = raw = issue = ''
        if item.get('state') in ('complete', 'truncated'):
            values = item.get('scoredNumbers')
            if (not isinstance(values, list) or not 80 <= len(values) <= expected
                    or len(values) != item.get('count')
                    or not all(type(v) is int and 1 <= v <= 355 for v in values)):
                return None
            text = ' '.join(map(str, values))
            original = item.get('rawText', '')
            if len(original) <= 12000 and re.fullmatch(r'[0-9\s,，、\[\];；]+', original):
                digits = ' '.join(re.findall('[0-9]+', original))
                if digits != text:
                    raw = digits
        elif _model_unavailable(item):
            issue = 'model_not_found'
        else:
            issue = '服务端拒绝' if item.get('promptRejected') else '未取得有效数字'
        slots.append(dict(text=text, expected_count=expected, raw=raw, issue=issue))
    return slots


def read_result(raw, code):
    slots = None
    try:
        report = json.loads(raw)
        one = report['rounds'][0]
        slots = _number_slots(one)
        result = one.get('analysis') or {}
        rows = result.get('results') or []
        note = _replacement_note(one)
        failed = [str(i) for i, sample in enumerate(one.get('samples', []), 1)
                  if _model_unavailable(sample)]
        if failed or _model_unavailable(one):
            groups = '第 ' + '、'.join(failed) + ' 组' if failed else '本批'
            raise ProbeError('模型不可用', f'{groups} model_not_found · 当前登录线路不支持 {TARGET} 或无访问权限。'
                             '请核对模型和服务商设置，不会自动换题或切换模型。')
        if result.get('decision') == 'not_model':
            raise RejectedSample(note)
        if code or not rows or report.get('scored_rounds') != 1:
            if note:
                raise ProbeError('无有效排名', note)
            errors = ' '.join(str(s.get('error', '')) for s in one.get('samples', []))
            details = (errors + ' ' + str(one.get('error', ''))).lower()
            unknown = re.search(r'unknown configuration field .([a-z0-9_.-]+)', details)
            if unknown:
                raise ProbeError('配置异常', f'Codex CLI 无法识别配置项 {unknown[1]}，未进入模型取样。')
            if 'error loading config.toml' in details:
                raise ProbeError('配置异常', 'Codex CLI 读取配置时失败，未进入模型取样。')
            if 'timed out' in details:
                raise ProbeError('超时', '抽测超时，未获得完整样本。未自动重试。')
            if 'too few valid numbers' in details:
                raise ProbeError('样本不足', '有效数字不足，未自动重试。')
            if any(word in details for word in ('limit', 'quota', 'rate_limit')):
                raise ProbeError('额度或限流', '抽测受额度或频率限制，未自动重试。')
            if any(word in details for word in ('login', 'log in', 'unauthorized', 'sign in')):
                raise ProbeError('登录异常', '抽测未能使用 Codex 登录，请检查桌面端登录状态。')
            if 'config' in details:
                raise ProbeError('配置异常', 'Codex CLI 配置检查失败。请检查当前客户端与 Dubias 的兼容性。')
            raise ProbeError('无有效排名', '未获得有效排名。请检查样本完整性或 Codex CLI，未自动重试。')
        used = result['used_outputs']
        if type(used) is not int or not 1 <= used <= PROBE_COUNT:
            raise ValueError
        calibrated = (used == PROBE_COUNT and result.get('probability_status') == 'reference_calibrated'
                      and result.get('decision') != 'partial')
        ranked = []
        for entry in rows[:3]:
            prob = entry.get('probability') if calibrated else None
            if prob is not None and (type(prob) not in (int, float) or not 0 <= prob <= 1):
                raise ValueError
            ranked.append((entry['model'], prob))
        # 展示数字，不输出原始提示、会话标识或命令行错误。
        samples = [s['count'] if s.get('state') in ('complete', 'truncated') else None
                   for s in one.get('samples', [])]
        return dict(used=used, ranked=ranked, bank=report['bank']['models'], counts=samples,
                    replacement_note=note, samples=slots)
    except ProbeError as exc:
        exc.samples = slots
        raise
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProbeError('报告异常', f'Dubias 未返回可识别的检测报告（退出码 {code}）。') from exc


def _storage_error(step, exc):
    win = getattr(exc, 'winerror', None)
    code = f'WinError {win}' if win else f'errno {exc.errno}' if exc.errno else type(exc).__name__
    hint = '磁盘空间不足' if win == 112 or exc.errno == errno.ENOSPC else '请检查目录权限和磁盘状态'
    return ProbeError('隔离失败', f'{step}失败（{code}），{hint}。未发起抽检。')


def _probe_home(home, workspace, *, private=False):
    # --ignore-user-config 只跳过 config.toml。全局指令仍由 CODEX_HOME 单独发现。
    try:
        document = next((name for name in ('AGENTS.override.md', 'AGENTS.md')
                         if (home/name).is_file() and (home/name).stat().st_size), None)
    except OSError as exc:
        raise _storage_error('检查全局指令文件', exc) from exc
    if not document and not private:
        return home, False
    profile = workspace / 'profile'
    try:
        profile.mkdir()
    except OSError as exc:
        raise _storage_error('创建隔离目录', exc) from exc
    step = '创建登录文件符号链接'
    try:
        # 让原生 CLI 使用原登录和执行规则。浮窗不打开、复制或硬链接凭据。
        (profile/'auth.json').symlink_to(home/'auth.json')
        if (home/'rules').is_dir():
            step = '创建执行规则符号链接'
            (profile/'rules').symlink_to(home/'rules', target_is_directory=True)
    except OSError as exc:
        # 仅对链接权限不足或文件系统不支持自动使用原目录，不因磁盘故障切换。
        win = getattr(exc, 'winerror', None)
        if win in (1, 5, 50, 1314) or (not win and (isinstance(exc, PermissionError) or exc.errno == errno.ENOTSUP)):
            if (profile/'auth.json').is_symlink():
                (profile/'auth.json').unlink()
            return home, bool(document)
        raise _storage_error(step, exc) from exc
    return profile, False


def _provider_url(section, url):
    if isinstance(url, str) and not url.strip():
        raise ProbeError('线路待核对', f'{section} 的 base_url 为空。请核对服务商提供的 Responses 基址。')
    try:
        parsed = urlsplit(url if isinstance(url, str) else '')
        local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
        valid = (parsed.hostname and (parsed.scheme == 'https' or local and parsed.scheme == 'http')
                 and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
                 and re.fullmatch(r'[/A-Za-z0-9_.-]*', parsed.path) and 'sk-' not in parsed.path.lower()
                 and not any(c.isspace() or c in '\\@?#' for c in url)
                 and parsed.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise ProbeError('线路待核对', f'{section} 的 base_url 无效。仅支持 HTTPS 或本机回环地址，不能含凭据、查询参数或片段。')
    return url


def _provider_env(home, provider, env):
    """只传当前服务商的白名单字段，返回是否由原生 CLI 补全自定义线路地址。"""
    config = home/'config.toml'
    try:
        settings = tomllib.loads(config.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        settings = {}
    except (OSError, ValueError):
        raise ProbeError('配置异常', '无法核对 Codex 服务商配置，未发起请求。') from None
    active = settings.get('model_provider', 'openai')
    if active == 'openai' and provider in ('', 'openai'):
        if settings.get('openai_base_url'):
            raise ProbeError('线路待核对', '检测到自定义 OpenAI 地址，无法确认原对话线路，未发起请求。')
        return False
    if not provider or provider != active or not re.fullmatch('[a-zA-Z0-9_-]{1,64}', provider):
        raise ProbeError('线路待核对', '原对话与当前服务商配置不一致。请在当前线路发送一条新消息后再测。')
    providers = settings.get('model_providers')
    row = providers.get(provider) if isinstance(providers, dict) else None
    if not isinstance(row, dict) or row.get('wire_api', 'responses') != 'responses':
        raise ProbeError('线路待核对', f'缺少 {provider} 的 Responses 线路配置，未回退到其他服务商。')
    if any(row.get(k) for k in ('experimental_bearer_token', 'http_headers', 'env_http_headers',
                                'query_params', 'auth', 'auth_command')):
        raise ProbeError('线路待核对', '该线路含额外认证或自定义请求参数，无法隔离复用。未发送请求。')
    section = f'[model_providers.{provider}]'
    options = dict(name=provider, wire_api='responses')
    if 'requires_openai_auth' in row:
        if type(row['requires_openai_auth']) is not bool:
            raise ProbeError('配置异常', '服务商认证设置无效。')
        options['requires_openai_auth'] = row['requires_openai_auth']
    # 仅原生登录允许缺省。保留服务商名称，由 CLI 根据登录方式解析地址。
    if 'base_url' in row:
        options['base_url'] = _provider_url(section, row['base_url'])
    elif not options.get('requires_openai_auth') or 'env_key' in row:
        raise ProbeError('线路待核对', f'{section} 缺少 base_url。无法确认线路，请核对服务商提供的 Responses 基址。')
    elif settings.get('openai_base_url') or settings.get('chatgpt_base_url'):
        raise ProbeError('线路待核对', f'{section} 缺少 base_url，且存在全局地址覆盖，无法确认原对话线路。')
    if 'env_key' in row:
        key = row['env_key']
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) or not os.getenv(key):
            raise ProbeError('登录异常', '当前服务商所需的认证环境变量不可用，未发起请求。')
        # 固定子进程变量名，防止配置中的变量名覆盖 PATH、NODE_OPTIONS 等运行环境。
        options['env_key'] = 'ASTRA_PROVIDER_API_KEY'
        env['ASTRA_PROVIDER_API_KEY'] = os.environ[key]
    env['ASTRA_PROVIDER'] = json.dumps(options, ensure_ascii=False)
    return 'base_url' not in options


def guard_subscription(home):
    """只验证桌面 CLI 的登录类型，避免用 API 密钥执行定时任务。"""
    env = {k: v for k, v in os.environ.items() if k.upper() in
           ('SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PATH')}
    env['CODEX_HOME'] = str(home)
    result = subprocess.run([str(native_codex(for_probe=True)), 'login', 'status'], cwd=home, env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=6,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode == 0 and b'logged in using chatgpt' in (result.stdout + result.stderr).lower()


def _hello_command(executable, effort, provider_env):
    cmd = [str(executable), 'exec', '--json', '--strict-config', '--ignore-user-config',
           '--skip-git-repo-check', '--sandbox', 'read-only', '--model', TARGET,
           '-c', 'project_doc_max_bytes=0', '-c', 'web_search="disabled"',
           '-c', f'model_reasoning_effort="{effort}"']
    if provider_env.get('ASTRA_PROVIDER'):
        provider = json.loads(provider_env['ASTRA_PROVIDER'])
        name = provider['name']
        fields = ','.join(k + '=' + json.dumps(v) for k, v in provider.items())
        cmd.extend(['-c', f'model_provider="{name}"', '-c', f'model_providers.{name}={{{fields}}}'])
    return cmd + ['HELLO']


class Detection:
    def __init__(self, samples=None, *, effort='', home=None, provider='', guard_action='', bank_task=None):
        self.manual = samples is not None
        self.bank_set = self.bank_reply = None
        if bank_task is not None:
            if self.manual or guard_action:
                raise ValueError('ModelBank 题组只能手动启动独立抽检。')
            self.bank_set, challenges = modelbank_task(bank_task)
        self.hello = guard_action == 'hello'
        self.private_profile = None
        self.used_compat = False
        self.native_url = False
        self.effort = probe_effort(effort)
        self.cli_version = ''
        if not self.manual and not self.effort:
            raise ValueError('当前轮次没有可用的推理档位，未发起请求。')
        self.start = time.monotonic()
        if not self.manual:
            home = Path(home or Path.home()/'.codex').resolve()
            if not (home/'auth.json').is_file():
                raise ProbeError('登录异常', '未检测到当前 Codex 登录，未发起抽检。')
        # 独立批次的临时目录位于用户自己的 Codex 目录内，完成或取消时一并清理。
        try:
            self.temp = tempfile.TemporaryDirectory(prefix='astra-numbers-', dir=None if self.manual else home)
        except OSError as exc:
            if self.manual:
                raise
            raise _storage_error('创建抽检工作目录', exc) from exc
        self.output = None
        self.job = self.proc = None
        try:
            self.output = tempfile.TemporaryFile('w+b')
            command = [str(NODE), str(CLI), '--json', '--no-update-check']
            if self.manual:
                path = Path(self.temp.name) / 'numbers.json'
                path.write_text(json.dumps(samples), encoding='utf-8')
                command.extend(['--input', str(path)])
            else:
                # 先校验线路，再启动任何 CLI 子进程。
                provider_env = {}
                self.native_url = _provider_env(home, provider, provider_env)
                if guard_action and provider_env and not self.native_url:
                    raise ProbeError('线路待核对', '额度守护仅使用本机订阅，不向自定义 API 地址发消息。')
                # 通用重试保持关闭，只有明确的题目拒绝允许在原位置换题一次。
                executable = native_codex(for_probe=True)
                self.cli_version = cli_version(executable)
                if self.hello:
                    command = _hello_command(executable, self.effort, provider_env)
                else:
                    command.extend(['--codex-cli-path', str(executable), '--model', TARGET,
                                    '--effort', self.effort, '--count', str(PROBE_COUNT), '--repeat', '1',
                                    '--parallel', str(PROBE_COUNT), '--retries', '0',
                                    '--timeout', str(REQUEST_TIMEOUT)])
                    if self.bank_set:
                        path = Path(self.temp.name) / 'challenges.json'
                        path.write_text(json.dumps(challenges, ensure_ascii=False), encoding='utf-8')
                        command.extend(['--challenges', str(path)])
            # 不继承整套环境；自定义线路只按配置引用单个认证变量。
            allowed = {'SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'USERPROFILE',
                       'USERNAME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PROGRAMDATA',
                       'PROGRAMFILES', 'HOMEDRIVE', 'HOMEPATH', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY'}
            env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
            if not self.manual:
                env.update(provider_env)
                profile, self.used_compat = _probe_home(home, Path(self.temp.name), private=bool(guard_action))
                if guard_action and profile != home:
                    self.private_profile = profile
                env['CODEX_HOME'] = str(profile)
                if not self.bank_set:
                    env['ASTRA_REPLACE_REJECTED_SAMPLE'] = '1'
                # 取消任务时，三个 CLI 的临时工作目录随批次一起回收。
                env['TEMP'] = env['TMP'] = self.temp.name
            self.proc = subprocess.Popen(command, cwd=self.temp.name, env=env, stdin=subprocess.DEVNULL,
                                         stdout=self.output, stderr=subprocess.DEVNULL,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            self.job = KillJob(self.proc)
            if os.name == 'nt' and not self.job.handle:
                raise OSError('无法管理抽测子进程')
        except (OSError, ValueError):
            self.close()
            raise

    def read(self):
        self.output.seek(0)
        if self.hello:
            if not self.proc.returncode:
                for line in self.output:
                    event = json.loads(line)
                    if isinstance(event, dict) and event.get('type') == 'turn.completed':
                        return
            raise ProbeError('发送失败', 'CLI 未确认 HELLO 完成，不重复发送。')
        raw = self.output.read()
        if self.bank_set:
            # 回填只用数字原文，避免把 Dubias 裁剪过的计分序列作为原始回复。
            try:
                samples = json.loads(raw)['rounds'][0]['samples']
                reply = dict(set=self.bank_set, answers=[s['rawText'] for s in samples
                             if s['state'] in ('complete','truncated')])
                if len(samples) == PROBE_COUNT and valid_bank_reply(reply):
                    self.bank_reply = reply
            except (ValueError, IndexError, KeyError, TypeError):
                self.bank_reply = None
        return read_result(raw, self.proc.returncode)

    def close(self):
        if self.job:
            self.job.close()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2)
        if self.output:
            self.output.close()
        # Windows 关闭 Job 后，子进程的工作目录句柄可能稍晚才释放。
        for delay in (.01, .02, .04, .08, .16):
            try:
                self.temp.cleanup()
                return
            except OSError as exc:
                if getattr(exc, 'winerror', None) not in (32, 145):
                    raise
                time.sleep(delay)
        self.temp.cleanup()


class TurnRanking:
    """只对准确匹配取样题的本轮数字做离线排名。切换对话时不会串用结果。"""
    def __init__(self):
        self.results = {}
        self.task = self.key = None

    @staticmethod
    def identity(thread, data):
        sample = data.get('number_sample')
        if sample:
            return (thread, data['turn'], sample['expected_count'], hash(sample['text']))
        return None

    def current(self, thread, data):
        if data.get('number_sample') is False:
            return '样本不足或含非数字文字'
        key = self.identity(thread, data)
        if key:
            return self.results.get(key, '正在本机计分…')
        return ''

    def poll(self, thread, data):
        if self.task:
            try:
                if self.task.proc.poll() is not None:
                    score = self.task.read()
                    self.results[self.key] = '、'.join(model for model, _ in score['ranked'])
                elif time.monotonic() - self.task.start > 45:
                    self.results[self.key] = '本机计分超时'
                else:
                    return
            except (OSError, ValueError):
                self.results[self.key] = '未获得有效排名'
            self.close()
        key = self.identity(thread, data)
        if key and key not in self.results:
            try:
                self.task = Detection([data['number_sample']])
                self.key = key
            except OSError:
                self.results[key] = '检测器启动失败'

    def close(self):
        if self.task:
            self.task.close()
            self.task = self.key = None
