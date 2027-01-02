"""Fast paths for short Windows HUD labels, with Qt handling all other text."""
from functools import lru_cache
import os

from PySide6.QtCore import QPointF, QRectF, QThread, Qt, qVersion
from PySide6.QtGui import (QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QPainter, QRawFont,
                           QTextCharFormat, QTextLayout)


# 只处理仪表与计价中已对账的字形，不改变应用字体或 Qt 的全局替换设置。
_DIAL = ('Bahnschrift', 'Consolas', 'Segoe UI')
_NUMBER = _DIAL + ('Microsoft YaHei UI',)
_FACES = (_DIAL, _NUMBER, ('Georgia', 'Consolas', 'Segoe UI'), ('Segoe UI', 'Microsoft YaHei UI'))
_SCENE_NUMBERS = (
    ('Georgia', 'Cambria', 'Segoe UI', 'Microsoft YaHei UI'),
    ('Consolas', 'Segoe UI', 'Microsoft YaHei UI'),
    ('Segoe UI Variable Display', 'Segoe UI', 'Microsoft YaHei UI'),
    ('Segoe UI', 'Microsoft YaHei UI'),
)

_CAPTIONS = frozenset('缓存命中已完成本轮近均时模型工具对话余部分金额查看构收起明细（）综合')
_ALLOWED = _CAPTIONS | frozenset('–—…≈▴▾')
_SUPPORTED = os.name == 'nt' and qVersion() == '6.12.1'


def _clear():
    _plan.cache_clear()
    _raw.cache_clear()
    _families.cache_clear()


@lru_cache(maxsize=1)
def _families():
    return frozenset(QFontDatabase.families())


@lru_cache(maxsize=1)
def _verified_platform():
    if not _SUPPORTED or QGuiApplication.platformName() != 'windows':
        return False
    if 'fontengine=' in os.environ.get('QT_QPA_PLATFORM', '').lower():
        return False
    import ctypes
    if ctypes.windll.kernel32.GetUserDefaultLangID() != 0x0804:
        return False
    QGuiApplication.instance().fontDatabaseChanged.connect(_clear)
    return True


def enabled():
    # 分数系统 DPI 下 DirectWrite 的字形栅格与字体加载顺序有关。
    # 每次核对屏幕状态以兼容运行中切换显示器，不限制浮窗自身的绘制比例。
    return _verified_platform() and QGuiApplication.instance().devicePixelRatio() == 1


@lru_cache(maxsize=96)
def _raw(font, family):
    # 只在查询覆盖范围时禁止字体合并，真正绘制仍允许 Qt 补字。
    check = QFont(font)
    check.setFamily(family)
    check.setStyleStrategy(QFont.NoFontMerging)
    return QRawFont.fromFont(check)


def _supports(font, family, ch):
    if family not in _families():
        return False
    raw = _raw(font, family)
    return raw.familyName() == family and raw.supportsCharacter(ord(ch))


def _fallback(font, names, ch, scene):
    if names == ('Microsoft YaHei UI',) and ch in '▴▾':
        # 按该版本 Qt 的简体中文候选顺序检查，不假定所有主机都有同一套字体。
        choices = ('SimSun', 'Arial', 'PMingLiU', 'Gulim', 'MS UI Gothic')
    elif scene and names in _SCENE_NUMBERS and ch in _CAPTIONS:
        choices = names[1:]
    elif names in (_DIAL, _NUMBER) and (ch in _CAPTIONS or ch == '≈'):
        choices = names[1:] + ('SimSun',)
    else:
        return None
    return next((name for name in choices if _supports(font, name, ch)), None)


