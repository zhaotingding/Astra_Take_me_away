"""按 Codex 日志里的内容类型估算上下文占用。只存计数，不保存文本。"""
from collections import Counter
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys


def _context_runtime_dir() -> Path:
    here = Path(__file__).resolve().parents[1]
    if sys.platform == 'darwin' and here.name == 'Contents' and (here / 'Resources' / 'context-runtime').is_dir():
        return here / 'Resources' / 'context-runtime'
    return here / 'context-runtime'


RUNTIME = _context_runtime_dir()
# 对应固定版本 tiktoken 的 o200k_base 缓存名和公开词表摘要。
VOCAB = 'fb374d419588a4632f3f557e76b4b70aebbca790'
DIGEST = '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'


@lru_cache(maxsize=1)
def local_encoder():
    cache = RUNTIME / 'encoding'
    try:
        if hashlib.sha256((cache / VOCAB).read_bytes()).hexdigest() != DIGEST:
            return None
        lib = RUNTIME / 'lib'
        if lib.is_dir() and str(lib) not in sys.path:
            sys.path.insert(0, str(lib))
        import tiktoken
        # 词表缺失时不触发自动下载。模型内部编码不可见，此处统一用本地代理编码。
        saved = os.environ.get('TIKTOKEN_CACHE_DIR')
        os.environ['TIKTOKEN_CACHE_DIR'] = str(cache)
        try:
            return tiktoken.get_encoding('o200k_base')
        finally:
            if saved is None:
                os.environ.pop('TIKTOKEN_CACHE_DIR', None)
            else:
                os.environ['TIKTOKEN_CACHE_DIR'] = saved
    except (ImportError, OSError, ValueError):
        return None


def category(role, kind):
    if kind.startswith(('host_skills.', 'cloud_skills.', 'skills.')):
        return 'skills'
    if kind.startswith(('agents_md.', 'permissions.')):
        return 'rules'
    if kind.startswith(('plugins.', 'tools.deferred_namespaces')):
        return 'plugins'
    if kind.startswith('tools.'):
        return 'tools'
    if kind.startswith('memories.'):
        return 'memory'
    if kind.startswith('multi_agent.'):
        return 'collaboration'
    if kind.startswith(('current_time.', 'exec.', 'environments.', 'persistent_mode.turn_budget')):
        return 'runtime'
    if role in ('developer', 'system'):
        return 'system'
    if role in ('user', 'assistant'):
        return 'messages'
    return 'other'


def count_item(item):
    """仅统计实际写入的可见文本与声明，跳过媒体、加密内容和重复的事件镜像。"""
    enc = local_encoder()
    counts = Counter()
    if not enc:
        return counts

    def add(key, text):
        if isinstance(text, str) and text:
            counts[key] += len(enc.encode_ordinary(text))

    kind = item.get('type')
    if kind == 'additional_tools':
        for tool in item.get('tools') or []:
            if isinstance(tool, dict):
                key = 'plugins' if str(tool.get('name')).startswith('mcp__') else 'tools'
                add(key, json.dumps(tool, ensure_ascii=False, separators=(',', ':')))
    elif kind == 'message':
        meta = item.get('internal_chat_message_metadata_passthrough') or {}
        tags = meta.get('content_item_kinds') or []
        for i, part in enumerate(item.get('content') or []):
            if isinstance(part, dict) and part.get('type') in ('text', 'input_text', 'output_text'):
                tag = tags[i] if i < len(tags) and isinstance(tags[i], str) else ''
                add(category(item.get('role'), tag), part.get('text'))
    elif kind in ('function_call', 'custom_tool_call'):
        add('exchange', item.get('arguments') or item.get('input'))
    elif kind in ('function_call_output', 'custom_tool_call_output'):
        output = item.get('output')
        if isinstance(output, list):
            for part in output:
                if isinstance(part, dict) and part.get('type') in ('text', 'input_text', 'output_text'):
                    add('exchange', part.get('text'))
        else:
            add('exchange', output)
    return counts


class ContextMix:
    def __init__(self):
        self.seen = set()
        self.counts = Counter()
        self.tools = Counter()
        self.cutoff = None
        self.boundary = None
        self.snapshot = None

    def observe(self, at, key, kind, counts):
        if not counts or at is None or (self.cutoff is not None and at <= self.cutoff):
            return
        if key in self.seen:
            return
        self.seen.add(key)
        if kind == 'additional_tools':
            self.tools = counts
        else:
            self.counts.update(counts)

    def compact(self, at, replacement):
        if self.cutoff is not None and at <= self.cutoff:
            return
        self.cutoff = at
        self.seen.clear()
        self.counts.clear()
        self.boundary = self.snapshot = None
        for item in replacement or []:
            if isinstance(item, dict):
                if item.get('type') == 'additional_tools':
                    self.tools = count_item(item)
                else:
                    self.counts.update(count_item(item))

    def finish_request(self, at, request):
        # 工具结果可能先于 token_count 到达，它们属于下一次请求。
        if at is not None and request and (self.boundary is None or at >= self.boundary[0]):
            self.boundary = at, request['total_tokens'], self.counts + self.tools

    def publish(self, window):
        self.snapshot = None
        if not window:
            return
        boundary = self.boundary
        counts = (boundary[2].copy() if boundary and boundary[1] == window['used']
                  else self.counts + self.tools)
        if not counts:
            return
        # 不伪造分类，也不将图片、协议开销、未公开信息强行分配给某一项。
        missing = window['used'] - sum(counts.values())
        if missing > 0:
            counts['other'] += missing
        self.snapshot = dict(counts=dict(counts), overflow=missing < 0)
