"""Build once and share the immutable, decoded steam textures with Qt on Windows."""
from functools import lru_cache, wraps
import hashlib
import mmap
from pathlib import Path
from struct import Struct
import sys
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QPoint, QRect, qVersion
from PySide6.QtGui import QBrush, QImage, QImageReader, QPixmap


SOURCES = {
    'steam-steel.jpg': QRect(70, 95, 548, 990),
    'steam-plates.jpg': QRect(34, 281, 604, 132),
    'steam-nameplate.jpg': QRect(68, 36, 606, 110),
}
# Pixel format and ratio must match the original QImage / QPixmap loaders.
_TEXTURES = {
    **{key: (QImage.Format_RGB32, 1.) for key in SOURCES},
    'steam-grain.png': (QImage.Format_ARGB32, 1.65),
    'steam-rust.png': (QImage.Format_ARGB32_Premultiplied, 1.),
    'steam-chips.png': (QImage.Format_ARGB32_Premultiplied, 3.),
}
FILENAME = 'steam-textures.bin'
BUNDLE = Path(__file__).with_name(FILENAME) if getattr(sys, 'frozen', False) else None
_MAGIC = b'ASTRA-T1'

# 额度和上下文动画各一组。整张表只包含固定种子绘出的透明气泡。
BUBBLES = 'steam-bubbles.bin'
FRAME_COUNT = 24
_HEIGHTS = (8, 12)
_ROW_BYTES = 240 * 4
_SHEET_BYTES = sum(_HEIGHTS) * 2 * _ROW_BYTES * FRAME_COUNT


def build_bubbles(folder, render):
    pixels = bytearray()
    for height in _HEIGHTS:
        for frame in range(FRAME_COUNT):
            image = render(height, frame)
            if (image.format() != QImage.Format_ARGB32_Premultiplied or image.devicePixelRatio() != 2
                    or image.height() != height * 2 or image.bytesPerLine() != _ROW_BYTES):
                raise ValueError('Unexpected bubble frame layout')
            pixels.extend(image.constBits())
    (folder/BUBBLES).write_bytes(hashlib.sha256(pixels).digest() + pixels)


@lru_cache(maxsize=1)
def bubble_pixels():
    if BUNDLE is None:
        return None
    try:
        with BUNDLE.with_name(BUBBLES).open('rb') as stream:
            if stream.seek(0, 2) != 32 + _SHEET_BYTES:
                return None
            data = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return None
    pixels = memoryview(data)[32:]
    return pixels if hashlib.sha256(pixels).digest() == data[:32] else None


