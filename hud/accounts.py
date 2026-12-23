"""Offline account-boundary detection. Auth files are stat'ed, never opened."""

from datetime import datetime, timezone
import heapq
import json
import math
from pathlib import Path

from local_io import write_json_atomic


def auth_signature(home):
    try:
        s = (Path(home) / 'auth.json').stat()
        return (s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)
    except OSError:
        return None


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
        self.latest = None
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


GUARD_PERIODS = {300: '5 小时', 10080: '7 天'}
GUARD_ACTIONS = {'off': '关闭', 'hello': 'HELLO', 'probe': '独立抽检'}


class QuotaGuard:
    """只预约已观察到的未来重置点。到点先落盘消费，避免重启后重复收费。"""
    def __init__(self, path, login, *, demo=False):
        self.path = path
        self.login = login
        self.demo = demo
        self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
        self.due = {}
        self.handled = {}
        self.message = ''
        self.error = ''
        if not login or demo or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data['login'] != list(login):
                return
            for period in GUARD_PERIODS:
                key = str(period)
                mode = data['modes'][key]
                if mode not in GUARD_ACTIONS:
                    raise ValueError
                self.modes[period] = mode
                for field, target in [('handled', self.handled), ('due', self.due)]:
                    at = data[field].get(key)
                    if type(at) in (int, float) and 0 < at < 253402300800:
                        target[period] = at
            if isinstance(data.get('message'), str):
                self.message = data['message'][:140]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
            self.due.clear()
            self.error = '守护设置读取失败，已停用。'

    @property
    def enabled(self):
        return any(m != 'off' for m in self.modes.values())

    def save(self):
        if self.demo:
            return True
        try:
            write_json_atomic(self.path, dict(login=self.login, modes=self.modes, due=self.due,
                                              handled=self.handled, message=self.message))
            self.error = ''
            return True
        except OSError:
            self.error = '守护设置写入失败，本次运行已停用，请检查资料目录。'
            self.modes = dict.fromkeys(GUARD_PERIODS, 'off')
            self.due.clear()
            return False

    def configure(self, modes, rows, now):
        if set(modes) != set(GUARD_PERIODS) or any(v not in GUARD_ACTIONS for v in modes.values()):
            raise ValueError('无效的守护设置')
        self.modes = dict(modes)
        self.due = {p: at for p, at in self.due.items() if modes[p] != 'off'}
        self.observe(rows, now, persist=False)
        return self.save()

    def observe(self, rows, now, *, persist=True):
        changed = False
        for row in rows:
            period, at = row.get('window_minutes'), row.get('resets_at')
            if (self.modes.get(period, 'off') == 'off' or type(at) not in (int, float)
                    or not now < at <= now + period*60 + 60 or row.get('pending')
                    or at <= self.handled.get(period, 0) or self.due.get(period) == at):
                continue
            self.due[int(period)] = at
            changed = True
        if changed and persist:
            self.save()

    def ready(self, now):
        # 给重置边界留两秒；长时间关机后不追发过时的请求。
        return tuple(p for p, at in self.due.items()
                     if self.modes[p] != 'off' and at > self.handled.get(p, 0) and now >= at + 2)

    def claim(self, now):
        ready = self.ready(now)
        if not ready or self.demo:
            return None
        periods = [p for p in ready if now - self.due[p] <= 600]
        for p in ready:
            self.handled[p] = self.due.pop(p)
        if not periods:
            self.message = '已错过重置 10 分钟，跳过本次守护'
            self.save()
            return None
        mode = 'probe' if any(self.modes[p] == 'probe' for p in periods) else 'hello'
        label = '、'.join(GUARD_PERIODS[p] for p in sorted(periods))
        self.message = label + ' · 本次已登记，重启后不重复发送'
        if self.save():
            return periods, mode, label


def recent_limit_events(home):
    from catalog import rollout_paths
    # Bounded tail reads inspect usage events only; do not open credentials or start any service.
    def dated_paths():
        for name in rollout_paths(home):
            p = Path(name)
            try:
                yield p.stat().st_mtime_ns, p
            except OSError:
                continue

    for _, p in heapq.nlargest(24, dated_paths()):
        try:
            with p.open('rb') as f:
                size = p.stat().st_size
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
                    yield raw, at
        except OSError:
            continue


def read_local_limits(home, now=None):
    import time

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
