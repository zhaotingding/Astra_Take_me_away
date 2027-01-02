"""只观察桌面用户新发起的轮次，每批并发采集三组独立样本，批次间排队。"""
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal
import json
import math
import re
from pathlib import Path
import secrets
import sqlite3
import subprocess
import time

from local_io import write_json_atomic
from accounts import QuotaGuard, auth_signature, bound_settings, read_account_key, recent_limit_events, timestamp
from catalog import local_rollout
from astra_watch import TARGET, model_id, probe_effort, provider_id, turn_model
from costs import price_identity
from dubias_local import (BANK_ERRORS, BATCH_TIMEOUT, PROBE_COUNT, Detection, ModelBankRun, ProbeError,
                          guard_subscription, valid_bank_reply, valid_bank_score, valid_proxy, valid_stats)
from routing import UUID

DEFAULT_PERCENT = 20
DEFAULT_EFFORT = 'medium'
# Persistent 是对话模式，只通过「跟随对话」沿用。
PROBE_LEVELS = ('follow', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra')
REVIEW = 'ModelBank 复核'
BANK_REASONS = ('ModelBank 原题', REVIEW)
HIGH_CONFIDENCE = .95
MIN_LEAD = .50
# 长会话恢复时 turn_context 可能晚于任务起点近两分钟。只延长本地配对，不重发请求。
CONTEXT_WAIT = 180
GRADE_RULE = (f'需 {PROBE_COUNT} 组有效。领先 ≥ {MIN_LEAD*100:g} 点或首选 > {HIGH_CONFIDENCE:.0%} 才判定。'
              '首测不同仅提示疑似，双库冲突保留存疑。')
INSTALL_REASONS = {'install': '安装抽检', 'update': '更新抽检'}
RETRYABLE = {'样本特征异常', '样本不足', '超时', '额度或限流', '无有效排名', '报告异常', '检测异常', '网络异常'}


def probe_time(at):
    recorded = datetime.fromtimestamp(at)
    return recorded.strftime('%H:%M:%S' if recorded.date() == datetime.now().date() else '%m-%d %H:%M')


@dataclass
class Turn:
    thread: str
    turn: str
    at: float
    first: bool
    effort: str = ''
    provider: str = ''
    model: str = ''


class DesktopTurns:
    """只读会话索引及日志的轮次起点。无需读取问题或回答来抽签。"""
    def __init__(self, home, since):
        self.home = home
        self.since = since
        self.offsets = {}
        self.first = {}
        self.pending = {}
        self.contexts = {}
        self.ready = []
        self.index_key = None
        self.index_rows = ()
        self.refresh_at = 0

    def _desktop_rows(self):
        db = max(self.home.glob('state_*.sqlite'), key=lambda p: p.stat().st_mtime_ns, default=None)
        if db is None:
            raise FileNotFoundError('缺少桌面会话索引')
        # 只缓存候选对话。日志追加、半行续写和等待档位的超时仍逐秒检查。
        signature = []
        for path in (db, Path(str(db)+'-wal'), Path(str(db)+'-journal')):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            signature.append((path, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        now = time.monotonic()
        if signature == self.index_key and now < self.refresh_at:
            return self.index_rows
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True, timeout=.4)) as conn:
            # 这是短连接。多数会话未归档，但本次启动以来更新的会话很少。
            # 提示规划器优先按时间缩小范围，不依赖某个版本的索引名。
            conn.execute('PRAGMA cache_size=-128')
            table = conn.execute("PRAGMA table_list('threads')").fetchone()
            # 扫描结果还按发送时间稳定排序。同秒的事件沿用归档索引内的行号顺序。
            order = ' ORDER BY rowid' if table and not table[4] else ''
            rows = conn.execute("""
                SELECT id, rollout_path, created_at FROM threads
                WHERE likelihood(updated_at >= ?, 0.001) AND originator='Codex Desktop' AND thread_source='user'
                  AND likelihood(archived=0, 0.9) AND agent_role IS NULL AND attached_thread_parent_id IS NULL
            """ + order, (int(self.since),)).fetchall()
        self.index_rows = [(thread, Path(file), created) for thread, path, created in rows
                           if UUID.fullmatch(thread) and (file := local_rollout(self.home, path))]
        self.index_key, self.refresh_at = signature, now + 30
        return self.index_rows

    def scan(self, daily_after=''):
        turns = self.ready
        for thread, file, created in self._desktop_rows():
            try:
                self._append(file, thread, created, turns)
            except FileNotFoundError:
                # 新对话可能先登记索引，下一次扫描再读实际落盘的文件。
                continue
        # 两类事件可乱序或跨扫描写入。只缓存型号、档位和线路，不缓存日志正文。
        now = time.time()
        self.contexts = {k:v for k,v in self.contexts.items() if now - v[0] < CONTEXT_WAIT}
        for key, turn in list(self.pending.items()):
            if now - turn.at >= CONTEXT_WAIT:
                turns.append(self.pending.pop(key))
        # 跨对话按发送时间判首轮，先发的档位尚未写完时，后发的不能抢先。
        turns.sort(key=lambda turn: turn.at)
        self.ready = []
        # 每日首轮确定后，其他对话不必等待一条缺失的日志。
        waiting = [t.at for t in self.pending.values() if daily_after is not None
                   and datetime.fromtimestamp(t.at).date().isoformat() > daily_after]
        if waiting:
            earliest = min(waiting)
            for i, turn in enumerate(turns):
                if turn.at > earliest:
                    self.ready = turns[i:]
                    return turns[:i]
        return turns

    def _append(self, path, thread, created, turns):
        stat = path.stat()
        inode, offset, owner, provider = self.offsets.get(path, (None, 0, None, ''))
        if inode != stat.st_ino or stat.st_size < offset:
            offset, owner, provider = 0, None, ''
        if stat.st_size == offset:
            return
        with path.open('rb') as stream:
            stream.seek(offset)
            while True:
                line = stream.readline()
                if not line.endswith(b'\n'):
                    break
                offset += len(line)
                head = line[:240]
                if (b'"session_meta"' not in head and b'"task_started"' not in head
                        and b'"turn_context"' not in head):
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict) or not isinstance(obj.get('payload'), dict):
                    continue
                p = obj['payload']
                if obj.get('type') == 'session_meta':
                    owner = p.get('id')
                    provider = provider_id(p)
                    continue
                if owner == thread and obj.get('type') == 'turn_context':
                    ident = p.get('turn_id')
                    if not isinstance(ident, str) or not UUID.fullmatch(ident):
                        continue
                    key = thread, ident
                    if key not in self.pending and (timestamp(obj.get('timestamp')) or self.since) < self.since:
                        continue
                    self.contexts[key] = (time.time(), turn_model(p), probe_effort(price_identity(p)[2]),
                                          provider_id(p) or provider)
                    self._pair(key, turns)
                    if len(self.contexts) > 64:
                        self.contexts.pop(next(iter(self.contexts)))
                    continue
                if (owner != thread or obj.get('type') != 'event_msg'
                        or p.get('type') != 'task_started'):
                    continue
                attr = p.get('turn_attribution') or {}
                ident = p.get('turn_id')
                if (not isinstance(attr, dict) or attr.get('turn_trigger') != 'composer' or attr.get('parent_turn_id')
                        or not isinstance(ident, str) or not UUID.fullmatch(ident)):
                    continue
                first = self.first.setdefault(thread, ident) == ident and created >= int(self.since)
                at = timestamp(obj.get('timestamp'))
                if at and self.since < at <= time.time():
                    self.pending.setdefault((thread, ident), Turn(thread, ident, at, first))
                    self._pair((thread, ident), turns)
        self.offsets[path] = (stat.st_ino, offset, owner, provider)

    def _pair(self, key, turns):
        if key in self.contexts and key in self.pending:
            turn = self.pending.pop(key)
            _, turn.model, turn.effort, turn.provider = self.contexts.pop(key)
            turns.append(turn)


