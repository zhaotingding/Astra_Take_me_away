"""Structured per-thread accounting; no screen text is interpreted as model tokens.

Design references (independent implementation): CodexBar turn-performance records,
ccusage advancing-snapshot deduplication, Codex Token Overlay latest-snapshot view.
"""

from accounts import timestamp
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
import marshal
from pathlib import Path
import re
from operator import itemgetter
from struct import Struct, error as StructError
import time
from copy import deepcopy
from heapq import nlargest
from backports import zstd
from catalog import foreign_rollout_name, open_rollout, plain_path
from astra_watch import QUESTION_PATTERN, capture_answer, provider_id, turn_model
from costs import price_identity
from turn_stats import TurnClock, context_snapshot, model_rate, usable_generation_window
import context_mix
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


_usage_fields = itemgetter(*FIELDS)
_request_layout = Struct(f'<d{len(FIELDS)}I')


class _TurnRequests(Mapping):
    """同一轮按请求 ID 保存一份记录。计价和测速时间不同的记录分别保留。"""

    __slots__ = ('_records', '_identity', '_earliest', '_latest')

    def __init__(self):
        self._records = {}
        self._identity = None
        self._earliest = self._latest = None

    def __len__(self):
        return len(self._records)

    def __iter__(self):
        return iter(self._records)

    def __contains__(self, rid):
        return rid in self._records

    def keys(self):
        return self._records.keys()

    def __getitem__(self, rid):
        record = self._records[rid]
        if isinstance(record, bytes):
            return (_request_layout.unpack(record)[0], *self._identity)
        return record[0]

    def counts(self, rid):
        record = self._records[rid]
        if isinstance(record, bytes):
            return _request_layout.unpack(record)[1:]
        return record[1]

    def billable(self):
        for rid, record in self._records.items():
            if isinstance(record, bytes):
                at, inputs, cached, _, outputs, reasoning, _ = _request_layout.unpack(record)
                yield rid, (inputs, cached, outputs), reasoning, at, *self._identity
            else:
                meta, (inputs, cached, _, outputs, reasoning, _), _ = record
                yield rid, (inputs, cached, outputs), reasoning, *meta

    def samples(self):
        for record in self._records.values():
            if isinstance(record, bytes):
                at, _, _, _, outputs, _, _ = _request_layout.unpack(record)
                yield at, outputs
            else:
                yield record[2], record[1][3]

    def in_window(self, start, end):
        # 只在有请求时调用。缺少任一测速时间即不可用于整轮测速。
        return (self._earliest is not None and end is not None
                and (start is None or self._earliest >= start) and self._latest <= end)

    def append(self, rid, values, meta, at):
        if not self._records or at is None:
            self._earliest = self._latest = at
        elif self._earliest is not None:
            self._earliest = min(self._earliest, at)
            self._latest = max(self._latest, at)
        self._store(rid, values, meta, at)

    def _store(self, rid, values, meta, at):
        counts = _usage_fields(values)
        identity = meta[1:]
        if self._identity is None:
            self._identity = identity
        if type(at) is float and type(meta[0]) is float and meta[0] == at and identity == self._identity:
            try:
                self._records[rid] = _request_layout.pack(at, *counts)
                return
            except StructError:
                pass
        # 超宽整数、缺失时间、同轮不同身份及先失败再补报的记录均按原值保留。
        self._records[rid] = meta, counts, at

    def enrich(self, rid, values, meta):
        # 补充计价参数或推理量不能延长原先的测速区间。
        record = self._records[rid]
        at = _request_layout.unpack(record)[0] if isinstance(record, bytes) else record[2]
        self._store(rid, values, meta, at)


