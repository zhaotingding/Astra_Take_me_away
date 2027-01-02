"""Offline account-boundary detection. Auth files are stat'ed, never opened."""

from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from local_io import desktop_codex, write_json_atomic


def auth_signature(home):
    try:
        s = (Path(home) / 'auth.json').stat()
        return (s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)
    except OSError:
        return None


def account_key(result):
    """只接受 Codex 同时确认的用户与工作区，不按邮箱、套餐或文件大小猜测。"""
    if not isinstance(result, dict):
        return None
    account, routing = result.get('account'), result.get('workspaceRouting')
    if not isinstance(account, dict) or account.get('type') != 'chatgpt' or not isinstance(routing, dict):
        return None
    ids = [result.get('userId'), routing.get('chatgptAccountId')]
    if not all(isinstance(value,str) and value.strip() for value in ids):
        return None
    return hashlib.sha256(json.dumps(ids, separators=(',', ':')).encode()).hexdigest()


def app_server_logs():
    """供只读 CLI 独占的短期诊断目录。保留原登录目录与会话索引。"""
    try:
        return tempfile.TemporaryDirectory(prefix='astra-guard-', ignore_cleanup_errors=True)
    except OSError:
        return None


class _HandshakeClosed(OSError):
    """CLI 在首次账号查询前已关闭管道。"""


def read_account_key(home, login):
    """后台短连接，只读 account/read。登录文件在查询途中变化时丢弃答复。"""
    if not login or auth_signature(home) != login:
        return None
    env = {k:v for k,v in os.environ.items() if k.upper() in (
        'SYSTEMROOT','WINDIR','USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','PATH')}
    env['CODEX_HOME'] = str(home)
    env['TOKIO_WORKER_THREADS'] = '1'
    command = [str(desktop_codex(for_probe=True)), 'app-server', '--listen', 'stdio://']
    deadline = time.monotonic() + 12
    logs = app_server_logs()
    if logs is not None:
        with logs:
            try:
                return _query_account(home, login, command + ['--log-dir', logs.name], env, deadline)
            except _HandshakeClosed:
                # 旧 CLI 不支持日志目录选项。只在尚未发出 account/read 时回退一次。
                if auth_signature(home) != login or time.monotonic() >= deadline:
                    return None
    return _query_account(home, login, command, env, deadline)


def _query_account(home, login, command, env, deadline):
    with subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS) as proc:
        def send(method, **fields):
            proc.stdin.write(json.dumps(dict(method=method, **fields)).encode()+b'\n')
            proc.stdin.flush()

        queried = False
        timer = threading.Timer(max(0, deadline-time.monotonic()), proc.kill)
        timer.start()
        try:
            send('initialize', id=1, params=dict(clientInfo=dict(name='astra_hud', title='Astra', version='1')))
            for line in proc.stdout:
                msg = json.loads(line)
                if not isinstance(msg, dict) or 'method' in msg:
                    continue
                if time.monotonic() >= deadline:
                    return None
                if msg.get('id') == 1 and not queried:
                    if 'error' in msg or auth_signature(home) != login:
                        return None
                    send('initialized')
                    queried = True
                    send('account/read', id=2, params=dict(refreshToken=False))
                elif msg.get('id') == 2 and queried:
                    if 'error' in msg or auth_signature(home) != login:
                        return None
                    return account_key(msg.get('result'))
            if not queried:
                raise _HandshakeClosed
        except BrokenPipeError as exc:
            if not queried:
                raise _HandshakeClosed from exc
            raise
        finally:
            try:
                with suppress(BrokenPipeError):
                    proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
            finally:
                timer.cancel()
    return None


def bound_settings(path, login, key):
    """旧配置只允许在原登录文件仍匹配时补绑定。不同账号的手动设置分开保存。"""
    if not path.exists():
        return path
    saved = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(saved, dict):
        raise ValueError
    owner = saved.get('account_key')
    if owner is None and saved.get('login') == list(login):
        saved['account_key'] = key
        write_json_atomic(path, saved)
        return path
    if owner == key:
        return path
    directory = path.parent / 'account-settings' / key
    directory.mkdir(parents=True, exist_ok=True)
    return directory / path.name


class AccountBoundary:
    def __init__(self, home):
        self.home = Path(home)
        self.signature = auth_signature(home)
        self.generation = 0
        self.not_before = self.signature[1] / 1e9 if self.signature else float('inf')

    def poll(self, now):
        current = auth_signature(self.home)
        if current == self.signature:
            return False
        self.signature = current
        self.generation += 1
        self.not_before = max(now, current[1] / 1e9) if current else float('inf')
        return True


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (AttributeError, ValueError, OverflowError, OSError, TypeError):
        return None