@dataclass
class Probe:
    source: Turn
    reason: str
    status: str = '排队中'
    detail: str = ''
    attempts: int = 0
    finished_at: float = 0
    winner: str = ''
    target: str = TARGET
    manual: bool = False
    used: int | None = None
    confidence: float | None = None
    runner_up: float | None = None
    legacy: bool = False
    samples: list[dict] | None = None
    bank_reply: dict | None = None
    bank_score: dict | None = None
    covered: bool = True
    target_stats: dict | None = None
    review_of: float = 0
    initial_signal: str = ''

    @property
    def reviewed(self):
        return self.reason == REVIEW and bool(self.winner and self.bank_score and 'model' in self.bank_score)

    @property
    def decision_model(self):
        return self.bank_score['model'] if self.reviewed else self.winner

    @property
    def preflight_failed(self):
        return not self.attempts and self.status in ('线路待核对', '配置异常', '登录异常', '隔离失败')

    @property
    def conflict(self):
        """分开核对复核批内的两库和先后两批的方向。"""
        web = self.bank_score
        if not self.winner or not web or 'model' not in web:
            return ''
        if web['model'].casefold() != self.winner.casefold():
            return '双库冲突'
        if self.reviewed and self.initial_signal == 'mismatch' and web['model'].casefold() == self.target.casefold():
            return '两次抽检冲突'
        return ''

    @property
    def decision_block(self):
        if self.conflict:
            return self.conflict
        if self.target_stats and self.target_stats['shared']:
            return '共用候选，无法区分单一型号'
        if not self.covered:
            return '目标未收录，仅显示最相似候选'
        if self.bank_score and 'model' in self.bank_score:
            stats = self.bank_score.get('target_stats')
            if stats and stats['shared']:
                return '共用候选，无法区分单一型号'
            if self.bank_score['model'].casefold() != self.target.casefold() and not (stats and stats['rank']):
                if stats and stats['total'] == stats['shown']:
                    return 'ModelBank 未收录目标'
                return 'ModelBank 未确认收录目标'
        if self.reviewed and (self.bank_score['uncertain'] or self.bank_score['percent'] <= HIGH_CONFIDENCE * 100):
            return 'ModelBank 未达到复核门槛'
        return ''

    @property
    def confidence_grade(self):
        if (self.legacy or not self.winner or self.used != PROBE_COUNT or not self.target
                or self.confidence is None or self.decision_block):
            return ''
        if self.reason == REVIEW:
            if not self.reviewed or self.initial_signal not in ('uncertain', 'mismatch'):
                return ''
            # 强红还需要首测方向明确，且复核批内两个库确实都收录了目标。
            if self.decision_model.casefold() != self.target.casefold():
                if not self.target_stats or not self.target_stats['rank']:
                    return ''
                if self.initial_signal != 'mismatch':
                    return '较为可信'
            return '相当可信'
        if self.confidence > HIGH_CONFIDENCE:
            return '相当可信' if self.winner.casefold() == self.target.casefold() else '较为可信'
        # 按输入的十进制精度比较，57% 与 7% 正好相差 50 个百分点。
        if self.runner_up is not None and Decimal(str(self.confidence)) - Decimal(str(self.runner_up)) >= Decimal(str(MIN_LEAD)):
            return '较为可信'
        return ''

    @property
    def decision_confidence(self):
        if self.reviewed:
            return self.bank_score['percent'] / 100
        return self.confidence

    def snapshot(self):
        # 统一输出 0–1 库内概率。存疑时保留各库读数，不给冲突结果合成分数。
        value = dict(signal=self.signal, last_at=self.finished_at, used=self.used,
                     grade=self.confidence_grade, target=self.target, verdict=self.verdict,
                     source=('modelbank' if self.reviewed else 'dubias') if self.winner else None,
                     confidence=self.decision_confidence if self.confidence_grade else None)
        if self.winner:
            value['dubias'] = dict(model=self.winner, confidence=self.confidence)
        if self.bank_score and 'model' in self.bank_score:
            value['modelbank'] = dict(model=self.bank_score['model'], confidence=self.bank_score['percent']/100)
        return value

    @property
    def signal(self):
        if self.legacy:
            return 'idle'
        if not self.winner or not self.target:
            return 'retry' if self.status in RETRYABLE else 'idle'
        if not self.confidence_grade:
            return 'uncertain'
        return 'match' if self.decision_model.casefold() == self.target.casefold() else 'mismatch'

    @property
    def lamp(self):
        signal = self.signal
        if signal in ('match', 'mismatch') and self.confidence_grade == '较为可信':
            return 'likely_' + signal
        return signal

    @property
    def verdict(self):
        if self.lamp == 'likely_mismatch':
            return '疑似不一致'
        if self.signal in ('match', 'mismatch'):
            direction = '一致' if self.signal == 'match' else '不一致'
            return f'{direction} · {self.confidence_grade}'
        return {'uncertain': self.conflict or '存疑', 'retry': '可重试'}.get(self.signal, '—')

    @property
    def samples_text(self):
        if self.legacy:
            return '旧版 1 组' if self.used == 1 else '旧版 —'
        return f'{self.used}/{PROBE_COUNT}' if self.used is not None else '—'

    @property
    def confidence_text(self):
        return f'{self.confidence:.1%}' if self.confidence is not None else '—'

    @property
    def filtered_reply(self):
        if not self.bank_reply or not self.samples:
            return False
        return any(slot['raw'] and slot['raw'].split() != re.findall('[0-9]+', answer)
                   for slot, answer in zip(self.samples, self.bank_reply['answers']))

    @property
    def explanation(self):
        if not self.winner:
            return self.detail
        if self.reason == REVIEW:
            score = self.bank_score or {}
            result = f"{score['model']} · {score['percent']:.1f}%" if self.reviewed else '未出分'
            original = probe_time(self.review_of) if self.review_of else '—'
            note = self.decision_block or ('有效样本不足，只显示候选排名' if self.used != PROBE_COUNT else
                                           '未获得库内校准概率' if self.confidence is None else self.verdict)
            return (f'原抽检 {original} · {note}\nModelBank · {result}\n'
                    f'Dubias · {self.winner} · {self.confidence_text}\n{self.detail}')
        if self.decision_block:
            note = self.decision_block
        elif self.legacy and self.used == 1:
            note = '旧版自动抽检按单组排名，未执行新版的三组联合检测'
        elif self.used is None:
            note = '旧记录缺少有效组数或置信度，无法复核'
        elif self.used != PROBE_COUNT:
            note = '有效样本不足，只显示候选排名'
        elif self.confidence is None:
            note = '未获得库内校准概率'
        elif self.runner_up is None:
            note = '未取得第二候选的概率'
        else:
            note = f'第一名比第二名高 {(self.confidence-self.runner_up)*100:.1f} 个百分点'
            if self.signal == 'uncertain':
                note += '，未达到判定门槛'
        return f'有效 {self.samples_text} · Dubias · 库内置信度 {self.confidence_text} · {self.verdict}\n{note}\n{self.detail}'

    def ranked(self, result):
        ranked = result['ranked']
        self.covered = result.get('covered', True)
        self.target_stats = result.get('target_stats')
        self.samples = result.get('samples')
        self.used = result['used']
        self.winner = self.status = ranked[0][0]
        if self.used == PROBE_COUNT:
            self.confidence = ranked[0][1]
            self.runner_up = ranked[1][1] if len(ranked) > 1 else None
        names = [name if prob is None else f'{name} {prob:.1%}' for name, prob in ranked]
        self.detail = ' / '.join(names)
        if result.get('replacement_note'):
            self.detail += '\n' + result['replacement_note']

    @property
    def display_status(self):
        if self.winner:
            return f'{self.winner} · {self.samples_text} · {self.verdict}'
        return self.status


