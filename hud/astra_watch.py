"""对照本轮的本地设置与逐请求记录。独立抽测不参与判定。"""
from datetime import datetime
import re
import secrets

from round_history import effort_name as effort_text
from costs import effective_history, resolve_sample_identity


TARGET = 'gpt-6.3-astra'
PROBE_EFFORTS = {'low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'}


def provider_id(meta):
    value = meta.get('model_provider')
    if value is None:
        return ''
    return value if isinstance(value, str) and re.fullmatch('[a-zA-Z0-9_-]{1,64}', value) else '?'


def model_id(value):
    """保留服务商模型 ID 的原始大小写，拒绝命令选项、地址和空白。"""
    if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.+:/-]{0,127}', value):
        if '//' not in value and not value.endswith('/'):
            return value
    return ''


def turn_model(payload):
    mode = payload.get('collaboration_mode')
    settings = mode.get('settings') if isinstance(mode, dict) else None
    return model_id(payload.get('model') or payload.get('model_id') or
                    (settings.get('model') if isinstance(settings, dict) else None))


def probe_effort(value):
    if value == 'extra_high':
        return 'xhigh'
    return value if value in PROBE_EFFORTS else ''

# 仅识别用户在对话中明确发出的本机取样题。普通聊天和数字表格不进入检测器。
QUESTION = ('请凭第一反应逐个选出 {n} 个 1 到 355 之间的整数，含两端。每个位置独立选择，可以重复。'
            '不要计数、排序或使用规律，不要调用工具或程序。请直接只输出所选整数，用英文逗号分隔。')
QUESTION_PATTERN = re.compile(re.escape(QUESTION).replace(re.escape('{n}'), r'([0-9]{3})'))


def new_question():
    return QUESTION.format(n=290 + secrets.randbelow(41))


def capture_answer(row, answer):
    if not row or row.number_sample is not None or len(row.questions) != 1:
        return False
    question = next(iter(row.questions))
    match = QUESTION_PATTERN.fullmatch(question)
    if not match or not 290 <= int(match[1]) <= 330:
        return False
    # 不保留文字解释。数量不足或含有说明时，明确提示这次未能计分。
    sample = False
    if isinstance(answer, str) and len(answer) <= 6000 and re.fullmatch(r'[0-9，,、\s\[\]；;]+', answer):
        numbers = re.findall(r'[0-9]+', answer)
        expected = int(match[1])
        if len(numbers) >= 80 and all(len(n) <= 3 and 1 <= int(n) <= 355 for n in numbers):
            sample = dict(text=' '.join(numbers[:expected]), expected_count=expected)
    row.number_sample = sample
    return True


def _model_text(model):
    match = re.fullmatch(r'(gpt-[0-9.]+|o[0-9]+)(?:-([a-z0-9.-]+))?', model or '')
    if not match:
        return model or '模型未记录'
    prefix, suffix = match.groups()
    name = prefix.replace('gpt-', 'GPT-')
    return name + (' ' + suffix.replace('-', ' ').title() if suffix else '')


def model_label(model):
    return _model_text(model) if model else '等待读取模型'


def _short_effort(value):
    return {'low': '低', 'medium': '中', 'high': '高', 'xhigh': '超高',
            'extra_high': '超高', 'persistent': '持续模式'}.get(value, effort_text(value))


def fingerprint_card(watch):
    """从同一请求取模型与档位，独立抽检结果不能替换这两个字段。"""
    if watch['state'] == 'conflict':
        return '模型指纹', '待核对', '同一请求记录冲突，点击查看', watch['message']
    requests = watch['requests']
    if not requests and not watch.get('current_model') and not watch.get('current_effort'):
        return '模型指纹', '', '等待读取本轮模型与推理强度', watch['message']

    # 先前异常不因后来恢复而隐藏。上行呈现异常记录，下行对照当时的设置。
    mismatch = next((r for r in reversed(requests) if r['model_mismatch'] or r['effort_mismatch']), None)
    row = mismatch or (requests[-1] if requests else None)
    model = row['model'] if row else watch['current_model']
    effort = row['effort'] if row else watch['current_effort']
    inferred = effort and not (row and row['direct'])
    badge = ('' if effort == 'persistent' else '推理 ') + _short_effort(effort)
    if inferred:
        badge += '*'
    source = '最近请求' if row else '本轮设置'
    note = ''
    if mismatch:
        source = '异常请求'
        note = f"当时设置 · {_model_text(row['planned_model'])} · {_short_effort(row['planned_effort'])}"
    elif watch['routes']:
        note = '改路 · ' + watch['routes'][-1]
    elif not row:
        note = '仅本轮设置 · 尚无用量记录'
    elif watch['state'] in ('mixed', 'changed'):
        note = f"最近请求 · 本轮共 {watch['count']} 条"
    elif not model or not effort:
        note = '最近请求信息不全 · 点击核对'
    tip = f"{source} · {model or '模型未记录'} · 推理强度 {effort_text(effort)}"
    if inferred:
        tip += '（* 取自当时设置）'
    if note and row:
        tip += '  /  ' + note
    return _model_text(model), badge, note, tip + ' · 点击查看逐次记录'


def clock_text(at, with_day=False):
    return datetime.fromtimestamp(at).strftime('%m/%d %H:%M' if with_day else '%H:%M:%S') if at else '—'


def _join(values):
    return ' / '.join(dict.fromkeys(v for v in values if v)) or '未记录'


def unavailable(title='等待本轮记录'):
    return dict(state='waiting', tone='muted', title=title, caption='核对模型与档位，或打开数字指纹',
                message='暂时没有可归属到本轮的记录。', count=0, models='', settings='', effort='',
                routes=[], fingerprints=[], requests=[], start=None, turn=None, setting_effort='')


