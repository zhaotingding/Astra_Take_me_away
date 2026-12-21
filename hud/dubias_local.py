"""Dubias 独立抽测和手动样本的本地计分。手动与自动共用同一批次设置。"""
import errno
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from astra_watch import TARGET, probe_effort
from local_io import desktop_codex as native_codex
from lifecycle import KillJob


TOOLS = Path(__file__).resolve().parent.parent / 'dubias'
CLI = TOOLS / 'node_modules' / 'lmfpd' / 'bin' / 'fpd.js'
NODE = TOOLS / 'node.exe'
PROBE_COUNT = 3
REQUEST_TIMEOUT = 180
# 三组并发，每组最多再取一道题，另留启动和计分时间。
BATCH_TIMEOUT = 2 * REQUEST_TIMEOUT + 30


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


class LinkUnavailable(ProbeError):
    """仅在明确的符号链接权限或文件系统限制下允许用户选择兼容模式。"""


def _storage_error(step, exc, *, document=None):
    win = getattr(exc, 'winerror', None)
    code = f'WinError {win}' if win else f'errno {exc.errno}' if exc.errno else type(exc).__name__
    if document and (win in (1, 5, 50, 1314) or
                     (not win and (isinstance(exc, PermissionError) or exc.errno == errno.ENOTSUP))):
        return LinkUnavailable('隔离失败', f'检测到全局 {document}，{step}受限（{code}）。隔离失败，未发起抽检。')
    hint = '磁盘空间不足' if win == 112 or exc.errno == errno.ENOSPC else '请检查目录权限和磁盘状态'
    return ProbeError('隔离失败', f'{step}失败（{code}），{hint}。未发起抽检。')


def _probe_home(home, workspace, allow_global):
    # --ignore-user-config 只跳过 config.toml。全局指令仍由 CODEX_HOME 单独发现。
    try:
        document = next((name for name in ('AGENTS.override.md', 'AGENTS.md')
                         if (home/name).is_file() and (home/name).stat().st_size), None)
    except OSError as exc:
        raise _storage_error('检查全局指令文件', exc) from exc
    if not document:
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
        problem = _storage_error(step, exc, document=document)
        if allow_global and isinstance(problem, LinkUnavailable):
            if (profile/'auth.json').is_symlink():
                (profile/'auth.json').unlink()
            return home, True
        raise problem from exc
    return profile, False


class Detection:
    def __init__(self, samples=None, *, effort='', home=None, allow_global=False):
        self.manual = samples is not None
        self.used_compat = False
        self.effort = probe_effort(effort)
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
                # 通用重试保持关闭，只有明确的题目拒绝允许在原位置换题一次。
                command.extend(['--codex-cli-path', str(native_codex()), '--model', TARGET,
                                '--effort', self.effort, '--count', str(PROBE_COUNT), '--repeat', '1',
                                '--parallel', str(PROBE_COUNT), '--retries', '0',
                                '--timeout', str(REQUEST_TIMEOUT)])
            # 只传 Windows 启动与网络环境，不传 API 密钥、工作目录或当前对话标识。
            allowed = {'SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'USERPROFILE',
                       'USERNAME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PROGRAMDATA',
                       'PROGRAMFILES', 'HOMEDRIVE', 'HOMEPATH', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY'}
            env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
            if not self.manual:
                profile, self.used_compat = _probe_home(home, Path(self.temp.name), allow_global)
                env['CODEX_HOME'] = str(profile)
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
        return read_result(self.output.read(), self.proc.returncode)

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