def windows(raw, *, keep_unknown=False):
    result = []
    if not isinstance(raw, dict):
        return result
    for key in ('primary', 'secondary'):
        value = raw.get(key)
        if not isinstance(value, dict):
            continue
        used = value.get('used_percent', value.get('usedPercent'))
        minutes = value.get('window_minutes', value.get('windowDurationMins'))
        reset = value.get('resets_at', value.get('resetsAt'))
        if type(used) not in (int, float) or not 0 <= used <= 100:
            used = None
        if type(minutes) not in (int, float) or minutes <= 0 or not math.isfinite(minutes):
            minutes = None
        if not keep_unknown and (used is None or minutes is None):
            continue
        result.append(
            dict(
                name=key,
                used_percent=used,
                remaining_percent=100 - used if used is not None else None,
                window_minutes=minutes,
                resets_at=reset,
            )
        )
    return result


def _current(window, at, now):
    reset = window['resets_at']
    if type(reset) in (float, int):
        return math.isfinite(reset) and reset > now
    return now - at <= 600


def snapshot(raw, at, not_before, now, *, allow_last_observation=False):
    if not isinstance(raw, dict) or at is None or at < not_before or at > now + 5:
        return None
    parsed = windows(raw)
    if not parsed:
        return None
    # A reset time is a freshness boundary, not proof the quota has refilled.
    if allow_last_observation:
        # A dated reading remains useful until that particular window resets.
        parsed = [w for w in parsed if _current(w, at, now)]
        if not parsed:
            return None
    elif now - at > 600 or any(
        isinstance(w['resets_at'], (int, float)) and w['resets_at'] <= now for w in parsed
    ):
        return None
    return dict(
        observed_at=datetime.fromtimestamp(at, timezone.utc).isoformat(),
        source='local_session_rate_limit_snapshot',
        live=False,
        limits=[
            dict(
                bucket=raw.get('limit_id') or 'codex',
                plan=raw.get('plan_type') or raw.get('planType'),
                windows=parsed,
            )
        ],
        usage=None,
        errors={},
    )


def display_windows(bucket):
    """Plus 的两行按周期定位，不依赖 primary 和 secondary 的顺序。"""
    if not bucket:
        return []
    rows = bucket['windows']
    by_period = {row.get('window_minutes'): row for row in rows}
    periods = (300, 10080)
    # 同时记录两个周期时，即使快照缺少套餐名也能正确排序。
    if all(minutes in by_period for minutes in periods):
        return [by_period[minutes] for minutes in periods]
    if (
        str(bucket.get('plan')).strip().lower() != 'plus'
        or bucket.get('bucket', 'codex') != 'codex'
        or any(minutes not in periods for minutes in by_period)
    ):
        return rows
    # 缺失的时间窗只在界面中占位，不写回快照或借用其他周期的读数。
    return [
        by_period.get(
            minutes, dict(window_minutes=minutes, remaining_percent=None, resets_at=None, pending=True)
        )
        for minutes in periods
    ]


class QuotaReadings:
    """浮窗按周期缓存读数。仅 Plus 的同一额度桶可以拼合部分快照。"""
    def __init__(self):
        self.plan = None
        self.latest = self.subscription_at = None
        self.rows = {}

    def observe(self, raw, at, not_before, now):
        if not isinstance(raw, dict) or at is None or not not_before <= at <= now + 5:
            return
        if (raw.get('limit_id') or raw.get('limitId') or 'codex') != 'codex':
            return
        rows = windows(raw)
        if not rows:
            return
        plan = str(raw.get('plan_type') or raw.get('planType') or '').strip().lower()
        split = (plan == self.plan == 'plus' and self.rows.keys() <= {300, 10080}
                 and all(w['window_minutes'] in (300, 10080) for w in rows))
        if not split:
            if self.latest is not None and at < self.latest:
                return
            self.rows.clear()
        self.latest = at if self.latest is None else max(self.latest, at)
        self.plan = plan
        for row in rows:
            period = row['window_minutes']
            previous = self.rows.get(period)
            # 新的周读数可能仍携带上一周期已过期的短窗，不让它覆盖重置后的读数。
            if previous and _current(previous, previous['observed_at'], now) and not _current(row, at, now):
                continue
            if not previous or at >= previous['observed_at']:
                self.rows[period] = dict(row, observed_at=at)

    def display(self, now):
        # 先选同一周期的最新记录再验证时效，避免过期后倒退到更早的读数。
        rows = [w for w in self.rows.values() if _current(w, w['observed_at'], now)]
        at = max((w['observed_at'] for w in rows), default=None)
        return display_windows(dict(plan=self.plan, bucket='codex', windows=rows)), at


