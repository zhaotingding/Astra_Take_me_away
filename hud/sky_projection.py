"""Lossless packed J2000 rows and the optional, stateless Windows projector."""
import ctypes as c
import hashlib
import json
from struct import Struct


STAR = Struct('<5d?')
_DOT = Struct('<4d')
_NODE = Struct('<Q2d')
_HEADER = Struct('<8s32s32sII')
_MAGIC = b'ASTRA-S1'


def write_table(source, target, stars, lines):
    edges = json.dumps(lines, separators=(',', ':')).encode('utf8')
    body = edges + b''.join(STAR.pack(*row) for row in stars)
    header = _HEADER.pack(_MAGIC, hashlib.sha256(source.read_bytes()).digest(),
                          hashlib.sha256(body).digest(), len(edges), len(stars))
    target.write_bytes(header + body)


def read_table(source, path):
    with path.open('rb') as stream:
        header = stream.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise ValueError('Incomplete atlas header')
        magic, source_hash, body_hash, size, count = _HEADER.unpack(header)
        if (magic != _MAGIC or count > 1_000_000 or size > 1024 * 1024
                or hashlib.sha256(source.read_bytes()).digest() != source_hash):
            raise ValueError('Incompatible sky atlas')
        edges = stream.read(size)
        rows = stream.read(count * STAR.size + 1)
    digest = hashlib.sha256(edges)
    digest.update(rows)
    if len(edges) != size or len(rows) != count * STAR.size or digest.digest() != body_hash:
        raise ValueError('Incomplete sky atlas')
    lines = json.loads(edges)
    nodes = {i for group in lines.values() for pair in group for i in pair}
    return _PackedStars(rows, len(nodes)), lines


def load_projector(path):
    project = c.CDLL(str(path.resolve())).astra_sky_project_v1
    project.argtypes = [c.c_char_p, c.c_size_t, c.POINTER(c.c_double),
                        c.c_void_p, c.c_void_p, c.c_size_t]
    project.restype = c.c_int64
    return project


class _PackedStars:
    def __init__(self, rows, node_count):
        self.rows = rows
        self.node_count = node_count

    def __len__(self):
        return len(self.rows) // STAR.size

    def __iter__(self):
        return STAR.iter_unpack(self.rows)

    def __getitem__(self, i):
        if not -len(self) <= i < len(self):
            raise IndexError(i)
        return STAR.unpack_from(self.rows, i * STAR.size)

    def project(self, native, frame):
        # 每次调用独占输出缓冲；旧星图和新星图可在不同渲染线程并行计算。
        dots = (c.c_double * (4 * len(self)))()
        nodes = (c.c_double * (3 * self.node_count))()
        sizes = native(self.rows, len(self.rows), (c.c_double * 13)(*frame),
                       dots, nodes, self.node_count)
        n, m = sizes >> 32, sizes & 0xffffffff
        if not 0 <= n <= len(self) or m > self.node_count:
            return None
        positions = _NODE.iter_unpack(memoryview(nodes).cast('B')[:m*_NODE.size])
        points = _DOT.iter_unpack(memoryview(dots).cast('B')[:n*_DOT.size])
        return list(points), {i: (x,y) for i,x,y in positions}
