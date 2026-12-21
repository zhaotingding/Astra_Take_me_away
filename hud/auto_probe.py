"""只观察桌面用户新发起的轮次，按选择串行发起独立的单样本抽测。"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path
import secrets
import sqlite3
import time

from local_io import write_json_atomic
from accounts import auth_signature, timestamp
from catalog import local_rollout
from astra_watch import TARGET, probe_effort
from costs import price_identity
from dubias_local import Detection, ProbeError, RejectedSample
from routing import UUID

DEFAULT_PERCENT = 20
DEFAULT_RETRIES = 1
MAX_RETRIES = 2
RETRYABLE = {'样本特征异常', '样本不足', '超时', '额度或限流', '无有效排名', '报告异常', '检测异常'}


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


class DesktopTurns:
    """只读会话索引及日志的轮次起点。无需读取问题或回答来抽签。"""
    def __init__(self, home, since):
        self.home = home
        self.since = since
        self.offsets = {}
        self.first = {}
        self.pending = {}

    def scan(self):
        db = max(self.home.glob('state_*.sqlite'), key=lambda p: p.stat().st_mtime_ns, default=None)
        if db is None:
            raise FileNotFoundError('缺少桌面会话索引')
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True, timeout=.4)) as conn:
            rows = conn.execute("""
                SELECT id, rollout_path, created_at FROM threads
                WHERE updated_at >= ? AND originator='Codex Desktop' AND thread_source='user'
                  AND archived=0 AND agent_role IS NULL AND attached_thread_parent_id IS NULL
            """, (int(self.since),)).fetchall()
        turns = []
        for thread, path, created in rows:
            file = local_rollout(self.home, path)
            if not file or not UUID.fullmatch(thread):
                continue
            try:
                self._append(Path(file), thread, created, turns)
            except FileNotFoundError:
                # 新对话可能先登记索引，下一次扫描再读实际落盘的文件。
                continue
        # task_started 与 turn_context 可能分两次写入。只等同一对话的同一轮。
        for key, turn in list(self.pending.items()):
            if time.time() - turn.at >= 15:
                turns.append(self.pending.pop(key))
        return sorted(turns, key=lambda turn: turn.at)

    def _append(self, path, thread, created, turns):
        stat = path.stat()
        inode, offset, owner = self.offsets.get(path, (None, 0, None))
        if inode != stat.st_ino or stat.st_size < offset:
            offset, owner = 0, None
        if stat.st_size == offset:
            return
        with path.open('rb') as stream:
            stream.seek(offset)
            while True:
                line = stream.readline()
                if not line.endswith(b'\n'):
                    break
                offset = stream.tell()
                head = line[:240]
                if (b'"session_meta"' not in head and b'"task_started"' not in head
                        and not (self.pending and b'"turn_context"' in head)):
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
                    continue
                if owner == thread and obj.get('type') == 'turn_context':
                    ident = p.get('turn_id')
                    turn = self.pending.pop((thread, ident), None) if isinstance(ident, str) else None
                    if turn:
                        turn.effort = probe_effort(price_identity(p)[2])
                        turns.append(turn)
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
        self.offsets[path] = (stat.st_ino, offset, owner)


@dataclass
class Probe:
    source: Turn
    reason: str
    status: str = '排队中'
    detail: str = ''
    retry_limit: int = 0
    attempts: int = 0
    finished_at: float = 0
    winner: str = ''
    target: str = TARGET
    manual: bool = False

    @property
    def signal(self):
        # 只有独立指纹排名能点亮红绿灯，日志字段吻合不等于完成抽检。
        if self.winner and self.target:
            return 'match' if self.winner == self.target else 'mismatch'
        return 'retry' if self.status in RETRYABLE else 'idle'

    def ranked(self, result):
        names = [name if prob is None else f'{name} {prob:.1%}' for name, prob in result['ranked']]
        self.winner = self.status = result['ranked'][0][0]
        self.detail = ('手动抽测' if self.manual else '单样本排名') + ' · ' + ' / '.join(names)

    @property
    def display_status(self):
        if self.status == '补抽中':
            return f'补抽中 · {self.attempts-1}/{self.retry_limit}'
        return f'{self.status} · 补{self.attempts-1}' if self.attempts > 1 else self.status


class AutoProbe:
    def __init__(self, home, data, *, demo=False):
        self.home = home
        self.demo = demo
        self.path = data / 'astra-auto.json'
        self.login = auth_signature(home)
        self.new = self.random = False
        self.percent = DEFAULT_PERCENT
        self.retries = DEFAULT_RETRIES
        self.error = ''
        self.queue = deque()
        self.history = deque(maxlen=30)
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
            self.new = self.random = True
            return
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                if self.login and isinstance(saved, dict) and saved.get('login') == list(self.login):
                    self.new, self.random = saved.get('new') is True, saved.get('random') is True
                    rate = saved.get('percent')
                    if type(rate) is int and 1 <= rate <= 100:
                        self.percent = rate
                    # 旧配置缺少补抽字段时，沿用原先的不补抽行为。
                    retries = saved.get('retries', 0)
                    if type(retries) is int and 0 <= retries <= MAX_RETRIES:
                        self.retries = retries
                    else:
                        self.retries = 0
            except (OSError, ValueError):
                self.error = '设置读取失败，自动抽检保持关闭。'
        elif self.login:
            # 首次使用即绑定本次登录。之后即使重启时已换号也不沿用默认开关。
            self.configure(True, True, DEFAULT_PERCENT, DEFAULT_RETRIES)

    def _load_history(self):
        if not self.login or not self.history_path.is_file():
            return
        try:
            saved = json.loads(self.history_path.read_text(encoding='utf-8'))
            if saved['login'] != list(self.login):
                return
            for row in saved['records'][:self.history.maxlen]:
                probe = Probe(source=Turn(**row.pop('source')), **row)
                if not all(isinstance(x, str) for x in (probe.source.thread, probe.source.turn,
                           probe.source.effort, probe.reason, probe.status, probe.detail, probe.winner, probe.target)):
                    raise ValueError
                if (type(probe.attempts) is not int or not 0 <= probe.attempts <= 1+MAX_RETRIES
                        or type(probe.finished_at) not in (int, float) or not 0 < probe.finished_at <= time.time()+5
                        or type(probe.manual) is not bool or probe.winner and probe.status != probe.winner):
                    raise ValueError
                self.history.append(probe)
        except (OSError, KeyError, TypeError, ValueError):
            self.history.clear()
            self.history_error = '本地抽检记录读取失败。'

    def record(self, probe):
        if self.login != auth_signature(self.home):
            return
        probe.finished_at = probe.finished_at or time.time()
        self.history.appendleft(probe)
        if not self.login:
            return
        # 仅保留已结束任务的关联信息和排名，不保存题目、回答、对话标题或登录内容。
        saved = dict(login=self.login, records=[asdict(p) for p in self.history])
        try:
            write_json_atomic(self.history_path, saved)
            self.history_error = ''
        except OSError:
            self.history_error = '记录暂存于内存，无法写入本地。'

    def latest(self, thread):
        if thread:
            return max((p for p in self.history if p.source.thread == thread and p.attempts
                        and p.finished_at and p.status != '已停止'), key=lambda p: p.finished_at, default=None)

    @property
    def mode(self):
        if self.new:
            return f'首轮 + {self.percent}%' if self.random else '新对话'
        return f'随机 {self.percent}%' if self.random else '关闭'

    def configure(self, new, random, percent=None, retries=None):
        if self.demo:
            return
        # 只接收生效后的新事件。关掉某一模式时，保留另一模式已经命中的请求。
        if (new or random) and (not self.login or self.login != auth_signature(self.home)):
            self.error = '登录状态不可确认，请先检查 Codex 登录。'
            return
        if percent is None:
            percent = self.percent
        if type(percent) is not int or not 1 <= percent <= 100:
            raise ValueError('抽检概率须为 1 到 100 的整数')
        if retries is None:
            retries = self.retries
        if type(retries) is not int or not 0 <= retries <= MAX_RETRIES:
            raise ValueError('补抽次数须为 0、1 或 2')
        settings = dict(new=new, random=random, login=self.login, percent=percent, retries=retries)
        try:
            write_json_atomic(self.path, settings)
            self.percent = percent
            self.retries = retries
            self.error = ''
        except OSError:
            self.error = '保存失败，本次运行已停用。重启前请检查数据目录。'
            new = random = False
        self.new, self.random = new, random
        self.source = DesktopTurns(self.home, time.time())
        if self.future:
            self.future.cancel()
            self.future = None

        def enabled(item):
            return new if item.reason == '新对话' else random

        self.queue = deque(item for item in self.queue if enabled(item))
        for item in self.queue:
            item.retry_limit = min(item.retry_limit, self.retries)
        if self.running and not enabled(self.running):
            self.cancel()
        elif self.running:
            self.running.retry_limit = min(self.running.retry_limit, self.retries)

    def consider(self, turns):
        for t in turns:
            key = (t.thread, t.turn)
            if key in self.seen or t.at <= self.source.since:
                continue
            # 未命中也要记住；重读同一轮不会增加中奖概率。
            self.seen.add(key)
            if self.new and t.first:
                reason = '新对话'
            elif self.random and secrets.randbelow(100) < self.percent:
                reason = f'随机 {self.percent}%'
            else:
                continue
            if not t.effort:
                self.record(Probe(t, reason, '已跳过', '未读到本轮支持的推理档位，未发起请求。'))
                continue
            self.queue.append(Probe(t, reason, retry_limit=self.retries))

    def tick(self, manual_busy=False):
        if self.demo or not (self.new or self.random):
            return
        if auth_signature(self.home) != self.login:
            self.reset_login()
            return
        if self.future and self.future.done():
            try:
                self.consider(self.future.result())
                self.error = ''
            except (OSError, ValueError, sqlite3.Error):
                self.error = '暂时无法读取桌面轮次，等待读取恢复。'
            self.future = None
        if self.future is None:
            self.future = self.pool.submit(self.source.scan)
        if self.task:
            self._poll_result()
        if not self.task and not manual_busy and (self.running or self.queue):
            probe = self.running or self.queue.popleft()
            self.running = probe
            if probe.attempts > probe.retry_limit:
                self._finish('样本特征异常', '补抽次数已调低，未继续请求。')
                return
            try:
                self.task = Detection(count=1, effort=probe.source.effort)
                probe.attempts += 1
                probe.status = '抽测中' if probe.attempts == 1 else '补抽中'
            except (OSError, ValueError):
                self._finish('启动失败', '请检查 Codex CLI 与 Dubias 安装。')

    def _poll_result(self):
        if self.task.proc.poll() is None:
            if time.monotonic() - self.task.start > 200:
                self._finish('超时', '已停止，未自动重试。')
            return
        try:
            result = self.task.read()
        except RejectedSample as exc:
            if self.running.attempts <= self.running.retry_limit:
                self.task.close()
                self.task = None
                self.running.status = '等待补抽'
                self.running.detail = str(exc)
                return
            self._finish(exc.status, str(exc))
        except ProbeError as exc:
            self._finish(exc.status, str(exc))
        except (ValueError, OSError):
            self._finish('检测异常', '无法读取检测结果，可稍后重试。')
        else:
            self.running.ranked(result)
            self._finish(self.running.status, self.running.detail)

    def _finish(self, status, detail):
        if self.task:
            self.task.close()
        self.running.status = status
        retries = max(0, self.running.attempts - 1)
        self.running.detail = (f'样本特征异常，已补抽 {retries} 次。' if retries else '') + detail
        self.record(self.running)
        self.task = self.running = None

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
        self.login = auth_signature(self.home)
        self.configure(False, False, DEFAULT_PERCENT, DEFAULT_RETRIES)
        self.seen.clear()

    def close(self):
        self.cancel()
        self.queue.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