def visible_watch(widget):
    tail = widget.tail
    if widget.error:
        return unavailable('日志读取异常')
    if widget.loading or not tail or getattr(tail, 'session', None) != widget.thread:
        return unavailable('等待读取对话')
    watch = getattr(widget, 'model_watch', None)
    if not watch or watch[0] != widget.thread or watch[1]['turn'] != tail.turn:
        return unavailable()
    return watch[1]


def watch_turn(tail, ident):
    row = tail.turns.get(ident)
    if not row:
        return unavailable()

    # 逐请求模型只认用量记录本身，档位允许引用当时生效的设置，并在明细标明来源。
    contexts = effective_history(row.watch_contexts)
    settings = effective_history(tail.price_settings)
    # 与计价一样按请求解包一次。未报告推理量和明确报告零必须区分。
    events = [(at, model, tier, direct, reasoning if measured else None)
              for _, _, reasoning, at, model, tier, direct, measured in row.price_requests.billable()]
    events.extend((*meta, None) for meta in row.unmeasured_requests.values())
    events.sort(key=lambda event: event[0] or 0)
    samples, expected, settings_efforts = [], [], []
    mismatch = effort_diff = missing_setting = False
    for at, model, tier, direct, reasoning in events:
        planned, planned_tier, effort = resolve_sample_identity('', '', '', at, contexts, settings)
        if planned:
            expected.append(planned)
        if effort:
            settings_efforts.append(effort)
        # 逐条对照当时的设置，独立抽测的目标不参与对话判定。
        wrong_model = bool(model and planned and model != planned)
        wrong_effort = bool(direct and effort and direct != effort)
        mismatch |= wrong_model
        effort_diff |= wrong_effort
        missing_setting |= not (planned and effort)
        samples.append(dict(at=at, model=model, effort=direct or effort, direct=bool(direct), tier=tier or planned_tier,
                            planned_model=planned, planned_effort=effort,
                            model_mismatch=wrong_model, effort_mismatch=wrong_effort,
                            reasoning=reasoning))

    # 保留先前请求的异常，即使同一轮最后一次请求已回到目标模型。
    latest_request = samples[-1]['at'] if samples else None
    as_of = max(row.start or 0, row.end or 0, contexts[-1][0] if contexts else 0, latest_request or 0)
    if ident == tail.turn and tail.active and settings:
        as_of = max(as_of, settings[-1][0])
    last, _, last_effort = resolve_sample_identity('', '', '', as_of, contexts, settings)
    if last:
        expected.append(last)
    if last_effort:
        settings_efforts.append(last_effort)
    models = [s['model'] for s in samples if s['model']]
    efforts = [s['effort'] for s in samples if s['effort']]
    all_efforts = set(efforts + settings_efforts)
    count = len(samples)
    routes = [f'{a} → {b}' for _, a, b in row.model_routes]
    fps = sorted(row.fingerprints)
    incomplete = bool(row.rejected_usage or row.anonymous_requests or row.unmeasured_requests
                      or tail.read_warning or row.failed)
    model_label, effort_label = _join(models), _join(map(effort_text, efforts + settings_efforts))
    summary = dict(turn=ident, start=row.start, settings=_join(expected), probe_effort=probe_effort(last_effort),
                   provider=row.provider, probe_model=row.probe_model,
                   current_model=last, current_effort=last_effort,
                   number_sample=row.number_sample, setting_effort=_join(map(effort_text, settings_efforts)),
                   effort=effort_label, models=model_label, routes=routes, fingerprints=fps,
                   count=count, requests=samples)

    def result(state, tone, title, message):
        caption = f'{count} 条记录 · {effort_label}' if count else f'设置 · {effort_label}'
        return dict(summary, state=state, tone=tone, title=title, message=message, caption=caption)

    if routes:
        return result('reroute', 'danger', '发现改路', '日志记录了模型改路。请核对下方的起点和目标，改路原因及能力差异未知。')
    if row.identity_conflict:
        return result('conflict', 'danger', '记录冲突', '同一请求有不同的模型或档位记录，无法确认最终值。')
    if mismatch or effort_diff:
        return result('mismatch', 'danger', '记录与设置不同', '至少一条用量记录与当时设置不同。需要结合当时的选择和客户端提示判断。')
    if len(set(models)) > 1 or len(set(expected)) > 1:
        return result('mixed', 'accent', '本轮出现多种模型', '本轮模型有变化。手动切换也可能改变记录。')
    if len(all_efforts) > 1:
        return result('changed', 'accent', '本轮档位有变化', '同一轮记录到不同推理档位。明细按请求发生时间显示。')
    if len(fps) > 1:
        return result('fingerprint', 'warn', '服务指纹有变化', '不同指纹表示服务配置可能有变化，无法单独据此判断底层模型。')
    if not count:
        return result('empty', 'muted', '等待请求记录' if tail.active and ident == tail.turn else '无逐请求记录',
                      '只有设置或汇总信息，无法对照各次请求。')
    if incomplete or missing_setting or len(models) != count or len(efforts) != count:
        return result('partial', 'warn', '记录不完整', '部分模型、档位或请求数据缺失，仅展示能核对的记录。')
    if all_efforts == {'persistent'}:
        return result('persistent', 'accent', '持续模式', '本轮设置为 Persistent（持续工作），未见明确冲突。')
    note = '部分档位按当时设置标注。' if not all(s['direct'] for s in samples) else ''
    return result('aligned', 'live', '设置相符', f'用量记录与本轮设置未见冲突。{note}')