POLL_SECONDS = (15, 30, 60, 120, 300)
DEFAULT_POLL = 30
GUARD_PERIODS = {300: '5 小时', 10080: '7 天'}
GUARD_ACTIONS = {'off': '关闭', 'hello': 'HELLO', 'probe': '独立抽检'}


class QuotaGuard:
    """预约与提前重置共享同一条执行路径，消费标记先于模型请求落盘。"""
    def __init__(self, path, login, *, demo=False, identity=None):
        self.path = path
        self.login = login
        self.identity = identity
        self.demo = demo
        self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
        self.due = {}
        self.handled = {}
        self.interval = DEFAULT_POLL
        self.baseline = {}
        self.pending = {}
        self.message = ''
        self.error = ''
        if not login or demo or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            changed = data['login'] != list(login)
            if data.get('account_key') != identity or (changed and not identity):
                return
            interval = data.get('interval')
            if type(interval) is int and interval in POLL_SECONDS:
                self.interval = interval
            for period in GUARD_PERIODS:
                key = str(period)
                mode = data['modes'][key]
                if mode not in GUARD_ACTIONS:
                    raise ValueError
                self.modes[period] = mode
                sample = data.get('baseline', {}).get(key)
                if (not changed and mode != 'off' and isinstance(sample, list) and len(sample) == 2
                        and all(type(v) in (float, int) and math.isfinite(v) for v in sample)
                        and 0 <= sample[1] <= 100):
                    self.baseline[period] = tuple(sample)
                for field, target in [('handled', self.handled), ('due', self.due), ('pending', self.pending)]:
                    if changed and field != 'handled':
                        continue
                    at = data.get(field, {}).get(key)
                    if type(at) in (int, float) and 0 < at < 253402300800:
                        target[period] = at
            if isinstance(data.get('message'), str):
                self.message = data['message'][:140]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
            self.due.clear()
            self.pending.clear()
            self.baseline.clear()
            self.error = '守护设置读取失败，已停用。'

    @property
    def enabled(self):
        return any(m != 'off' for m in self.modes.values())

    def save(self):
        if self.demo:
            return True
        try:
            write_json_atomic(self.path, dict(login=self.login, account_key=self.identity, modes=self.modes, due=self.due,
                                              handled=self.handled, message=self.message, interval=self.interval,
                                              baseline=self.baseline, pending=self.pending))
            self.error = ''
            return True
        except OSError:
            self.error = '守护设置写入失败，本次运行已停用，请检查资料目录。'
            self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
            self.due.clear()
            return False

    def configure(self, modes, rows, now, *, interval=None):
        if set(modes) != set(GUARD_PERIODS) or any(v not in GUARD_ACTIONS for v in modes.values()):
            raise ValueError('无效的守护设置')
        if interval is not None:
            if type(interval) is not int or interval not in POLL_SECONDS:
                raise ValueError('无效的轮询间隔')
            self.interval = interval
        for period, mode in modes.items():
            if mode == 'off' or self.modes[period] == 'off':
                self.due.pop(period, None)
                self.baseline.pop(period, None)
                self.pending.pop(period, None)
        self.modes = dict(modes)
        self.observe(rows, now, persist=False)
        return self.save()

    def observe(self, rows, now, *, persist=True):
        changed = False
        for row in rows:
            p, at = row.get('window_minutes'), row.get('resets_at')
            if self.modes.get(p, 'off') == 'off' or row.get('pending'):
                continue
            p = int(p)
            seen = row.get('observed_at', now)
            if type(seen) not in (float, int) or not 0 < seen <= now + 5:
                continue
            previous = self.baseline.get(p)
            if (previous and seen <= previous[0]) or (row.get('observed_at') and seen <= self.handled.get(p, 0)):
                continue
            if at is not None and (type(at) not in (int, float) or not now < at <= now + p*60 + 60):
                continue
            remaining = row.get('remaining_percent')
            old = self.due.get(p)
            # 新快照可能先于定时器到达，换预约时先保留已经到点的任务。
            if old and old <= now and old > self.handled.get(p, 0):
                self.pending.setdefault(p, old)
                self.due.pop(p)
                changed = True
            if type(remaining) in (float, int) and 0 <= remaining <= 100:
                if previous and (not old or old > now) and seen > self.handled.get(p, 0):
                    # 只认回满，或周期明显重开且可用量回升；单独改时间和小额返还均不触发。
                    reopened = old and at and at > old + 60 and abs(at - seen - p*60) <= 120
                    if remaining > previous[1] and (remaining == 100 or reopened):
                        self.pending.setdefault(p, seen)
                        if at is None:
                            self.due.pop(p, None)
                        changed = True
                self.baseline[p] = (seen, remaining)
                changed |= not previous or remaining != previous[1]
            if at and at != old and at > self.handled.get(p, 0):
                self.due[p] = at
                changed = True
        if changed and persist:
            self.save()

    def ready(self, now):
        return tuple(p for p in GUARD_PERIODS if self.modes[p] != 'off' and (
            p in self.pending or (p in self.due and now >= self.due[p]+2
                                  and self.due[p] > self.handled.get(p, 0))))

    def claim(self, now):
        ready = self.ready(now)
        if not ready or self.demo:
            return None
        periods = []
        detected = False
        for p in ready:
            trigger = self.pending.pop(p, None)
            if self.due.get(p, math.inf) <= now:
                trigger = self.due.pop(p)
            elif trigger is not None:
                detected = True
            if now - trigger <= 600:
                periods.append(p)
            self.handled[p] = now
            # 刚回满时旧时间戳可能还没换掉，避免几秒后再按同一边界收费。
            if self.due.get(p, math.inf) <= now + 5:
                self.handled[p] = self.due.pop(p)
            # 动作返回的首份额度只建立基准，不能再次认作重置。
            self.baseline.pop(p, None)
        if not periods:
            self.message = '已错过重置 10 分钟，跳过本次守护'
            self.save()
            return None
        mode = 'probe' if any(self.modes[p] == 'probe' for p in periods) else 'hello'
        label = '、'.join(GUARD_PERIODS[p] for p in sorted(periods))
        if detected:
            label += '重置'
        self.message = label + ' · 本次已登记，重启后不重复发送'
        if self.save():
            return periods, mode, label


