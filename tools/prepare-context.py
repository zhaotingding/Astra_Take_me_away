"""开发准备时下载公开分词词表。运行中的浮窗只使用本地文件。"""
import os
from pathlib import Path

import tiktoken


if __name__ == '__main__':
    cache = Path(__file__).resolve().parents[1] / 'context-runtime' / 'encoding'
    os.environ['TIKTOKEN_CACHE_DIR'] = str(cache)
    codec = tiktoken.get_encoding('o200k_base')
    print(f'{codec.name} ready: {cache}')
