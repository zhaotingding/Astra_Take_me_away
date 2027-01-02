"""从校验过的本机词表生成 Rust 只读查找表，无下载和全局缓存。"""
from array import array
import base64
import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'hud'))
from context_mix import DIGEST, RUNTIME, VOCAB


def build(out):
    data = (RUNTIME/'encoding'/VOCAB).read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError('Unexpected o200k_base vocabulary')
    # 空槽为零；存储序号加一。哈希及线性探测与 Rust rank 保持一致。
    size = 1 << 19
    table = array('I', [0])*size
    offsets = array('I', [0])
    tokens = bytearray()
    if table.itemsize != 4 or sys.byteorder != 'little':
        raise RuntimeError('Expected little-endian 32-bit unsigned entries')
    for index, line in enumerate(data.splitlines()):
        token, rank = line.split()
        value = base64.b64decode(token, validate=True)
        if index != int(rank) or not 1 <= len(value) <= 128 or index >= size-1:
            raise ValueError('Unexpected vocabulary entry')
        h = 2166136261
        for byte in value:
            h = ((h ^ byte) * 16777619) & 0xffffffff
        slot = h & (size-1)
        while table[slot]:
            slot = (slot+1) & (size-1)
        table[slot] = index+1
        tokens.extend(value)
        offsets.append(len(tokens))
    (out/'table').write_bytes(table.tobytes())
    (out/'offsets').write_bytes(offsets.tobytes())
    (out/'tokens').write_bytes(tokens)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