def recent_limit_events(home, *, cache=None):
    from catalog import rollout_entries
    # 旧日期目录里的续聊也会更新。按枚举得到的修改时间排名，只为入选项查询完整文件标识。
    def dated_paths():
        for entry in rollout_entries(home):
            try:
                yield entry.stat(follow_symlinks=False).st_mtime_ns, Path(entry.path)
            except OSError:
                continue

    recent = []
    for _, path in heapq.nlargest(24, dated_paths()):
        try:
            stat = path.stat()
        except OSError:
            continue
        recent.append((stat.st_mtime_ns, path, stat.st_size, stat.st_ino))
    if cache is not None:
        for stale in cache.keys() - set(recent):
            del cache[stale]
    for key in recent:
        if cache is not None and key in cache:
            yield from cache[key]
            continue
        _, p, size, _ = key
        events = []
        try:
            with p.open('rb') as f:
                start = max(0, size - 512 * 1024)
                f.seek(start)
                if start:
                    f.readline()
                lines = f.read().splitlines(keepends=True)
            for line in lines:
                if not line.endswith(b'\n') or b'"token_count"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(r, dict) or r.get('type') != 'event_msg':
                    continue
                payload = r.get('payload')
                if not isinstance(payload, dict) or payload.get('type') != 'token_count':
                    continue
                raw = payload.get('rate_limits')
                at = timestamp(r.get('timestamp'))
                if isinstance(raw, dict) and at is not None:
                    events.append((raw, at))
        except OSError:
            continue
        if cache is not None:
            cache[key] = events
        yield from events


def read_local_limits(home, now=None):
    now = time.time() if now is None else now
    boundary = AccountBoundary(home)
    best = None
    best_at = 0
    for raw, at in recent_limit_events(home):
        value = snapshot(raw, at, boundary.not_before, now)
        if value and at >= best_at:
            best = value
            best_at = at
    if auth_signature(home) != boundary.signature:
        best = None
    return best or dict(
        observed_at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        source='local_session_rate_limit_snapshot',
        live=False,
        limits=None,
        usage=None,
        errors={'limits': '无当前登录状态之后的有效额度快照；等待 Codex 自己记录，不启动登录或账户服务。'},
    )