def bubble(height, frame):
    if height not in _HEIGHTS or not 0 <= frame < FRAME_COUNT:
        return None
    pixels = bubble_pixels()
    if pixels is None:
        return None
    # 调用方传入逻辑高度，文件按 2 倍物理分辨率逐帧排列。
    preceding = sum(_HEIGHTS[:_HEIGHTS.index(height)]) * FRAME_COUNT
    start = (preceding + height * frame) * 2 * _ROW_BYTES
    end = start + height * 2 * _ROW_BYTES
    image = QImage(pixels[start:end], 240, height * 2, _ROW_BYTES, QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(2)
    return image


# 仅保存由几何尺寸和固定种子生成的底图。文字、读数及会话图层不进入磁盘。
_ART_HEADER = Struct('<32s32sIId')
_ART_SIZE = Struct('<IId')
_ART_LIMIT = 5 * 1024 * 1024
_art_folder = None
_art_version = ''
_written = set()


def configure_cache(folder, version):
    global _art_folder, _art_version
    _art_folder = folder
    _art_version = version + '/' + qVersion()
    _written.clear()


def _load_art(path, key):
    try:
        with path.open('rb') as stream:
            if not _ART_HEADER.size < stream.seek(0, 2) <= _ART_HEADER.size + _ART_LIMIT:
                return None
            data = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return None
    saved, digest, w, h, scale = _ART_HEADER.unpack_from(data)
    pixels = memoryview(data)[_ART_HEADER.size:]
    if (saved != key or not (0 < w <= 4096 and 0 < h <= 4096 and .5 <= scale <= 6)
            or len(pixels) != 4*w*h):
        return None
    if hashlib.sha256(memoryview(data)[len(key) + len(digest):]).digest() != digest:
        return None
    image = QImage(pixels, w, h, w*4, QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(scale)
    return image


def texture(image, brush=False):
    # QPixmap 只在 GUI 线程创建，源图持有底层映射。
    pixmap = QPixmap.fromImage(image)
    result = QBrush(pixmap) if brush else pixmap
    result._mapped_source = image
    return result


def _store_art(path, key, image):
    scale = image.devicePixelRatio()
    if (image.isNull() or image.sizeInBytes() > _ART_LIMIT or not .5 <= scale <= 6
            or image.format() != QImage.Format_ARGB32_Premultiplied):
        return None
    pixels = image.constBits()
    dims = _ART_SIZE.pack(image.width(), image.height(), scale)
    digest = hashlib.sha256(dims)
    digest.update(pixels)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(key + digest.digest() + dims)
            stream.write(pixels)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return _load_art(path, key)


def _publish(path, key, image):
    # 同一槽位每次运行最多写一次。映射占用或目录不可写时保留原图。
    if path.name in _written:
        return None
    _written.add(path.name)
    try:
        return _store_art(path, key, image)
    except OSError:
        return None


def map_backdrop(geometry, image):
    """后台只处理无文字的静态表壳，不接收窗口画面或仪表数据。"""
    if _art_folder is None:
        return None
    path = _art_folder/'backdrop.bin'
    key = hashlib.sha256(repr((_art_version, 'backdrop', geometry)).encode()).digest()
    cached = _load_art(path, key)
    return cached if cached is not None else _publish(path, key, image)


def art_cache(maxsize, *, brush=False, variable_width=False):
    def decorate(draw):
        @lru_cache(maxsize=maxsize)
        def cached(*args, **kwargs):
            if _art_folder is None or kwargs:
                return draw(*args, **kwargs)
            # 每种高度只保留一份宽度，拖动缩放不会为每个小数宽度建文件。
            slot = args[1:] if variable_width else args
            name = draw.__name__ + '-' + hashlib.sha256(repr(slot).encode()).hexdigest()[:16] + '.bin'
            path = _art_folder / name
            key = hashlib.sha256(repr((_art_version, draw.__name__, args)).encode()).digest()
            image = _load_art(path, key)
            if image is not None:
                return texture(image, brush)
            value = draw(*args)
            image = _publish(path, key, (value.texture() if brush else value).toImage())
            return texture(image, brush) if image is not None else value
        return wraps(draw)(cached)
    return decorate


def decode_steel(path):
    # 预留 JPEG 解码与平滑采样边缘，起点按 64 像素对齐以保持分数缩放取整。
    crop = SOURCES[path.name].adjusted(-16, -16, 16, 16)
    crop.setLeft(crop.left() // 64 * 64)
    crop.setTop(crop.top() // 64 * 64)
    reader = QImageReader(str(path))
    reader.setClipRect(crop)
    image = reader.read()
    if image.size() != crop.size():
        return QImage(str(path))
    image.setOffset(crop.topLeft())
    return image


def _source_hash(folder):
    digest = hashlib.sha256()
    for name in _TEXTURES:
        digest.update(name.encode('ascii'))
        digest.update((folder/name).read_bytes())
    return digest.digest()


def build(folder):
    from struct import pack
    pixels = bytearray()
    for name, (fmt, _) in _TEXTURES.items():
        path = folder/name
        image = decode_steel(path) if name in SOURCES else QImage(str(path)).convertToFormat(fmt)
        if image.isNull() or image.format() != fmt or image.bytesPerLine() != image.width()*4:
            raise ValueError('Unexpected texture format: ' + name)
        pixels.extend(pack('<4I', image.width(), image.height(), image.offset().x(), image.offset().y()))
        pixels.extend(image.constBits())
    (folder/FILENAME).write_bytes(_MAGIC + _source_hash(folder) + hashlib.sha256(pixels).digest() + pixels)


def _read(path):
    with path.open('rb') as stream:
        data = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
    # QImage retains its buffer view for the lifetime of the shared Qt pixels.
    view = memoryview(data)
    if (data[:8] != _MAGIC or data[8:40] != _source_hash(path.parent)
            or data[40:72] != hashlib.sha256(view[72:]).digest()):
        return {}
    header = Struct('<4I')
    offset = 72
    result = {}
    for name, (fmt, ratio) in _TEXTURES.items():
        if offset + header.size > len(view):
            return {}
        w, h, x, y = header.unpack_from(view, offset)
        offset += header.size
        end = offset + 4*w*h
        if not (0 < w <= 8192 and 0 < h <= 8192 and x <= 8192 and y <= 8192 and end <= len(view)):
            return {}
        image = QImage(view[offset:end], w, h, 4*w, fmt)
        if image.isNull():
            return {}
        image.setOffset(QPoint(x, y))
        image.setDevicePixelRatio(ratio)
        result[name] = image
        offset = end
    return result if offset == len(view) else {}


@lru_cache(maxsize=1)
def cached_materials():
    if BUNDLE:
        try:
            return _read(BUNDLE)
        except (OSError, ValueError, OverflowError):
            pass
    return {}


def image(name):
    original = cached_materials().get(name)
    # Keep the mapped image private. A writable Qt copy detaches on first mutation.
    if original is None:
        return None
    copy = QImage(original)
    copy._mapped_source = original
    return copy
