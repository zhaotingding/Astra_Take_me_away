"""Discover new desktop threads through read-only state and the native session index."""

import json
import os
import re
from contextlib import closing
from pathlib import Path, PureWindowsPath
import sqlite3
import stat
import time
from backports import zstd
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
            return list(rollout_paths(self.home, ident, compressed=True))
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
            for path in folder.glob(f'*{ident}*.jsonl*'):
                if (local := local_rollout(self.home, str(path), compressed=True)) and rollout_owner(path) == ident:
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


def local_rollout(home, value, *, roots=None, compressed=False):
    if not value:
        return None
    try:
        if roots is None:
            roots = [(home / folder).resolve() for folder in ('sessions', 'archived_sessions')]
        p = Path(_strip_win_verbatim(value)).resolve()
        if compressed and p.name.endswith('.jsonl.zst'):
            p = p.with_suffix('')
        if p.suffix == '.jsonl' and any(p.is_relative_to(root) for root in roots):
            if compressed and not p.is_file():
                archive = p.with_suffix('.jsonl.zst')
                if archive.is_file() and not archive.is_symlink():
                    return str(archive)
            return str(p)
    except (OSError, ValueError):
        pass
    return None


_ROLLOUT_ID = re.compile(r'(?:^|-)([0-9a-fA-F-]{36})(?:_.*)?$')


def plain_path(path):
    return path.with_suffix('') if path.name.endswith('.jsonl.zst') else path


def open_rollout(path):
    # 保持原始文件只读。ZstdFile 支持多帧流，按行解码，不产生明文副本。
    return zstd.open(path, 'rb') if path.suffix == '.zst' else path.open('rb', buffering=512 * 1024)


def rollout_owner(path):
    match = _ROLLOUT_ID.search(plain_path(path).stem)
    if match and UUID.fullmatch(match[1]):
        return match[1].lower()
    # 非标准文件名只读首行。绝不根据最后修改时间推断当前对话。
    try:
        with open_rollout(path) as stream:
            first = json.loads(stream.readline(1024 * 1024))
        if isinstance(first, dict) and first.get('type') == 'session_meta':
            ident = first['payload']['id']
            if isinstance(ident, str) and UUID.fullmatch(ident):
                return ident
    except (OSError, ValueError, KeyError, TypeError, EOFError, zstd.ZstdError):
        pass
    return None


def _session_directory(entry, root):
    # Windows 的目录联接不一定是符号链接。只在遇到重解析点时核对目标目录。
    if os.name == 'nt':
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return Path(entry.path).resolve().is_relative_to(root.resolve())
    return True


def rollout_entries(home, *, compressed=False):
    suffixes = ('.jsonl', '.jsonl.zst') if compressed else ('.jsonl',)
    for folder in ('sessions', 'archived_sessions'):
        root = home / folder
        pending = [root]
        while pending:
            directory = pending.pop()
            children = []
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                if _session_directory(entry, root):
                                    children.append(entry.path)
                            elif entry.name.endswith(suffixes) and entry.is_file(follow_symlinks=False):
                                yield entry
                        except OSError:
                            continue
            except OSError:
                continue
            pending.extend(reversed(children))


def rollout_paths(home, ident=None, *, compressed=False):
    for entry in rollout_entries(home, compressed=compressed):
        if ident and (ident not in entry.name or rollout_owner(Path(entry.path)) != ident):
            continue
        yield entry.path


def rollout_index(home):
    grouped = {}
    for filename in rollout_paths(home, compressed=True):
        ident = rollout_owner(Path(filename))
        if ident:
            item = grouped.setdefault(ident, dict(id=ident, files=[], name=ident[:18]))
            item['files'].append(filename)
    return list(grouped.values())


def foreign_rollout_name(path, thread_id):
    stem = plain_path(path).stem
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
                name = 'name' if 'name' in cols else "''"
                cwd = 'cwd' if 'cwd' in cols else "''"
                for ident, title, path, first, alias, folder in conn.execute(
                    f'SELECT id,title,rollout_path,{anchor},{name},{cwd} FROM threads'
                ):
                    if not isinstance(ident, str) or not UUID.fullmatch(ident):
                        continue
                    if isinstance(alias, str) and alias.strip():
                        put(ident, alias)
                        title = title or alias
                    if isinstance(folder, str) and folder:
                        put(ident, None)
                        items[ident]['project'] = PureWindowsPath(folder).name
                        items[ident]['project_path'] = str(PureWindowsPath(_strip_win_verbatim(folder)))
                    # 已收录的绝对路径无需每轮再打开句柄解析。新增或变更路径仍检查目录边界。
                    known = items.get(ident, {}).get('files', ())
                    raw = _strip_win_verbatim(path)
                    if raw in known or (isinstance(raw, str) and raw+'.zst' in known) or (isinstance(raw, str) and known and
                                        os.path.normcase(raw) in map(os.path.normcase, known)):
                        put(ident, title, anchor=first)
                    else:
                        put(ident, title, local_rollout(home, path, roots=roots, compressed=True), first)
            break
        except (OSError, sqlite3.Error):
            continue
    for ident, title in _index_names(home/'session_index.jsonl', index_titles):
        put(ident, title)
    for ident, item in items.items():
        item['files'] = [name for name in item['files'] if not stale_foreign_rollout(name, ident)]
    # No timestamp ranking is used to decide which thread is on screen.
    return list(items.values())
