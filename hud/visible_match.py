"""用当前项目内的可见正文核对本机会话，仅在标题无法对应时作为路由依据。"""
from collections import deque
import json
from pathlib import Path, PureWindowsPath
import re

from backports import zstd
from catalog import open_rollout, rollout_owner
from routing import normalized

# 与渲染后的可见文本比较，排除 Markdown 标记和过短、重复的寒暄行。
_MARKUP = re.compile(r'^(?:#{1,6}\s+|[-*+]\s+|\d{1,3}[.)]\s+|>\s+)')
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
    value = _MARKUP.sub('', line.strip())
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
