"""用本地 tiktoken 对账 Windows Rust 分词库。只使用固定词表和合成数据。"""
import argparse
import base64
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'hud'))
from context_mix import _CompactEncoder, RUNTIME, VOCAB, local_encoder


def samples():
    vocab = [base64.b64decode(line.split()[0]).decode('utf8', 'replace')
             for line in (RUNTIME/'encoding'/VOCAB).read_bytes().splitlines()]
    yield from vocab
    yield from ('\ud800', '\udc00', 'a\ud83d\ude80b', '\ud800👋\udc00', '<|endoftext|>')
    rng = random.Random(415)
    special = ['', '中文', '  ', '\r', '\n', '\t', '\u200a', '\u2028', '\u200d', '👩‍💻', '1',
               '\0', '\x03', '\u0998', 'ts', 'ǅ', 'ǆ', "'re", "I'm", "'s", "'d", "'ſ", 'å', 'A',
               'a', '_', ',', '%', ':', '\\', "'", 'ß', '\u0301']
    for _ in range(15000):
        yield ''.join(rng.choices(special, k=rng.randrange(100)))
    for _ in range(15000):
        yield ''.join(rng.choices(vocab, k=rng.randrange(2, 14)))
    for ch in (' ', 'a', '中', '💻', '+', '\t', '\n', '\u200d', '0'):
        for size in (63, 64, 65, 222, 1024, 4096):
            yield ch*size
    for i in range(0, 0x110000, 512):
        if not 0xd800 <= i <= 0xdfff:
            yield ''.join('A'+chr(x)+'a.' for x in range(i, i+512))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path)
    args = parser.parse_args()
    expected = local_encoder()
    if expected is None or isinstance(expected, _CompactEncoder):
        raise RuntimeError('需要本地 tiktoken 对照实现')
    native = _CompactEncoder(args.library.resolve(strict=True))
    total = 0
    for i, text in enumerate(samples(), 1):
        ids = expected.encode_ordinary(text)
        if native.encode_ordinary(text) != ids or native.count(text) != len(ids):
            raise AssertionError(f'第 {i} 组分词或计数不一致')
        total += len(ids)
    print(f'{i} 组，{total} 个 Token，序列与计数全部一致')


if __name__ == '__main__':
    main()
