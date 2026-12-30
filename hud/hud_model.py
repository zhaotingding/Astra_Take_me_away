"""Pure-Python HUD view model, telemetry grouping, and anchor geometry.

No Qt or Tkinter imports here so display logic stays fast, deterministic,
and fully testable in headless CI environments.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from routing import AMBIGUOUS_HOST, DURABLE, needs_chat_selection
from transparent import mix
from round_history import RoundCell, effort_name, request_layout, round_layout, speed_name


VIEW_MODES = {
    'auto': '输入栏统计条',
    'floating': '独立悬浮胶囊',
    'expanded': '常驻完整面板',
}

HUD_NAME = 'Astra-Take-me-away'
DETAIL_WIDTH = 348
COST_DETAIL_HEADER = 22
SPEED_HEIGHT = 59
TREND_HEIGHT = 80
QUOTA_ROW_HEIGHT = 47
METRICS_HEIGHT = 46
CONTEXT_HEIGHT = 65
CONTEXT_EXTRA = 72
CONTEXT_ROW = 18

# 已用量和剩余量取原始快照，只有分项按本地可见文本估计。
CONTEXT_PARTS = (
    ('messages', '对话消息', '用户与助手的文字消息'),
    ('system', '系统提示', '模型基础说明与开发者指令'),
    ('tools', '系统工具', '内置工具定义与参数说明，不包含调用和结果'),
    ('skills', '技能', '日志标为技能的说明与目录'),
    ('rules', '规则', '项目规则与权限说明'),
    ('plugins', '插件', '插件命名空间与 MCP 工具声明'),
    ('memory', '记忆', '日志标记的记忆上下文'),
    ('collaboration', '协作指令', '协作与角色说明，不包含独立子智能体的上下文'),
    ('runtime', '运行提示', '时间提醒、运行环境和任务时限等'),
    ('exchange', '工具交互', '工具调用参数和返回的文本'),
    ('other', '未归类', '快照总量减去估算分项，含媒体、封装开销和估算差异'),
)


# 颜色由占用排名决定。剩余空间不参加排名，原顺序只用于相同数量时稳定排序。
GREEN = '#26bd76'
GREEN_LIGHT = '#087d50'
TOP_COLORS = (GREEN, '#ffb037', '#dd79ff')
SMALL_COLOR = '#96a5b9'


COMPACTION_LIMITS = (5, 10)
MAX_COMPACTION_LIMIT = 999


def _valid_compactions(count):
    return type(count) is int and count >= 0


def compaction_status(count, limits=COMPACTION_LIMITS):
    """有效的本机会话记录数才有状态，零次与尚无读数分开。"""
    if not _valid_compactions(count):
        return None
    normal, tight = limits
    if count <= normal:
        return 'muted', f'压缩{count}次：正常使用'
    if count <= tight:
        return 'warn', f'压缩{count}次：紧张'
    return 'danger', f'压缩{count}次：建议新开对话'


def context_rows(snapshot, dark=True, theme=None):
    ctx, mix = snapshot.get('context_window'), snapshot.get('context_mix')
    if not ctx or not mix:
        return []
    counts = mix['counts']
    ranked = sorted((part for part in CONTEXT_PARTS if counts.get(part[0], 0) > 0),
                    key=lambda part: -counts[part[0]])
    if not ranked:
        return []
    if mix['overflow']:
        # 只折算展示值。按最大余数法分配整数 Token，同余时保留原排名。
        total = sum(counts[key] for key, *_ in ranked)
        shares = {key: divmod(counts[key] * ctx['used'], total) for key, *_ in ranked}
        counts = {key: whole for key, (whole, _) in shares.items()}
        extra = ctx['used'] - sum(counts.values())
        for key in sorted(shares, key=lambda k: -shares[k][1])[:extra]:
            counts[key] += 1
    colors = TOP_COLORS if dark else (GREEN_LIGHT, '#e88100', '#a13fcd')
    track = '#484e59' if dark else '#d6dce6'
    if theme:
        colors = (theme.get('series1', theme['green']), theme['series2'], theme['series3'])
        track = theme['track']
    small = SMALL_COLOR if dark else '#728197'
    rows = [(key, name, colors[i] if i < len(colors) else small, note, counts[key])
            for i, (key, name, note) in enumerate(ranked)]
    rows.append(('free', '剩余空间', track,
                 '窗口上限减去当前已用量', ctx['free']))
    return rows


def context_segments(rows, ctx, used_color, free_color):
    """只合并条形图的小项，保留明细和原始总量。"""
    if not rows:
        return [('used', '已使用', used_color, ctx['used']), ('free', '剩余空间', free_color, ctx['free'])]
    k = len(TOP_COLORS)
    segments = [(key, name, color, value) for key, name, color, _, value in rows[:-1][:k]]
    rest = rows[k:-1]
    if rest:
        segments.append(('rest', f'其余 {len(rest)} 项合计', rest[0][2], sum(r[-1] for r in rest)))
    segments.append(('free', '剩余空间', rows[-1][2], ctx['free']))
    return segments


def context_tooltip(key, name, value, limit):
    share = value * 100 / limit
    percent = '<0.01%' if 0 < share < .01 else f'{share:.2f}%'
    prefix = '' if key in ('free', 'used') else '约 '
    return f'{name}  ·  {prefix}{value:,} Token  ·  占窗口 {percent}'


def compact_tokens(value):
    """Format a token count compactly while keeping None distinct from 0."""
    if value is None:
        return '—'
    try:
        n = float(value)
    except (TypeError, ValueError):
        return '—'
    if not math.isfinite(n) or n < 0:
        return '—'
    if n >= 1e9:
        return f'{n / 1e9:.2f}B'
    if n >= 1e6:
        return f'{n / 1e6:.2f}M'
    if n >= 1000:
        return f'{n / 1e3:.1f}K'
    return str(int(round(n)))


def format_duration_ms(ms, provisional=False):
    """Format turn duration in ms cleanly; never fabricate missing durations."""
    if ms is None or isinstance(ms, bool):
        return '—'
    try:
        value = float(ms)
    except (TypeError, ValueError):
        return '—'
    if not math.isfinite(value) or value <= 0:
        return '—'
    prefix = '~' if provisional else ''
    seconds = value / 1000.0
    if seconds < 60:
        return f'{prefix}{seconds:.1f}s'
    total_sec = int(round(seconds))
    if total_sec < 3600:
        mins, secs = divmod(total_sec, 60)
        return f'{prefix}{mins}m {secs:02d}s'
    hours, rem = divmod(total_sec, 3600)
    mins = rem // 60
    return f'{prefix}{hours}h {mins:02d}m'


def reset_percent(ts, minutes, now):
    """圆环只表示周期剩余时间，与可用额度无关。"""
    if not ts or not minutes or isinstance(ts, bool) or isinstance(minutes, bool):
        return None
    try:
        target, period = float(ts), float(minutes) * 60
    except (ValueError, TypeError):
        return None
    if not math.isfinite(target) or not math.isfinite(period) or period <= 0:
        return None
    return max(0., min(100., (target - now) * 100 / period))


def reset_clock_text(ts, now):
    if not ts or isinstance(ts, bool):
        return '—'
    try:
        seconds = max(0, int(float(ts) - now))
    except (ValueError, TypeError, OverflowError):
        return '—'
    if seconds >= 86400:
        return f'{seconds//86400}d{seconds%86400//3600}h'
    if seconds >= 3600:
        return f'{seconds//3600}h{seconds%3600//60}m'
    if seconds >= 60:
        return f'{seconds//60}m{seconds%60}s'
    return f'{seconds}s'


def short_duration(ms):
    if ms is None:
        return '—'
    if ms < 1000:
        return f'{round(ms)}ms'
    if ms < 60000:
        return f'{ms/1000:.1f}s'
    seconds = int(ms // 1000)
    if seconds < 3600:
        return f'{seconds//60}m {seconds%60:02d}s'
    return f'{seconds//3600}h {seconds%3600//60:02d}m'


def speed_label(mode):
    if not mode or not mode.get('tier'):
        return '速度档未知', '没有速度档记录，不能从实际吞吐推断是否加速。'
    tier = mode['tier']
    if tier == 'mixed':
        return '混合速度档', '本轮有多种档位或倍率，点击本轮费用查看逐请求记录。'
    name = speed_name(tier).removesuffix('档')
    included, payg = mode['included'], mode['payg']
    if included and payg and included != payg:
        text = f'{name} · 套餐×{included} / 额度×{payg}'
    elif included:
        text = f'{name} · 用量 ×{included}'
    elif payg:
        text = f'{name} · 额度 ×{payg}'
    else:
        text = f'{name} · 倍率未知'
    inc = '×'+included if included else '待核对'
    paid = '×'+payg if payg else '待核对'
    return text, f'相对标准档，套餐用量 {inc}，额外额度 {paid}。原始 Token 数不乘倍率。'


def format_reset_countdown(ts, now=None):
    """Format quota reset countdown; return empty string if timestamp is absent."""
    if not ts or isinstance(ts, bool):
        return ''
    try:
        target = float(ts)
    except (TypeError, ValueError):
        return ''
    if not math.isfinite(target):
        return ''
    now = time.time() if now is None else now
    left = int(target - now)
    if left <= 0:
        return '待刷新'
    if left >= 86400:
        days = left // 86400
        hours = (left % 86400) // 3600
        return f'{days}天{hours}小时后重置'
    if left >= 3600:
        hours = left // 3600
        mins = (left % 3600) // 60
        return f'{hours}小时{mins:02d}分后重置'
    mins, secs = divmod(left, 60)
    return f'{mins:02d}:{secs:02d}后重置'


def clean_model_name(raw):
    if not isinstance(raw, str):
        return ''
    name = raw.strip()
    if not name or name in ('未知模型', 'unknown', 'None'):
        return ''
    return name


def truncate_text(text, limit=18):
    if not text:
        return ''
    text = ' '.join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + '…'


def resolve_chat_title(thread, sessions, follow=True, limit=22):
    if thread and sessions:
        for row in sessions:
            if row.get('id') == thread and row.get('name'):
                name = ' '.join(str(row['name']).split())
                return truncate_text(name, limit) if limit is not None else name
    if thread:
        return f'对话 {str(thread)[:8]}'
    return '自动跟随对话' if follow else '未选择对话'


PACE_LABELS = {
    'abundant': '速蹬！', 'surplus': '可以猛用', 'normal': '正常用',
    'critical': '慢点用', 'severe': '最好有重置卡！', 'unknown': '',
}


# 排列顺序也是竖向收放时的保留优先级。设置只保存关闭的模块。
DISPLAY_GROUPS = {
    'full': dict(fingerprint='模型指纹', speed='实时速度', quota='账户额度', timing='用时统计',
                 trend='速度曲线', context='上下文', cost='费用估算'),
    'mini': dict(fingerprint='模型判定', speed='实时速度', pace='额度提示'),
    'card': dict(speed='实时速度', status='本轮状态', rounds='完成轮数', quota='账户额度'),
}
DEFAULT_FULL_MODULES = ('fingerprint', 'speed')
PHRASE_LIMIT = 12


def display_options(raw=None):
    raw = raw if isinstance(raw, dict) else {}
    options = {}
    for group, modules in DISPLAY_GROUPS.items():
        hidden = raw.get(group)
        keys = [k for k in modules if k in hidden] if isinstance(hidden, list) else []
        # full=[] 表示用户已选择全部模块，只有缺失或无效配置才使用初始值。
        if group == 'full' and (not isinstance(hidden, list) or len(keys) == len(modules)):
            keys = [k for k in modules if k not in DEFAULT_FULL_MODULES]
        options[group] = keys if len(keys) < len(modules) else []
    limit = raw.get('limit')
    options['limit'] = limit if type(limit) is int and 0 < limit < len(DISPLAY_GROUPS['full']) else 0
    # 上限包含边界。旧配置或无效组合整组使用默认值，不改变其他显示偏好。
    limits = raw.get('compaction_limits')
    if (isinstance(limits, list) and len(limits) == 2 and all(_valid_compactions(n) for n in limits)
            and limits[0] < limits[1] <= MAX_COMPACTION_LIMIT and tuple(limits) != COMPACTION_LIMITS):
        options['compaction_limits'] = list(limits)
    for key in ('trend_color','wrench_color','ring_color','render_color'):
        color = raw.get(key)
        if isinstance(color, str) and (color == 'theme' or re.fullmatch('#[0-9a-fA-F]{6}', color)):
            options[key] = color.lower()
    if raw.get('rate_mode') == 'total':
        options['rate_mode'] = 'total'
    if raw.get('sky_labels') is True:
        options['sky_labels'] = True
    # 只有明确选择过才写入，取消勾选也要保留。
    if isinstance(raw.get('scene_transparent'), bool):
        options['scene_transparent'] = raw['scene_transparent']
    if raw.get('scene_quality') in ('quality','eco'):
        options['scene_quality'] = raw['scene_quality']
    if raw.get('manage_scene_palette') is True:
        options['manage_scene_palette'] = True
    hidden_tips = raw.get('hidden_scene_tips')
    if isinstance(hidden_tips, list) and hidden_tips:
        options['hidden_scene_tips'] = [k for k in ('cosmos','ocean') if k in hidden_tips]
    site = raw.get('sky_location')
    if (isinstance(site, list) and len(site) == 2
            and all(type(v) in (float, int) and -bound <= v <= bound
                    for v, bound in zip(site, (90, 180)))):
        options['sky_location'] = list(site)
    if raw.get('wait_style') in ('ring','timer'):
        options['wait_style'] = raw['wait_style']
    for key in ('global_motion', 'sky_lines', 'dragon_motion', 'ocean_motion', 'sealife_digits', 'cosmos_motion', 'constellation_digits', 'margin_motion', 'forest_digits', 'forest_motion',
                'steam_motion', 'drum_motion'):
        if raw.get(key) is False:
            options[key] = False
    # Legacy forest and industrial installs used the shared margin toggle. Preserve an explicit opt-in too.
    for key in ('forest_motion', 'steam_motion'):
        if raw.get(key) is True and raw.get('margin_motion') is False:
            options[key] = True
    if isinstance(raw.get('dragon_ink'), str) and re.fullmatch('#[0-9a-fA-F]{6}', raw['dragon_ink']):
        options['dragon_ink'] = raw['dragon_ink'].lower()
    phrases = raw.get('phrases')
    options['phrases'] = {
        key: text.strip()[:PHRASE_LIMIT] for key, text in phrases.items()
        if PACE_LABELS.get(key) and isinstance(text, str) and text.strip() and text.strip().isprintable()
    } if isinstance(phrases, dict) else {}
    return options


def trend_color(options, theme, key='trend_color'):
    color = options.get(key)
    if color == 'theme':
        return theme['accent']
    return color or theme.get('green', GREEN if theme['dark'] else GREEN_LIGHT)


def quota_gap(remaining, time_left):
    """两者都以完整周期为 100%，直接相减得到百分点差。"""
    if any(type(x) not in (float, int) or not 0 <= x <= 100 for x in (remaining, time_left)):
        return None
    if time_left == 0:  # 等待重置后的新快照
        return None
    return round(remaining - time_left, 10)


def quota_alert_level(gap):
    if gap is None:
        return 'unknown'
    if gap > 30:
        return 'abundant'
    if gap > 10:
        return 'surplus'
    if gap < -30:
        return 'severe'
    if gap < -10:
        return 'critical'
    return 'normal'


def quota_color(gap, dark=True, palette=None):
    """正常档用中性灰，快慢四档按额度与时间的百分点差渐变。"""
    level = quota_alert_level(gap)
    if level == 'unknown':
        return '#8993a3'
    if level == 'normal':
        if palette and level in palette:
            return mix(*palette[level], (gap+10)/20)
        return '#c9cdd3' if dark else '#4b525b'
    if palette and level in palette:
        colors = palette[level]
    elif level == 'abundant':
        colors = ('#3fd68a', '#56e69c') if dark else ('#00552f', '#004726')
    elif level == 'surplus':
        colors = ('#93bd9f', '#9cc6a9') if dark else ('#287448', '#236c42')
    elif level == 'critical':
        colors = ('#ffafa9', '#ff9c9e') if dark else ('#ae414e', '#a63b46')
    else:
        colors = ('#ff7069', '#ff6459') if dark else ('#ba1018', '#a70912')
    fraction = (abs(gap) - 30) / 70 if abs(gap) > 30 else (abs(gap) - 10) / 20
    return mix(*colors, fraction)


@lru_cache(maxsize=8)
def trend_bounds(rates):
    """仅用有效轮次定标，给极值留边，稳定时不过度放大小抖动。"""
    if not rates:
        return 0.0, 10.0
    low, high = min(rates), max(rates)
    span = max(10.0, high * .30, (high - low) * 1.25)
    floor = max(0.0, (low + high - span) / 2)
    return floor, floor + span


def recent_turn_history(tail, limit=10, rate_mode='model'):
    """Extract verified completed-turn throughput history without fabricating gaps."""
    turns = getattr(tail, 'turns', None)
    completed_fn = getattr(tail, 'completed_performance', None)
    if not isinstance(turns, dict) or not callable(completed_fn):
        return [], 0
    revision = getattr(tail, 'recent_revision', None)
    cached = getattr(tail, 'trend_cache', None)
    if revision is not None and cached and cached[:2] == (revision, (limit, rate_mode)):
        return [point.copy() for point in cached[2]], cached[3]
    completed = [
        (ident, row)
        for ident, row in turns.items()
        if row.get('complete')
    ]
    completed.sort(
        key=lambda item: (
            item[1].get('end') if item[1].get('end') is not None else item[1].get('start') or 0,
            item[1].get('start') or 0,
            str(item[0]),
        )
    )
    total_completed = len(completed)
    points = []
    for number, (ident, row) in enumerate(completed[-limit:], max(1, total_completed-limit+1)):
        perf = completed_fn(ident)
        rate = perf.get('tokens_per_second') if isinstance(perf, dict) else None
        adjusted = rate_mode == 'model' and isinstance(perf, dict) and perf.get('model_tokens_per_second') is not None
        if adjusted:
            rate = perf['model_tokens_per_second']
        valid = isinstance(rate, (int, float)) and not isinstance(rate, bool) and math.isfinite(rate) and rate >= 0
        points.append(
            dict(
                turn_id=ident,
                number=number, end=row.get('end'),
                rate=float(rate) if valid else None,
                basis='model' if adjusted else 'total',
                rate_method=perf.get('rate_method') if adjusted else 'total',
                output_tokens=perf.get('output_tokens', 0) if isinstance(perf, dict) else 0,
                duration_ms=perf.get('duration_ms') if isinstance(perf, dict) else None,
                valid=valid,
            )
        )
    if revision is not None:
        tail.trend_cache = (revision, (limit, rate_mode), tuple(point.copy() for point in points), total_completed)
    return points, total_completed


def format_speed_readout(rate, loading, performance_kind):
    if loading or rate is None:
        return '--'
    try:
        val = float(rate)
    except (TypeError, ValueError):
        return '--'
    if not math.isfinite(val) or val < 0:
        return '--'
    number = compact_tokens(val) if val >= 10000 else f'{val:.1f}'
    prefix = '~' if performance_kind == 'recorded_lower_bound' else ''
    return prefix + number


def classify_feedback(error, notice, loading, loading_since, route_status, tail, rate, now=None):
    """Build structured feedback banner + direct click action metadata."""
    now = time.monotonic() if now is None else now
    if error:
        if str(error).endswith('FileNotFoundError'):
            msg = '本机未找到该对话日志，正在重试'
        elif str(error).endswith('PermissionError'):
            msg = '暂时无法打开日志，正在重试'
        else:
            msg = '日志读取失败，正在重试'
        return dict(visible=True, level='error', message=msg, action='retry', action_label='重读')
    if notice:
        return dict(visible=True, level='warning', message=str(notice), action='retry', action_label='重读')
    if loading:
        if route_status in (DURABLE, AMBIGUOUS_HOST):
            return dict(visible=True, level='source', message=route_status, action='choose', action_label='选对话')
        if needs_chat_selection(route_status):
            return dict(
                visible=True,
                level='warning',
                message=route_status.replace(' · 右键可手动固定', ''),
                action='choose',
                action_label='选对话',
            )
        if loading_since is not None and now - loading_since >= 15:
            if route_status == '等待当前对话的本地记录':
                return dict(visible=True, level='source', message='未匹配到本地日志，请检查会话来源',
                            action='choose', action_label='选对话')
            return dict(
                visible=True,
                level='timeout',
                message='读取超时，可重读或手动选对话',
                action='choose',
                action_label='选对话',
            )
        return dict(visible=False, level=None, message=None, action=None, action_label='')
    read_warning = getattr(tail, 'read_warning', None) if tail else None
    if read_warning:
        return dict(visible=True, level='warning', message=str(read_warning), action='retry', action_label='重读')
    if rate is None and not (tail and getattr(tail, 'active', False)):
        return dict(
            visible=True,
            level='info',
            message='本轮缺少有效用量或正式耗时',
            action='retry',
            action_label='重读',
        )
    return dict(visible=False, level=None, message=None, action=None, action_label='')


def classify_status(error, notice, loading, feedback, tail, rate, performance_kind):
    if error or notice:
        return 'error', '读取异常', 'danger'
    if loading:
        if feedback.get('level') == 'source':
            return 'unavailable', '暂无用量' if feedback['message'] == DURABLE else '待选对话', 'muted'
        if feedback.get('level') == 'warning' and feedback.get('action') == 'choose':
            return 'loading', '待选对话', 'warn'
        if feedback.get('level') == 'timeout':
            return 'timeout', '读取超时', 'warn'
        return 'loading', '读取中', 'info'
    if tail and getattr(tail, 'read_warning', None):
        return 'warning', '记录不全', 'warn'
    if rate is None:
        if tail and getattr(tail, 'active', False):
            return 'waiting', '等待落盘', 'live'
        return 'unknown', '速度未知', 'muted'
    if performance_kind == 'recorded_lower_bound':
        return 'running', '生成中', 'live'
    return 'calibrated', '已校准', 'ok'


def dragon_expression(first_wait, elapsed_ms, status, finished_at, now):
    """等待时间只决定表情，只有实际的异常或完成事件才触发对应提示。"""
    if first_wait:
        if elapsed_ms < 3000:
            return 'listen'
        if elapsed_ms < 10000:
            return 'think'
        return 'puzzle' if elapsed_ms < 30000 else 'sleepy'
    if status in ('error', 'timeout'):
        return 'surprise'
    if status == 'calibrated' and finished_at is not None and 0 <= now - finished_at < 3:
        return 'cheer'
    return ''


def build_hud_snapshot(
    *,
    thread=None,
    sessions=None,
    follow=True,
    loading=False,
    loading_since=None,
    error=None,
    notice=None,
    route_status='',
    tail=None,
    rate=None,
    performance=None,
    rendering=False,
    total=None,
    windows=None,
    quota_caption='等待快照',
    pace_phrases=None,
    rate_mode='model',
    cost=None,
    now_wall=None,
    now_mono=None,
):
    """Build the complete, grouped display snapshot consumed by Qt and Tk renderers."""
    now_wall = time.time() if now_wall is None else now_wall
    now_mono = time.monotonic() if now_mono is None else now_mono
    perf = performance if isinstance(performance, dict) else {}
    perf_kind = perf.get('kind')
    active = bool(tail and getattr(tail, 'active', False))

    feedback = classify_feedback(error, notice, loading, loading_since, route_status, tail, rate, now=now_mono)
    status_code, status_label, status_tone = classify_status(
        error, notice, loading, feedback, tail, rate, perf_kind
    )
    if status_code == 'calibrated' and rate_mode == 'model':
        if perf.get('rate_method') == 'non_tool':
            status_label = '耗时估算'
        elif perf.get('rate_method') == 'total':
            status_label = '综合吞吐'
    timing = perf.get('timing', {}) if not loading else {}
    working = active and timing.get('tool_count', 0) and status_code in ('running', 'waiting')
    first_wait = (active and status_code == 'waiting' and not working and timing.get('ttft_ms') is None
                  and timing.get('elapsed_ms') is not None and not perf.get('output_tokens')
                  and getattr(tail, 'session', thread) == thread)
    output_state = ''
    if working:
        count = timing['tool_count']
        status_code, status_tone = 'tool', 'warn'
        status_label = '工具执行中' + (f' ×{count}' if count > 1 else '')
    elif first_wait:
        status_label = '等待首包'
    elif status_code == 'waiting' and rate_mode == 'model' and perf.get('rate_method') == 'calibrating':
        status_label = '测速校准中'
    elif status_code == 'running' and rate_mode == 'model' and perf.get('sample_age_ms', 0) >= 5000:
        output_state = 'render' if rendering else 'hold'
        status_label = '渲染中' if rendering else '等待用量'
    pulse = status_code != 'unavailable' and bool(loading or (active and not working and not first_wait))
    finished_at = None
    if perf_kind == 'completed_turn' and not active and not loading and getattr(tail,'session',None) == thread:
        finished_at = (getattr(tail,'turns',{}).get(perf.get('turn_id')) or {}).get('end')
    expression = dragon_expression(first_wait, timing.get('elapsed_ms'), status_code, finished_at, now_wall)

    chat_title = resolve_chat_title(thread, sessions or [], follow=follow, limit=None)
    model_name = clean_model_name(getattr(tail, 'model', '')) if (tail and not loading) else ''

    speed_value = format_speed_readout(rate, loading, perf_kind)
    if (rate_mode == 'model' and perf_kind == 'completed_turn'
            and perf.get('rate_method') == 'non_tool' and speed_value != '--'):
        speed_value = '~' + speed_value
    if working:
        speed_value = speed_value.removeprefix('~')
    provisional = perf_kind == 'recorded_lower_bound'

    duration_ms = None if loading else perf.get('duration_ms')
    duration_text = format_duration_ms(duration_ms, provisional=provisional)

    # Current-turn structured usage (strictly scoped to the current turn!)
    turn_output = None
    turn_reasoning = None
    turn_input = None
    if tail and not loading:
        turn_output = getattr(tail, 'observed_output', None)
        turn_usage_fn = getattr(tail, 'turn_usage', None)
        if turn_output is not None and callable(turn_usage_fn):
            tu = turn_usage_fn() or {}
            turn_reasoning = tu.get('reasoning_output_tokens', 0)
            turn_input = tu.get('input_tokens')
        elif turn_output is not None:
            turn_reasoning = getattr(tail, 'reasoning', None)

    reasoning_percent = None
    if turn_output and turn_output > 0 and turn_reasoning is not None:
        reasoning_percent = round(100.0 * turn_reasoning / turn_output)

    if turn_output is None:
        reasoning_badge = '—'
    elif turn_reasoning is None:
        reasoning_badge = '—'
    elif turn_reasoning > 0 and reasoning_percent is not None:
        reasoning_badge = f'{compact_tokens(turn_reasoning)} ({reasoning_percent}%)'
    else:
        reasoning_badge = '0'

    sparkline, completed_turns = recent_turn_history(tail, rate_mode=rate_mode) if (tail and not loading) else ([], 0)
    # 已结束的轮次来自历史缓存。本轮只临时追加一个点，完成后由正式记录接替。
    ident = perf.get('turn_id')
    if (active and not loading and not error and perf_kind == 'recorded_lower_bound'
            and ident and ident == getattr(tail, 'turn', None) and getattr(tail, 'session', thread) == thread
            and not any(point['turn_id'] == ident for point in sparkline)):
        current = perf.get('sample_tokens_per_second') if rate_mode == 'total' else rate
        if current is not None and math.isfinite(current) and current >= 0 and perf.get('output_tokens'):
            sparkline = sparkline[-9:]
            sparkline.append(dict(turn_id=ident, number=completed_turns+1, end=None,
                                  rate=current, basis=perf.get('display_basis', rate_mode),
                                  rate_method=perf.get('rate_method') if rate_mode == 'model' else 'total',
                                  output_tokens=perf['output_tokens'], valid=True, provisional=True))

    # Session cumulative totals (strictly scoped to the entire conversation!)
    totals = (getattr(tail, 'totals', None) or {}) if (tail and not loading) else {}
    sess_total = total if not loading else None
    if sess_total is None and totals:
        sess_total = totals.get('total_tokens')
    sess_input = totals.get('input_tokens') if totals else None
    sess_output = totals.get('output_tokens') if totals else None
    sess_cached = totals.get('cached_input_tokens') if totals else None

    cache_hit_percent = None
    if isinstance(sess_input, (int, float)) and sess_input > 0 and isinstance(sess_cached, (int, float)):
        cache_hit_percent = round(100.0 * max(0.0, min(sess_cached, sess_input)) / sess_input, 1)
    cache_hit_text = f'{cache_hit_percent:.1f}%' if cache_hit_percent is not None else '—'

    # Account quotas with reset countdown & alert colors
    quota_items = []
    # 额度已由登录边界和重置时间校验，当前对话的日志加载状态与它无关。
    if windows:
        for row in list(windows)[:2]:
            minutes = row.get('window_minutes')
            rem = row.get('remaining_percent')
            resets_at = row.get('resets_at')
            if minutes and minutes >= 1440:
                days = minutes / 1440
                win_label = f'{days:g} 天额度'
                short_label = f'{days:g}d'
            elif minutes:
                hours = minutes / 60
                win_label = f'{hours:g} 小时额度'
                short_label = f'{hours:g}h'
            else:
                win_label = '账户额度'
                short_label = '额度'
            time_left = reset_percent(resets_at, minutes, now_wall)
            gap = quota_gap(rem, time_left)
            alert = quota_alert_level(gap)
            rem_text = '未知' if rem is None else f'余 {rem:g}%'
            quota_items.append(
                dict(
                    label=win_label,
                    short_label=short_label,
                    window_minutes=minutes,
                    remaining_percent=rem,
                    remaining_text=rem_text,
                    pending=bool(row.get('pending')),
                    observed_at=row.get('observed_at'),
                    reset_text='等新快照' if row.get('pending') else format_reset_countdown(resets_at, now=now_wall),
                    clock_text=reset_clock_text(resets_at, now_wall),
                    time_left_percent=time_left,
                    pace_gap=gap,
                    pace_label=(pace_phrases or {}).get(alert, PACE_LABELS[alert]),
                    alert_level=alert,
                    urgent=alert in ('critical', 'severe'),
                )
            )

    valid_quotas = [q for q in quota_items if q['remaining_percent'] is not None]
    # 精简视图优先提醒消耗最快的周期，避免另一个临近重置的低余量窗口掩盖它。
    measured = [q for q in valid_quotas if q['pace_gap'] is not None]
    lowest_quota = (min(measured, key=lambda q: q['pace_gap']) if measured
                    else min(valid_quotas, key=lambda q: q['remaining_percent'], default=None))

    # Smart secondary chip for the ultra-compact Pill HUD
    if feedback['visible'] and feedback['level'] in ('error', 'timeout', 'source'):
        pill_secondary = dict(
            text=status_label,
            tone='danger' if feedback['level'] == 'error' else 'warn',
            action=feedback['action'],
        )
    elif active and duration_text != '—':
        extra = f' · {compact_tokens(turn_output)}' if turn_output is not None else ''
        pill_secondary = dict(text=f'{duration_text}{extra}', tone='live', action=None)
    elif lowest_quota and lowest_quota['urgent']:
        pill_secondary = dict(
            text=f"{lowest_quota['short_label']} 余{lowest_quota['remaining_percent']:g}%",
            tone='danger', pace_gap=lowest_quota['pace_gap'],
            action=None,
        )
    elif lowest_quota:
        pill_secondary = dict(text=lowest_quota['remaining_text'], tone='quota',
                              pace_gap=lowest_quota['pace_gap'], action=None)
    else:
        pill_secondary = dict(text=status_label, tone=status_tone, action=None)

    # 汇总与主面板共用同一份读数，不能把缓存和推理再次加到总量。
    amounts = dict(cost) if cost and not loading else dict(turn='—', session='—', currency='USD', note='')
    amounts['usage_summary'] = {
        'turn': f'本轮输入 {compact_tokens(turn_input)}  ·  本轮输出 {compact_tokens(turn_output)}  ·  推理输出 {reasoning_badge}',
        'session': f'总计 {compact_tokens(sess_total)}  ·  总输入 {compact_tokens(sess_input)}  ·  总输出 {compact_tokens(sess_output)}',
    }
    context = perf.get('context_window') if not loading else None
    compactions = perf.get('compactions') if context else None
    return dict(
        cost=amounts,
        context_window=context,
        context_mix=perf.get('context_mix') if not loading else None,
        compactions=compactions if _valid_compactions(compactions) else None,
        header=dict(
            chat_title=truncate_text(chat_title, 22),
            full_title=chat_title,
            thread_short=str(thread)[:8] if thread else '',
            model=model_name,
            follow=bool(follow),
            status_code=status_code,
            status_label=status_label,
            status_tone=status_tone,
            pulse=pulse,
        ),
        turn=dict(
            active=active,
            provisional=provisional,
            speed_value=speed_value,
            speed_numeric=None if loading else rate,
            speed_unit='tok/s',
            duration_ms=duration_ms,
            duration_text=duration_text,
            timing=timing,
            tool_active=bool(working),
            output_state=output_state,
            first_wait=first_wait,
            dragon=expression,
            wait_text=(f"{timing['elapsed_ms']/1000:.1f}s" if timing['elapsed_ms'] < 60000
                       else short_duration(timing['elapsed_ms'])) if first_wait else '',
            total_rate=perf.get('tokens_per_second') if not loading else None,
            model_rate=perf.get('model_tokens_per_second') if not loading else None,
            timed_output=perf.get('timed_output') if not loading else None,
            generation_ms=perf.get('generation_ms') if not loading else None,
            estimate_ms=perf.get('estimate_ms') if not loading else None,
            estimate_tokens=perf.get('estimate_tokens') if not loading else None,
            sample_age_ms=perf.get('sample_age_ms') if not loading else None,
            basis=perf.get('display_basis','model'),
            fallback=rate_mode == 'model' and perf.get('display_basis') == 'total' and rate is not None and not loading,
            output_tokens=turn_output,
            output_text=compact_tokens(turn_output),
            reasoning_tokens=turn_reasoning,
            reasoning_text=compact_tokens(turn_reasoning),
            reasoning_percent=reasoning_percent,
            reasoning_badge=reasoning_badge,
            input_tokens=turn_input,
            input_text=compact_tokens(turn_input),
            completed_turns=completed_turns,
            sparkline=sparkline,
        ),
        session=dict(
            total_tokens=sess_total,
            total_text=compact_tokens(sess_total),
            input_tokens=sess_input,
            input_text=compact_tokens(sess_input),
            output_tokens=sess_output,
            output_text=compact_tokens(sess_output),
            cached_tokens=sess_cached,
            cached_text=compact_tokens(sess_cached),
            cache_hit_percent=cache_hit_percent,
            cache_hit_text=cache_hit_text,
        ),
        quotas=quota_items,
        lowest_quota=lowest_quota,
        quota_caption=quota_caption,
        quota_empty_text='暂无有效额度快照',
        feedback=feedback,
        pill_secondary=pill_secondary,
    )


@dataclass(frozen=True)
class CostDetail:
    widths: tuple
    rows: tuple
    notes: tuple
    height: int
    round_cells: tuple = ()
    round_height: int = 0


def cost_buttons(cost, scope):
    return [(key, f"{'▾' if scope == key else '▸'} {name}  {cost[key]}")
            for key, name in (('turn', '本轮'), ('session', '本对话'))]


def cost_detail_layout(cost, scope, width, measure, browser=None, *, ui=str):
    """Both HUDs measure and paint these same rows using their own native fonts."""
    widths = (width // 4, width * 3 // 8, width - width // 4 - width * 3 // 8)
    if not scope:
        return CostDetail(widths, (), (), 0)
    detail = cost.get('breakdown', {}).get(scope) or {}
    entries = detail.get('categories') or []
    cells, notes = [], []
    round_cells, round_height = (), 0
    if browser is not None and 'rounds' in cost:
        rounds = cost['rounds']
        if scope == 'turn':
            selected = next((row for row in rounds if row['id'] == cost.get('turn_id')), None)
        else:
            selected = browser.selection(rounds) if browser.opened else None
        if selected and browser.request_turn == selected['id']:
            round_cells, round_height = request_layout(selected, browser, width, measure, ui=ui)
            return CostDetail(widths, (), (), round_height+6, round_cells, round_height)
        if scope == 'session':
            round_cells, round_height = round_layout(rounds, cost.get('round_count', len(rounds)), browser, width, measure, ui=ui)
            if browser.opened:
                if not selected:
                    return CostDetail(widths, (), (), round_height+6, round_cells, round_height)
                entries = selected['categories']
                detail = dict(speeds=selected.get('premiums', ()), efforts=[])
        if selected and 'request_count' in selected:
            link, round_height = request_layout(selected, browser, width, measure, top=round_height, ui=ui)
            round_cells += link
    # 仅在两个费用汇总页展示对应的用量，避免把本轮用量混入历史明细。
    summary = cost.get('usage_summary', {}).get(scope)
    if summary and not (scope == 'session' and browser and browser.opened):
        summary = ui(summary)
        height = max(20, measure(summary, width-8)+5)
        round_cells += (RoundCell(0, round_height, width, height, summary, 'fg', ''),)
        round_height += height + 2
    if not entries or all(entry['tokens'] is None for entry in entries):
        notes.append('等待用量记录')
    else:
        cells.append(('计费项', 'Token 数', '美元'))
        for label, entry in zip(('普通输入', '缓存命中', '输出'), entries):
            cells.append((label, f"{entry['tokens']:,}", entry['amount']))
        for speed in detail['speeds']:
            tier = speed_name(speed['tier'])
            mult = f"×{speed['multiplier']}" if speed['multiplier'] else '倍率待定'
            surcharge = speed['surcharge']
            caption = '加价' if surcharge.startswith('待') else '已含加价 '
            notes.append(f"{tier} {mult} · {speed['records']} 笔 · {caption}{surcharge}")
        for effort in detail['efforts']:
            name = effort_name(effort['effort'])
            output, reasoning = effort['output_tokens'], effort['reasoning_tokens']
            notes.append(f"思考档位 {name} · 输出 {output:,} token")
            if reasoning is None:
                text = '推理用量未记录'
            elif effort['measured'] != effort['records']:
                text = f"其中已记录推理 {reasoning:,} · {effort['reasoning_cost']}"
            else:
                share = f"（{reasoning/output:.1%}）" if output else ''
                text = f"其中推理 {reasoning:,}{share} · {effort['reasoning_cost']}"
            notes.append(text)
            if effort['timed_turns']:
                notes.append(f"同档完成 {effort['timed_turns']} 轮 · {format_duration_ms(effort['duration_ms'])}"
                             f" · {effort['tokens_per_second']:.1f} tok/s（含工具等待）")
        if any('$' in entry['amount'] for entry in entries):
            notes.append('分项四舍五入到美分，合计按原始精度计算。')
    cells = [tuple(map(ui, row)) for row in cells]
    notes = list(map(ui, notes))
    rows = tuple((row, max(16, *(measure(text, w-4) + 2 for text, w in zip(row, widths)))) for row in cells)
    measured = tuple((text, max(15, measure(text, width-4) + 3)) for text in notes)
    return CostDetail(widths, rows, measured, 8 + round_height + sum(h for _, h in rows) + sum(h for _, h in measured),
                      round_cells, round_height)


@dataclass(frozen=True, slots=True)
class Section:
    top: int
    height: int

    @property
    def bottom(self):
        return self.top + self.height


@dataclass(frozen=True, slots=True)
class DetailLayout:
    toolbar: Section
    fingerprint: Section
    turn_heading: Section
    speed: Section
    timing: Section
    trend: Section
    context: Section
    quota_title: Section
    quotas: Section
    cost_title: Section
    amounts: Section
    detail: Section
    basis: Section
    note: Section
    feedback: Section
    ant_footer: Section
    height: int

    @property
    def scenery_top(self):
        """底部场景与费用行或独立的蚁径入口对齐。"""
        return self.cost_title.top if self.cost_title.height else self.ant_footer.top

    @property
    def header_bottom(self):
        return self.fingerprint.bottom + 8

    @property
    def detail_top(self):
        return self.detail.top

    @property
    def basis_top(self):
        return self.basis.top


def detail_layout(quota_count, has_feedback, has_sparkline, *,
                  amount_height=18, inline_cost=False, cost_inset=0, note_height=0, breakdown_height=0, context_open=False, has_context=False,
                  metrics_height=METRICS_HEIGHT, context_rows=0, hidden=(), limit=0,
                  quota_row_height=QUOTA_ROW_HEIGHT, speed_height=SPEED_HEIGHT, ant_height=0, scenery_height=0):
    """One vertical flow for measurement, drawing, and click targets."""
    available = dict(timing=bool(metrics_height), trend=has_sparkline, context=has_context)
    selected = [k for k in DISPLAY_GROUPS['full'] if k not in hidden and available.get(k, True)]
    shown = set(selected[:limit] if limit else selected)
    toolbar = Section(12, 22)
    y = toolbar.bottom

    def section(key, height, gap=0):
        nonlocal y
        if key not in shown:
            return Section(y, 0)
        row = Section(y + gap, height)
        y = row.bottom
        return row

    fingerprint = section('fingerprint', 45, 8)
    turn_heading = section('speed', 23, 18)
    speed = section('speed', speed_height)
    timing = section('timing', metrics_height, 0 if speed.height else 9)
    trend = section('trend', TREND_HEIGHT-9, 9)
    extra = CONTEXT_EXTRA + context_rows * CONTEXT_ROW if context_open else 0
    context = section('context', CONTEXT_HEIGHT + extra, 11)
    quota_title = section('quota', 22, 18 if context.height else 21)
    quotas = section('quota', quota_row_height * quota_count if quota_count else 22)
    # Transfer space from the footer to the top of the entire cost block, including hit targets.
    inset = cost_inset if 'cost' in shown else 0
    footer_gap = cost_inset + (0 if quotas.height else 10)
    cost_title = section('cost', amount_height if inline_cost else 19, footer_gap)
    amounts = cost_title if inline_cost else section('cost', amount_height)
    detail = section('cost', breakdown_height, 2 + (COST_DETAIL_HEADER if breakdown_height else 0))
    basis = section('cost', 14 if breakdown_height else 0)
    note = section('cost', note_height)
    if not shown and not has_feedback:
        y += 36  # 仅选择了尚无数据的模块时，保留提示和设置入口。
    feedback = Section(y + (6 if has_feedback else 0), 28 if has_feedback else 0)
    # Wrapped notes and feedback still need their full clearance above the resize handle.
    footer = 14 if note.height or detail.height or feedback.height else 14 - inset
    # 费用栏可见时与它共用一行，收起时单独留出蚁径入口和底部拖动区。
    ant_gap = footer_gap if cost_inset else 2
    ant_footer = Section(feedback.bottom + ant_gap, 0 if cost_title.height else ant_height)
    # 底部拖动区高 10，另留 2 像素吸收非整数缩放的取整误差。
    height = ant_footer.bottom + 12 if ant_footer.height else feedback.bottom + footer
    if ant_footer.height and 'cost' in hidden and scenery_height:
        # 取消勾选只隐去费用文字。主动拖动收起时则保留紧凑档，仍能拖回费用行。
        height = max(height, ant_footer.top - cost_inset + scenery_height)
    return DetailLayout(toolbar, fingerprint, turn_heading, speed, timing, trend, context, quota_title,
                        quotas, cost_title, amounts, detail, basis, note, feedback, ant_footer, height)


def hud_dimensions(display_state, quota_count, has_feedback, has_sparkline=False):
    """Logical (unscaled) width and height for each HUD presentation state."""
    if display_state == 'pill':
        return (264, 42)
    return (DETAIL_WIDTH, detail_layout(quota_count, has_feedback, has_sparkline).height)


def anchored_morph_position(x, y, old_w, old_h, new_w, new_h, bounds=None):
    """Expand/collapse around the nearest host/monitor corner without jumping offscreen."""
    anchor_right = True
    anchor_bottom = True
    if bounds and len(bounds) == 4:
        left, top, right, bottom = bounds
        mid_x = (left + right) / 2.0
        mid_y = (top + bottom) / 2.0
        anchor_right = (x + old_w / 2.0) >= mid_x
        anchor_bottom = (y + old_h / 2.0) >= mid_y
    nx = (x + old_w - new_w) if anchor_right else x
    ny = (y + old_h - new_h) if anchor_bottom else y
    if bounds and len(bounds) == 4:
        left, top, right, bottom = bounds
        if right - left >= new_w:
            nx = min(max(nx, left), right - new_w)
        else:
            nx = left
        if bottom - top >= new_h:
            ny = min(max(ny, top), bottom - new_h)
        else:
            ny = top
    return round(nx), round(ny)


def normalize_view_mode(value, minimal=False, compact=False):
    if isinstance(value, str) and value in VIEW_MODES:
        return value
    # 旧精简卡改用常驻完整面板，保留已有的模块选择。
    if value == 'compact' or compact:
        return 'expanded'
    if minimal:
        return 'auto'
    return 'expanded'


def cycle_view_mode(current):
    order = tuple(VIEW_MODES)
    if current == 'compact':
        return 'expanded'
    try:
        return order[(order.index(current) + 1) % len(order)]
    except ValueError:
        return 'auto'