@lru_cache(maxsize=256)
def _plan(font, text, scene):
    names = tuple(font.families())
    if names not in _FACES and not (scene and names in _SCENE_NUMBERS) and names != ('Microsoft YaHei UI',):
        return font, ()
    if names[0] not in _families():
        return font, ()
    spans = []
    last = None
    for i, ch in enumerate(text):
        if _supports(font, names[0], ch):
            continue
        family = _fallback(font, names, ch, scene)
        if family is None:
            return font, ()
        if spans and last == family and spans[-1].start + spans[-1].length == i:
            spans[-1].length += 1
            continue
        fmt = QTextCharFormat()
        fmt.setFontFamilies([family])
        span = QTextLayout.FormatRange()
        span.start, span.length, span.format = i, 1, fmt
        spans.append(span)
        last = family
    face = QFont(font)
    face.setFamily(names[0])
    return face, tuple(spans)


def _resolve(font, text, scene=False):
    if (not _SUPPORTED or not text or len(text) > 64
            or (len(font.families()) == 1 and '▴' not in text and '▾' not in text)
            or not QThread.isMainThread() or not enabled()
            or any(not (' ' <= ch <= '~' or ch in _ALLOWED) for ch in text)):
        return font, ()
    # 调用者之后可能调整字号，不能直接把可变的字体对象作为缓存键。
    return _plan(QFont(font), text, scene)


def _layout(font, text, runs, device=None):
    layout = QTextLayout(text, font, device)
    layout.setFormats(runs)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1 << 24)
    layout.endLayout()
    return layout, line


def direct(font, text, *, scene=False):
    """Only substitute a single face when it covers the entire string."""
    base, runs = _resolve(font, text, scene)
    return font if runs else base


def dropdown_font(font):
    """只在 Qt 的中文后备顺序命中已经核过像素的箭头字体时启用。"""
    _, runs = _resolve(font, '▾')
    if len(runs) != 1 or runs[0].format.fontFamilies() != ['MS UI Gothic']:
        return None
    face = QFont(font)
    face.setFamily('MS UI Gothic')
    return face if QFontMetricsF(face).horizontalAdvance('▾') == 6 else None


def advance(font, text, *, scene=False):
    base, runs = _resolve(font, text, scene)
    if not runs:
        return QFontMetricsF(base).horizontalAdvance(text)
    layout, line = _layout(base, text, runs)
    return line.horizontalAdvance()


def draw(painter, rect, flags, text, *, scene=False):
    """Draw a single line inside the original design rectangle."""
    font = painter.font()
    base, runs = _resolve(font, text, scene)
    if not runs:
        if base == font:
            return QPainter.drawText(painter, rect, flags, text)
        painter.save()
        QPainter.setFont(painter, base)
        QPainter.drawText(painter, rect, flags, text)
        painter.restore()
        return
    layout, line = _layout(base, text, runs, painter.device())
    # 即使整行都来自补充字体，Qt 仍计入主字体的上、下行距。保留小数到最终绘制。
    metrics = QFontMetricsF(base)
    ascent = max(line.ascent(), metrics.ascent())
    height = ascent + max(line.descent(), metrics.descent())
    x, y = rect.x(), rect.y() + ascent - line.ascent()
    if flags & Qt.AlignVCenter:
        y += (rect.height() - height) / 2
    if flags & Qt.AlignHCenter:
        x += (rect.width() - line.horizontalAdvance()) / 2
    elif flags & Qt.AlignRight:
        x += rect.width() - line.horizontalAdvance()
    painter.save()
    if line.naturalTextWidth() > rect.width() or height > rect.height():
        painter.setClipRect(rect, Qt.IntersectClip)
    line.draw(painter, QPointF(x, y))
    painter.restore()


class ScenePainter(QPainter):
    """动画主题的单行标签沿用已核对的测宽与栅格路径。"""

    def drawText(self, *args):
        if (len(args) == 3 and isinstance(args[0], QRectF) and isinstance(args[2], str)
                and not (int(args[1]) & (int(Qt.TextWordWrap) | int(Qt.TextWrapAnywhere)))):
            return draw(self, *args, scene=True)
        return super().drawText(*args)