class _RequestIndex(Mapping):
    """只保留跨轮次插入顺序。精确用量与计价共用轮内索引。"""

    def __init__(self, turns):
        self._turns = turns
        self._idents = []
        self._rids = []

    def __len__(self):
        return len(self._rids)

    def __iter__(self):
        return zip(self._idents, self._rids)

    def _counts(self, key):
        if not isinstance(key, tuple) or len(key) != 2:
            raise KeyError(key)
        ident, rid = key
        try:
            return self._turns[ident].price_requests.counts(rid)
        except KeyError:
            raise KeyError(key) from None

    def __getitem__(self, key):
        return dict(zip(FIELDS, self._counts(key)))

    def billing(self, key):
        inputs, cached, _, outputs, reasoning, _ = self._counts(key)
        return (inputs, cached, outputs), reasoning

    def reasoning(self, key):
        return self._counts(key)[4]

    def append(self, ident, rid):
        self._idents.append(ident)
        self._rids.append(rid)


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
    unmeasured_requests: dict = field(default_factory=dict)
    anonymous_requests: bool = False
    price_requests: _TurnRequests = field(default_factory=_TurnRequests)
    price_contexts: list = field(default_factory=list)
    price_fallback: list = field(default_factory=list)
    questions: dict = field(default_factory=dict)
    watch_contexts: list = field(default_factory=list)
    model_routes: list = field(default_factory=list)
    fingerprints: frozenset = frozenset()
    identity_conflict: bool = False
    number_sample: dict | bool | None = None
    revision: int = 0
    performance_cache: dict | None = None
    _live_samples: list | None = None

    @property
    def output_samples(self):
        # 活跃轮次的测速高频重用同一批样本。已结束轮次仅在回看时还原。
        if self.complete:
            return list(self.price_requests.samples())
        if self._live_samples is None:
            self._live_samples = list(self.price_requests.samples())
        return self._live_samples

    @property
    def requests(self):
        # 每个有效请求都有计价元数据，直接使用其键集合，避免维护两份请求索引。
        return self.price_requests.keys()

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


# Inline media can recur in every compaction. Match only typed media fields, never
# quoted text in a prompt or a tool's JSON arguments. Keep the item's array slot.
_MEDIA_PREFIX = re.compile(
    rb'"type"\s*:\s*"(?:input_|output_)?(image|audio)"\s*,\s*"\1_url"\s*:\s*"data:\1/[\w.+-]+;base64,'
)
_READ_CHUNK = 512 * 1024
_PACK_BATCH_BYTES = 1024 * 1024
_EVENT_BLOCK_BYTES = 512 * 1024
_DEFAULT_POLL_HOOKS = (
    _PACK_BATCH_BYTES,
    _EVENT_BLOCK_BYTES,
    zstd,
    marshal.dumps,
    count_item,
    json.loads,
    context_mix.local_encoder,
)
_INTERESTING_HEAD = re.compile(
    rb'"(?:session_meta|event_msg|turn_context|token_usage_record|response_item|compacted)"'
)
_NATIVE_CATEGORIES = (
    'skills',
    'rules',
    'plugins',
    'tools',
    'memory',
    'collaboration',
    'runtime',
    'system',
    'messages',
    'other',
    'exchange',
)


@lru_cache(maxsize=1)
def _event_sorter(library):
    if not library:
        return None
    import ctypes
    try:
        sort = ctypes.CDLL(str(library)).astra_order_v1
    except (OSError, AttributeError):
        return None
    sort.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    sort.restype = ctypes.c_int
    return sort


@lru_cache(maxsize=1)
def _rollout_api(library):
    if not library:
        return None
    import ctypes
    try:
        # 原生提纯会丢弃原文。计数自检失败时必须保留原文供 tiktoken 回退。
        context_mix._CompactEncoder(library)
        dll = ctypes.CDLL(str(library))
        new = dll.astra_rollout_new_v1
        free = dll.astra_rollout_free_v1
        mark = dll.astra_rollout_mark_v1
        truncate = dll.astra_rollout_truncate_v1
        line = dll.astra_rollout_line_v1
        scratch = dll.astra_rollout_scratch_v1
        count = dll.astra_rollout_count_v1
    except (OSError, AttributeError, ValueError):
        return None
    c_char_ptr = ctypes.POINTER(ctypes.c_char)
    c_size_ptr = ctypes.POINTER(ctypes.c_size_t)
    c_u64_ptr = ctypes.POINTER(ctypes.c_uint64)
    new.argtypes = []
    new.restype = ctypes.c_void_p
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    mark.argtypes = [ctypes.c_void_p, c_size_ptr]
    mark.restype = ctypes.c_int
    truncate.argtypes = [ctypes.c_void_p, c_size_ptr]
    truncate.restype = ctypes.c_int
    line.argtypes = [
        ctypes.c_void_p,
        c_char_ptr,
        ctypes.c_size_t,
        ctypes.c_int,
        c_char_ptr,
        ctypes.c_size_t,
        c_size_ptr,
    ]
    line.restype = ctypes.c_int
    scratch.argtypes = [ctypes.c_void_p, c_char_ptr, ctypes.c_size_t]
    scratch.restype = ctypes.c_ssize_t
    count.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, c_u64_ptr, c_u64_ptr]
    count.restype = ctypes.c_int
    return ctypes, new, free, mark, truncate, line, scratch, count


