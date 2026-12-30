"""按需为同名本机会话建立仅在内存存活的可见消息索引，并在标题缺失时按项目核对可见正文。"""
from collections import deque
import json
from pathlib import Path, PureWindowsPath
import re
import time

from backports import zstd
from catalog import local_rollout, open_rollout, plain_path, rollout_owner
from routing import normalized

_MARKUP = re.compile(r'^(?:#{1,6}|[-*+]|[0-9]{1,3}[.)])\s+')
_TEXT = re.compile(r'[^\W\d_]', re.UNICODE)
_TYPES = re.compile(rb'"type"\s*:\s*"(session_meta|event_msg|response_item)"')


def line_keys(text):
    # 完整行匹配，排除短寒暄、纯数字、重复符号和大段代码。
    for line in text.splitlines():
        if not 12 <= len(line) <= 4096:
            continue
        value = normalized(_MARKUP.sub('', line.strip()).replace('**', '').replace('\x60', ''))
        if 12 <= len(value) <= 512 and len(set(value)) >= 8 and _TEXT.search(value):
            yield len(value), hash(value)


def messages(payload):
    kind = payload.get('type')
    if kind == 'item_completed':
        item = payload.get('item') or {}
        if item.get('type') in ('UserMessage', 'userMessage', 'user_message'):
            for part in item.get('content') or []:
                if part.get('type') == 'text':
                    yield True, part.get('text')
        elif item.get('type') == 'AgentMessage' and item.get('phase') == 'final_answer':
            for part in item.get('content') or []:
                yield False, part.get('text')
    elif kind == 'user_message':
        yield True, payload.get('message')
    elif kind in ('task_complete', 'task_completed', 'turn_complete', 'turn_completed'):
        yield False, payload.get('last_agent_message')
    elif kind == 'message' and payload.get('role') == 'assistant' and payload.get('phase') == 'final_answer':
        for part in payload.get('content') or []:
            yield False, part.get('text')


def index_file(path, ident, previous):
    """追加时只读增量，末尾半行留到下次，压缩文件不产生明文副本。"""
    stat = path.stat()
    stamp = stat.st_ino, stat.st_size, stat.st_mtime_ns
    if previous and previous[0] == stamp:
        return previous
    offset, keys = 0, {}
    if (previous and path.suffix != '.zst' and previous[0][0] == stat.st_ino
            and previous[0][1] < stat.st_size):
        offset, keys = previous[1], previous[2].copy()
    with open_rollout(path) as stream:
        if offset:
            stream.seek(offset)
        owner = bool(offset)
        for raw in stream:
            if not raw.endswith(b'\n'):
                break
            offset += len(raw)
            head = _TYPES.search(raw[:256])
            if not head:
                continue
            if head[1] != b'session_meta' and not any(tag in raw[:1024] for tag in (
                    b'item_completed', b'user_message', b'task_complet', b'turn_complet', b'"assistant"')):
                continue
            obj = json.loads(raw)
            p = obj.get('payload') or {}
            if obj.get('type') == 'session_meta':
                if p.get('id') != ident:
                    raise ValueError('会话归属不符')
                owner = True
                continue
            if not owner or p.get('thread_id', ident) != ident:
                continue
            for user, text in messages(p):
                if not isinstance(text, str) or text.startswith(('<', '# AGENTS.md')):
                    continue
                for key in line_keys(text):
                    keys[key] = user or keys.get(key, False)
    if not owner:
        raise ValueError('无法确认会话归属')
    return stamp, offset, keys


def build_index(home, group, cache):
    result, updated = {}, {}
    try:
        for ident, names in group:
            paths = {}
            for name in names:
                filename = local_rollout(home, name, compressed=True)
                if filename and Path(filename).is_file():
                    path = Path(filename)
                    paths[plain_path(path)] = path
            if not paths:
                return {}, {}
            for path in paths.values():
                key = ident, path
                item = index_file(path, ident, cache.get(key))
                updated[key] = item
                for token, is_user in item[2].items():
                    # 分支前共享的历史或模板不能区分两个会话。
                    if token in result and result[token][0] != ident:
                        result[token] = (None, False)
                    else:
                        result[token] = (ident, is_user or result.get(token, (None, False))[1])
    except (OSError, ValueError, EOFError, zstd.ZstdError, AttributeError, TypeError, RecursionError):
        return {}, {}
    return result, updated


