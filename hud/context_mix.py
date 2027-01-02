"""按 Codex 日志里的内容类型估算上下文占用。只存计数，不保存文本。"""
from collections import Counter, OrderedDict
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys


RUNTIME = Path(__file__).resolve().parents[1] / 'context-runtime'
TOKEN_LIBRARY = Path(__file__).resolve().with_name('AstraToken.dll') if getattr(sys, 'frozen', False) else None
# 对应固定版本 tiktoken 的 o200k_base 缓存名和公开词表摘要。
VOCAB = 'fb374d419588a4632f3f557e76b4b70aebbca790'
DIGEST = '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'
_shared_counts = OrderedDict()


class _OrdinaryEncoder:
    """只保留上下文计数需要的 Rust CoreBPE，不持有 Python 词表。"""
    def __init__(self, core):
        self._core = core

    def encode_ordinary(self, text):
        try:
            return self._core.encode_ordinary(text)
        except UnicodeEncodeError:
            # 与 tiktoken 0.14 的 Encoding.encode_ordinary 保持相同的代理字符处理。
            text = text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')
            return self._core.encode_ordinary(text)


@lru_cache(maxsize=1)
def _token_function(path):
    # DLL 只加载一次，避免每次空闲回收再反复增加系统模块引用。
    import ctypes
    fn = ctypes.CDLL(str(path)).astra_tokens_v1
    fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32)]
    fn.restype = ctypes.c_ssize_t
    return fn


class _CompactEncoder:
    """固定 o200k_base 的原生计数器。日常计数不构造 Python Token 列表。"""
    def __init__(self, path):
        self._tokens = _token_function(path)
        if self.encode_ordinary('hello world') != [24912, 2375]:
            raise ValueError('Unexpected AstraToken vocabulary')

    @staticmethod
    def _bytes(text):
        try:
            return text.encode('utf-8')
        except UnicodeEncodeError:
            return text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace').encode('utf-8')

    def encode_ordinary(self, text):
        import ctypes
        data = self._bytes(text)
        result = (ctypes.c_uint32 * len(data))()
        size = self._tokens(data, len(data), result)
        if not 0 <= size <= len(data):
            raise ValueError('Invalid AstraToken output')
        return result[:size]

    def count(self, text):
        data = self._bytes(text)
        size = self._tokens(data, len(data), None)
        if not 0 <= size <= len(data):
            raise ValueError('Invalid AstraToken count')
        return size


def _token_count(encoder, text):
    if isinstance(encoder, _CompactEncoder):
        return encoder.count(text)
    return len(encoder.encode_ordinary(text))


@lru_cache(maxsize=1)
def local_encoder():
    cache = RUNTIME / 'encoding'
    try:
        with (cache / VOCAB).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != DIGEST:
                return None
        if TOKEN_LIBRARY and TOKEN_LIBRARY.is_file():
            try:
                return _CompactEncoder(TOKEN_LIBRARY)
            except (OSError, AttributeError, ValueError):
                # 缺依赖、接口不兼容或自检失败时保留已校验的 tiktoken 路径。
                pass
        lib = RUNTIME / 'lib'
        if lib.is_dir() and str(lib) not in sys.path:
            sys.path.insert(0, str(lib))
        import tiktoken
        from tiktoken_ext.openai_public import o200k_base
        # 词表缺失时不触发自动下载。模型内部编码不可见，此处统一用本地代理编码。
        saved = os.environ.get('TIKTOKEN_CACHE_DIR')
        os.environ['TIKTOKEN_CACHE_DIR'] = str(cache)
        try:
            # 独立构造，避免 get_encoding 将完整 Encoding 留在全局注册表。
            encoding = tiktoken.Encoding(**o200k_base())
            return _OrdinaryEncoder(encoding._core_bpe)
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
    counts = Counter()

    def add(key, text):
        if not isinstance(text, str) or not text:
            return
        # 图片、空工具输出等没有可分词的内容，不唤醒已释放的编码器。
        enc = local_encoder()
        if not enc:
            return
        if kind != 'additional_tools' and item.get('role') not in ('developer', 'system'):
            counts[key] += _token_count(enc, text)
            return
        # 跨会话只复用固定词表下的声明和规则计数，缓存中不保留文本或工具定义。
        digest = hashlib.sha256(text.encode('utf-8', 'surrogatepass')).digest()
        size = _shared_counts.pop(digest, None)
        if size is None:
            size = _token_count(enc, text)
        _shared_counts[digest] = size
        if len(_shared_counts) > 512:
            _shared_counts.popitem(last=False)
        counts[key] += size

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


def _seen_key(key):
    """用固定 64 位摘要替代事件键元组和长工具调用 ID 字符串，降低常驻去重集占用。"""
    h = hashlib.blake2b(digest_size=8)
    for part in (key if isinstance(key, tuple) else (key,)):
        h.update(type(part).__name__.encode('ascii') + b'\x00')
        h.update(str(part).encode('utf-8', 'surrogatepass') + b'\x00')
    return int.from_bytes(h.digest(), 'little')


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
        token = _seen_key(key)
        if token in self.seen:
            return
        self.seen.add(token)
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

    def finish_request(self, at, total_tokens):
        # 工具结果可能先于 token_count 到达，它们属于下一次请求。
        if at is not None and (self.boundary is None or at >= self.boundary[0]):
            self.boundary = at, total_tokens, self.counts + self.tools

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