class _NativeRolloutStore:
    """持有单次扫描的独立原生 VirtualAlloc 页块，完成后立即整块释放给系统。"""

    __slots__ = ('_ctypes', '_free', '_mark_fn', '_trunc_fn', '_line_fn', '_scratch_fn',
                 '_count_fn', '_handle', '_buf', '_out_len', '_mark_buf', '_counts', '_tools')

    def __init__(self, api):
        (
            self._ctypes,
            new,
            self._free,
            self._mark_fn,
            self._trunc_fn,
            self._line_fn,
            self._scratch_fn,
            self._count_fn,
        ) = api
        self._handle = new()
        if not self._handle:
            raise MemoryError('AstraToken rollout arena unavailable')
        self._buf = self._ctypes.create_string_buffer(4096)
        self._out_len = self._ctypes.c_size_t()
        self._mark_buf = (self._ctypes.c_size_t * 5)()
        self._counts = (self._ctypes.c_uint64 * len(_NATIVE_CATEGORIES))()
        self._tools = (self._ctypes.c_uint64 * len(_NATIVE_CATEGORIES))()

    def close(self):
        handle, self._handle = self._handle, None
        if handle:
            self._free(handle)

    def __del__(self):
        self.close()

    def mark(self):
        self._mark_fn(self._handle, self._mark_buf)
        return tuple(self._mark_buf)

    def truncate(self, saved):
        for i, val in enumerate(saved):
            self._mark_buf[i] = val
        self._trunc_fn(self._handle, self._mark_buf)

    def distill(self, raw_line, track_context):
        code = self._line_fn(
            self._handle,
            raw_line,
            len(raw_line),
            int(bool(track_context)),
            self._buf,
            len(self._buf),
            self._ctypes.byref(self._out_len),
        )
        if code == 3:
            needed = self._out_len.value
            self._buf = self._ctypes.create_string_buffer(max(needed, len(self._buf) * 2))
            written = self._scratch_fn(self._handle, self._buf, len(self._buf))
            if written < 0:
                return 2, None
            return 1, self._buf[:written]
        if code == 1:
            return 1, self._buf[:self._out_len.value]
        return code, None

    def count_item(self, mix_id):
        from collections import Counter
        if not self._handle or not mix_id:
            return Counter()
        if not isinstance(context_mix.local_encoder(), context_mix._CompactEncoder):
            return Counter()
        has_tools = self._count_fn(self._handle, mix_id, 0, self._counts, self._tools)
        if has_tools < 0:
            return Counter()
        src = self._tools if has_tools else self._counts
        return Counter({name: val for name, val in zip(_NATIVE_CATEGORIES, src) if val})

    def apply_compact(self, mix, at, compact_id):
        from collections import Counter
        if mix.cutoff is not None and at <= mix.cutoff:
            return
        mix.cutoff = at
        mix.seen.clear()
        mix.counts.clear()
        mix.boundary = mix.snapshot = None
        if not self._handle or not compact_id:
            return
        if not isinstance(context_mix.local_encoder(), context_mix._CompactEncoder):
            return
        has_tools = self._count_fn(self._handle, compact_id, 1, self._counts, self._tools)
        if has_tools < 0:
            return
        for name, val in zip(_NATIVE_CATEGORIES, self._counts):
            if val:
                mix.counts[name] += val
        if has_tools:
            mix.tools = Counter({name: val for name, val in zip(_NATIVE_CATEGORIES, self._tools) if val})


class _EventBatch:
    """大批次用连续索引隔离临时排序字段，避免与长期统计对象混用小块内存池。"""

    _layout = Struct('<dqQII')  # 时间、ordinal、原始位置、块内首尾偏移

    def __init__(self, sorter):
        self.sorter = sorter
        self.keys = bytearray()
        self.records = []
        self.turns = []
        self.extra = {}

    def __len__(self):
        return len(self.records)

    def append(self, row):
        at, ordinal, record, turn = row
        if isinstance(record, tuple):
            record, start, end = record
        else:
            start = end = 0
        i = len(self.records)
        if type(ordinal) is not int or not -(1 << 63) <= ordinal < (1 << 63):
            # 非整数和超宽序号不截断，整批按 Python 的原比较规则排序。
            self.extra[i] = ordinal
            ordinal = 0
        self.keys.extend(self._layout.pack(at if at is not None else float('nan'), ordinal, i, start, end))
        self.records.append(record)
        self.turns.append(turn)

    def truncate(self, n):
        del self.keys[n*self._layout.size:]
        del self.records[n:]
        del self.turns[n:]
        if self.extra:
            self.extra = {i: value for i, value in self.extra.items() if i < n}

    def ordered(self):
        import ctypes
        from math import isnan
        if not self.records:
            return
        if self.extra or not self.sorter(ctypes.byref(ctypes.c_ubyte.from_buffer(self.keys)), len(self.keys)):
            rows = sorted(self._layout.iter_unpack(self.keys), key=lambda r: (
                0 if isnan(r[0]) else r[0], self.extra.get(r[2], r[1])))
        else:
            rows = self._layout.iter_unpack(self.keys)
        for at, _, i, start, end in rows:
            record = self.records[i]
            self.records[i] = None
            if end:
                record = (record, start, end)
            yield None if isnan(at) else at, record, self.turns[i]