class MessageMatch:
    def __init__(self, home):
        self.home = home
        self.group = self.pending = None
        self.index, self.cache = {}, {}
        self.refresh = 0

    def match(self, candidates, lines, pool):
        # 大批同名后台任务不能触发全库扫描。常规唯一标题不进入这里。
        if not 2 <= len(candidates) <= 12:
            return set()
        visible = {key for line in lines for key in line_keys(line)}
        if not visible:
            return set()
        group = tuple(sorted((row['id'], tuple(row.get('files', ()))) for row in candidates))
        if self.pending and self.pending.done():
            self.index, self.cache = self.pending.result()
            self.pending = None
        if not self.pending and (group != self.group or time.monotonic() >= self.refresh):
            if group != self.group:
                self.group, self.index, self.cache = group, {}, {}
            self.refresh = time.monotonic() + 3
            self.pending = pool.submit(build_index, self.home, group, self.cache)
        if group != self.group or not self.index:
            return set()
        hits, strong = {}, set()
        for key in visible:
            ident, user = self.index.get(key, (None, False))
            if ident:
                hits[ident] = hits.get(ident, 0) + 1
                if user or key[0] >= 32:
                    strong.add(ident)
        if len(hits) > 1:
            return set(hits)
        return strong | {ident for ident, count in hits.items() if count >= 2}


# 与渲染后的可见文本比较，排除 Markdown 标记和过短、重复的寒暄行。
_VISIBLE_MARKUP = re.compile(r'^(?:#{1,6}\s+|[-*+]\s+|\d{1,3}[.)]\s+|>\s+)')
_MARKUP_CHARS = ('**', '__', '~~', '`')
MIN_LINE = 16
MAX_LINE = 512
STRONG_LINE = 24
TAIL_BYTES = 512 * 1024
MAX_FILES = 4
CACHE_LIMIT = 160


def project_hint(frame):
    """标题为工作目录时返回项目名；普通标题仅在无同名记录时才用于项目核对。"""
    raw = (frame.get('document_title') or '').strip()
    if not raw or normalized(raw) in ('codex', 'chatgpt'):
        return ''
    path = PureWindowsPath(raw)
    if path.drive or raw.startswith(('\\\\', '//')):
        return normalized(path.name)
    return normalized(raw)


def _line_key(line):
    value = _VISIBLE_MARKUP.sub('', line.strip())
    for mark in _MARKUP_CHARS:
        value = value.replace(mark, '')
    value = normalized(value)
    if MIN_LINE <= len(value) <= MAX_LINE and len(set(value)) >= 8:
        return value
    return ''


def _visible_lines(text):
    keys = set()
    for line in (text or '').splitlines():
        key = _line_key(line)
        if key:
            keys.add(key)
    return keys


def _message_texts(kind, payload):
    texts = []
    if kind == 'response_item':
        if payload.get('role') in ('user', 'assistant'):
            for part in payload.get('content') or ():
                if isinstance(part, dict) and isinstance(part.get('text'), str):
                    texts.append(part['text'])
    elif kind == 'event_msg':
        if isinstance(payload.get('message'), str):
            texts.append(payload['message'])
        if isinstance(payload.get('last_agent_message'), str):
            texts.append(payload['last_agent_message'])
        item = payload.get('item') or {}
        if isinstance(item, dict) and item.get('type') in ('UserMessage', 'AgentMessage'):
            for part in item.get('content') or ():
                if isinstance(part, dict) and isinstance(part.get('text'), str):
                    texts.append(part['text'])
    return texts


def _tail_lines(path):
    # 常规日志只读末尾窗口；用于分段的压缩日志按流读取，仅在内存中保留尾部。
    if path.name.endswith('.zst'):
        window, size = deque(), 0
        with open_rollout(path) as stream:
            for line in stream:
                window.append(line)
                size += len(line)
                while size > TAIL_BYTES and window:
                    size -= len(window.popleft())
        return list(window)
    with path.open('rb') as stream:
        stream.seek(0, 2)
        size = stream.tell()
        start = max(0, size - TAIL_BYTES)
        stream.seek(start)
        data = stream.read()
    if start:
        cut = data.find(b'\n')
        data = data[cut + 1:] if cut >= 0 else b''
    return data.split(b'\n')


