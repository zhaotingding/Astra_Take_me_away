"""Structured per-thread accounting; no screen text is interpreted as model tokens.

Design references (independent implementation): CodexBar turn-performance records,
ccusage advancing-snapshot deduplication, Codex Token Overlay latest-snapshot view.
"""

from accounts import timestamp
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import time
from copy import deepcopy
from heapq import nlargest
from catalog import foreign_rollout_name
from astra_watch import QUESTION_PATTERN, capture_answer, provider_id, turn_model
from costs import price_identity
from turn_stats import LiveTrend, TurnClock, context_snapshot, model_rate
from context_mix import ContextMix, count_item

FIELDS = (
    'input_tokens',
    'cached_input_tokens',
    'cache_write_input_tokens',
    'output_tokens',
    'reasoning_output_tokens',
    'total_tokens',
)


def _user_question(content, kinds=()):
    """Extract user-authored text from both desktop message forms without logging attachment data."""
    pieces = []
    attachment = False
    for i, part in enumerate(content):
        if not isinstance(part, dict):
            continue
        if i < len(kinds) and isinstance(kinds[i], str) and not kinds[i].startswith('user.'):
            continue
        kind = part.get('type')
        if kind in ('input_image', 'image', 'local_image', 'input_file'):
            attachment = True
            continue
        if kind not in ('text', 'input_text') or not isinstance(part.get('text'), str):
            continue
        text = part['text'].strip()
        if text.startswith(
            ('<environment_context>', '<external_codex_apps_', '<subagent_notification>', '<turn_aborted>')
        ):
            continue
        if text == '</image>' or re.fullmatch(r'<image\b[^>]*>', text):
            continue
        if text.startswith('# Files mentioned by the user:'):
            attachment = True
            parts = re.split(r'(?m)^## My request:[ \t]*(?:\r?\n|$)', text, maxsplit=1)
            text = parts[1].strip() if len(parts) == 2 else ''
        if text.startswith('<send_user_message_question_reply>'):
            raw = (
                text.removeprefix('<send_user_message_question_reply>')
                .removesuffix('</send_user_message_question_reply>')
                .strip()
            )
            try:
                replies = json.loads(raw)
            except ValueError:
                continue
            if isinstance(replies, list):
                pieces.extend(
                    r['answer'].strip()
                    for r in replies
                    if isinstance(r, dict) and isinstance(r.get('answer'), str) and r['answer'].strip()
                )
            continue
        if text:
            pieces.append(text)
    return ' '.join(' '.join(pieces).split()) or ('已发送附件' if attachment else '')


def usage(raw):
    if not isinstance(raw, dict):
        return None
    if not all(k in raw for k in ('input_tokens', 'output_tokens')):
        return None
    result = {}
    for key in FIELDS:
        value = raw.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        result[key] = value
    if 'total_tokens' not in raw:
        result['total_tokens'] = result['input_tokens'] + result['output_tokens']
    if (
        result['cached_input_tokens'] > result['input_tokens']
        or result['reasoning_output_tokens'] > result['output_tokens']
    ):
        return None
    return result


def zero():
    return dict.fromkeys(FIELDS, 0)


@dataclass(frozen=True)
class RequestCheckpoint:
    at: float
    total: dict
    usage: dict


@dataclass(slots=True)
class TurnRecord:
    """一轮的实测、回退和计价信息。None 表示缺失，0 是有效读数。"""

    start: float | None = None
    end: float | None = None
    duration_ms: int | None = None
    failed: bool = False
    complete: bool = False
    completion_conflict: bool = False
    clock: TurnClock = field(default_factory=TurnClock)
    provider: str = ''
    probe_model: str = ''
    elapsed_anchor: tuple | None = None
    fallback: dict = field(default_factory=zero)
    canonical: dict = field(default_factory=zero)
    fallback_complete: bool = True
    fallback_observed: bool = False
    reported_usage: dict | None = None
    reported_at: float | None = None
    last_output_at: float | None = None
    rejected_usage: bool = False
    requests: set = field(default_factory=set)
    output_samples: list = field(default_factory=list)
    unmeasured_requests: dict = field(default_factory=dict)
    anonymous_requests: bool = False
    price_requests: dict = field(default_factory=dict)
    price_contexts: list = field(default_factory=list)
    price_fallback: list = field(default_factory=list)
    questions: dict = field(default_factory=dict)
    watch_contexts: list = field(default_factory=list)
    model_routes: list = field(default_factory=list)
    fingerprints: set = field(default_factory=set)
    identity_conflict: bool = False
    number_sample: dict | bool | None = None
    revision: int = 0
    performance_cache: dict | None = None

    # Legacy extensions still read and update individual named fields.
    def __getitem__(self, name):
        try:
            return getattr(self, name)
        except AttributeError as exc:
            raise KeyError(name) from exc

    def __setitem__(self, name, value):
        if name not in self.__slots__:
            raise KeyError(name)
        setattr(self, name, value)

    def get(self, name, default=None):
        return getattr(self, name, default)