def _ordered_events(pending):
    if isinstance(pending, _EventBatch):
        yield from pending.ordered()
        return
    pending.sort(key=lambda r: (r[0] or 0, r[1]))
    for index, (at, _, record, turn) in enumerate(pending):
        pending[index] = None
        yield at, record, turn


class _EventBlock:
    """排序与延后分词共用的内存块。只接收本次读取已解析的 JSON，零拷贝切片读完即释放大块缓冲。"""

    __slots__ = ('data', 'readers')

    def __init__(self):
        self.data = bytearray()
        self.readers = 0

    def append(self, raw):
        start = len(self.data)
        self.data.extend(raw)
        self.readers += 1
        return self, start, len(self.data)

    def retain(self):
        self.readers += 1

    def release(self):
        self.readers -= 1
        if self.readers <= 0:
            self.data = None

    def seal(self):
        # 已写满的块在排序阶段压缩，首次读取时还原一次。最后的短块无需压缩。
        if self.readers > 0:
            self.data = zstd.compress(self.data, -3)
        else:
            self.data = None

    def read(self, start, end):
        if isinstance(self.data, bytes):
            self.data = memoryview(zstd.decompress(self.data))
        return memoryview(self.data)[start:end]


def _unpack_event(record):
    # marshal 数据只能来自下方 poll 内的 dumps，日志字段不参与此接口。
    if isinstance(record, tuple):
        block, start, end = record
        try:
            return marshal.loads(block.read(start, end))
        finally:
            block.release()
    return marshal.loads(record)


