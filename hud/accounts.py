"""Offline account-boundary detection. Auth files are stat'ed, never opened."""

from datetime import datetime, timezone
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


def snapshot(raw, at, not_before, now, *, allow_last_observation=False):
    if not isinstance(raw, dict) or at is None or at < not_before or at > now + 5:
        return None
    parsed = windows(raw)
    if not parsed:
        return None
    # A reset time is a freshness boundary, not proof the quota has refilled.
    if allow_last_observation:
        # A dated reading remains useful until that particular window resets.
        parsed = [
            w
            for w in parsed
            if (
                math.isfinite(w['resets_at']) and w['resets_at'] > now
                if type(w['resets_at']) in (float, int)
                else now - at <= 600
            )
        ]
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


def read_local_limits(home, now=None):
    import time

    now = time.time() if now is None else now
    boundary = AccountBoundary(home)
    best = None
    best_at = 0
    # Bounded tail reads inspect usage events only; do not open credentials or start any service.
    paths = [
        p for folder in ('sessions', 'archived_sessions') for p in (Path(home) / folder).rglob('*.jsonl')
    ]
    paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in paths[:24]:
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
                payload = r.get('payload') or {}
                if r.get('type') != 'event_msg' or payload.get('type') != 'token_count':
                    continue
                at = timestamp(r.get('timestamp'))
                value = snapshot(payload.get('rate_limits'), at, boundary.not_before, now)
                if value and at >= best_at:
                    best = value
                    best_at = at
        except OSError:
            continue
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
