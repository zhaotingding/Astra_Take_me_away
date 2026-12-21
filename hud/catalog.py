"""Discover new desktop threads through read-only state and the native session index."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import time
from routing import UUID,normalized

class CatalogRefresh:
    """Avoid reloading every thread while the local catalog is unchanged."""

    def __init__(self, home):
        self.home = Path(home)
        self.signature = None
        self.last_read = 0.0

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
        rows = read_catalog(self.home, existing)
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


def local_rollout(home,value,*,roots=None):
    if not value:return None
    try:
        if roots is None:roots=[(home/folder).resolve() for folder in ('sessions','archived_sessions')]
        p=Path(_strip_win_verbatim(value)).resolve()
        if p.suffix=='.jsonl' and any(p.is_relative_to(root) for root in roots):return str(p)
    except (OSError,ValueError):pass
    return None

def foreign_rollout_name(path, thread_id):
    stem = path.stem
    suffix = stem[-36:]
    if not (isinstance(thread_id,str) and UUID.fullmatch(thread_id) is not None
            and path.name.startswith('rollout-') and UUID.fullmatch(suffix) is not None):
        return False
    if suffix.casefold() == thread_id.casefold():
        return False
    # 长对话滚动切分生成的续写日志形如 rollout-<ts>-<thread_id>_<rollout_id>.jsonl，属于同一对话
    if len(stem) >= 74 and stem[-37] == '_' and stem[-74] == '-' and stem[-73:-37].casefold() == thread_id.casefold():
        return False
    return True

def stale_foreign_rollout(filename, thread_id):
    """A missing file indexed under a replayed parent cannot supply that chat."""
    path = Path(filename)
    if not foreign_rollout_name(path,thread_id):
        return False
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass  # Let the telemetry reader surface actual access errors.
    return False  # Existing mirrors still get their session_meta checked by the reader.

def read_catalog(home,existing=()):
    home=Path(home);items={s['id']:{**s,'files':list(s.get('files',[])),'aliases':list(s.get('aliases',[])),
                                'anchors':list(s.get('anchors',[]))} for s in existing}
    roots = [(home / folder).resolve() for folder in ('sessions', 'archived_sessions')]
    def put(ident,name,path=None,anchor=None):
        if not isinstance(ident,str) or not UUID.fullmatch(ident):return
        item=items.setdefault(ident,dict(id=ident,name=name or ident[:18],files=[],aliases=[],anchors=[]))
        if name:
            item['name']=name
            if name not in item['aliases']:item['aliases'].append(name)
        if path and path not in item['files']:item['files'].append(path)
        # Short first-message anchors disambiguate repeated generated titles; never persisted.
        if isinstance(anchor,str) and 1<len(normalized(anchor))<=512 and not anchor.startswith('<'):
            value=normalized(anchor)
            if value not in item['anchors']:item['anchors'].append(value)
    for db in sorted(home.glob('state_*.sqlite'),reverse=True):
        try:
            with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=.5)) as conn:
                cols={r[1] for r in conn.execute('PRAGMA table_info(threads)')}
                if not {'id','title','rollout_path'}.issubset(cols):continue
                anchor='first_user_message' if 'first_user_message' in cols else "''"
                for ident,title,path,first in conn.execute('SELECT id,title,rollout_path,'+anchor+' FROM threads'):
                    put(ident,title,local_rollout(home,path,roots=roots),first)
            break
        except (OSError,sqlite3.Error):continue
    try:
        with (home/'session_index.jsonl').open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    r=json.loads(line);put(r.get('id'),r.get('thread_name') or r.get('title'))
                except ValueError:pass
    except OSError:pass
    for ident, item in items.items():
        item['files'] = [name for name in item['files'] if not stale_foreign_rollout(name, ident)]
    # No timestamp ranking is used to decide which thread is on screen.
    return list(items.values())
