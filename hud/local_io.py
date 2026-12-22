"""Local files shared by the HUD, the offline CLI, and the logon watcher."""

from functools import lru_cache
import json
import re
import subprocess
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time


def write_json_atomic(path, value):
    """Keep the previous file intact until a complete replacement is closed."""
    path = Path(path)
    stream = NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=path.parent, prefix=path.name + '.', suffix='.tmp', delete=False
    )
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
        content = json.dumps({k: v for k, v in status.items() if k != 'updated_at'}, ensure_ascii=False)
        if content == self.previous and now < self.next_heartbeat:
            return
        write_json_atomic(self.path, status)
        self.previous = content
        self.next_heartbeat = now + 20


@lru_cache(maxsize=32)
def _version(path, modified):
    try:
        info = subprocess.run([str(path), '--version'], capture_output=True, timeout=2,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return ''
    match = re.search(rb'\b(\d+\.\d+\.\d+(?:-[\w.]+)?)\b', info.stdout)
    return match[1].decode('ascii') if match else ''


def cli_version(path):
    path = Path(path)
    return _version(path, path.stat().st_mtime_ns) if path.is_file() else ''


def desktop_codex(*, for_probe=False):
    """Only native executables in desktop installation directories, never PATH."""
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        raise FileNotFoundError('缺少本机应用目录')
    base = Path(local)
    roots = [base]
    roots.extend((base / 'Packages').glob('OpenAI.Codex_*/LocalCache/Local'))
    candidates = []
    for root in roots:
        folder = (root / 'OpenAI' / 'Codex' / 'bin').resolve()
        for path in folder.glob('*/codex.exe'):
            resolved = path.resolve()
            if resolved.is_relative_to(folder) and resolved.is_file():
                candidates.append(resolved)
    if not candidates:
        raise FileNotFoundError('找不到桌面版 Codex CLI')
    # 桌面缓存可能同时保留多个版本，旧文件复制时间更晚不等于 CLI 更新。
    def rank(path):
        version = cli_version(path) if for_probe else ''
        numbers = tuple(int(n) for n in re.findall(r'[0-9]+', version.split('-')[0]))
        return numbers, path.stat().st_mtime_ns
    return max(candidates, key=rank)