def _scan(ident, paths):
    keys = set()
    for path in paths:
        try:
            if rollout_owner(path) != ident:
                continue
            for raw in _tail_lines(path):
                if not raw.strip():
                    continue
                try:
                    obj = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                payload = obj.get('payload')
                if not isinstance(payload, dict):
                    continue
                for text in _message_texts(obj.get('type'), payload):
                    for line in text.splitlines():
                        key = _line_key(line)
                        if key:
                            keys.add(key)
        except (OSError, ValueError, EOFError, AttributeError, TypeError, RecursionError, zstd.ZstdError):
            continue
    return frozenset(keys)


def _file_state(row):
    entries = []
    for name in row.get('files', ()):
        if not name:
            continue
        path = Path(name)
        for candidate in (path, path.with_name(path.name + '.zst')) if path.suffix == '.jsonl' else (path,):
            try:
                stat = candidate.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime_ns, str(candidate), stat.st_ino, stat.st_size, candidate))
            break
    entries.sort(reverse=True)
    entries = entries[:MAX_FILES]
    return [entry[4] for entry in entries], tuple((entry[1], entry[2], entry[3]) for entry in entries)


def _append_only(previous, current):
    if len(previous) != len(current):
        return False
    for (old_path, old_ino, old_size), (new_path, new_ino, new_size) in zip(previous, current):
        if old_path != new_path or old_ino != new_ino or new_size < old_size:
            return False
    return True


class VisibleMatch:
    """只在标题无法对应时，按项目筛候选并异步核对可见正文；结果不落盘。"""

    def __init__(self):
        self.cache = {}
        self.inflight = {}

    def clear(self):
        self.cache.clear()
        self.inflight.clear()

    def _store(self, ident, meta, lines):
        self.cache.pop(ident, None)
        self.cache[ident] = (meta, lines)
        while len(self.cache) > CACHE_LIMIT:
            self.cache.pop(next(iter(self.cache)))

    def _collect(self):
        for ident, (future, meta) in list(self.inflight.items()):
            if not future.done():
                continue
            self.inflight.pop(ident, None)
            try:
                lines = future.result()
            except Exception:
                lines = frozenset()
            self._store(ident, meta, lines)

    def match(self, frame, sessions, pool=None):
        visible = _visible_lines(frame.get('text', ''))
        if not visible:
            return None
        hint = project_hint(frame)
        if not hint:
            return None
        rows = [row for row in sessions
                if row.get('id') and normalized(row.get('project', '')) == hint]
        if not rows:
            return None
        self._collect()
        results, pending = [], False
        for row in rows:
            ident = row['id']
            paths, meta = _file_state(row)
            if not paths:
                continue
            cached = self.cache.get(ident)
            if cached and cached[0] == meta:
                results.append((ident, cached[1]))
                continue
            if cached and _append_only(cached[0], meta):
                # 日志仅追加时复用旧文本，同时后台刷新；避免生成中的写入反复阻塞路由。
                if pool is None:
                    lines = _scan(ident, paths)
                    self._store(ident, meta, lines)
                    results.append((ident, lines))
                    continue
                results.append((ident, cached[1]))
                if ident not in self.inflight:
                    try:
                        self.inflight[ident] = (pool.submit(_scan, ident, paths), meta)
                    except RuntimeError:
                        pass
                continue
            if pool is None:
                lines = _scan(ident, paths)
                self._store(ident, meta, lines)
                results.append((ident, lines))
                continue
            if ident not in self.inflight:
                try:
                    self.inflight[ident] = (pool.submit(_scan, ident, paths), meta)
                except RuntimeError:
                    return None
            pending = True
        if pending:
            return None
        scores = {}
        for ident, lines in results:
            hits = visible & lines
            if not hits:
                continue
            score = sum(2 if len(hit) >= STRONG_LINE else 1 for hit in hits)
            if score >= 2:
                scores[ident] = score
        # 多段正文同时命中时不猜测；交给用户手动选择。
        return next(iter(scores)) if len(scores) == 1 else None