def _trim_media(item):
    # 按位置保留图片占位，保证 content_item_kinds 仍与文字一一对应。
    for key in ('content', 'output'):
        parts = item.get(key)
        if isinstance(parts, list):
            for index, part in enumerate(parts):
                if isinstance(part, dict) and part.get('type') in ('image', 'input_image', 'output_image'):
                    parts[index] = {'type': part['type']}


def _compact_payload(payload):
    history = payload.get('replacement_history')
    if isinstance(history, list):
        for item in history:
            if isinstance(item, dict):
                _trim_media(item)
    return {'replacement_history': history, 'thread_id': payload.get('thread_id')}


class SessionTelemetry:
    def __init__(self, path, session):
        self.path = Path(path) if not isinstance(path, (list, tuple)) else Path(path[0])
        self.paths = [Path(p) for p in path] if isinstance(path, (list, tuple)) else [self.path]
        self.session = session
        self.offsets = {}
        self.file_states = {}
        self.prompt = ''
        self.turn = None
        self.started = None
        self.active = False
        self.model = '未知模型'
        self.totals = None
        self.snapshot_at = None
        self.snapshot_source = None
        self.latest_native = None
        self.native_at = None
        self.last_exact = None
        self.changed = False
        self.requests = {}
        self.turns = {}
        self.live_trend = LiveTrend()
        self.snapshots = set()
        self.rejected_records = 0
        self.last_completed = None
        self.rate_limits = None
        self.rate_limits_at = None
        self.previous_native = None
        self.file_signatures = {}
        self.trend_cache = self.duration_cache = None
        self.recent_revision = 0
        self.recent_cache = None
        self.recent_cache_revision = -1
        self.read_warning = None
        self.price_epoch = object()
        self.cost_cache = None
        self.price_revision = 0
        self.price_models = set()
        self.model_at = None
        self.price_settings = []
        self.request_checkpoint = None
        self.window_usage = self.window_at = None
        self.compactions = set()
        self.context_mix = ContextMix()
        self.mix_pending = False
        self._mix_jobs = None
        self.native_change_at = self.previous_native_change_at = self.native_change_usage = None

    def _turn(self, ident):
        if ident not in self.turns:
            self.turns[ident] = TurnRecord()
        return self.turns[ident]

    def _remember_question(self, p, content, at, context_turn):
        meta = p.get('internal_chat_message_metadata_passthrough')
        meta = meta if isinstance(meta, dict) else {}
        explicit = p.get('turn_id') or meta.get('turn_id')
        ident = explicit or context_turn or (self.turn if self.active else None)
        if not ident:
            return
        row = self.turns.get(ident)
        if not explicit and row and row.end is not None and (at is None or at > row.end):
            return
        kinds = meta.get('content_item_kinds')
        question = _user_question(content, kinds if isinstance(kinds, list) else ())
        if question:
            questions = self._turn(ident).questions
            when = at if at is not None else float('inf')
            if question not in questions or when < questions[question]:
                questions[question] = when
                self.price_revision += 1

    def _touch(self, row):
        row.revision += 1
        row.performance_cache = None
        self.price_revision += 1
        if row.complete:
            self.recent_revision += 1

    def _price_context(self, ident, p, at, *, thread_wide=False):
        model, tier, effort = price_identity(p)
        if not (model or tier or effort):
            return
        if model:
            self.price_models.add(model)
            if self.model_at is None or (at or 0) >= self.model_at:
                self.model, self.model_at = model, at or 0
        if thread_wide or ident:
            contexts = self.price_settings if thread_wide else self._turn(ident).price_contexts
            context = (at or 0, model, tier, effort)
            if context not in contexts:
                contexts.append(context)
                contexts.sort(key=lambda item: item[0])
                self.price_revision += 1

    def _record_native_total(self, total, at):
        if self.native_at is not None and at < self.native_at:
            return
        if self.latest_native != total:
            self.previous_native_change_at = self.native_change_at
            self.native_change_at = at
            self.native_change_usage = (
                {k: total[k] - self.latest_native[k] for k in FIELDS}
                if self.latest_native is not None
                else None
            )
        self.latest_native, self.native_at = total, at
        self._select_thread_total()

    def _select_thread_total(self):
        request = self.request_checkpoint
        total, at, source = self.latest_native, self.native_at, 'token_count.total_token_usage'
        if request:
            # After compaction a token_count can echo a request on a smaller baseline.
            # A further, unmatched advance is independent evidence of additional usage.
            use_request = total is None or request.at > at or request.total == total
            if not use_request and usage({k: request.total[k] - total[k] for k in FIELDS}) is not None:
                paired = (
                    self.previous_native_change_at is not None
                    and self.previous_native_change_at <= request.at
                    and self.native_change_usage == request.usage
                )
                use_request = self.native_change_at <= request.at or paired
            if use_request:
                total, at, source = request.total, request.at, 'token_usage_record.thread_token_usage'
        if self.totals != total:
            self.price_revision += 1
        self.totals, self.snapshot_at, self.snapshot_source = total, at, source

    def _rebuild(self):
        replacement = SessionTelemetry(self.paths, self.session)
        self.__dict__.update(replacement.__dict__)
        return self.poll()

    @property
    def outputs(self):
        return self.turn_usage()['output_tokens']

    @property
    def observed_output(self):
        """Keep a measured zero distinct from a new turn with no usage record yet."""
        row = self.turns.get(self.turn)
        if row and (row.requests or row.reported_usage is not None or row.fallback_observed):
            return self.outputs
        return None

    @property
    def reasoning(self):
        return self.turn_usage()['reasoning_output_tokens']

    def turn_usage(self, ident=None):
        state = self.turns.get(ident or self.turn)
        if not state:
            return zero()
        return state.reported_usage or (state.canonical if state.requests else state.fallback)

    def _mix_event(self, method, *args):
        if self._mix_jobs is not None:
            self._mix_jobs.append((method, args))
        else:
            method(self.context_mix, *args)

    @staticmethod
    def _observe(mix, at, key, item):
        mix.observe(at, key, item.get('type'), count_item(item))

    def finish_context(self, cancelled):
        """只用于首次加载。独立构建分类，完整后一次替换，避免发布中间快照。"""
        mix = ContextMix()
        jobs, self._mix_jobs = self._mix_jobs, None
        for index, (method, args) in enumerate(jobs):
            jobs[index] = None
            if cancelled():
                return False
            try:
                method(mix, *args)
            except (TypeError, ValueError, AttributeError, KeyError):
                self.read_warning = '日志格式异常 · 上下文分类可能不完整'
        self.context_mix = mix
        self.mix_pending = False
        return True

    def poll(self, *, defer_context=False, cancelled=None):
        # 单遍读取。收集压缩边界后再按时间和序号消费，避免重复扫描、解析全部用量行。
        cutoff = self.context_mix.cutoff
        snapshots = set()
        pending = []
        self.changed = False
        available = 0
        unobserved_mirrors = set()
        if self.read_warning and self.read_warning.startswith('部分日志'):
            self.read_warning = None
        for path in self.paths:
            key = str(path)
            try:
                stat = path.stat()
                size = stat.st_size
            except OSError as exc:
                if (
                    isinstance(exc, FileNotFoundError)
                    and key not in self.file_signatures
                    and foreign_rollout_name(path, self.session)
                ):
                    unobserved_mirrors.add(path)
                    continue
                self.read_warning = '部分日志不可读 · 将自动重试'
                continue
            available += 1
            offset = self.offsets.get(key, 0)
            signature = (stat.st_ino, size, stat.st_mtime_ns)
            previous = self.file_signatures.get(key)
            if previous == signature:
                continue
            if size < offset or (
                previous
                and (previous[0] != signature[0] or (previous[1] == size and previous[2] != signature[2]))
            ):
                # A rewritten/truncated source requires rebuilding derived state, never adding it twice.
                return self._rebuild()
            state = self.file_states.setdefault(key, {'owner': None, 'turn': None, 'fork_at': None})
            with path.open('rb') as stream:
                stream.seek(offset)
                pos = offset
                while True:
                    if cancelled and cancelled():
                        return None
                    line = stream.readline()
                    if not line or not line.endswith(b'\n'):
                        self.offsets[key] = pos
                        break
                    pos += len(line)  # 二进制流按完整行推进，无需逐条查询系统文件位置。
                    head = line[:260]
                    if not any(
                        t in head
                        for t in (
                            b'"session_meta"',
                            b'"event_msg"',
                            b'"turn_context"',
                            b'"token_usage_record"',
                            b'"response_item"',
                            b'"compacted"',
                        )
                    ):
                        continue
                    if b'"response_item"' in head and not (
                        b'"message"' in head
                        or b'"additional_tools"' in head
                        or b'"function_call' in head
                        or b'"custom_tool_call' in head
                    ):
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        self.read_warning = '日志含损坏记录 · 已跳过'
                        continue
                    if not isinstance(obj, dict) or not isinstance(obj.get('payload'), dict):
                        self.read_warning = '日志格式异常 · 已跳过'
                        continue
                    payload = obj.get('payload') or {}
                    typ = obj.get('type')
                    # 在排队排序前释放不参与计时、指纹或上下文统计的大字段。
                    if typ == 'compacted':
                        obj['payload'] = payload = _compact_payload(payload)
                    elif typ == 'response_item':
                        _trim_media(payload)
                    elif typ == 'event_msg' and payload.get('type') == 'item_completed':
                        item = payload.get('item')
                        if isinstance(item, dict):
                            if item.get('type') in ('UserMessage', 'userMessage', 'user_message', 'AgentMessage'):
                                _trim_media(item)
                            else:
                                payload['item'] = {'type': item.get('type'), 'id': item.get('id')}
                        del item
                    del line
                    if typ == 'session_meta':
                        state['owner'] = payload.get('id')
                        state['provider'] = provider_id(payload)
                        if payload.get('forked_from_id') or payload.get('forked_from_thread_id'):
                            state['fork_at'] = timestamp(obj.get('timestamp'))
                        continue
                    if state['owner'] and state['owner'] != self.session:
                        continue
                    at = timestamp(obj.get('timestamp'))
                    if state['fork_at'] and at is not None and at < state['fork_at']:
                        continue
                    if at is not None and (not payload.get('thread_id') or payload['thread_id'] == self.session):
                        if typ == 'event_msg' and payload.get('type') == 'token_count' and payload.get('info'):
                            snapshots.add(at)
                        elif typ == 'compacted' and (self.window_at is None or at > self.window_at):
                            cutoff = at if cutoff is None else max(at, cutoff)
                    if typ == 'turn_context':
                        state['turn'] = payload.get('turn_id') or state['turn']
                        payload.setdefault('model_provider', state.get('provider') or None)
                    if payload.get('type') in ('task_started', 'turn_started'):
                        state['turn'] = payload.get('turn_id') or state['turn']
                    pending.append((at or 0, obj.get('ordinal') or 0, obj, state['turn']))
            self.file_signatures[key] = signature
        if not available:
            raise FileNotFoundError('对话日志不存在或不可读')
        if unobserved_mirrors:
            self.paths = [p for p in self.paths if p not in unobserved_mirrors]
        if cutoff in snapshots:
            cutoff = self.context_mix.cutoff  # 同时间戳按 ordinal 处理
        if defer_context and pending:
            self._mix_jobs = []
        pending.sort(key=lambda r: (r[0], r[1]))
        for index, (at, _, obj, turn) in enumerate(pending):
            if cancelled and cancelled():
                return None
            pending[index] = None
            if (obj.get('type') == 'response_item' and cutoff is not None and at <= cutoff
                    and obj['payload'].get('type') != 'additional_tools'):
                obj['_skip_mix'] = True
            try:
                self.consume(obj, turn)
            except (TypeError, ValueError, AttributeError, KeyError):
                self.read_warning = '日志格式异常 · 数据可能不完整'
                row = self._turn(turn or self.turn or 'unknown')
                row.rejected_usage = True
                self._touch(row)
        self.mix_pending = bool(self._mix_jobs)
        if not self.mix_pending:
            self._mix_jobs = None
        return self

    def consume(self, obj, context_turn=None):
        p = obj.get('payload') or {}
        typ = obj.get('type')
        at = timestamp(obj.get('timestamp'))
        if p.get('thread_id') and p['thread_id'] != self.session:
            return
        if typ == 'response_item':
            self._on_response_item(obj, p, at, context_turn)
        elif typ == 'compacted':
            self._on_compacted(p, at)
        elif typ == 'turn_context':
            self._on_turn_context(p, at, context_turn)
        elif typ == 'event_msg':
            self._on_event_msg(obj, p, at, context_turn)
        elif typ == 'token_usage_record':
            self._on_usage_record(obj, p, at, context_turn)

    def _on_response_item(self, obj, p, at, context_turn):
        key = (p.get('type'), p.get('id') or p.get('call_id') or (at, obj.get('ordinal')))
        if at is not None and not obj.get('_skip_mix'):
            self._mix_event(self._observe, at, key, p)
        if p.get('type') in (
            'function_call',
            'function_call_output',
            'custom_tool_call',
            'custom_tool_call_output',
        ):
            meta = p.get('internal_chat_message_metadata_passthrough') or {}
            turn = p.get('turn_id') or meta.get('turn_id') or context_turn or self.turn
            if turn:
                row = self._turn(turn)
                row.clock.call(p['type'], p.get('call_id'), at, meta.get('create_time'), p.get('name'))
                if row.complete:
                    self._touch(row)
            return
        if p.get('role') == 'user':
            content = p.get('content') or []
            self._remember_question(p, content, at, context_turn)
            prompt = '\n'.join(
                c['text']
                for c in content
                if isinstance(c, dict)
                and c.get('type') in ('input_text', 'text')
                and isinstance(c.get('text'), str)
            )
            if prompt.startswith('<send_user_message_question_reply>'):
                match = re.search(r'"answer"\s*:\s*"([^"]+)"', prompt)
                if match:
                    prompt = match.group(1)
            if prompt and not prompt.startswith(('<environment_context>', '<external_codex_apps_open_page>')):
                if len(re.sub(r'\s+', '', prompt)) >= 12 or not self.prompt:
                    self.prompt = prompt
            return

    def _on_compacted(self, p, at):
        if at is not None:
            self.compactions.add(at)
            if self.window_at is None or at > self.window_at:
                self._mix_event(ContextMix.compact, at, p.get('replacement_history'))
                self.window_usage, self.window_at = None, at
        return

    def _on_turn_context(self, p, at, context_turn):
        ident = p.get('turn_id') or context_turn or self.turn
        self._price_context(ident, p, at)
        # 对照用的原始设置单独保留，改路后的计价模型不能覆盖它。
        if ident:
            row = self._turn(ident)
            provider = provider_id(p)
            if provider and provider != row.provider:
                row.provider = provider
                self.price_revision += 1
            # 按本轮显式选择抽检，不使用计价别名、改路目标或其他轮的设置。
            model = turn_model(p)
            if model and model != row.probe_model:
                row.probe_model = model
                self.price_revision += 1
            contexts = row.watch_contexts
            context = (at or 0, *price_identity(p))
            if context not in contexts:
                contexts.append(context)
                contexts.sort(key=lambda value: value[0])
                self.price_revision += 1
        return

    def _on_event_msg(self, obj, p, at, context_turn):
        kind = p.get('type')
        ident = p.get('turn_id') or context_turn or self.turn or 'unknown'
        if kind == 'user_message':
            parts = [dict(type='text', text=p.get('message', ''))]
            if p.get('images') or p.get('local_images'):
                parts.append(dict(type='input_image'))
            self._remember_question(p, parts, at, context_turn)
            return
        if kind in ('item_started', 'item_completed'):
            item = p.get('item') or {}
            if ident != 'unknown':
                row = self._turn(ident)
                row.clock.item(p)
                if row.complete:
                    self._touch(row)
            if kind == 'item_started':
                return
            if item.get('type') in ('UserMessage', 'userMessage', 'user_message'):
                self._remember_question(p, item.get('content') or [], at, context_turn)
            elif item.get('type') == 'AgentMessage' and item.get('phase') == 'final_answer':
                row = self.turns.get(ident)
                questions = row.questions if row else {}
                if len(questions) == 1 and QUESTION_PATTERN.fullmatch(next(iter(questions))):
                    answer = ' '.join(
                        part['text']
                        for part in item.get('content', [])
                        if isinstance(part, dict) and isinstance(part.get('text'), str)
                    )
                    if answer and capture_answer(row, answer):
                        self._touch(row)
            return
        if kind == 'thread_settings_applied':
            settings = p.get('thread_settings')
            if isinstance(settings, dict) and at is not None:
                self._price_context(None, settings, at, thread_wide=True)
            return
        if kind == 'model_reroute':
            routes = self._turn(ident).model_routes
            route = (at, p.get('from_model') or '未知', p.get('to_model') or '未知')
            if route not in routes:
                routes.append(route)
                self.price_revision += 1
            if p.get('to_model'):
                self._price_context(ident, dict(p, model=p['to_model']), at)
            return
        if kind in ('task_started', 'turn_started'):
            row = self._turn(ident)
            if at is not None:
                first = min(row.start, at) if row.start is not None else at
                if first != row.start:
                    row.start = first
                    row.elapsed_anchor = (time.time() - first, time.monotonic())
                    self._touch(row)
            current = self.turns.get(self.turn, {})
            if self.turn is None or at is None or at >= (current.get('start') or 0):
                self.turn = ident
                self.started = obj.get('timestamp')
                self.active = not row.complete
            return
        if kind in ('task_complete', 'task_completed', 'turn_complete', 'turn_completed', 'turn_aborted'):
            row = self._turn(ident)
            row.complete = True
            row.failed |= kind == 'turn_aborted' or p.get('error') is not None
            if not row.failed:
                capture_answer(row, p.get('last_agent_message'))
            if at is not None:
                row.end = max(row.end, at) if row.end is not None else at
            duration = p.get('duration_ms')
            latency = p.get('time_to_first_token_ms')
            if type(latency) is int and latency >= 0:
                row.clock.ttft = latency
            if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0:
                if row.duration_ms is not None and row.duration_ms != duration:
                    row.completion_conflict = True
                row.duration_ms = duration
            self._touch(row)
            if ident == self.turn:
                self.active = False
            if not row.failed and (
                self.last_completed is None or (at or 0) >= (self.turns[self.last_completed].end or 0)
            ):
                self.last_completed = ident
            return
        if kind != 'token_count':
            return
        if (
            isinstance(p.get('rate_limits'), dict)
            and at is not None
            and (self.rate_limits_at is None or at >= self.rate_limits_at)
        ):
            self.rate_limits = p['rate_limits']
            self.rate_limits_at = at
        self._on_token_count(p, at, ident)

    def _on_token_count(self, p, at, ident):
        info = p.get('info') or {}
        total = usage(info.get('total_token_usage'))
        last = usage(info.get('last_token_usage'))
        if info and at is not None and (self.window_at is None or at >= self.window_at):
            self.window_usage, self.window_at = context_snapshot(info), at
            self._mix_event(ContextMix.publish, self.window_usage)
        if total is None:
            return
        self._record_native_total(total, at or 0)
        # Older mirrors cannot advance a counter. Adjacent equal counters charge zero.
        previous = self.previous_native
        if previous and (at is None or (previous['at'] is not None and at < previous['at'])):
            return
        if previous and total == previous['usage']:
            return
        total_has_reasoning = 'reasoning_output_tokens' in info['total_token_usage']
        last_has_reasoning = last is not None and 'reasoning_output_tokens' in info['last_token_usage']
        self.previous_native = dict(at=at, usage=total, turn=ident, has_reasoning=total_has_reasoning)
        row = self._turn(ident)
        delta = None
        complete = True
        if previous:
            has_reasoning = total_has_reasoning and previous['has_reasoning']
            delta = {k: total[k] - previous['usage'][k] for k in FIELDS}
            if not has_reasoning:
                delta['reasoning_output_tokens'] = 0
            if any(v < 0 for v in delta.values()) or usage(delta) is None:
                delta = (
                    last
                    if last and all(last[k] <= total[k] for k in ('input_tokens', 'output_tokens'))
                    else None
                )
                has_reasoning = last_has_reasoning
                complete = False
            elif previous['turn'] != ident and (
                row.start is None or previous['at'] is None or previous['at'] > row.start
            ):
                complete = False
        else:
            delta = last
            complete = last == total
            has_reasoning = last_has_reasoning
        if delta is None:
            complete = False
        row.fallback_complete &= complete
        row.fallback_observed |= delta is not None
        if delta:
            model, tier, effort = price_identity({**info, **p})
            if (
                not has_reasoning
                and last_has_reasoning
                and all(delta[k] == last[k] for k in ('input_tokens', 'cached_input_tokens', 'output_tokens'))
            ):
                delta['reasoning_output_tokens'] = last['reasoning_output_tokens']
                has_reasoning = True
            row.price_fallback.append((delta, at, model, tier, effort, has_reasoning))
            if not row.requests and delta['output_tokens'] and at is not None:
                row.last_output_at = at
            if model:
                self.price_models.add(model)
            for k in FIELDS:
                row.fallback[k] += delta[k]
            self.changed = True
        self._touch(row)
        return

    def _on_usage_record(self, obj, p, at, context_turn):
        ident = p.get('turn_id') or context_turn or self.turn or 'unknown'
        row = self._turn(ident)
        previous_output = self.turn_usage(ident)['output_tokens']
        rid = p.get('response_id')
        rid = rid if isinstance(rid, str) and rid else None
        # 仅接收用量记录明示的指纹，不在消息正文、工具输出或模型名中搜索。
        fingerprint = p.get('system_fingerprint')
        if isinstance(fingerprint, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', fingerprint):
            if fingerprint not in row.fingerprints:
                row.fingerprints.add(fingerprint)
                self.price_revision += 1
        model, tier, effort = price_identity(p)
        if model:
            self.price_models.add(model)
        values = usage(p.get('usage'))
        self._mix_event(ContextMix.finish_request, at, values)
        if values is None:
            self.rejected_records += 1
            if rid:
                if rid not in row.requests:
                    row.unmeasured_requests.setdefault(rid, (at, model, tier, effort))
            else:
                row.rejected_usage = True
            self._touch(row)
            return
        if rid is None:
            row.anonymous_requests = True
            rid = hashlib.sha256(
                json.dumps([obj.get('timestamp'), values, ident], sort_keys=True).encode()
            ).hexdigest()
        key = (ident, rid)
        pending = row.unmeasured_requests.pop(rid, None)
        if pending:
            old_at, old_model, old_tier, old_effort = pending
            model, tier, effort = model or old_model, tier or old_tier, effort or old_effort
        else:
            old_at = None
        has_reasoning = 'reasoning_output_tokens' in p['usage']
        if key in self.requests:
            old_at, old_model, old_tier, old_effort, old_has_reasoning = row.price_requests[rid]
            if (old_model and model and old_model != model) or (
                old_effort and effort and old_effort != effort
            ):
                row.identity_conflict = True
                self.price_revision += 1
            prior = self.requests[key]
            if any(
                prior[k] != values[k]
                for k in FIELDS
                if k != 'reasoning_output_tokens' or (old_has_reasoning and has_reasoning)
            ):
                self.rejected_records += 1
                row.rejected_usage = True
                self._touch(row)
                return
            if not old_has_reasoning and has_reasoning:
                row.canonical['reasoning_output_tokens'] += (
                    values['reasoning_output_tokens'] - prior['reasoning_output_tokens']
                )
                self.requests[key] = values
                if self.last_exact and self.last_exact['response_id'] == rid:
                    self.last_exact['reasoning_output_tokens'] = values['reasoning_output_tokens']
                self._touch(row)
            enriched = (
                old_at if old_at is not None else at,
                old_model or model,
                old_tier or tier,
                old_effort or effort,
                old_has_reasoning or has_reasoning,
            )
            if row.price_requests[rid] != enriched:
                row.price_requests[rid] = enriched
                self.price_revision += 1
        else:
            row.price_requests[rid] = (
                old_at if old_at is not None else at,
                model,
                tier,
                effort,
                has_reasoning,
            )
            self.requests[key] = values
            row.requests.add(rid)
            row.output_samples.append((at, values['output_tokens']))
            for k in FIELDS:
                row.canonical[k] += values[k]
            self.last_exact = {'response_id': rid, 'timestamp': obj.get('timestamp'), **values}
            self.changed = True
            self._touch(row)
        reported = usage(p.get('turn_token_usage'))
        if reported is not None and (row.reported_at is None or (at or 0) >= row.reported_at):
            if row.reported_usage != reported:
                self._touch(row)
            row.reported_usage = reported
            row.reported_at = at or 0
        # 镜像、重复上报和仅输入变化都不能延长已有输出的测速时间。
        if at is not None and self.turn_usage(ident)['output_tokens'] != previous_output:
            row.last_output_at = max(row.last_output_at or at, at)
        total = usage(p.get('thread_token_usage'))
        if total is not None and (self.request_checkpoint is None or (at or 0) >= self.request_checkpoint.at):
            checkpoint = RequestCheckpoint(at or 0, total, values)
            if checkpoint != self.request_checkpoint:
                self.request_checkpoint = checkpoint
                self.price_revision += 1
                self._select_thread_total()

    @staticmethod
    def _model_speed(result, row, timing):
        # 用同一批可计时输出及其时长求加权均速。旧日志缺少分段时沿用非工具耗时。
        tokens, duration = row.clock.output_windows(row)
        if duration and tokens <= result['output_tokens']:
            result.update(timed_output=tokens, generation_ms=duration,
                          model_tokens_per_second=tokens * 1000 / duration)
        else:
            result['model_tokens_per_second'] = model_rate(result['output_tokens'], timing)

    def performance(self, now=None):
        explicit_now = now
        now = time.time() if now is None else now
        # A failed current turn must stay unknown rather than showing a previous turn's rate.
        ident = self.turn or self.last_completed
        row = self.turns.get(ident)
        result = {
            'tokens_per_second': None,
            'kind': 'unavailable',
            'turn_id': ident,
            'output_tokens': 0,
            'duration_ms': None,
            'generation_tokens_per_second': None,
            'includes_tools_and_wait': True,
        }
        if not row:
            return result
        if not row.requests and not row.fallback['total_tokens']:
            return result
        output = self.turn_usage(ident)['output_tokens']
        result['output_tokens'] = output
        if row.failed or row.rejected_usage or row.unmeasured_requests:
            return result
        if self.active:
            if row.start is None or not (row.requests or row.fallback['total_tokens']):
                return result
            seconds = now - row.start
            if explicit_now is None and row.elapsed_anchor:
                elapsed, anchor = row.elapsed_anchor
                seconds = elapsed + time.monotonic() - anchor
            if seconds <= 0:
                return result
            if row.requests and any(
                t is None or t < row.start or t > row.start + seconds + 5 for t, _ in row.output_samples
            ):
                return result
            result.update(
                tokens_per_second=output / seconds,
                kind='recorded_lower_bound',
                duration_ms=round(seconds * 1000),
            )
            # 思考、长回复期间用量会延迟落盘。分子、分母和工具区间取同一采样边界。
            if row.last_output_at is not None and row.start < row.last_output_at <= row.start + seconds + 5:
                sample_ms = round((row.last_output_at - row.start) * 1000)
                if sample_ms > 0:
                    timing = row.clock.values(row, now, elapsed_ms=sample_ms)
                    result.update(sample_age_ms=max(0, result['duration_ms'] - sample_ms),
                                  sample_tokens_per_second=output * 1000 / sample_ms)
                    self._model_speed(result, row, timing)
        else:
            return self.completed_performance(ident)
        return result

    def completed_performance(self, ident):
        """Validate a historical turn independently of whether the current turn is active."""
        row = self.turns.get(ident)
        if row and row.performance_cache is not None:
            return dict(row.performance_cache)
        result = {
            'tokens_per_second': None,
            'kind': 'unavailable',
            'turn_id': ident,
            'output_tokens': 0,
            'duration_ms': None,
            'generation_tokens_per_second': None,
            'includes_tools_and_wait': True,
        }
        if not row:
            return result
        if not row.requests and not row.fallback['total_tokens']:
            return result
        output = self.turn_usage(ident)['output_tokens']
        result['output_tokens'] = output
        if (
            not row.complete
            or row.failed
            or row.rejected_usage
            or row.unmeasured_requests
            or row.completion_conflict
            or not row.duration_ms
        ):
            return result
        if not row.requests and not row.fallback_complete:
            return result
        if row.reported_usage and row.canonical['output_tokens'] != row.reported_usage['output_tokens']:
            return result
        if row.requests and any(
            t is None or row.end is None or t > row.end or (row.start is not None and t < row.start)
            for t, _ in row.output_samples
        ):
            return result
        result.update(
            tokens_per_second=output * 1000 / row.duration_ms,
            kind='completed_turn',
            duration_ms=row.duration_ms,
        )
        self._model_speed(result, row, row.clock.values(row, row.end))
        row.performance_cache = dict(result)
        return result

    def recent_average(self):
        """Latest two finished turns only: sum(output) / sum(official duration).

        A failed/incomplete sample stays in the two-turn window and makes it
        unknown; never backfill an older good turn or include the active turn.
        """
        if self.recent_cache_revision == self.recent_revision and self.recent_cache is not None:
            return deepcopy(self.recent_cache)
        selected = nlargest(
            2,
            ((ident, row) for ident, row in self.turns.items() if row.complete),
            key=lambda item: (
                item[1]['end'] if item[1]['end'] is not None else item[1]['start'] or 0,
                item[1]['start'] or 0,
                item[0],
            ),
        )[::-1]
        result = dict(
            tokens_per_second=None,
            kind='unavailable',
            turn_ids=[ident for ident, _ in selected],
            required_turns=2,
            completed_turns=len(selected),
            output_tokens=0,
            duration_ms=None,
            includes_tools_and_wait=True,
            generation_tokens_per_second=None,
            method='sum_output_over_sum_duration',
            reason='insufficient_turns',
            invalid_turn_ids=[],
        )
        if len(selected) < 2:
            return self._save_average(result)
        samples = [self.completed_performance(ident) for ident, _ in selected]
        invalid = [s['turn_id'] for s in samples if s['tokens_per_second'] is None]
        if invalid:
            result.update(reason='invalid_turn_sample', invalid_turn_ids=invalid)
            return self._save_average(result)
        output = sum(s['output_tokens'] for s in samples)
        duration = sum(s['duration_ms'] for s in samples)
        result.update(
            tokens_per_second=output * 1000 / duration,
            kind='completed_turn_average',
            output_tokens=output,
            duration_ms=duration,
            reason=None,
        )
        return self._save_average(result)

    def _save_average(self, result):
        self.recent_cache = deepcopy(result)
        self.recent_cache_revision = self.recent_revision
        return result
