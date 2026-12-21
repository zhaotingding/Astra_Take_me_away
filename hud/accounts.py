"""Offline account-boundary detection. Auth files are stat'ed, never opened."""

from datetime import datetime, timezone
import heapq
import json
import math
from pathlib import Path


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