def valid_samples(slots):
    if not isinstance(slots, list) or len(slots) != PROBE_COUNT:
        return False
    for slot in slots:
        if not isinstance(slot, dict) or set(slot) != {'text', 'expected_count', 'raw', 'issue'}:
            return False
        text, raw, expected = slot['text'], slot['raw'], slot['expected_count']
        if (type(expected) is not int or not 1 <= expected <= 1000
                or not all(isinstance(s, str) and len(s) <= 12000 and re.fullmatch('[0-9 ]*', s)
                           for s in (text, raw))):
            return False
        if not text:
            if raw or slot['issue'] not in ('服务端拒绝', '未取得有效数字', 'model_not_found'):
                return False
        elif (slot['issue'] != '' or not 80 <= len(text.split()) <= expected
              or any(len(n) > 3 or not 1 <= int(n) <= 355 for n in text.split())):
            return False
    return True


class AutoProbe:
    def __init__(self, home, data, *, demo=False, verify_account=False):
        self.home = home
        self.demo = demo
        self.data = data
        self.verify_account = verify_account and not demo
        self.identity = self.identity_check = None
        self.identity_retry = 0
        self.path = data / 'astra-auto.json'
        self.login = auth_signature(home)
        self.guard = QuotaGuard(data / 'astra-quota-guard.json', None if self.verify_account else self.login, demo=demo)
        self.guard_check = self.guard_batch = self.guard_events = None
        self.daily = self.new = self.random = False
        self.last_daily = ''
        self.install_turn = None
        self.percent = DEFAULT_PERCENT
        self.override = ''
        self.effort_mode = DEFAULT_EFFORT
        self.proxy = 'codex'
        self.review_enabled = not self.verify_account
        self.error = ''
        self.queue = deque()
        self.history = deque(maxlen=30)
        self.paused_providers = set()
        self.history_path = data / 'astra-probe-history.json'
        self.history_error = ''
        if not demo:
            self._load_history()
        self.seen = set()
        self.task = self.running = self.future = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-turns')
        self.source = DesktopTurns(home, time.time())
        if demo:
            # 展示新装默认值，不修改正式配置或启动抽测。
            self.daily = self.new = self.random = True
            return
        if not self.verify_account:
            self._load_settings(first_login=True)

    def _load_settings(self, *, first_login):
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                if (self.login and isinstance(saved, dict) and saved.get('account_key') == self.identity
                        and (self.identity or saved.get('login') == list(self.login))):
                    self.new, self.random = saved.get('new') is True, saved.get('random') is True
                    # 旧版开启过自动抽检才默认加入每日首轮，保留「全部关闭」。
                    self.daily = saved.get('daily', self.new or self.random) is True
                    day = saved.get('last_daily')
                    if isinstance(day, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                        self.last_daily = day
                    self.override = model_id(saved.get('model'))
                    if saved.get('effort') in PROBE_LEVELS:
                        self.effort_mode = saved['effort']
                    if valid_proxy(saved.get('proxy')):
                        self.proxy = saved['proxy']
                    self.review_enabled = saved.get('review', self.enabled) is True
                    rate = saved.get('percent')
                    if type(rate) is int and 1 <= rate <= 100:
                        self.percent = rate
            except (OSError, ValueError):
                self.error = '设置读取失败，自动抽检保持关闭。'
        elif self.login and first_login:
            # 首次使用即绑定本次登录。之后即使重启时已换号也不沿用默认开关。
            self.review_enabled = True
            self.configure(True, True, DEFAULT_PERCENT, daily=True)

    @property
    def identity_pending(self):
        return self.verify_account and self.identity is None

    def check_identity(self):
        """仅启动、登录变化或失败退避后核对。核对中不读取旧任务，不覆盖原配置。"""
        if not self.identity_pending:
            return
        if not self.login:
            self.error = self.guard.error = '等待确认 Codex 登录'
            return
        if self.identity_check is None:
            if time.monotonic() < self.identity_retry:
                return
            self.error = self.guard.error = '正在核对账号，自动任务已暂停'
            self.identity_check = self.pool.submit(read_account_key, self.home, self.login)
            return
        if not self.identity_check.done():
            return
        check, self.identity_check = self.identity_check, None
        try:
            key = check.result()
            if auth_signature(self.home) != self.login:
                return
            if not key:
                raise ValueError
            auto = self.data / 'astra-auto.json'
            guard = self.data / 'astra-quota-guard.json'
            first_login = not auto.exists() and not guard.exists()
            auto_path = bound_settings(auto, self.login, key)
            guard_path = bound_settings(guard, self.login, key)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self.identity_retry = time.monotonic()+60
            self.error = self.guard.error = '账号未确认，已暂停自动任务并保留原设置'
            return
        if auth_signature(self.home) != self.login:
            return
        self.identity = key
        self.path = auto_path
        self.error = ''
        self.guard = QuotaGuard(guard_path, self.login, identity=key)
        self._load_settings(first_login=first_login)
        self.source = DesktopTurns(self.home, time.time())
        if auto_path != auto and not auto_path.exists():
            self.error = '当前账号未启用自动抽检，原账号设置已保留'
        if guard_path != guard and not guard_path.exists():
            self.guard.message = '当前账号未启用额度守护，原账号设置已保留'

    def _load_history(self):
        if not self.login or not self.history_path.is_file():
            return
        try:
            saved = json.loads(self.history_path.read_text(encoding='utf-8'))
            if saved['login'] != list(self.login):
                return
            # 旧版只会暂停 Astra，将旧暂停记录限定到当时的固定型号。
            self.paused_providers = {(p, TARGET) for p in saved.get('paused_providers', [])
                                     if isinstance(p, str) and provider_id({'model_provider': p}) == p}
            for pair in saved.get('paused_models', []):
                if (isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str)
                        and provider_id({'model_provider': pair[0]}) == pair[0] and model_id(pair[1])):
                    self.paused_providers.add((pair[0], pair[1].casefold()))
            metadata = saved.get('probe_meta', {})
            bank_replies = saved.get('modelbank', {})
            bank_scores = saved.get('modelbank_scores', {})
            records = saved['records'][:self.history.maxlen]
            if not all(isinstance(row, dict) for row in records):
                raise ValueError
            stamps = Counter(row.get('finished_at') for row in records)
            for row in records:
                # 旧自动抽检每次只排名一个样本，旧手动记录可能只有部分成功。
                row.pop('retry_limit', None)
                if 'used' not in row:
                    row['legacy'] = True
                    if row.get('winner') and not row.get('manual'):
                        row['used'] = 1
                probe = Probe(source=Turn(**row.pop('source')), **row)
                if not all(isinstance(x, str) for x in (probe.source.thread, probe.source.turn,
                           probe.source.effort, probe.source.provider, probe.reason, probe.status, probe.detail, probe.winner, probe.target)):
                    raise ValueError
                if (type(probe.attempts) is not int or not 0 <= probe.attempts <= 3
                        or probe.used is not None and (type(probe.used) is not int or not 0 <= probe.used <= PROBE_COUNT)
                        or any(v is not None and (type(v) not in (int, float) or not 0 <= v <= 1)
                               for v in (probe.confidence, probe.runner_up))
                        or type(probe.finished_at) not in (int, float) or not 0 < probe.finished_at <= time.time()+5
                        or type(probe.legacy) is not bool or type(probe.manual) is not bool
                        or probe.winner and probe.status != probe.winner):
                    raise ValueError
                # 兼容已经由早期 1.1.1 读入并重新保存过的旧摘要。
                if probe.winner and (probe.used is None or
                        (probe.used == 1 and not probe.manual and '单样本排名 · ' in probe.detail)):
                    probe.legacy = True
                # 损坏的数字记录不影响同一批的摘要，也不影响其他记录。
                if probe.samples is not None and not valid_samples(probe.samples):
                    probe.samples = None
                # 旧版若有同秒同刻的重复键，已无法辨认旁表归属。只保留行内样本和排名。
                if stamps[probe.finished_at] > 1:
                    probe.covered = False
                    probe.detail = '同一时刻有多批记录，无法确认原始判定。\n' + probe.detail
                    probe.finished_at = self._unique_time(probe.finished_at)
                    self.history.append(probe)
                    continue
                meta = metadata.get(str(probe.finished_at), {}) if isinstance(metadata, dict) else {}
                if isinstance(meta, dict):
                    probe.covered = meta.get('covered', True) is True
                    stats = meta.get('target_stats')
                    if valid_stats(stats):
                        probe.target_stats = stats
                    if probe.reason == REVIEW and meta.get('initial_signal') in ('uncertain', 'mismatch'):
                        at = meta.get('review_of')
                        if type(at) in (int, float) and 0 < at <= probe.finished_at:
                            probe.review_of = at
                            probe.initial_signal = meta['initial_signal']
                if isinstance(bank_replies, dict):
                    reply = bank_replies.get(str(probe.finished_at))
                    probe.bank_reply = reply if valid_bank_reply(reply) and probe.reason in BANK_REASONS else None
                if isinstance(bank_scores, dict):
                    score = bank_scores.get(str(probe.finished_at))
                    probe.bank_score = score if valid_bank_score(score) and probe.reason in BANK_REASONS else None
                    if (probe.bank_score and 'model' in probe.bank_score and isinstance(meta, dict)
                            and valid_stats(meta.get('web_stats'))):
                        probe.bank_score['target_stats'] = meta['web_stats']
                self.history.append(probe)
        except (OSError, KeyError, TypeError, ValueError):
            self.history.clear()
            self.history_error = '本地抽检记录读取失败。'

    def _unique_time(self, at):
        # 历史表、回看和旧客户端都以完成时间索引。仅碰撞时移动到下一个可表示的时刻。
        occupied = {p.finished_at for p in self.history}
        while at in occupied:
            at = math.nextafter(at, math.inf)
        return at

    def record(self, probe, *, used_compat=False, cli_version='', native_url=False, review=False):
        if self.login != auth_signature(self.home):
            return
        if probe.preflight_failed:
            probe.detail = f'预检停止 · 模型请求 0 次 · {probe.source.provider or "默认"} · {probe.target}\n' + probe.detail
        if isinstance(cli_version, str) and cli_version:
            route = probe.source.provider or 'openai'
            if native_url:
                route += '（CLI 按登录方式选择默认地址）'
            probe.detail = f"线路 {route} · {probe.target} · CLI {cli_version}\n" + probe.detail
        if used_compat:
            probe.detail = '系统限制符号链接，本批沿用原登录目录，可能包含全局 AGENTS.md 指令。\n' + probe.detail
        if probe.filtered_reply:
            probe.detail = '回填已过滤越界数字或规范前导零，原始数字已保留。\n' + probe.detail
        probe.finished_at = self._unique_time(probe.finished_at or time.time())
        provider = (probe.source.provider or 'openai', probe.target.casefold())
        if probe.status == '模型不可用':
            self.paused_providers.add(provider)
        elif probe.winner:
            self.paused_providers.discard(provider)
        self.history.appendleft(probe)
        # 只从刚完成的 Dubias 批次派生一次，恢复历史、读取状态和本地复算都不会发请求。
        if (review and self.review_enabled and self.login and not self.demo
                and probe.reason not in BANK_REASONS and probe.used == PROBE_COUNT
                and probe.signal in ('uncertain', 'mismatch') and probe.attempts and not probe.legacy):
            self.queue.appendleft(Probe(probe.source, REVIEW, target=probe.target, manual=probe.manual,
                                        initial_signal=probe.signal, review_of=probe.finished_at))
        if not self.login:
            return
        # 数字样本随批次一起保留和淘汰，不保存题目、对话正文或登录内容。
        # 题组回填数据单独按批次索引，让旧版本仍能读原有的 records。
        entries, bank_replies, bank_scores, metadata = [], {}, {}, {}
        for entry in self.history:
            row = asdict(entry)
            row['source'].pop('model')
            extra = {k: row.pop(k) for k in ('covered', 'review_of', 'initial_signal', 'target_stats')}
            reply = row.pop('bank_reply')
            score = row.pop('bank_score')
            if valid_bank_score(score):
                # 旧版对官网结果字段做严格校验。新增排名留在旁表，降级后仍可查看首选。
                if 'target_stats' in score:
                    extra['web_stats'] = score.pop('target_stats')
                bank_scores[str(entry.finished_at)] = score
            if entry.target_stats or not entry.covered or entry.review_of or 'web_stats' in extra:
                metadata[str(entry.finished_at)] = extra
            if valid_bank_reply(reply):
                bank_replies[str(entry.finished_at)] = reply
            entries.append(row)
        saved = dict(login=self.login, records=entries, paused_models=sorted(self.paused_providers))
        if metadata:
            saved['probe_meta'] = metadata
        if bank_replies:
            saved['modelbank'] = bank_replies
        if bank_scores:
            saved['modelbank_scores'] = bank_scores
        try:
            write_json_atomic(self.history_path, saved)
            self.history_error = ''
        except OSError:
            self.history_error = '记录暂存于内存，无法写入本地。'

    def latest(self, thread, target=None, provider=None):
        """仅新版批次参与当前对话的灯色、完成时间与首行置顶。"""
        if thread:
            return max((p for p in self.history if not p.legacy and p.source.thread == thread
                        and (target is None or p.target.casefold() == target.casefold())
                        and (provider is None or (p.source.provider or 'openai') == (provider or 'openai'))
                        and (p.reason != REVIEW or p.reviewed)
                        and (p.attempts or p.reason in INSTALL_REASONS.values() or p.preflight_failed)
                        and p.finished_at and p.status != '已停止'), key=lambda p: p.finished_at, default=None)

    @property
    def enabled(self):
        return self.daily or self.new or self.random

    @property
    def mode(self):
        modes = []
        if self.daily:
            modes.append('每日首轮')
        if self.new:
            modes.append('新对话')
        if self.random:
            modes.append(f'{self.percent}%' if modes else f'随机 {self.percent}%')
        return ' + '.join(modes) or '关闭'

    def _save_settings(self, new, random, percent, daily, day):
        write_json_atomic(self.path, dict(new=new, random=random, login=self.login, account_key=self.identity, percent=percent,
                                          daily=daily, last_daily=day, model=self.override,
                                          review=self.review_enabled, effort=self.effort_mode, proxy=self.proxy))

    @property
    def connection(self):
        # 手动、自动和守护共用当前登录的连接选项，离线复算无需代理。
        options = dict(home=self.home)
        if self.proxy != 'codex':
            options['proxy'] = self.proxy
        return options

    def target(self, watch):
        return self.override or model_id(watch.get('probe_model'))

    def sampling_effort(self, logged):
        # 仍需确认触发轮次的日志。固定档只改变独立请求，不覆盖对话原始记录。
        observed = probe_effort(logged)
        return observed if not observed or self.effort_mode == 'follow' else self.effort_mode

    def set_options(self, override, review, *, effort=None, proxy=None):
        if self.identity_pending:
            return False
        if self.demo or not self.login or self.login != auth_signature(self.home):
            self.error = '登录状态不可确认，请先检查 Codex 登录。'
            return False
        if override and not model_id(override):
            self.error = '请输入有效的模型 ID'
            return False
        if effort is not None and effort not in PROBE_LEVELS:
            raise ValueError('不支持的抽检推理强度')
        previous = self.override, self.review_enabled, self.effort_mode, self.proxy
        if proxy is not None:
            if not valid_proxy(proxy):
                self.error = '请输入 HTTP 代理地址和端口，不含账号、密码或路径。'
                return False
            self.proxy = proxy
        if effort is not None:
            self.effort_mode = effort
        self.override, self.review_enabled = override, review
        try:
            self._save_settings(self.new, self.random, self.percent, self.daily, self.last_daily)
        except OSError:
            self.override, self.review_enabled, self.effort_mode, self.proxy = previous
            self.error = '保存失败，设置未更改'
            return False
        self.error = ''
        if not review:
            self.queue = deque(p for p in self.queue if p.reason != REVIEW)
            if self.running and self.running.reason == REVIEW:
                self.cancel()
        return True

    def configure(self, new, random, percent=None, *, daily=False):
        if self.demo or self.identity_pending:
            return
        # 只接收生效后的新事件。关掉某一模式时，保留另一模式已经命中的请求。
        if (daily or new or random) and (not self.login or self.login != auth_signature(self.home)):
            self.error = '登录状态不可确认，请先检查 Codex 登录。'
            return
        if percent is None:
            percent = self.percent
        if type(percent) is not int or not 1 <= percent <= 100:
            raise ValueError('抽检概率须为 1 到 100 的整数')
        try:
            self._save_settings(new, random, percent, daily, self.last_daily)
            self.percent = percent
            self.error = ''
        except OSError:
            self.error = '保存失败，本次运行已停用。重启前请检查数据目录。'
            daily = new = random = False
        self.daily, self.new, self.random = daily, new, random
        self.source = DesktopTurns(self.home, time.time())
        if self.future:
            self.future.cancel()
            self.future = None

        def enabled(item):
            if item.reason == REVIEW:
                return self.review_enabled and (item.manual or self.enabled)
            if item.reason in INSTALL_REASONS.values():
                return self.enabled
            if item.reason == '每日首轮':
                return daily or (new and item.source.first)
            return new if item.reason == '新对话' else random

        self.queue = deque(item for item in self.queue if enabled(item))
        if self.running and not self.guard_batch and not enabled(self.running):
            self.cancel()

    def queue_install(self, reason, thread, turn, effort, provider='', model=''):
        target = self.override or model_id(model)
        effort = self.sampling_effort(effort)
        if not target or not effort:
            return
        # 与同一轮命中的自动抽检共用一批，不复用启动前的旧结果。
        key = (thread, turn)
        if key in self.seen:
            for item in (self.running, *self.queue):
                if item and item.reason != REVIEW and (item.source.thread, item.source.turn) == key:
                    item.reason = reason
                    return
            if any((p.source.thread, p.source.turn) == key and p.finished_at >= self.source.since
                   and p.attempts for p in self.history):
                return
        # 安装时读到的可能是昨天的对话。等桌面确实上报新消息，再计入每日首轮。
        self.install_turn = key
        self.queue.appendleft(Probe(Turn(thread, turn, time.time(), False, effort, provider, model), reason, target=target))

    def consider(self, turns):
        for t in turns:
            key = (t.thread, t.turn)
            if key in self.seen or t.at <= self.source.since:
                continue
            # 未命中也要记住；重读同一轮不会增加中奖概率。
            self.seen.add(key)
            day = datetime.fromtimestamp(t.at).date().isoformat()
            target = self.override or model_id(t.model)
            effort = self.sampling_effort(t.effort)
            if self.daily and day > self.last_daily:
                reason = '每日首轮'
                if effort and target:
                    # 用发送时的本地日期。排队前落盘，不依赖仅保留 30 批的历史。
                    try:
                        self._save_settings(self.new, self.random, self.percent, True, day)
                    except OSError:
                        self.error = '每日首轮日期保存失败，本轮未追加抽检。'
                        continue
                    self.last_daily = day
            elif self.new and t.first:
                reason = '新对话'
            elif self.random and secrets.randbelow(100) < self.percent:
                reason = f'随机 {self.percent}%'
            else:
                continue
            if key == self.install_turn:
                continue
            if not effort:
                self.record(Probe(t, reason, '已跳过', '未读到本轮支持的推理档位，未发起请求。', target=target))
                continue
            if not target:
                self.record(Probe(t, reason, '已跳过', '模型 ID 不可用，未发起请求。', target=''))
                continue
            # 在入队时冻结强度，复核和补测直接复用本批请求参数。
            self.queue.append(Probe(replace(t, effort=effort), reason, target=target))

    def configure_guard(self, modes, rows, *, interval=None):
        if self.identity_pending:
            return False
        if not self.demo and (not self.login or self.login != auth_signature(self.home)):
            self.guard.error = '请先确认 Codex 订阅登录。'
            return False
        if self.guard_check:
            self.guard_check.cancel()
            self.guard_check = None
        if self.guard_batch and any(self.guard.modes[p] != modes[p] for p in self.guard_batch[0]):
            self.cancel()
        return self.guard.configure(modes, rows, time.time(), interval=interval)

    @property
    def sending_hello(self):
        return bool(self.guard_batch and self.guard_batch[1] == 'hello')

    def _guard_tick(self, now, thread, watch):
        if not self.guard.ready(now):
            self.guard_check = None
            return False
        if self.guard_check is None:
            self.guard_check = self.pool.submit(guard_subscription, self.home)
            return True
        if not self.guard_check.done():
            return True
        check, self.guard_check = self.guard_check, None
        self.guard_batch = self.guard.claim(now)
        if not self.guard_batch:
            return False
        _, mode, label = self.guard_batch
        # HELLO 始终低档。守护在无对话档位时保留跟随模式原有的低档回退。
        effort = self.sampling_effort(watch.get('probe_effort') or 'low') if mode == 'probe' else 'low'
        provider = watch.get('provider') or ''
        source = Turn(thread if watch.get('turn') and thread else '额度守护', f'guard-{now}', now,
                      False, effort, provider)
        target = TARGET if mode == 'hello' else self.target(watch)
        self.running = Probe(source, '额度守护 · ' + label, target=target)
        try:
            if not check.result() or auth_signature(self.home) != self.login:
                raise ProbeError('登录异常', '无法确认 ChatGPT 订阅，未发请求。')
            if not target:
                raise ProbeError('已跳过', '模型 ID 不可用，未发起请求。')
            if (provider or 'openai', target.casefold()) in self.paused_providers:
                raise ProbeError('已跳过', '该线路的模型不可用，未发请求。')
            self.task = Detection(effort=effort, provider=provider, guard_action=mode, target=target, **self.connection)
            self.running.attempts = 1
            self.running.status = '发送 HELLO' if self.sending_hello else '抽测中'
        except ProbeError as exc:
            self._finish(exc.status, str(exc))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self._finish('启动失败', '未能确认登录或启动 CLI。')
        return True

    def tick(self, manual_busy=False, *, rows=(), thread=None, watch=None):
        if self.demo or self.identity_pending or not (self.enabled or self.guard.enabled or self.task or self.queue):
            return
        if auth_signature(self.home) != self.login:
            self.reset_login()
            return
        if self.future and self.future.done():
            try:
                if self.error == '暂时无法读取桌面轮次，等待读取恢复。':
                    self.error = ''
                self.consider(self.future.result())
            except (OSError, ValueError, sqlite3.Error):
                self.error = '暂时无法读取桌面轮次，等待读取恢复。'
            self.future = None
        if self.enabled and self.future is None:
            self.future = self.pool.submit(self.source.scan, self.last_daily if self.daily else None)
        if self.task:
            self._poll_result()
        if self.guard.enabled:
            now = time.time()
            self.guard.observe(rows, now)
            if not self.task and not manual_busy and self._guard_tick(now, thread, watch or {}):
                return
        if not self.task and not manual_busy and self.queue:
            self.running = self.queue.popleft()
            try:
                source = self.running.source
                if (source.provider or 'openai', self.running.target.casefold()) in self.paused_providers:
                    # 不重复发请求，也不让跳过记录冲掉原始错误与数字样本。
                    self.running = None
                    return
                if self.running.reason == REVIEW:
                    self.task = ModelBankRun(effort=source.effort, provider=source.provider,
                                             target=self.running.target, **self.connection)
                    self.running.status = self.task.phase
                    return
                self.task = Detection(effort=source.effort, provider=source.provider,
                                      target=self.running.target, **self.connection)
                self.running.attempts = 1
                self.running.status = '抽测中'
            except ProbeError as exc:
                self._finish(exc.status, str(exc))
            except (OSError, ValueError):
                self._finish('启动失败', '请检查 Codex CLI 与 Dubias 安装。')

    def _poll_result(self):
        try:
            if self.running.reason == REVIEW:
                done = self.task.step()
                self.running.attempts = int(self.task.started)
                self.running.status = self.task.phase
                if not done:
                    return
                self.running.bank_reply = self.task.bank_reply
                self.running.bank_score = self.task.bank_score
            elif self.task.proc.poll() is None:
                if time.monotonic() - self.task.start > BATCH_TIMEOUT:
                    self._finish('超时', '已停止本批请求。')
                return
            result = self.task.read()
        except ProbeError as exc:
            self.running.samples = exc.samples
            self._finish(exc.status, str(exc))
        except (ValueError, OSError):
            self._finish('检测异常', '无法读取检测结果，可稍后重试。')
        else:
            if self.sending_hello:
                self._finish('HELLO 已完成', '')
                return
            self.running.ranked(result)
            if self.running.reason == REVIEW and not self.running.reviewed:
                self._finish('复核失败', self.running.detail)
                return
            self._finish(self.running.status, self.running.detail)

    def _finish(self, status, detail):
        same_account = self.login == auth_signature(self.home)
        if self.guard_batch and same_account:
            # 隔离目录随进程结束删除，先取出本批实际返回的额度事件。
            profile = self.task.private_profile if self.task else None
            self.guard_events = sorted(recent_limit_events(profile), key=lambda pair: pair[1]) if profile else []
            label = self.guard_batch[2]
            self.guard.message = f'{probe_time(time.time())} · {label} · {status}'
            if detail and not self.running.attempts:
                self.guard.message += ' · ' + detail
            self.guard.save()
        if self.running.reason == REVIEW and status != '已停止' and not self.running.reviewed:
            score = getattr(self.task, 'bank_score', None)
            if valid_bank_score(score) and 'error' in score:
                self.running.bank_score = score
                detail = BANK_ERRORS[score['error']] + '\n' + detail
            self.running.winner = ''
        if self.task:
            self.task.close()
        self.running.status = status
        self.running.detail = detail
        if not self.sending_hello:
            self.record(self.running, review=not self.guard_batch, used_compat=bool(self.task and self.task.used_compat),
                        cli_version=getattr(self.task, 'cli_version', ''), native_url=getattr(self.task, 'native_url', False))
        self.task = self.running = self.guard_batch = None

    def cancel(self):
        if self.running:
            self._finish('已停止', '已发出的请求仍可能消耗额度。')

    def lookup(self, thread, turn):
        for item in (self.running, *self.queue, *self.history):
            if item and not item.manual and item.source.thread == thread and item.source.turn == turn:
                return item
        return None

    def reset_login(self):
        self.cancel()
        self.history.clear()
        self.history_error = ''
        self.paused_providers.clear()
        previous = self.login
        self.login = auth_signature(self.home)
        if self.guard_check:
            self.guard_check.cancel()
        self.guard_check = self.guard_events = None
        if self.identity_check:
            self.identity_check.cancel()
        self.identity_check = self.identity = None
        self.identity_retry = 0
        self.path = self.data / 'astra-auto.json'
        self.guard = QuotaGuard(self.data / 'astra-quota-guard.json',
                                None if self.verify_account else self.login, demo=self.demo)
        self.error = ''
        self.new = self.random = self.daily = False
        self.percent = DEFAULT_PERCENT
        if self.future:
            self.future.cancel()
            self.future = None
        self.source = DesktopTurns(self.home, time.time())
        first_login = previous is None and self.login is not None and not self.path.exists()
        self.last_daily = ''
        self.override, self.review_enabled = '', False
        self.effort_mode = DEFAULT_EFFORT
        self.proxy = 'codex'
        self.install_turn = None
        if not self.verify_account:
            self._load_settings(first_login=first_login)
        self.queue.clear()
        self.seen.clear()

    def close(self):
        self.cancel()
        self.queue.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
