"""Discover new desktop threads through read-only state and the native session index."""

import json
import os
import re
from contextlib import closing
from pathlib import Path
import sqlite3
import time
from routing import UUID, normalized


class CatalogRefresh:
    """Avoid reloading every thread while the local catalog is unchanged."""

    def __init__(self, home):
        self.home = Path(home)
        self.signature = None
        self.last_read = 0.0
        self.indexed = False
        self.index_titles = {}

    def history(self, initial=None):
        # 冷启动已读过数据库和标题索引，后台只合并目录中额外的分段。
        initial = read_catalog(self.home) if initial is None else initial
        rows = {row['id']: dict(row, files=list(row['files'])) for row in initial}
        for segment in rollout_index(self.home):
            ident = segment['id']
            if ident in rows:
                previous = rows[ident]['files']
                rows[ident]['files'] = list(dict.fromkeys([*segment['files'], *previous]))
            else:
                rows[ident] = dict(segment, aliases=[segment['name']], anchors=[])
        self.indexed = True
        return list(rows.values())

    def segments(self, ident, known):
        # 索引建立后只查已有分段所在目录、当天目录和归档入口。
        if not self.indexed or not known:
            return list(rollout_paths(self.home, ident))
        directories = {Path(p).parent for p in known}
        directories.update(
            (
                self.home / 'sessions',
                self.home / 'archived_sessions',
                self.home / 'sessions' / time.strftime('%Y/%m/%d'),
            )
        )
        paths = []
        for folder in directories:
            for path in folder.glob(f'*{ident}*.jsonl'):
                if rollout_owner(path) == ident and (local := local_rollout(self.home, str(path))):
                    paths.append(local)
        return paths

    def _signature(self):
        paths = [self.home / 'session_index.jsonl']
        for db in sorted(self.home.glob('state_*.sqlite')):
            paths.extend((db, Path(str(db) + '-wal'), Path(str(db) + '-journal')))
        signature = []
        for path in paths:
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            signature.append((path.name, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        return tuple(signature)

    def poll(self, existing, max_age=30):
        signature = self._signature()
        now = time.monotonic()
        if signature == self.signature and now - self.last_read < max_age:
            return None
        rows = read_catalog(self.home, existing, index_titles=self.index_titles)
        # Record the signature from before the read so concurrent writes trigger another read.
        self.signature, self.last_read = signature, now
        return rows


def _strip_win_verbatim(value):
    if not isinstance(value, str):
        return value
    if value.startswith('\\\\?\\UNC\\'):
        return '\\\\' + value[8:]
    if value.startswith('\\\\?\\'):
        return value[4:]
    return value


def local_rollout(home, value, *, roots=None):
    if not value:
        return None
    try:
        home_path = Path(home)
        home_resolved = home_path.resolve()
        if roots is None:
            roots = [(home_resolved / folder).resolve() for folder in ('sessions', 'archived_sessions')]
        p = Path(_strip_win_verbatim(value)).resolve()
        if p.suffix == '.jsonl' and any(p.is_relative_to(root) for root in roots):
            if p.is_relative_to(home_resolved):
                return str(home_path / p.relative_to(home_resolved))
            return str(p)
    except (OSError, ValueError):
        pass
    return None


_ROLLOUT_ID = re.compile(r'(?:^|-)([0-9a-fA-F-]{36})(?:_.*)?$')


def rollout_owner(path):
    match = _ROLLOUT_ID.search(path.stem)
    if match and UUID.fullmatch(match[1]):
        return match[1].lower()
    # 非标准文件名只读首行。绝不根据最后修改时间推断当前对话。
    try:
        with path.open('rb') as stream:
            first = json.loads(stream.readline(1024 * 1024))
        if isinstance(first, dict) and first.get('type') == 'session_meta':
            ident = first['payload']['id']
            if isinstance(ident, str) and UUID.fullmatch(ident):
                return ident
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def rollout_paths(home, ident=None):
    for folder in ('sessions', 'archived_sessions'):
        root = home / folder
        for directory, children, names in os.walk(root):
            # Do not follow directory junctions out of the session tree.
            if os.name == 'nt':
                children[:] = [
                    name
                    for name in children
                    if not os.path.islink(os.path.join(directory, name))
                    and Path(directory, name).resolve().is_relative_to(root.resolve())
                ]
            for name in names:
                if not name.endswith('.jsonl') or (ident and ident not in name):
                    continue
                path = Path(directory) / name
                if path.is_symlink() or (ident and rollout_owner(path) != ident):
                    continue
                yield str(path)


def rollout_index(home):
    grouped = {}
    for filename in rollout_paths(home):
        ident = rollout_owner(Path(filename))
        if ident:
            item = grouped.setdefault(ident, dict(id=ident, files=[], name=ident[:18]))
            item['files'].append(filename)
    return list(grouped.values())


def foreign_rollout_name(path, thread_id):
    stem = path.stem
    suffix = stem[-36:]
    if not (
        isinstance(thread_id, str)
        and UUID.fullmatch(thread_id) is not None
        and path.name.startswith('rollout-')
        and UUID.fullmatch(suffix) is not None
    ):
        return False
    if suffix.casefold() == thread_id.casefold():
        return False
    # 长对话滚动切分生成的续写日志形如 rollout-<ts>-<thread_id>_<rollout_id>.jsonl，属于同一对话
    if (
        len(stem) >= 74
        and stem[-37] == '_'
        and stem[-74] == '-'
        and stem[-73:-37].casefold() == thread_id.casefold()
    ):
        return False
    return True


def stale_foreign_rollout(filename, thread_id):
    """A missing file indexed under a replayed parent cannot supply that chat."""
    path = Path(filename)
    if not foreign_rollout_name(path, thread_id):
        return False
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass  # Let the telemetry reader surface actual access errors.
    return False  # Existing mirrors still get their session_meta checked by the reader.


def _index_names(path, cache):
    try:
        stat = path.stat()
        key = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if cache is not None and key in cache:
            return cache[key]
        names = []
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    names.append((row.get('id'), row.get('thread_name') or row.get('title')))
    except OSError:
        return ()
    if cache is not None:
        cache.clear()
        cache[key] = names
    return names


def read_catalog(home, existing=(), *, index_titles=None):
    home = Path(home)
    items = {
        s['id']: {
            **s,
            'files': list(s.get('files', [])),
            'aliases': list(s.get('aliases', [])),
            'anchors': list(s.get('anchors', [])),
        }
        for s in existing
    }
    roots = [(home / folder).resolve() for folder in ('sessions', 'archived_sessions')]

    def put(ident, name, path=None, anchor=None):
        if not isinstance(ident, str) or not UUID.fullmatch(ident):
            return
        item = items.setdefault(
            ident, dict(id=ident, name=name or ident[:18], files=[], aliases=[], anchors=[])
        )
        if name:
            item['name'] = name
            if name not in item['aliases']:
                item['aliases'].append(name)
        if path and path not in item['files']:
            item['files'].append(path)
        # Short first-message anchors disambiguate repeated generated titles; never persisted.
        if isinstance(anchor, str) and not anchor.startswith('<'):
            # 大段首条消息只需检查前缀，就能排除超出 512 字符的消歧锚点。
            if len(anchor) > 1024 and len(normalized(anchor[:1024])) > 512:
                return
            value = normalized(anchor)
            if 1 < len(value) <= 512 and value not in item['anchors']:
                item['anchors'].append(value)

    for db in sorted(home.glob('state_*.sqlite'), reverse=True):
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.5)) as conn:
                cols = {r[1] for r in conn.execute('PRAGMA table_info(threads)')}
                if not {'id', 'title', 'rollout_path'}.issubset(cols):
                    continue
                anchor = 'first_user_message' if 'first_user_message' in cols else "''"
                for ident, title, path, first in conn.execute(
                    'SELECT id,title,rollout_path,' + anchor + ' FROM threads'
                ):
                    # 已收录的绝对路径无需每轮再打开句柄解析。新增或变更路径仍检查目录边界。
                    known = items.get(ident, {}).get('files', ())
                    raw = _strip_win_verbatim(path)
                    if raw in known or (isinstance(raw, str) and known and
                                        os.path.normcase(raw) in map(os.path.normcase, known)):
                        put(ident, title, anchor=first)
                    else:
                        put(ident, title, local_rollout(home, path, roots=roots), first)
            break
        except (OSError, sqlite3.Error):
            continue
    for ident, title in _index_names(home/'session_index.jsonl', index_titles):
        put(ident, title)
    for ident, item in items.items():
        item['files'] = [name for name in item['files'] if not stale_foreign_rollout(name, ident)]
    # No timestamp ranking is used to decide which thread is on screen.
    return list(items.values())
