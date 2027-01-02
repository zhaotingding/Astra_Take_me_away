"""Dubias 独立抽测和手动样本的本地计分。手动与自动共用同一批次设置。"""
import errno
import sys
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import tomllib
from urllib.parse import urlsplit

from astra_watch import model_id, probe_effort
from accounts import auth_signature
from local_io import cli_version, desktop_codex as native_codex, write_json_atomic
from lifecycle import KillJob


TOOLS = Path(__file__).resolve().parents[1] / 'dubias' / 'runtime'


def runner(mode):
    if getattr(sys, 'frozen', False):
        return [sys.executable, mode]
    return [sys.executable, '-B', '-s', str(Path(__file__).with_name('desktop.py')), mode]


PROBE_COUNT = 3
REQUEST_TIMEOUT = 180
# 三组并发，每组最多补测一次，另留启动和计分时间。
BATCH_TIMEOUT = 2 * REQUEST_TIMEOUT + 30


MODEL_BANK_URL = 'https://modelbank.ai/zh/verify?mode=manual'
SET_ID = re.compile(r'[0-9a-fA-F]{1,8}(?:-[0-9a-fA-F]{1,8}){2}')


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


def _bank_answers(bank_set, samples):
    """只处理可追溯的数字序列。正常原文不截短，不从解释性文本中抓取数字。"""
    if len(samples) != PROBE_COUNT:
        return None
    answers = []
    for sample in samples:
        raw = sample['rawText']
        if (sample['state'] not in ('complete', 'truncated') or not isinstance(raw, str)
                or len(raw) > 12000 or not re.fullmatch(r'[0-9\s,，、\[\];；]+', raw)):
            return None
        digits = re.findall('[0-9]+', raw)
        if len(digits) > 1000 or any(len(n) > 4 for n in digits):
            return None
        numbers = [int(n) for n in digits if 1 <= int(n) <= 355]
        if len(numbers) != len(digits) or any(len(n) > 3 for n in digits):
            # 越界/补零仅在与本地解析的同槽计分序列吻合时才允许清理。
            if numbers[:sample['expectedCount']] != sample['scoredNumbers']:
                return None
            raw = ' '.join(map(str, numbers))
        answers.append(raw)
    reply = dict(set=bank_set, answers=answers)
    return reply if valid_bank_reply(reply) else None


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
    prefix = ''
    for i, (sample, question) in enumerate(zip(one.get('samples', []), one.get('challenges', [])), 1):
        before, after = sample.get('replacedLanguage'), question.get('languageId')
        if sample.get('previousAttempts'):
            action = '原题重试'
        elif before:
            if not all(isinstance(v, str) and re.fullmatch('[a-z]{2,3}', v) for v in (before, after)):
                raise ValueError
            prefix = '拒绝后换题 · '
            action = f'{before}→{after}'
        else:
            continue
        if sample.get('state') in ('complete', 'truncated'):
            outcome = '成功'
        else:
            outcome = '再次被拒' if sample.get('promptRejected') else '失败'
        notes.append(f'第{i}组 {action} {outcome}')
    return prefix + '，'.join(notes)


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


def target_stats(target, candidates, total):
    """只在本机匹配请求 ID。排名从 1 开始，百分数统一为 0 到 100。"""
    if not target or not candidates:
        return None
    target = target.casefold()
    for rank, (name, percent) in enumerate(candidates, 1):
        key = name.casefold()
        # 上游将这两个型号列作一个候选，不能将组概率解释为单个型号的概率。
        shared = (key in ('gpt-6-astra', 'gpt-6-astra/6.1-sol')
                  and target in ('gpt-6-astra', 'gpt-6.1-sol', 'gpt-6-astra/6.1-sol'))
        if key == target or shared:
            return dict(rank=rank, percent=percent, total=total, shown=len(candidates), shared=shared)
    return dict(rank=None, percent=None, total=total, shown=len(candidates), shared=False)


def valid_stats(stats):
    if not isinstance(stats, dict) or set(stats) != {'rank','percent','total','shown','shared'}:
        return False
    rank, percent, total, shown = (stats[k] for k in ('rank','percent','total','shown'))
    return (type(shown) is int and 1 <= shown <= 10000 and type(stats['shared']) is bool
            and (total is None or type(total) is int and shown <= total <= 10000)
            and (rank is None and percent is None and not stats['shared'] or type(rank) is int and 1 <= rank <= shown
                 and (percent is None or type(percent) in (float,int) and 0 <= percent <= 100)))


