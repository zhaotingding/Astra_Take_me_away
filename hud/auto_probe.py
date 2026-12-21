"""只观察桌面用户新发起的轮次，按选择串行发起独立的单样本抽测。"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import secrets
import sqlite3
import time

from accounts import auth_signature, timestamp
from catalog import local_rollout
from dubias_local import Detection
from routing import UUID

DEFAULT_PERCENT = 20


@dataclass
class Turn:
    thread: str
    turn: str
    at: float
    first: bool


class DesktopTurns:
    """只读会话索引及日志的轮次起点。无需读取问题或回答来抽签。"""
    def __init__(self, home, since):
        self.home = home
        self.since = since
        self.offsets = {}
        self.first = {}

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
                if b'"session_meta"' not in head and b'"task_started"' not in head:
                    continue
                obj = json.loads(line)
                p = obj.get('payload') or {}
                if obj.get('type') == 'session_meta':
                    owner = p.get('id')
                    continue
                if (owner != thread or obj.get('type') != 'event_msg'
                        or p.get('type') != 'task_started'):
                    continue
                attr = p.get('turn_attribution') or {}
                ident = p.get('turn_id')
                if (attr.get('turn_trigger') != 'composer' or attr.get('parent_turn_id')
                        or not isinstance(ident, str) or not UUID.fullmatch(ident)):
                    continue
                first = self.first.setdefault(thread, ident) == ident and created >= int(self.since)
                at = timestamp(obj.get('timestamp'))
                if at and self.since < at <= time.time():
                    turns.append(Turn(thread, ident, at, first))
        self.offsets[path] = (stat.st_ino, offset, owner)


@dataclass
class Probe:
    source: Turn
    reason: str
    status: str = '排队中'
    detail: str = ''


class AutoProbe:
    def __init__(self, home, data):
        self.home = home
        self.path = data / 'astra-auto.json'
        self.login = auth_signature(home)
        self.new = self.random = False
        self.percent = DEFAULT_PERCENT
        self.error = ''
        self.queue = deque()
        self.history = deque(maxlen=30)
        self.seen = set()
        self.task = self.running = self.future = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-turns')
        self.source = DesktopTurns(home, time.time())
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                if self.login and isinstance(saved, dict) and saved.get('login') == list(self.login):
                    self.new, self.random = saved.get('new') is True, saved.get('random') is True
                    rate = saved.get('percent')
                    if type(rate) is int and 1 <= rate <= 100:
                        self.percent = rate
            except (OSError, ValueError):
                self.error = '设置读取失败，自动抽检保持关闭。'

    @property
    def mode(self):
        if self.new:
            return f'首轮 + {self.percent}%' if self.random else '新对话'
        return f'随机 {self.percent}%' if self.random else '关闭'

    def configure(self, new, random, percent=None):
        # 只接收生效后的新事件。关掉某一模式时，保留另一模式已经命中的请求。
        if (new or random) and (not self.login or self.login != auth_signature(self.home)):
            self.error = '登录状态不可确认，请先检查 Codex 登录。'
            return
        if percent is None:
            percent = self.percent
        if type(percent) is not int or not 1 <= percent <= 100:
            raise ValueError('抽检概率须为 1 到 100 的整数')
        settings = dict(new=new, random=random, login=self.login, percent=percent)
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(settings), encoding='utf-8')
            tmp.replace(self.path)
            self.percent = percent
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
        if self.running and not enabled(self.running):
            self.cancel()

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
            self.queue.append(Probe(t, reason))

    def tick(self, manual_busy=False):
        if not (self.new or self.random):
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
        if self.queue and not self.task and not manual_busy:
            self.running = self.queue.popleft()
            self.running.status = '抽测中'
            try:
                self.task = Detection(count=1)
            except (OSError, ValueError):
                self._finish('启动失败', '请检查 Codex CLI 与 Dubias 安装。')

    def _poll_result(self):
        if self.task.proc.poll() is None:
            if time.monotonic() - self.task.start > 200:
                self._finish('超时', '已停止，未自动重试。')
            return
        try:
            result = self.task.read()
        except (ValueError, OSError) as exc:
            self._finish('未出分', str(exc))
        else:
            names = [name for name, _ in result['ranked']]
            self._finish(names[0], '单样本排名  ' + '  /  '.join(names))

    def _finish(self, status, detail):
        if self.task:
            self.task.close()
        self.running.status = status
        self.running.detail = detail
        self.history.appendleft(self.running)
        self.task = self.running = None

    def cancel(self):
        if self.running:
            self._finish('已停止', '已发出的请求仍可能消耗额度。')

    def lookup(self, thread, turn):
        for item in (self.running, *self.queue, *self.history):
            if item and item.source.thread == thread and item.source.turn == turn:
                return item
        return None

    def reset_login(self):
        self.login = auth_signature(self.home)
        self.configure(False, False, DEFAULT_PERCENT)
        self.seen.clear()
        self.history.clear()

    def close(self):
        self.cancel()
        self.queue.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
