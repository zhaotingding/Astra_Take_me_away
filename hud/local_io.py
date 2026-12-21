"""Local files shared by the HUD, the offline CLI, and the logon watcher."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


def write_json_atomic(path, value):
    """Keep the previous file intact until a complete replacement is closed."""
    path = Path(path)
    stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                prefix=path.name+'.', suffix='.tmp', delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class StatusWriter:
    """Write changes immediately and refresh an unchanged heartbeat every 20 s."""

    def __init__(self, path):
        self.path = path
        self.previous = None
        self.next_heartbeat = 0

    def write(self, status):
        now = time.monotonic()
        # Nested telemetry dictionaries can change in place between ticks.
        content = json.dumps({k:v for k,v in status.items() if k != 'updated_at'}, ensure_ascii=False)
        if content == self.previous and now < self.next_heartbeat:
            return
        write_json_atomic(self.path, status)
        self.previous = content
        self.next_heartbeat = now + 20


def desktop_codex():
    """Only native executables in desktop installation directories, never PATH."""
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        raise FileNotFoundError('缺少本机应用目录')
    base = Path(local)
    roots = [base]
    roots.extend((base/'Packages').glob('OpenAI.Codex_*/LocalCache/Local'))
    candidates = []
    for root in roots:
        folder = (root/'OpenAI'/'Codex'/'bin').resolve()
        for path in folder.glob('*/codex.exe'):
            resolved = path.resolve()
            if resolved.is_relative_to(folder) and resolved.is_file():
                candidates.append(resolved)
    if not candidates:
        raise FileNotFoundError('找不到桌面版 Codex CLI')
    return max(candidates, key=lambda p: p.stat().st_mtime_ns)