def read_result(raw, code, target=''):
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
            raise ProbeError('模型不可用', f'{groups} model_not_found · 当前登录线路不支持 {target or "请求的模型"} 或无访问权限。'
                             '请核对模型和服务商设置，不会自动换题或切换模型。')
        if result.get('decision') == 'not_model':
            raise RejectedSample(note)
        if code or not rows or report.get('scored_rounds') != 1:
            if note:
                raise ProbeError('无有效排名', note)
            errors = ' '.join(str(s.get('error', '')) for s in one.get('samples', []))
            details = (errors + ' ' + str(one.get('error', ''))).lower()
            # 0.180 的弃用警告含 --config，不能据此认定用户配置错误。
            if any(s in details for s in ('unexpected argument', 'unrecognized option', 'unknown option')):
                raise ProbeError('参数不兼容', '当前 Codex CLI 不支持抽检参数。请更新 Codex 桌面端后重试。')
            unknown = re.search(r'unknown configuration field .([a-z0-9_.-]+)', details)
            if unknown:
                raise ProbeError('配置异常', f'Codex CLI 无法识别配置项 {unknown[1]}，未进入模型取样。')
            if any(s in details for s in ('error loading config.toml','failed to load config',
                                          'invalid configuration','error parsing config','toml parse error')):
                raise ProbeError('配置异常', 'Codex CLI 读取配置时失败，未进入模型取样。')
            if 'timed out' in details or 'deadline exceeded' in details:
                # 只保留超时来源，不落盘 CLI 原文或线路地址。
                if 'waiting for codex exec' in details:
                    raise ProbeError('超时', '本机等待 Codex CLI 超时，未自动重试。')
                raise ProbeError('超时', 'CLI 报告线路请求超时，未自动重试。')
            if 'too few valid numbers' in details:
                raise ProbeError('样本不足', '有效数字不足，未自动重试。')
            if any(word in details for word in ('rate limit','usage limit','quota','rate_limit','status 429','429 too many requests')):
                raise ProbeError('额度或限流', '抽测受额度或频率限制，未自动重试。')
            if any(word in details for word in ('login', 'log in', 'not logged in', 'unauthorized', 'sign in','status 401')):
                raise ProbeError('登录异常', '抽测未能使用 Codex 登录，请检查桌面端登录状态。')
            if 'status 403' in details or '403 forbidden' in details:
                raise ProbeError('访问被拒', '服务返回 HTTP 403，请核对当前线路和模型访问权限。')
            if any(word in details for word in ('error sending request','connection refused','connection reset',
                                                'failed to connect','dns error','certificate verify','stream disconnected',
                                                'unexpected status 502','unexpected status 503','unexpected status 504')):
                raise ProbeError('网络异常', '无法连接服务或连接中断。请检查网络、代理和服务状态。')
            raise ProbeError('无有效排名', '未获得有效排名。请检查样本完整性或 Codex CLI，未自动重试。')
        used = result['used_outputs']
        if type(used) is not int or not 1 <= used <= PROBE_COUNT:
            raise ValueError
        calibrated = (used == PROBE_COUNT and result.get('probability_status') == 'reference_calibrated'
                      and result.get('decision') != 'partial')
        ranked = []
        for entry in rows:
            prob = entry.get('probability') if calibrated else None
            if prob is not None and (type(prob) not in (int, float) or not 0 <= prob <= 1):
                raise ValueError
            ranked.append((entry['model'], prob))
        # 展示数字，不输出原始提示、会话标识或命令行错误。
        samples = [s['count'] if s.get('state') in ('complete', 'truncated') else None
                   for s in one.get('samples', [])]
        candidates = [(name, 100 * prob if prob is not None else None) for name, prob in ranked]
        stats = target_stats(target, candidates, report['bank']['models'])
        return dict(used=used, ranked=ranked[:3], target_stats=stats,
                    covered=not target or bool(stats and stats['rank']),
                    bank=report['bank']['models'], counts=samples,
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


def _probe_home(home, workspace):
    # --ignore-user-config 只跳过 config.toml。全局指令仍由 CODEX_HOME 单独发现。
    try:
        document = next((name for name in ('AGENTS.override.md', 'AGENTS.md')
                         if (home/name).is_file() and (home/name).stat().st_size), None)
    except OSError as exc:
        raise _storage_error('检查全局指令文件', exc) from exc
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


def _probe_config(home):
    config = home/'config.toml'
    try:
        settings = tomllib.loads(config.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        settings = {}
    except (OSError, ValueError):
        raise ProbeError('配置异常', '无法核对 Codex 服务商配置，未发起请求。') from None
    features = settings.get('features')
    respect_proxy = isinstance(features, dict) and features.get('respect_system_proxy') is True
    return settings, respect_proxy


def codex_proxy_hint(home):
    """只显示代理来源，不展示可能含凭据的环境变量，也不发送网络探测。"""
    if os.getenv('HTTPS_PROXY') or os.getenv('HTTP_PROXY'):
        return '检测到进程代理变量，抽检将优先沿用。'
    try:
        _, enabled = _probe_config(home)
    except ProbeError as exc:
        return str(exc)
    if enabled:
        return '已检测到 Codex 的系统代理开关，抽检将沿用此设置。'
    return '未检测到进程代理变量或 Codex 系统代理开关。需要代理时可在上方选择。'


def _provider_env(home, provider, env):
    """只传当前服务商的白名单字段，另返回是否使用原生地址和系统代理。"""
    settings, respect_proxy = _probe_config(home)
    active = settings.get('model_provider', 'openai')
    if active == 'openai' and provider in ('', 'openai'):
        if settings.get('openai_base_url'):
            raise ProbeError('线路待核对', '检测到自定义 OpenAI 地址，无法确认原对话线路，未发起请求。')
        return False, respect_proxy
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
    return 'base_url' not in options, respect_proxy


def valid_proxy(proxy):
    # 代理地址会保存到本机并用于浏览器启动，拒绝凭据、请求路径和额外参数。
    if not isinstance(proxy, str):
        return False
    if proxy in ('codex', 'system'):
        return True
    if not re.fullmatch(r'http://(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:]+\]):[0-9]{1,5}', proxy):
        return False
    try:
        return bool(urlsplit(proxy).port)
    except ValueError:
        return False


@lru_cache(maxsize=8)
def _supports_system_proxy(executable, version):
    # 不根据版本号猜测实验开关是否可用。只读取功能列表，不发起模型请求。
    try:
        result = subprocess.run([str(executable), 'features', 'list'], capture_output=True, timeout=4,
                                stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(re.search(rb'(?m)^\s*respect_system_proxy\s+', result.stdout))


def _probe_network(env, proxy, respect_proxy, executable, version):
    if not valid_proxy(proxy):
        raise ProbeError('配置异常', '抽检代理无效，请在设置与更新中重新选择。')
    # 跟随模式保留用户显式指定的代理。手动选择 Windows 时只使用 CLI 的系统代理开关。
    if proxy == 'codex' and (not respect_proxy or env.get('HTTPS_PROXY') or env.get('HTTP_PROXY')):
        return
    if proxy in ('codex', 'system'):
        if not _supports_system_proxy(executable, version):
            raise ProbeError('参数不兼容', '当前 CLI 不支持系统代理，请更新 Codex 或选择自定义 HTTP 代理。')
        env.pop('HTTP_PROXY', None)
        env.pop('HTTPS_PROXY', None)
        env['ASTRA_SYSTEM_PROXY'] = '1'
    else:
        env['HTTP_PROXY'] = env['HTTPS_PROXY'] = proxy
    # 不把本机回环服务转发给代理，保留用户原来的内网豁免。
    env['NO_PROXY'] = ','.join(filter(None, (env.get('NO_PROXY'), 'localhost,127.0.0.1,::1')))


def guard_subscription(home):
    """只验证桌面 CLI 的登录类型，避免用 API 密钥执行定时任务。"""
    env = {k: v for k, v in os.environ.items() if k.upper() in
           ('SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PATH')}
    env['CODEX_HOME'] = str(home)
    result = subprocess.run([str(native_codex(for_probe=True)), 'login', 'status'], cwd=home, env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=6,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode == 0 and b'logged in using chatgpt' in (result.stdout + result.stderr).lower()


@lru_cache(maxsize=8)
def _native_options(executable, version):
    """按本机 CLI 实际能力选参数，启动抽检前检查一次，避免发请求后换参数重试。"""
    if not version:
        return False
    try:
        result = subprocess.run([str(executable), 'exec', '--help'], capture_output=True, timeout=4,
                                stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and all(re.search(rb'(?m)^\s*' + flag + rb'\s',result.stdout)
                                         for flag in (b'--web-search',b'--effort'))


def _hello_command(executable, effort, provider_env, target, native):
    cmd = [str(executable), 'exec', '--json', '--strict-config', '--ignore-user-config',
           '--skip-git-repo-check', '--sandbox', 'read-only', '--model', target,
           '-c', 'project_doc_max_bytes=0']
    cmd.extend(['--web-search','disabled','--effort',effort] if native else
               ['-c','web_search="disabled"','-c',f'model_reasoning_effort="{effort}"'])
    if provider_env.get('ASTRA_SYSTEM_PROXY') == '1':
        cmd.extend(['--enable', 'respect_system_proxy'])
    if provider_env.get('ASTRA_PROVIDER'):
        provider = json.loads(provider_env['ASTRA_PROVIDER'])
        name = provider['name']
        fields = ','.join(k + '=' + json.dumps(v) for k, v in provider.items())
        cmd.extend(['-c', f'model_provider="{name}"', '-c', f'model_providers.{name}={{{fields}}}'])
    return cmd + ['HELLO']


class Detection:
    def __init__(self, samples=None, *, effort='', home=None, provider='', guard_action='', bank_task=None,
                 target='', proxy='codex'):
        self.manual = samples is not None
        self.target = model_id(target)
        if not self.manual and not self.target:
            raise ProbeError('已跳过', '模型 ID 不可用，未发起请求。')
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
            command = runner('--run-dubias')
            if self.manual:
                path = Path(self.temp.name) / 'numbers.json'
                path.write_text(json.dumps(samples), encoding='utf-8')
                command.extend(['--input', str(path)])
            else:
                # 先校验线路，再启动任何 CLI 子进程。
                provider_env = {}
                self.native_url, respect_proxy = _provider_env(home, provider, provider_env)
                if guard_action and provider_env and not self.native_url:
                    raise ProbeError('线路待核对', '额度守护仅使用本机订阅，不向自定义 API 地址发消息。')
                # Dubias 走拒绝换题，ModelBank 只允许同一题号原题重试。两者互斥。
                executable = native_codex(for_probe=True)
                self.cli_version = cli_version(executable)
                native = _native_options(executable, self.cli_version)
                # 自定义端点的 CLI 内部重连独立于 Dubias 的 --retries。禁止重放已提交的取样。
                if native and provider_env and not self.native_url:
                    route = json.loads(provider_env['ASTRA_PROVIDER'])
                    route.update(request_max_retries=0, stream_max_retries=0)
                    provider_env['ASTRA_PROVIDER'] = json.dumps(route, ensure_ascii=False)
                if self.hello:
                    self.output = tempfile.TemporaryFile('w+b')
                else:
                    command.extend(['--codex-cli-path', str(executable), '--model', self.target,
                                    '--effort', self.effort, '--count', str(PROBE_COUNT), '--repeat', '1',
                                    '--parallel', str(PROBE_COUNT), '--retries', '1' if self.bank_set else '0',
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
                _probe_network(env, proxy, respect_proxy, executable, self.cli_version)
                env.update(provider_env)
                if self.hello:
                    command = _hello_command(executable, self.effort, env, self.target, native)
                else:
                    env['ASTRA_BANK_NUMBERS_ONLY'] = '1'
                    if native:
                        env['ASTRA_NATIVE_OPTIONS'] = '1'
                profile, self.used_compat = _probe_home(home, Path(self.temp.name))
                if guard_action and profile != home:
                    self.private_profile = profile
                env['CODEX_HOME'] = str(profile)
                if not self.bank_set:
                    env['ASTRA_REPLACE_REJECTED_SAMPLE'] = '1'
                # 取消任务时，三个 CLI 的临时工作目录随批次一起回收。
                env['TEMP'] = env['TMP'] = self.temp.name
            self.proc = subprocess.Popen(command, cwd=self.temp.name, env=env, stdin=subprocess.DEVNULL,
                                         stdout=self.output or subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            self.job = KillJob(self.proc)
            if os.name == 'nt' and not self.job.handle:
                raise OSError('无法管理抽测子进程')
        except (OSError, ValueError):
            self.close()
            raise

    def read(self):
        if self.hello:
            self.output.seek(0)
            if not self.proc.returncode:
                for line in self.output:
                    event = json.loads(line)
                    if isinstance(event, dict) and event.get('type') == 'turn.completed':
                        return
            raise ProbeError('发送失败', 'CLI 未确认 HELLO 完成，不重复发送。')
        try:
            raw = (Path(self.temp.name)/'report.json').read_bytes()
        except OSError:
            raw = b''  # 统一交由 read_result 转换为不含本机路径的报告异常。
        if self.bank_set:
            # 回填只用数字原文，避免把 Dubias 裁剪过的计分序列作为原始回复。
            try:
                samples = json.loads(raw)['rounds'][0]['samples']
                self.bank_reply = _bank_answers(self.bank_set, samples)
            except (ValueError, IndexError, KeyError, TypeError):
                self.bank_reply = None
        return read_result(raw, self.proc.returncode, self.target)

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


BANK_ERRORS = {
    'browser': '无法启动隔离浏览器，请检查是否安装 Edge 或 Chrome。',
    'reply_timeout': '等待三组回复超时，未追加请求。',
    'context': '隔离浏览器已启动，但无法创建检测页面。',
    'bridge': '取题进程意外退出，请检查插件安装和安全软件拦截记录。',
    'deadline': '浏览器取题超过 75 秒，已停止，未请求模型。',
    'page': '浏览器未能打开 ModelBank 检测页，可点「打开 ModelBank」检查。',
    'timeout': '检测页加载超时，已重试一次，未请求模型。',
    'connection': '与 ModelBank 的连接中断，已重试一次，未请求模型。',
    'dns': '无法解析 modelbank.ai，已重试一次，请检查 DNS。',
    'unavailable': 'ModelBank 服务暂不可用，已重试一次，请稍后再试。',
    'limited': 'ModelBank 限制访问频率，请稍后再试。',
    'denied': 'ModelBank 拒绝访问，请打开官网确认访问条件。',
    'http': 'ModelBank 检测页返回异常状态，请打开官网检查。',
    'tls': 'ModelBank 安全连接失败，请检查系统时间、证书或代理。',
    'proxy': '浏览器无法通过代理连接 ModelBank，请检查系统代理。',
    'task': '未能取得可信格式的三道原题，尚未请求模型。',
    'import': '官网没有接受本批回复，未追加请求。',
    'rank': '未取得 ModelBank 排名，已保留本批数字，未追加请求。',
    'samples': '没有取得三条可用的纯数字回复。',
}


def valid_bank_score(score):
    if not isinstance(score, dict):
        return False
    if set(score) == {'error'}:
        return isinstance(score['error'], str) and score['error'] in BANK_ERRORS
    return (set(score) - {'target_stats'} == {'model', 'percent', 'uncertain'}
            and ('target_stats' not in score or valid_stats(score['target_stats']))
            and isinstance(score['model'], str)
            and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.+:/-]{0,99}', score['model']) is not None
            and type(score['percent']) in (float, int) and 0 <= score['percent'] <= 100
            and type(score['uncertain']) is bool)


class ModelBankRun:
    """网页与 Codex 分进程，浏览器只收到题组编号与经过校验的数字回复。"""
    manual = False

    def __init__(self, *, home, provider, effort, target, proxy='codex'):
        self.target = model_id(target)
        if not self.target:
            raise ProbeError('已跳过', '模型 ID 不可用，未发起请求。')
        self.home, self.provider, self.effort = home, provider, effort
        self.login = auth_signature(home)
        if not self.login:
            raise ProbeError('登录异常', '未确认本机登录，未发起抽测。')
        _provider_env(home, provider, {})
        if not valid_proxy(proxy):
            raise ProbeError('配置异常', '抽检代理无效，请在设置与更新中重新选择。')
        self.proxy = proxy
        self.start = self.since = time.monotonic()
        self.phase = '正在从 ModelBank 获取三道原题'
        self.used_compat = self.native_url = self.started = False
        self.cli_version = ''
        self.task = self.result = self.failure = self.bank_reply = self.bank_score = None
        self.temp = tempfile.TemporaryDirectory(prefix='astra-bank-')
        self.root = Path(self.temp.name)
        self.job = self.proc = None
        # 不传入 CODEX_HOME、密钥、用户浏览器配置或会话标识。
        allowed = {'SYSTEMROOT','WINDIR','PATH','PATHEXT','COMSPEC','USERPROFILE','APPDATA',
                   'LOCALAPPDATA','PROGRAMDATA','PROGRAMFILES','PROGRAMFILES(X86)','PROGRAMW6432'}
        env = {k:v for k,v in os.environ.items() if k.upper() in allowed}
        env['TMP'] = env['TEMP'] = self.temp.name
        env['ASTRA_BANK_WAIT_MS'] = str((BATCH_TIMEOUT + 10) * 1000)
        if proxy not in ('codex', 'system'):
            env['ASTRA_BROWSER_PROXY'] = proxy
        try:
            self.proc = subprocess.Popen(runner('--run-bank'), cwd=self.root, env=env,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            self.job = KillJob(self.proc)
            if os.name == 'nt' and not self.job.handle:
                raise OSError('无法管理浏览器进程')
        except OSError:
            self.close()
            raise

    def _web_result(self, default):
        try:
            data = json.loads((self.root/'result.json').read_text(encoding='utf-8'))
        except (ValueError, OSError):
            return {'error':default}
        if isinstance(data, dict) and 'rows' in data:
            rows, total = data.pop('rows'), data.pop('total', None)
            if (valid_bank_score(data) and 'model' in data and isinstance(rows, list) and rows
                    and all(isinstance(v, dict) and set(v) == {'model','percent'}
                            and valid_bank_score(dict(v, uncertain=False)) for v in rows)
                    and rows[0] == dict(model=data['model'], percent=data['percent'])):
                stats = target_stats(self.target, [(r['model'], r['percent']) for r in rows], total)
                if valid_stats(stats):
                    data['target_stats'] = stats
        return data if valid_bank_score(data) else {'error':default}

    def step(self):
        """由面板定时推进，等待网页时不阻塞 Qt，不重放已发出的模型请求。"""
        elapsed = time.monotonic() - self.since
        if self.login != auth_signature(self.home):
            raise ProbeError('登录异常', '登录状态已变化，本批已停止。')
        if not self.started:
            path = self.root/'questions.txt'
            exited = self.proc.poll() is not None
            if exited or elapsed > 75:
                self.bank_score = self._web_result('bridge' if exited else 'deadline')
                raise ProbeError('取题失败', BANK_ERRORS[self.bank_score.get('error','task')])
            if not path.is_file():
                if (self.root/'retry.txt').is_file():
                    self.phase = '正在重试加载 ModelBank（1/1）· 尚未请求模型'
                return False
            text = path.read_text(encoding='utf-8-sig')
            _, questions = modelbank_task(text)
            if len({q['expected_count'] for q in questions}) != PROBE_COUNT:
                raise ProbeError('题组异常', BANK_ERRORS['task'])
            self.task = Detection(effort=self.effort, home=self.home, provider=self.provider, bank_task=text,
                                  target=self.target, proxy=self.proxy)
            self.started = True
            self.since = time.monotonic()
            self.phase = '正在并发抽测 3 组'
            self.cli_version = self.task.cli_version
            self.used_compat, self.native_url = self.task.used_compat, self.task.native_url
            return False
        if self.task:
            if self.task.proc.poll() is None:
                if elapsed > BATCH_TIMEOUT:
                    raise ProbeError('超时', '原题抽测超时，未追加请求。')
                return False
            try:
                self.result = self.task.read()
            except ProbeError as exc:
                self.failure = exc
            self.bank_reply = self.task.bank_reply
            self.task.close()
            self.task = None
            if not valid_bank_reply(self.bank_reply):
                self.bank_score = {'error':'samples'}
                return True
            self.phase = '正在读取 ModelBank 排名'
            self.since = time.monotonic()
            write_json_atomic(self.root/'reply.json', self.bank_reply)
            return False
        if self.proc.poll() is None and elapsed < 80:
            return False
        self.bank_score = self._web_result('rank')
        return True

    def read(self):
        if self.failure:
            raise self.failure
        return self.result

    def close(self):
        if self.task:
            self.task.close()
            self.task = None
        if self.job:
            self.job.close()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=3)
        for delay in (.03, .08, .16, .32):
            try:
                self.temp.cleanup()
                return
            except PermissionError:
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