def _read_record(stream, cancelled):
    """Bound temporary memory on long JSONL lines and retain the original byte count."""
    block = stream.readline(_READ_CHUNK)
    size = len(block)
    if size < 16384:
        return block, size
    parts = []
    in_media = False
    while block:
        pos = 0
        while True:
            if in_media:
                end = block.find(b'"', pos)
                stop = len(block) if end < 0 else end
                # Standard base64 is unescaped ASCII. Leave unusual encodings to json.loads.
                if block.find(b'\\', pos, stop) < 0:
                    pos = stop
                    if end < 0:
                        # An unterminated string must still be handed to the JSON error path.
                        if block.endswith(b'\n'):
                            pos -= 1
                        break
                in_media = False
            match = _MEDIA_PREFIX.search(block, pos)
            if not match:
                break
            parts.append(block[pos:match.end()])
            pos = match.end()
            in_media = True
        if block.endswith(b'\n'):
            parts.append(block[pos:])
            break
        if cancelled and cancelled():
            return None, 0
        # 类型和 data URL 可能分属两块。只重查尚未匹配的尾部，游标只计新读入的字节。
        following = stream.readline(_READ_CHUNK)
        if not following:
            parts.append(block[pos:])
            break
        size += len(following)
        split = len(block) if in_media else max(pos, len(block) - 128)
        parts.append(block[pos:split])
        block = block[split:] + following
    return b''.join(parts), size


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
    def __init__(self, path, session, *, track_context=True):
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
        self.turns = {}
        self.requests = _RequestIndex(self.turns)
        self.snapshots = set()
        self.rejected_records = 0
        self.last_completed = None
        self.rate_limits = None
        self.rate_limits_at = None
        self.previous_native = None
        self.file_signatures = {}
        self.trend_cache = self.duration_cache = None
        self.finished_timing = None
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
        self.track_context = track_context
        self.context_mix = ContextMix()
        self.mix_pending = False
        self._mix_jobs = None
        self._native_mix_store = None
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
            return context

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

    def _rebuild(self, *, defer_context=False, cancelled=None):
        replacement = SessionTelemetry(self.paths, self.session, track_context=self.track_context)
        self.__dict__.update(replacement.__dict__)
        return self.poll(defer_context=defer_context, cancelled=cancelled)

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
        if not self.track_context:
            return
        if self._mix_jobs is not None:
            self._mix_jobs.append((method, args))
        else:
            method(self.context_mix, *args)

    @staticmethod
    def _observe(mix, at, key, item):
        if not isinstance(item, dict):
            item = _unpack_event(item)['payload']
        mix.observe(at, key, item.get('type'), count_item(item))

    @staticmethod
    def _observe_native(mix, at, key, kind, store, mix_id):
        mix.observe(at, key, kind, store.count_item(mix_id))

    @staticmethod
    def _compact_native(mix, at, store, compact_id):
        store.apply_compact(mix, at, compact_id)

    def finish_context(self, cancelled, *, incremental=False):
        """首次加载独立构建，增量续用原有去重和边界。完成前由 mix_pending 隐藏分类。"""
        mix = self.context_mix if incremental else ContextMix()
        jobs, self._mix_jobs = self._mix_jobs, None
        store, self._native_mix_store = self._native_mix_store, None
        try:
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
        finally:
            if store is not None:
                store.close()

    def poll(self, *, defer_context=False, cancelled=None):
        # 单遍读取。收集压缩边界后再按时间和序号消费，避免重复扫描、解析全部用量行。
        if self._native_mix_store is not None:
            self._native_mix_store.close()
            self._native_mix_store = None
        native_api = (
            _rollout_api(context_mix.TOKEN_LIBRARY)
            if (_PACK_BATCH_BYTES, _EVENT_BLOCK_BYTES, zstd, marshal.dumps,
                count_item, json.loads, context_mix.local_encoder) == _DEFAULT_POLL_HOOKS
            else None
        )
        store = _NativeRolloutStore(native_api) if native_api else None
        try:
            return self._poll_inner(store, defer_context=defer_context, cancelled=cancelled)
        finally:
            if store is not None and self._native_mix_store is not store:
                store.close()

    def _poll_inner(self, store, *, defer_context=False, cancelled=None):
        cutoff = self.context_mix.cutoff
        snapshots = set()
        pending = []
        self.changed = False
        available = 0
        unobserved_mirrors = set()
        if self.read_warning and self.read_warning.startswith('部分日志'):
            self.read_warning = None
        # 同一分段可能同时由历史索引和目录扫描发现。优先读取可追加的原文。
        for base in dict.fromkeys(plain_path(path) for path in self.paths):
            path = base
            key = str(path)
            try:
                try:
                    stat = path.stat()
                    if path.is_symlink():
                        raise PermissionError('Linked rollout')
                except FileNotFoundError:
                    path = base.with_suffix('.jsonl.zst')
                    if path.is_symlink():
                        raise PermissionError('Linked archive')
                    stat = path.stat()
                    key = str(path)
                size = stat.st_size
            except OSError as exc:
                if (
                    isinstance(exc, FileNotFoundError)
                    and str(base) not in self.file_signatures
                    and str(path) not in self.file_signatures
                    and foreign_rollout_name(base, self.session)
                ):
                    unobserved_mirrors.add(base)
                    continue
                self.read_warning = '部分日志不可读 · 将自动重试'
                continue
            available += 1
            # 压缩与解压会改变字节坐标，不能在新流里复用上一个文件的偏移量。
            alternate = base if path != base else base.with_suffix('.jsonl.zst')
            if str(alternate) in self.file_signatures:
                return self._rebuild(defer_context=defer_context, cancelled=cancelled)
            offset = self.offsets.get(key, 0)
            signature = (stat.st_ino, size, stat.st_mtime_ns)
            previous = self.file_signatures.get(key)
            if previous == signature:
                continue
            if (path.suffix == '.zst' and previous) or size < offset or (
                previous
                and (previous[0] != signature[0] or (previous[1] == size and previous[2] != signature[2]))
            ):
                # A rewritten/truncated source requires rebuilding derived state, never adding it twice.
                return self._rebuild(defer_context=defer_context, cancelled=cancelled)
            state = self.file_states.setdefault(key, {'owner': None, 'turn': None, 'fork_at': None})
            first_row = len(pending)
            store_mark = store.mark() if store is not None else None
            previous_cutoff, segment_snapshots = cutoff, set()
            # 大批次的临时字典与长期轮次数据混在同一批内存页中，会阻碍回收。
            # Zstd 文件的磁盘大小无法反映展开量。普通短追加仍直接传递原对象。
            pack = path.suffix == '.zst' or size - offset >= _PACK_BATCH_BYTES
            if pack and not pending:
                sorter = _event_sorter(context_mix.TOKEN_LIBRARY)
                if sorter:
                    pending = _EventBatch(sorter)
            block = _EventBlock() if pack else None
            with open_rollout(path) as stream:
                if offset:
                    stream.seek(offset)
                pos = offset
                while True:
                    if cancelled and cancelled():
                        return None
                    try:
                        line, consumed = _read_record(stream, cancelled)
                        if line is None:
                            return None
                    except (EOFError, zstd.ZstdError):
                        # 丢弃损坏分段的部分数据，不能把失败前读到的记录当作完整结果。
                        if isinstance(pending, _EventBatch):
                            pending.truncate(first_row)
                        else:
                            del pending[first_row:]
                        if store is not None:
                            store.truncate(store_mark)
                        if block is not None:
                            block.data = None
                            block = None
                        cutoff = previous_cutoff
                        self.file_states.pop(key, None)
                        self.read_warning = '部分日志不可读 · 将自动重试'
                        available -= 1
                        break
                    if not line or not line.endswith(b'\n'):
                        self.offsets[key] = pos
                        break
                    pos += consumed  # 游标按原始完整行推进，不按去掉媒体后的长度。
                    head = line[:260]
                    if not _INTERESTING_HEAD.search(head):
                        continue
                    if b'"response_item"' in head and not (
                        b'"message"' in head
                        or b'"additional_tools"' in head
                        or b'"function_call' in head
                        or b'"custom_tool_call' in head
                    ):
                        continue
                    distilled = False
                    if store is not None:
                        code, slim = store.distill(line, self.track_context)
                        if code == 0:
                            del line
                            continue
                        if code == -1:
                            del line
                            self.read_warning = '日志含损坏记录 · 已跳过'
                            continue
                        if code == -2:
                            del line
                            self.read_warning = '日志格式异常 · 已跳过'
                            continue
                        if code == 1:
                            del line
                            line = slim
                            distilled = True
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
                    if not distilled:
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
                            segment_snapshots.add(at)
                        elif typ == 'compacted' and (self.window_at is None or at > self.window_at):
                            cutoff = at if cutoff is None else max(at, cutoff)
                    if typ == 'turn_context':
                        state['turn'] = payload.get('turn_id') or state['turn']
                        payload.setdefault('model_provider', state.get('provider') or None)
                    if payload.get('type') in ('task_started', 'turn_started'):
                        state['turn'] = payload.get('turn_id') or state['turn']
                    # 已被后续压缩边界覆盖或无需上下文统计时，提前剥离不参与计时和提问的大文本载荷。
                    if typ == 'response_item' and (
                        not self.track_context
                        or (cutoff is not None and cutoff not in segment_snapshots and at is not None and at < cutoff)
                    ):
                        ptype = payload.get('type')
                        if '_mix' in obj and ptype != 'additional_tools':
                            if ptype not in (
                                'function_call',
                                'function_call_output',
                                'custom_tool_call',
                                'custom_tool_call_output',
                            ) and payload.get('role') != 'user':
                                continue
                            obj['_mix'] = 0
                        if not distilled:
                            if ptype in ('function_call', 'function_call_output', 'custom_tool_call', 'custom_tool_call_output'):
                                obj['payload'] = payload = {
                                    k: payload[k]
                                    for k in ('type', 'call_id', 'turn_id', 'name', 'internal_chat_message_metadata_passthrough')
                                    if k in payload
                                }
                            elif ptype == 'additional_tools' or (ptype == 'message' and payload.get('role') != 'user'):
                                obj['payload'] = payload = {'type': ptype}
                    # JSON 树没有循环引用，格式 2 可省去逐行维护引用表的开销。
                    record = marshal.dumps(obj, 2) if pack else obj
                    # 连续索引也能紧凑保存小记录的偏移。大于四分之一块的记录避免二次复制。
                    if pack and len(record) <= _EVENT_BLOCK_BYTES // 4 and (
                            isinstance(pending, _EventBatch) or len(record) >= 480):
                        if len(block.data) + len(record) > _EVENT_BLOCK_BYTES:
                            block.seal()
                            block = _EventBlock()
                        record = block.append(record)
                    pending.append((at, obj.get('ordinal') or 0, record, state['turn']))
            del block
            if key in self.file_states:
                snapshots.update(segment_snapshots)
                self.file_signatures[key] = signature
        if not available:
            raise FileNotFoundError('对话日志不存在或不可读')
        if unobserved_mirrors:
            self.paths = [p for p in self.paths if plain_path(p) not in unobserved_mirrors]
        if cutoff in snapshots:
            cutoff = self.context_mix.cutoff  # 同时间戳按 ordinal 处理
        if self.track_context and defer_context and pending:
            self._mix_jobs = []
        snapshots.clear()
        segment_snapshots = None
        for at, record, turn in _ordered_events(pending):
            if cancelled and cancelled():
                return None
            if isinstance(record, dict):
                packed = None
                obj = record
            else:
                packed = record
                if isinstance(packed, tuple):
                    packed[0].retain()
                obj = _unpack_event(packed)
            if (obj.get('type') == 'response_item' and cutoff is not None and (at or 0) <= cutoff
                    and obj['payload'].get('type') != 'additional_tools'):
                obj['_skip_mix'] = True
            try:
                self._consume(obj, turn, at, packed, store)
            except (TypeError, ValueError, AttributeError, KeyError):
                self.read_warning = '日志格式异常 · 数据可能不完整'
                row = self._turn(turn or self.turn or 'unknown')
                row.rejected_usage = True
                self._touch(row)
            finally:
                if isinstance(packed, tuple):
                    packed[0].release()
        for ident, row in self.turns.items():
            if ident != self.turn or not self.active:
                row.clock.compact()
        self.mix_pending = bool(self._mix_jobs)
        if self.mix_pending:
            self._native_mix_store = store
        else:
            self._mix_jobs = None
        return self

    def consume(self, obj, context_turn=None, at=None):
        self._consume(obj, context_turn, at, None, None)

    def _consume(self, obj, context_turn, at, packed, store=None):
        p = obj.get('payload') or {}
        typ = obj.get('type')
        if at is None:
            at = timestamp(obj.get('timestamp'))
        if p.get('thread_id') and p['thread_id'] != self.session:
            return
        if typ == 'response_item':
            self._on_response_item(obj, p, at, context_turn, packed, store)
        elif typ == 'compacted':
            self._on_compacted(obj, p, at, store)
        elif typ == 'turn_context':
            self._on_turn_context(p, at, context_turn)
        elif typ == 'event_msg':
            self._on_event_msg(obj, p, at, context_turn)
        elif typ == 'token_usage_record':
            self._on_usage_record(obj, p, at, context_turn)

    def _on_response_item(self, obj, p, at, context_turn, packed, store=None):
        key = (p.get('type'), p.get('id') or p.get('call_id') or (at, obj.get('ordinal')))
        if at is not None and not obj.get('_skip_mix'):
            if store is not None and '_mix' in obj:
                mix_id = obj['_mix']
                if mix_id:
                    self._mix_event(self._observe_native, at, key, p.get('type'), store, mix_id)
            else:
                # 首屏发布前避免分词队列同时保留所有工具输出和消息的字典树。
                use_packed = self._mix_jobs is not None and packed is not None
                if use_packed and isinstance(packed, tuple):
                    packed[0].retain()
                self._mix_event(self._observe, at, key, packed if use_packed else p)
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

    def _on_compacted(self, obj, p, at, store=None):
        if at is not None:
            new_boundary = at not in self.compactions and (
                self.context_mix.cutoff is None or at > self.context_mix.cutoff
            )
            self.compactions.add(at)
            if self.window_at is None or at > self.window_at:
                use_native = store is not None and '_compact' in obj
                history = None if use_native else p.get('replacement_history')
                has_tools = (
                    bool(obj.get('_has_tools'))
                    if use_native
                    else (
                        isinstance(history, list)
                        and any(isinstance(item, dict) and item.get('type') == 'additional_tools' for item in history)
                    )
                )
                # Only a replacement with its own tool definitions supersedes all prior
                # classification work. Billing, timing and turn history were consumed separately.
                if new_boundary and self._mix_jobs and has_tools:
                    for _, job_args in self._mix_jobs:
                        if len(job_args) == 3 and isinstance(job_args[2], tuple):
                            job_args[2][0].release()
                    self._mix_jobs.clear()
                if use_native:
                    self._mix_event(self._compact_native, at, store, obj['_compact'])
                else:
                    self._mix_event(ContextMix.compact, at, history)
                self.window_usage, self.window_at = None, at
        return

    def _on_turn_context(self, p, at, context_turn):
        ident = p.get('turn_id') or context_turn or self.turn
        context = self._price_context(ident, p, at)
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
            # 两份历史独立追加，原始设置只共享不可变元组。空设置仍进入指纹历史。
            if context is None:
                context = (at or 0, '', '', '')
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
            row._live_samples = None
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
            row.clock.compact()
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
            if not row.requests:
                row.price_fallback.append((delta, at, model, tier, effort, has_reasoning))
                if delta['output_tokens'] and at is not None:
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
                row.fingerprints = row.fingerprints.union((fingerprint,))
                self.price_revision += 1
        model, tier, effort = price_identity(p)
        if model:
            if model == self.model:
                model = self.model
            self.price_models.add(model)
        values = usage(p.get('usage'))
        if values is None:
            self.rejected_records += 1
            if rid:
                if rid not in row.requests:
                    row.unmeasured_requests.setdefault(rid, (at, model, tier, effort))
            else:
                row.rejected_usage = True
            self._touch(row)
            return
        # 延后分词只需用量边界，避免队列再持有一份完整请求字典。
        self._mix_event(ContextMix.finish_request, at, values['total_tokens'])
        if rid is None:
            row.anonymous_requests = True
            rid = hashlib.sha256(
                json.dumps([obj.get('timestamp'), values, ident], sort_keys=True).encode()
            ).hexdigest()
        pending = row.unmeasured_requests.pop(rid, None)
        if pending:
            old_at, old_model, old_tier, old_effort = pending
            model, tier, effort = model or old_model, tier or old_tier, effort or old_effort
        else:
            old_at = None
        has_reasoning = 'reasoning_output_tokens' in p['usage']
        if rid in row.price_requests:
            previous = row.price_requests[rid]
            old_at, old_model, old_tier, old_effort, old_has_reasoning = previous
            if (old_model and model and old_model != model) or (
                old_effort and effort and old_effort != effort
            ):
                row.identity_conflict = True
                self.price_revision += 1
            prior = self.requests[ident, rid]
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
            if previous != enriched:
                row.price_requests.enrich(rid, values if has_reasoning else prior, enriched)
                self.price_revision += 1
        else:
            # 精确请求索引只增不减。此后计价只用精确记录，仍累计快照校验完整性。
            if row.price_fallback:
                row.price_fallback.clear()
            meta = (
                old_at if old_at is not None else at,
                model,
                tier,
                effort,
                has_reasoning,
            )
            row.price_requests.append(rid, values, meta, at)
            if row._live_samples is not None:
                row._live_samples.append((at, values['output_tokens']))
            self.requests.append(self.turn if ident == self.turn else ident, rid)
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
        # 进行中和已完成轮次共用判断。只改变估算方式，不改用量和整轮吞吐。
        tokens, duration = row.clock.output_windows(row)
        output = result['output_tokens']
        if usable_generation_window(tokens, duration, output, timing):
            result.update(rate_method='generation', timed_output=tokens, generation_ms=duration,
                          model_tokens_per_second=tokens * 1000 / duration)
            return
        # 集中落盘时等待足够长的增量区间，不从几个毫秒推算速度。
        elapsed = timing.get('model_ms')
        if elapsed and duration * 4 < elapsed and row.clock.first_seen is not None:
            increment = row.clock.output_increment(row, output)
            if increment and increment[1] >= 2000:
                delta, span = increment
                result.update(rate_method='non_tool', estimate_tokens=delta, estimate_ms=span,
                              model_tokens_per_second=delta * 1000 / span)
                return
            if increment is not None and not row.complete:
                result.update(rate_method='calibrating', model_tokens_per_second=None)
                return
        rate = model_rate(output, timing)
        result['model_tokens_per_second'] = rate
        result['rate_method'] = 'non_tool' if rate is not None else 'total'
        if rate is not None:
            result['estimate_ms'] = timing['model_ms']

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
            if row.requests and not row.price_requests.in_window(row.start, row.start + seconds + 5):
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
        if row.requests and not row.price_requests.in_window(row.start, row.end):
            return result
        result.update(
            tokens_per_second=output * 1000 / row.duration_ms,
            kind='completed_turn',
            duration_ms=row.duration_ms,
        )
        self._model_speed(result, row, row.clock.values(row, row.end))
        row.performance_cache = dict(result)
        row.clock.compact()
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
