"""Ocean HUD artwork. Coordinates are logical pixels; the host owns all hit regions."""

from functools import lru_cache
import math
import time

from PySide6.QtCore import Qt, QRectF, QPointF as P
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from skin_scene import LayerScene, remaining_arcs as tide_fractions, tint, trace_surface
from skins import OCEAN_WATER

TAU = math.tau
COST_INSET = 4
MARINE_INK = '#104756'
OUTLINE_SCALE = .9
NAVY, BLUE, AQUA, CORAL = '#0d2a3f', '#07699e', '#3ea9d1', '#e86642'
# 入水位置、浮窗参考宽度及向左偏移量。全局海洋也沿用这六束阳光。
SUNLIGHT_BANDS = (
    (.06,25,94), (.29,8,104), (.44,49,111),
    (.62,15,91), (.76,31,90), (.95,9,47),
)


def stroke(ink, width=1.4):
    return QPen(QColor(ink), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def poly(*pairs):
    return QPolygonF([P(x, y) for x, y in pairs])


def line(p, x, y, u, v):
    p.drawLine(P(x, y), P(u, v))


def disk(p, x, y, r, ink):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ink))
    p.drawEllipse(P(x, y), r, r)


def curve(p, x, y, *controls):
    path = QPainterPath(P(x, y))
    path.cubicTo(*controls)
    p.drawPath(path)


def bubble(p, x, y, radius, strength=1):
    p.setPen(stroke(tint('#288dbd', 126 * strength), 0.9))
    p.setBrush(tint('#c1f1ff', 145 * strength))
    p.drawEllipse(P(x, y), radius, radius)
    disk(p, x - radius * 0.29, y - radius * 0.35, max(0.5, radius * 0.32), tint('#ffffff', 245 * strength))


@lru_cache(maxsize=32)
def wave(width, height, wavelength):
    path = QPainterPath(P(0, 0))
    for i in range(math.ceil(width / wavelength)):
        x = i * wavelength
        path.cubicTo(
            x + wavelength * 0.24, -height * 3.45, x + wavelength * 0.76, height * 3.45, x + wavelength, 0
        )
    return path


def star(p, x, y, r, ink):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ink))
    p.drawPolygon(
        poly(
            *[
                (
                    x + math.sin(i * TAU / 10) * r * (0.48 if i % 2 else 1),
                    y - math.cos(i * TAU / 10) * r * (0.48 if i % 2 else 1),
                )
                for i in range(10)
            ]
        )
    )


def depth_stops(h, layout, compact):
    """Keep the shallows, reef and sand aligned with visible rows even when the panel is cropped."""
    if compact or layout is None:
        return 38, max(44, h * 0.74), h - 7
    # 沙滩和两侧珊瑚共用底景起点，与费用文字是否可见无关。
    bed = layout.scenery_top - COST_INSET
    bed = max(42, min(bed, h - 10))
    reef = layout.quota_title.top - 10 if layout.quota_title.height else bed - 5
    middle = next((section.top - 5 for section in (layout.trend, layout.context) if section.height), reef)
    reef = min(bed, max(40, reef))
    return min(reef, max(39, middle)), reef, bed


def below(p, width, bottom, crest, fill):
    shape = QPainterPath(crest)
    shape.lineTo(width + 128, bottom)
    shape.lineTo(-128, bottom)
    shape.closeSubpath()
    p.fillPath(shape, fill)


def fronds(p, x, y, size, ink, side):
    p.save()
    p.translate(x, y)
    p.scale(side * size, size)
    for dx, dy in ((-4, 19), (3, 31), (9, 16)):
        leaf = QPainterPath(P())
        leaf.cubicTo(dx - 5, -dy * 0.36, dx + 2, -dy * 0.64, dx, -dy)
        leaf.cubicTo(dx + 7, -dy * 0.72, dx - 1, -dy * 0.28, 1, 0)
        p.fillPath(leaf, QColor(ink))
    p.restore()


def reef_edge(p, w, y, depth):
    if depth < 28:
        return
    p.save()
    # Keep detailed plant silhouettes in the margins. The centre stays clear for the readings.
    for x, side in ((0, 1), (w, -1)):
        p.save()
        p.translate(x, y)
        p.scale(side, 1)
        p.setPen(Qt.NoPen)
        for dx, dy, rx, ry in ((0, -4, 48, 13), (6, -11, 13, 12), (1, -20, 10, 16), (56, 0, 42, 8)):
            p.setBrush(tint('#207fa3', 58))
            p.drawEllipse(P(dx, dy), rx, ry)
        fronds(p, 2, 0, min(1.55, depth / 58), '#409daf', 1)
        fronds(p, 8, -1, min(0.61, depth / 50), '#168c91', 1)
        p.restore()
    # Branching staghorn coral and a fan on the far edge of the sand.
    if depth > 76:
        p.translate(w - 6, y)
        p.scale(0.82, 0.91)
        p.setBrush(Qt.NoBrush)
        p.setPen(stroke('#ed8065', 2.6))
        curve(p, 0, 3, -1, -14, 5, -22, 0, -39)
        curve(p, 1, -12, -7, -17, -4, -19, -6, -23)
        curve(p, 1, -24, -6, -26, -3, -30, -6, -33)
        curve(p, 1, -16, 6, -19, 5, -26, 7, -29)
        p.setPen(stroke('#f7b175', 1.7))
        line(p, -4, -19, -8, -20)
        line(p, -4, -29, -2, -34)
    p.restore()


def seabed(p, w, h, y, t):
    crest = 1.5 if h - y >= 32 else 4
    sand = QPainterPath(P(-1, y - crest))
    sand.cubicTo(w * 0.18, y + crest * .25, w * 0.28, y - crest * 1.5, w * 0.52, y)
    sand.cubicTo(w * 0.71, y + crest, w * 0.87, y - crest * 2.5, w + 1, y - crest)
    p.strokePath(sand, stroke('#fff8d3', 3))
    grad = QLinearGradient(0, y, 0, h)
    grad.setColorAt(0, QColor('#fff4d5'))
    grad.setColorAt(1, QColor(t['sand']))
    below(p, w, h + 1, sand, grad)
    # Wind ripples, small shells and two low dunes leave the cost columns untouched.
    if h - y >= 32:
        dune = wave(w, 2.2, 88).translated(0, h - 8)
        below(p, w, h + 1, dune, QColor('#eed09e'))
        p.strokePath(dune, stroke('#ffefc5', 1.2))
        star(p, 32, h - 8, 7.6, '#ee8054')
        disk(p, 32, h - 8, 1.5, '#ffce8d')
        icon(p, 'coin', P(w - 53, h - 7), 12, '#b47751')
        for x, dy in (
            (17, 4),
            (48, 8),
            (53, 6),
            (91, 8),
            (w - 29, 4),
            (w - 68, 8),
            (w - 74, 7),
            (w - 105, 4),
        ):
            disk(p, x, h - dy, 1.05, '#c59767')
    else:
        star(p, 22, h - 6, 5, CORAL)


def shell(p, w, h, t, pill, compact, stops):
    p.save()
    box = QRectF(0.65, 0.65, w - 1.3, h - 1.3)
    path = QPainterPath()
    radius = h / 2 if pill else 14
    path.addRoundedRect(box, radius, radius)
    p.setClipPath(path, Qt.IntersectClip)
    if pill:
        water = QLinearGradient(0, 0, 0, h)
        water.setColorAt(0, QColor('#c4ecfb'))
        water.setColorAt(.46, QColor('#e9fbff'))
        water.setColorAt(1, QColor('#c9eff9'))
        p.fillPath(path, water)
        sheen = QLinearGradient(4, 0, w * 0.70, 0)
        for k, a in ((0, 0), (0.14, 205), (0.46, 136), (1, 0)):
            sheen.setColorAt(k, tint('#ffffff', a))
        rim = QPainterPath(P(4, h * 0.42))
        rim.quadTo(8, 3, 25, 3)
        rim.cubicTo(w * 0.28, 2, w * 0.47, 7, w * 0.70, 4)
        p.strokePath(rim, QPen(sheen, 2.2, Qt.SolidLine, Qt.RoundCap))
    else:
        middle, reef, bed = stops
        sky = QLinearGradient(0, 0, 0, 39)
        sky.setColorAt(0, QColor('#95d8fc'))
        sky.setColorAt(1, QColor('#fff9df'))
        p.fillPath(path, sky)
        # Sky above a distinct horizon. Keep the sun away from the toolbar actions.
        if not compact and w > 300:
            disk(p, w * 0.495, 31, 17, tint('#fff5b7', 125))
            disk(p, w * 0.495, 31, 11, '#ffc65d')
            disk(p, w * 0.495, 29, 9.7, '#ffe991')
            p.setBrush(Qt.NoBrush)
            p.setPen(stroke(tint(NAVY, 170), 1.05))
            for x, y in ((w * 0.449, 16), (w * 0.557, 11)):
                curve(p, x - 4, y - 1, x - 2, y - 1, x - 1, y, x, y + 1.3)
                curve(p, x, y + 1.3, x + 1, y, x + 2, y - 1, x + 4, y - 1)
        for x, y in ((22, 11), (w - 58, 10), (w * 0.31, 9)):
            for dx, dy, r in ((-8, 0, 4), (-1, -2, 6), (6, 0, 3.6)):
                disk(p, x + dx, y + dy, r, tint('white', 115))
        # Continuous water column. The two screen-space tints keep the sides deeper.
        sea = QLinearGradient(0, 34, 0, max(42, bed))

        def depth(y):
            return min(0.99, max(0.01, (y - 34) / max(8, bed - 34)))

        crest_color, shallows, midwater, reef_color, deep = OCEAN_WATER
        sea.setColorAt(0, QColor(crest_color))
        sea.setColorAt(depth(min(106, middle - 6)), QColor(shallows))
        if compact or bed - reef <= 5:
            # 隐藏额度时没有礁石区的浅色衬底，保持读数下方的浅海色。
            sea.setColorAt(depth(middle), QColor('#baeaf5'))
            sea.setColorAt(1, QColor('#c4f1f8'))
        else:
            sea.setColorAt(depth(middle), QColor(midwater))
            sea.setColorAt(depth(reef), QColor(reef_color))
            sea.setColorAt(1, QColor(deep))
        crest = wave(w, 2.4, 60).translated(0, 36)
        below(p, w, h, crest, sea)
        p.strokePath(crest, stroke('#ffffff', 2.7))
        p.strokePath(crest.translated(0, 1.5), stroke('#369fc3', 1))
        p.strokePath(wave(w, 1.6, 39).translated(0, 40), stroke(tint('white', 153), 1))
        if not compact:
            p.save()
            p.setClipRect(QRectF(0, 40, w, max(0, bed - 40)), Qt.IntersectClip)
            light = QLinearGradient(0, 40, 0, min(bed, 315))
            light.setColorAt(0, tint('white', 142))
            light.setColorAt(0.45, tint('white', 89))
            light.setColorAt(1, tint('white', 0))
            for x, width, slant in SUNLIGHT_BANDS:
                start = x * w
                beam = QPainterPath()
                beam.addPolygon(
                    poly(
                        (start, 39),
                        (start + width, 39),
                        (start + width - slant, 302),
                        (start - slant - 40, 302),
                    )
                )
                p.fillPath(beam, light)
            for i in range(3):
                p.strokePath(
                    wave(w + 50, 4, 79).translated(-10 * i, 44 + i * 5), stroke(tint('white', 95), 1.1)
                )
            p.restore()
            if bed - reef > 18:
                wash = QLinearGradient(0, 0, w, 0)
                for stop, opacity in ((0, 5), (0.05, 224), (0.25, 232), (0.75, 225), (0.95, 227), (1, 6)):
                    wash.setColorAt(stop, tint('#e1f7ff', opacity))
                below(p, w, bed + 4, wave(w, 1.8, 106).translated(0, reef - 2), wash)
                p.strokePath(wave(w, 1.8, 106).translated(0, reef - 2), stroke(tint('white', 180), 1))
            reef_edge(p, w, bed, bed - reef)
        seabed(p, w, h, bed, t)
    p.setPen(stroke(tint(BLUE, 105), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.restore()


def tile(p, box, t, fill, edge, slot):
    if t.get('scene_transparent') and fill.alpha() == t['tile_alpha']:
        # 去掉普通卡片的水色和高光，保留悬停边线及独立的强不一致警示。
        if edge is not None:
            p.setPen(stroke(edge, 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(box, 12, 12)
        return
    if fill.alpha() == t['tile_alpha']:
        # Light translucent panels reveal the rays above, deepening into the reef below.
        fill = QLinearGradient(0, box.top(), 0, box.bottom())
        a, b = t['water_cards'][slot]
        fill.setColorAt(0, tint(a, 204 if slot < 2 else 232))
        fill.setColorAt(1, tint(b, 177 if slot < 2 else 229))
    p.save()
    p.setBrush(fill)
    p.setPen(stroke(edge or tint('#569bb6', 74), 1))
    p.drawRoundedRect(box, 12, 12)
    p.setPen(stroke(tint('white', 178), 1))
    line(p, box.left() + 11, box.top() + 1, box.right() - 12, box.top() + 1)
    bubble(p, box.right() - 5, box.top() + 11, 2, 0.65)
    bubble(p, box.right() - 8, box.top() + 6, 1.35, 0.7)
    p.restore()


def chip(p, rect, ink, badge):
    p.save()
    p.translate(rect.topLeft())
    w, h = rect.width(), rect.height()
    if badge:
        path = QPainterPath(P(0, 4))
        for i in range(5):
            path.quadTo(w*(i+0.5)/5, -2, w*(i+1)/5, 4)
        path.lineTo(w, h - 4)
        path.quadTo(w, h, w - 5, h)
        path.lineTo(5, h)
        path.quadTo(0, h, 0, h - 4)
        path.closeSubpath()
        p.fillPath(path, QColor(ink))
    else:
        path = QPainterPath(P(h * 0.6, 1))
        path.lineTo(w - h * 0.52, 0.5)
        path.cubicTo(w + 3, 0.5, w + 2, h - 1, w - h * 0.64, h - 1)
        path.lineTo(h * 0.54, h - 0.5)
        path.cubicTo(-3, h - 0.5, -1, 1, h * 0.6, 1)
        p.fillPath(path, tint(AQUA, 33))
        p.strokePath(path, stroke(tint(BLUE, 95), 1))
    p.restore()


def drop(p, center, size, color, label=''):
    p.save()
    p.translate(center)
    p.scale(size / 18, size / 18)
    path = QPainterPath(P(0, -9))
    path.cubicTo(-20, 14, 20, 14, 0, -9)
    p.fillPath(path, QColor(color))
    if label:
        f = QFont('Segoe UI')
        f.setPixelSize(10 if len(label) == 1 else 8)
        f.setWeight(QFont.Bold)
        p.setPen(Qt.white)
        p.setFont(f)
        p.drawText(QRectF(-9, -5, 18, 13), Qt.AlignCenter, label)
    p.restore()


def lifebuoy(p, center, size):
    p.save()
    p.translate(center)
    p.scale(size / 18, size / 18)
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke('#a2392c', 4.6))
    p.drawEllipse(P(), 6, 6)
    p.setPen(stroke('#fc785d', 3.6))
    p.drawEllipse(P(), 6, 6)
    for i in range(4):
        p.setPen(QPen(QColor('white'), 3.55, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(QRectF(-6, -6, 12, 12), (i * 90 + 24) * 16, 42 * 16)
    p.restore()


def icon(p, kind, center, size=18, ink=BLUE, phase=0):
    p.save()
    p.translate(center)
    p.scale(size / 20, size / 20)
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke(ink, 1.65))
    if kind in ('theme', 'coin'):
        path = QPainterPath(P(-3, 6))
        path.lineTo(-9, -2)
        for i in range(5):
            x = i * 3.6 - 9
            y = -3 - 4 * math.sin(math.pi * (i + 0.5) / 5)
            path.quadTo(x + 1.8, y - 4, x + 3.6, -2 - 4 * math.sin(math.pi * (i + 1) / 5))
        path.lineTo(3, 6)
        path.closeSubpath()
        p.fillPath(path, QColor('#bde8f7' if kind == 'theme' else '#ffd787'))
        p.drawPath(path)
        for x in (-5, 0, 5):
            line(p, 0, 5, x, -4)
        disk(p, 0, 4, 3.4, ink)
        disk(p, -0.25, 3.5, 2.25, 'white')
    elif kind == 'settings':
        p.drawEllipse(P(), 6.15, 6.15)
        for _ in range(8):
            line(p, 0, 0, 0, -9)
            p.rotate(45)
        disk(p, 0, 0, 2.5, ink)
        disk(p, 0, 0, 1, 'white')
    elif kind == 'collapse':
        for sign in (-1, 1):
            curve(p, -6, sign * 6, -0.5, sign * 3, 0.5, -sign * 3, 6, -sign * 6)
            p.setBrush(QColor(ink))
            p.drawEllipse(P(5, -sign * 4.8), 1.9, 0.85)
            p.setBrush(Qt.NoBrush)
    elif kind == 'anchor':
        p.drawEllipse(P(0, -6), 2, 2)
        line(p, 0, -4, 0, 8)
        line(p, -4, -2, 4, -2)
        curve(p, -8, 2, -5, 10, 5, 10, 8, 2)
        for sign in (-1, 1):
            line(p, 8 * sign, 2, 4 * sign, 3)
    elif kind == 'bottle':
        p.rotate(24 + 9 * math.sin(phase * 3))
        p.setBrush(QColor('#c2f1ff'))
        p.drawRoundedRect(QRectF(-5, -4, 10, 13), 3, 3)
        p.drawRect(QRectF(-2, -8, 4, 4))
        p.fillRect(QRectF(-2.5, -10, 5, 2), QColor(CORAL))
        p.fillRect(QRectF(-3, -1, 6, 7), QColor('#fff6ce'))
        line(p, 0, -1, 0, 4)
        line(p, -2, 2, 0, 4)
        line(p, 2, 2, 0, 4)
    elif kind == 'hook':
        line(p, 0, -7, 0, 2)
        curve(p, 0, 2, 0, 8, 8, 8, 7, 1)
        line(p, 7, 1, 5, 3)
    elif kind == 'crest':
        curve(p, -9, 3, -4, 4, -3, -6, 3, -5)
        curve(p, 3, -5, 8, -4, 4, 1, 2, -1)
        curve(p, 0, 0, 3, 4, 6, 4, 9, 2)
    elif kind == 'crab':
        for sign in (-1, 1):
            for k in range(2):
                line(p, sign * 3, 2 + k * 2, sign * (8 - k), 4 + k * 2)
            line(p, sign * 4, 1, sign * 7, -3)
            p.save()
            p.translate(sign * 7, -4)
            p.rotate(sign * 15 * math.sin(TAU * phase))
            angle = 40 + sign * 25 * math.sin(TAU * phase)
            p.setBrush(QColor(ink))
            p.drawPie(QRectF(-2.4, -2.5, 4.8, 5), int(16 * (90 + angle)), int(16 * (360 - 2 * angle)))
            p.restore()
        p.setBrush(QColor(ink))
        p.drawEllipse(P(0, 2), 4.7, 3.3)
        for x in (-2, 2):
            disk(p, x, -1, 1.65, ink)
            disk(p, x, -1, 0.85, 'white')
    p.restore()


def anchor_icon():
    img = QPixmap(36, 36)
    img.setDevicePixelRatio(2)
    img.fill(Qt.transparent)
    with QPainter(img) as p:
        p.setRenderHint(QPainter.Antialiasing)
        icon(p, 'anchor', P(9, 9), 17)
    return QIcon(img)


def minnow(p, x, y, size, ink, angle=0):
    p.save()
    p.translate(x, y)
    p.rotate(angle)
    p.scale(size / 12, size / 12)
    p.setBrush(QColor(ink))
    p.setPen(Qt.NoPen)
    p.drawPolygon(poly((-2, 0), (-6, -3), (-6, 3)))
    p.drawEllipse(P(1, 0), 4.7, 2.8)
    disk(p, 3, -0.6, 0.8, 'white')
    p.restore()


# Each creature has its own 24 × 36 silhouette. The navy contour keeps the
# numeral readable at 1x. Details inside the silhouette simplify on the small card.
SEALIFE_GLYPHS = {
    '0': 'puffer',
    '1': 'seahorse',
    '2': 'eel',
    '3': 'crab',
    '4': 'sailboat',
    '5': 'clownfish',
    '6': 'nautilus',
    '7': 'shark',
    '8': 'octopus',
    '9': 'whale',
    '.': 'pearl',
    '~': 'crest',
}


def advance(ch):
    return 0.36 if ch == '.' else 1.0


def eye(p, x, y, closed=False, radius=3.05):
    if closed:
        p.setPen(stroke(NAVY, 1.7))
        p.setBrush(Qt.NoBrush)
        curve(p, x - radius * 0.68, y, x - 1, y + 2, x + 1, y + 2, x + radius * 0.68, y)
        return
    disk(p, x, y, radius + 0.68, NAVY)
    disk(p, x, y, radius, 'white')
    disk(p, x - 0.45, y + 0.3, radius * 0.7, NAVY)
    disk(p, x - 0.95, y - 0.48, radius * 0.24, 'white')


def body(p, path, color, width=6):
    p.strokePath(path, stroke(MARINE_INK, width + 3.5 * OUTLINE_SCALE))
    p.strokePath(path, stroke(color, width))


def fin(p, color, *vertices):
    p.setPen(QPen(QColor(MARINE_INK), 1.3 * OUTLINE_SCALE, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(QColor(color))
    p.drawPolygon(poly(*vertices))


def ring(p, box, color, width):
    path = QPainterPath()
    path.addEllipse(QRectF(*box))
    body(p, path, color, width)


def cheek(p, x, y):
    p.setPen(stroke('#ff886c', 1.65))
    line(p, x - 1, y, x + 1, y)


def creature(p, ch, detail, closed):
    animal = SEALIFE_GLYPHS[ch]
    gold = '#ffb832'
    orange = '#ff7b35'
    teal = '#10b9ad'
    pink = '#f56894'
    azure = '#37a3ed'
    if animal == 'puffer':
        fin(p, orange, (6, 19), (1, 13), (1, 24))
        fin(p, orange, (17, 22), (22, 16), (23, 26))
        for x, y, dx, dy in [
            (6, 8, -3, -4),
            (11, 6, -1, -5),
            (16, 7, 2, -5),
            (6, 26, -4, 3),
            (15, 29, 2, 5),
            (9, 29, -2, 5),
        ]:
            fin(p, gold, (x - 2, y), (x + dx, y + dy), (x + 2, y))
        ring(p, (5.8, 6.5, 12.5, 22.7), gold, 6.4)
        eye(p, 16.7, 9, closed)
        disk(p, 21.6, 13.5, 1.9, CORAL)
        for x, y in ((6, 14), (8, 10), (9, 27), (17, 24)):
            disk(p, x, y, 1.05, '#ae5026')
    elif animal == 'seahorse':
        fin(p, orange, (9, 7), (9, 1), (13, 4), (17, 1), (17, 6), (21, 7), (17, 11))
        fin(p, '#ff8367', (14, 13), (22, 14), (19, 17), (21, 21), (15, 20))
        path = QPainterPath(P(4, 12))
        path.lineTo(12.5, 6)
        path.cubicTo(15, 5, 14, 11, 13, 16)
        path.lineTo(12, 25)
        path.cubicTo(13, 33, 22, 31, 18, 26)
        body(p, path, gold, 6)
        p.setPen(stroke(MARINE_INK, 3.7 * OUTLINE_SCALE))
        line(p, 5, 11, 2.3, 11)
        p.setPen(stroke(orange, 1.5))
        line(p, 5, 11, 2.3, 11)
        eye(p, 11, 7, closed)
        cheek(p, 10, 12)
        if detail:
            p.setPen(stroke('#bd5b25', 1.25))
            for y in (16, 19, 22):
                line(p, 10.3, y, 12.5, y + 0.5)
        p.setPen(stroke(MARINE_INK, 1.4 * OUTLINE_SCALE))
        p.setBrush(Qt.NoBrush)
        curve(p, 19, 25, 16, 22, 14, 27, 17, 27)
        p.setPen(stroke(MARINE_INK, 3.4 * OUTLINE_SCALE))
        line(p, 6, 31, 15, 31)
    elif animal == 'eel':
        fin(p, '#5ae4cc', (7, 7), (5, 1), (10, 4), (14, 1), (16, 6))
        fin(p, '#31d7c5', (15, 30), (22, 24), (21, 30), (23, 34), (15, 33))
        path = QPainterPath(P(5.5, 11))
        path.cubicTo(10, -2, 27, 9, 14, 19)
        path.quadTo(8, 23, 5, 29.8)
        path.lineTo(16, 29.8)
        body(p, path, teal, 6.1)
        disk(p, 6.4, 10.4, 5, NAVY)
        disk(p, 6.4, 10.4, 3.7, '#59e3bc')
        eye(p, 6.2, 8.4, closed)
        p.setPen(stroke(MARINE_INK, 1.3 * OUTLINE_SCALE))
        line(p, 2.5, 12, 5.5, 12.5)
        if detail:
            for x, y in [(15, 8), (17.5, 12), (14, 17), (10, 21), (7, 25)]:
                disk(p, x, y, 1.05, '#cdfd98')
    elif animal == 'crab':
        for y in (9, 14, 22, 27):
            fin(p, orange, (18, y - 1), (23, y - 2), (22, y + 2), (18, y + 2))
        path = QPainterPath(P(7, 8))
        path.cubicTo(23, 1, 22, 17, 10, 17.6)
        path.cubicTo(24, 16.3, 21, 35, 6, 29.4)
        body(p, path, '#ff6448', 6.2)
        for y in (8, 28.8):
            p.setPen(stroke(MARINE_INK, 1.45 * OUTLINE_SCALE))
            p.setBrush(QColor('#ff754c'))
            p.drawPie(QRectF(0.9, y - 4.8, 9.6, 9.6), 180 * 16, 284 * 16)
        eye(p, 10.5, 4.3, closed, 2.45)
        eye(p, 16.6, 4.35, closed, 2.45)
        if detail:
            p.setPen(stroke('white', 1))
            p.setBrush(Qt.NoBrush)
            curve(p, 12, 9, 13, 10.5, 15, 10.5, 16, 9)
            disk(p, 17.5, 24, 1.2, '#ffcc8c')
    elif animal == 'sailboat':
        fin(p, '#ef5942', (15, 1.5), (5, 2.5), (15, 6))
        fin(p, '#4dcced', (14, 6), (2.1, 21.2), (14, 21.2))
        if detail:
            p.setPen(stroke('white', 1.65))
            line(p, 7, 17, 13, 17)
            line(p, 10, 13, 13, 13)
        p.setPen(stroke(MARINE_INK, 3.2 * OUTLINE_SCALE))
        line(p, 2.5, 21, 14, 6)
        line(p, 2.5, 21.4, 21.5, 21.4)
        p.setPen(stroke(MARINE_INK, 4.5 * OUTLINE_SCALE))
        line(p, 15.5, 3, 15.5, 32.4)
        fin(p, orange, (3, 28), (22.5, 28), (19.5, 32.2), (9, 32.2))
        if detail:
            for x in (10, 14, 18):
                disk(p, x, 30, 0.84, '#fffaf0')
    elif animal == 'clownfish':
        fin(p, orange, (9, 6), (12, 1), (15, 5))
        fin(p, orange, (16, 6), (22.6, 1.5), (21.8, 6), (23, 11))
        path = QPainterPath(P(16, 6))
        path.lineTo(6.5, 6)
        path.lineTo(5, 16.7)
        path.cubicTo(24, 9.7, 21, 36, 5.2, 28.3)
        body(p, path, '#ff812c', 6.5)
        if detail:
            for x, y, a, b in [(12, 3, 11, 9), (3, 11, 8.5, 12), (12, 26.6, 13.4, 32)]:
                p.setPen(stroke(MARINE_INK, 3.6 * OUTLINE_SCALE))
                line(p, x, y, a, b)
                p.setPen(stroke('white', 2.1))
                line(p, x, y, a, b)
        eye(p, 17, 21, closed, 3.15)
        cheek(p, 18, 25)
        fin(p, '#ff9943', (15, 27), (17, 31), (20, 28))
    elif animal == 'nautilus':
        for dx in (-1, 2, 5):
            p.setPen(stroke('#c55540', 1.35))
            p.setBrush(Qt.NoBrush)
            curve(p, 15, 6, 19 + dx, 7, 16 + dx, 3, 18 + dx, 1.5)
        path = QPainterPath(P(15, 6.5))
        path.quadTo(4.5, 9, 5.6, 24)
        body(p, path, '#ff9669', 5.8)
        ring(p, (5, 15.4, 14.1, 14.6), '#ffbb6a', 5.35)
        p.setPen(stroke('#984228', 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(
            poly(
                *[
                    (12 + 0.108 * i * math.cos(i * 0.34), 22.6 + 0.108 * i * math.sin(i * 0.34))
                    for i in range(53)
                ]
            )
        )
        eye(p, 13, 6.9, closed)
        cheek(p, 16, 10)
    elif animal == 'shark':
        fin(p, azure, (8, 6), (11.8, 1), (15.5, 6))
        fin(p, azure, (10, 18), (19, 15), (15, 22))
        fin(p, azure, (9, 28), (13, 34), (8, 32), (2, 34), (5, 28))
        path = QPainterPath(P(5.2, 7.6))
        path.lineTo(18.6, 7.6)
        path.quadTo(10, 19, 7.8, 28)
        body(p, path, '#4388d2', 6.3)
        eye(p, 6.1, 6.2, closed, 2.85)
        fin(p, 'white', (2, 10), (11, 10), (9, 13.5), (7, 11.4), (5, 13.5))
        if detail:
            p.setPen(stroke(MARINE_INK, 1.05 * OUTLINE_SCALE))
            for x in (12, 14, 16):
                line(p, x, 6, x - 1, 9)
    elif animal == 'octopus':
        p.setPen(stroke(MARINE_INK, 3.2 * OUTLINE_SCALE))
        p.setBrush(Qt.NoBrush)
        for x in (5, 10, 15, 20):
            curve(p, x, 26, x - 3, 31, x + 3, 33, x, 34)
        ring(p, (5.4, 16, 13.2, 12.5), pink, 5.5)
        ring(p, (5.8, 5.4, 12.4, 11.7), '#f486b4', 5.4)
        eye(p, 5.65, 9, closed, 2.55)
        eye(p, 18.45, 9, closed, 2.55)
        disk(p, 12, 14.9, 1.7, NAVY)
        disk(p, 12, 14.9, 0.78, '#ffbada')
        if detail:
            for x in (5, 10, 15, 20):
                p.setPen(stroke(pink, 1.25))
                curve(p, x, 27, x - 3, 31, x + 3, 33, x, 34)
    elif animal == 'whale':
        p.setPen(stroke('#078fba', 1.6))
        p.setBrush(Qt.NoBrush)
        for x in (6, 15):
            curve(p, 11, 6, 11, 1, x, 0, x, 2.8)
        path = QPainterPath(P(18.2, 12))
        path.quadTo(21, 26, 9.5, 30)
        body(p, path, azure, 5.8)
        fin(p, azure, (11, 29), (3, 26), (5.5, 31), (2, 34), (10, 33))
        ring(p, (5, 7.5, 13, 12.6), '#489adf', 6)
        eye(p, 5.6, 13, closed)
        cheek(p, 6.1, 17.7)
        fin(p, '#74dbef', (14, 18), (11, 24), (17, 22))


@lru_cache(maxsize=72)
def sprite(ch, height, detail, closed):
    # Only the small, transparent character sprites are cached. No full-frame image assets.
    image = QImage(round(height * 2 / 3), height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(height / 36, 0)
        p.scale(height / 36 * 11 / 12, height / 36)
        creature(p, ch, detail, closed)
    return image


def draw_number(p, rect, text, ink, right=False, scene=None):
    units = sum(advance(ch) for ch in text)
    pitch = min(rect.height() * 2 / 3, rect.width() / max(units, 4.36))
    h = pitch * 1.5
    left = rect.right() - pitch * units if right else rect.left()
    top = rect.center().y() - h / 2
    res = max(24, round(h * p.deviceTransform().m11() * 1.5))
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    for i, ch in enumerate(text):
        box = QRectF(left, top, pitch, h)
        if ch == '.':
            x = left + 0.18 * pitch
            y = top + h - 0.18 * pitch
            disk(p, x, y, 0.155 * pitch, BLUE)
            disk(p, x - 0.04 * pitch, y - 0.05 * pitch, 0.06 * pitch, 'white')
        elif ch.isascii() and ch.isdigit():

            def paint(painter, now, b=box, c=ch, index=i):
                closed = now > 0 and (now - index * 0.33) % 4 < 0.14
                painter.save()
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(b, sprite(c, res, h >= 30, closed))
                painter.restore()

            if scene and scene.moving and ch != '4':
                scene.add(box.adjusted(-1, -1, 1, 1), paint)
            else:
                paint(p, 0)
        else:
            p.setPen(stroke(ink, pitch * 0.15))
            line(p, left + pitch * 0.24, rect.center().y(), left + pitch * 0.76, rect.center().y())
        left += pitch * advance(ch)
    p.restore()


def angler(p, center, state, color, phase=None):
    p.save()
    p.translate(center)
    # Light stays on the result side. The mouth, eye and eyelid are drawn
    # in the final orientation so that the question mark and z read normally.
    strength = 1 if phase is None else 0.76 + 0.24 * math.sin(TAU * phase / 1.6)
    tail = 1.6 * math.sin(TAU * phase) if phase is not None else 0
    lit = state != 'idle' or phase is not None
    p.setPen(stroke(NAVY, 1.25))
    p.setBrush(QColor('#60c6de'))
    p.drawPolygon(poly((-6, 3), (-13, -1 + tail), (-12, 4 + tail), (-13, 8 + tail)))
    p.drawEllipse(P(0.2, 4), 9.55, 7.8)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#fff2c9'))
    p.drawEllipse(P(0.8, 8.1), 5.6, 2.7)
    p.setPen(stroke(NAVY, 1.25))
    p.setBrush(Qt.NoBrush)
    curve(p, -2, -3.5, -4, -12, 6.4, -15.4, 8.1, -9)
    if state in ('mismatch', 'likely_mismatch'):
        line(p, 2, -1, 7, 0.4)
        p.setBrush(QColor(NAVY))
        p.drawEllipse(P(6, 7), 3.25, 2.55)
        p.setPen(Qt.NoPen)
        p.setBrush(Qt.white)
        for i in range(3):
            p.drawPolygon(poly((3 + i * 2, 5), (4 + i * 2, 7), (5 + i * 2, 5)))
    elif state == 'idle':
        curve(p, 3, 1, 4, 3, 6, 3, 7, 1)
        p.drawPolyline(poly((-6, 1), (-3, 1), (-6, 4), (-3, 4)))
    else:
        curve(p, 3, 6, 5, 9, 8, 8, 9, 5.5)
    if state in ('uncertain', 'retry'):
        p.setBrush(Qt.NoBrush)
        curve(p, 2.2, 0, 2.5, -3, 8.8, -0.7, 5, 1.6)
        disk(p, 5, 3.5, 0.8, NAVY)
    elif state != 'idle':
        disk(p, 4.8, 2.15, 2.7, 'white')
        disk(p, 5.35, 2.25, 1.72, NAVY)
        disk(p, 5.85, 1.55, 0.59, 'white')
    if state in ('match', 'likely_match'):
        p.setPen(stroke('#ef8573', 1))
        line(p, 1, 4.7, 2.5, 5)
    pt = P(8.25, -8.7)
    if lit:
        bright = {
            'match': '#00ec78',
            'likely_match': '#9ce8ac',
            'mismatch': '#ff3347',
            'likely_mismatch': '#ff999d',
            'uncertain': '#ffd12f',
            'retry': '#ffd12f',
        }.get(state, '#38cff1')
        radius = 7.55
        halo = QRadialGradient(pt, radius)
        for stop, alpha in ((0, 240), (0.56, 165), (0.78, 65), (1, 0)):
            halo.setColorAt(stop, tint(bright, alpha * strength))
        p.setBrush(halo)
        p.setPen(Qt.NoPen)
        p.drawEllipse(pt, radius, radius)
        lens = QRadialGradient(pt, 4.6, pt + P(-0.85, -0.95))
        lens.setColorAt(0, QColor('#ffffee'))
        lens.setColorAt(0.38, QColor(bright).lighter(122))
        lens.setColorAt(0.77, QColor(bright))
        lens.setColorAt(1, QColor(color))
        p.setBrush(lens)
        p.setPen(stroke(color, 0.95))
        p.drawEllipse(pt, 4.05, 4.05)
        disk(p, pt.x() - 1.1, pt.y() - 1.35, 1.12, '#fffff7')
    else:
        p.setBrush(QColor('#eefaff'))
        p.setPen(stroke(color, 1.2))
        p.drawEllipse(pt, 3.4, 3.4)
    p.restore()


def aquarium(p, rect, used, color):
    p.save()
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke(tint(BLUE, 130), 1))
    p.drawRoundedRect(rect, 4, 4)
    p.fillRect(QRectF(rect.right() - 7, rect.top() - 1, 4, 5), QColor(BLUE))
    width = rect.width() * min(1, used)
    x = rect.left() + width
    if width > 0:
        p.save()
        p.setClipRect(QRectF(rect.left(), rect.top(), width, rect.height()), Qt.IntersectClip)
        p.strokePath(wave(rect.width(), 0.9, 17).translated(rect.left(), rect.top() + 3), stroke(color, 1))
        if width >= 12:
            minnow(p, x - 7, rect.center().y() + 1.6, 9, '#ffffff')
        if used >= 0.95:
            for dx, dy in ((13, 4), (16, 7), (19, 4)):
                disk(p, x - dx, rect.top() + dy, 1.1, 'white')
        p.restore()
    if rect.width() - width > 22:
        bubble(p, rect.right() - 14, rect.top() + 8, 2)
        bubble(p, rect.right() - 20, rect.top() + 5, 1.3)
    p.restore()


@lru_cache(maxsize=6)
def water_light(points, scale):
    # 水纹沿有效点之间的曲线连续绘制，不移动测速点。
    ripple = QPainterPath(P(points[0][0], points[0][1] + 2))
    for (x, y), (u, v) in zip(points, points[1:]):
        count = max(2, math.ceil((u - x) / 2))
        for i in range(1, count + 1):
            f = i / count
            a = x + (u - x) * (f + 0.5 * f * (1 - f) * (1 - 2 * f))
            b = y + (v - y) * f * f * (3 - 2 * f)
            ripple.lineTo(a, b + 2.5 + 1.4 * math.sin(TAU * a / 14))
    origin, image = trace_surface(ripple, scale)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-origin)
        painter.strokePath(ripple, stroke(tint('white', 178), 1.15))
    return origin, image


def wave_chart(p, runs, top, bottom, ink, t, selected, hovering, latest):
    # 只有实际测速点参与峰值和悬停标记。
    peak = min((dot for run in runs for _, dot in run), key=lambda d: d.y(), default=None)
    for run in runs:
        path = QPainterPath(run[0][1])
        for (_, a), (_, b) in zip(run, run[1:]):
            mid = (a.x() + b.x()) / 2
            path.cubicTo(mid, a.y(), mid, b.y(), b.x(), b.y())
        area = QPainterPath(path)
        area.lineTo(run[-1][1].x(), bottom)
        area.lineTo(run[0][1].x(), bottom)
        area.closeSubpath()
        grad = QLinearGradient(0, top, 0, bottom)
        grad.setColorAt(0, tint(AQUA, 140))
        grad.setColorAt(1, tint('#3dc8da', 24))
        p.fillPath(area, grad)
        p.save()
        p.setClipPath(area, Qt.IntersectClip)
        for dy in (5, 11):
            p.strokePath(path.translated(0, dy), stroke(tint('white', 165), 1.3))
        p.restore()
        p.strokePath(path, stroke(ink, 2))
        if len(run) > 1:
            points = tuple((dot.x(), dot.y()) for _, dot in run)
            p.drawPixmap(*water_light(points, p.deviceTransform().m11()))
        for index, dot in run:
            if len(run) == 1:
                disk(p, dot.x(), dot.y(), 2.4, ink)
            if index == selected and hovering:
                icon(p, 'hook', dot + P(-2, -5), 11, NAVY)
                disk(p, dot.x(), dot.y(), 3.4, CORAL)
                disk(p, dot.x(), dot.y(), 1.7, 'white')
            elif dot == peak and index != latest:
                icon(p, 'crest', dot + P(0, -4), 9, BLUE)
    if not runs or runs[-1][-1][0] != latest:
        return None
    dot = runs[-1][-1][1]
    delta = runs[-1][-2][1].y() - dot.y() if len(runs[-1]) > 1 else 0
    # The timeline always advances to the right. Pitch follows the last segment;
    # the nose, gaze and lead hand remain forward. All spray goes behind the tail.
    pitch = max(-16, min(16, -delta))
    p.save()
    p.translate(dot)
    p.rotate(pitch)
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke('#ffffff', 1.25))
    curve(p, -5, 0, -10, -1, -9, -5, -13, -3.5)
    line(p, -8, 0.25, -13, 0.25)
    if dot == peak:
        icon(p, 'crest', P(-10, -3.2), 6, BLUE)
    board = QPainterPath(P(-8, -1.4))
    board.lineTo(4.4, -1.4)
    board.quadTo(7, -1.4, 8.3, -3.3)
    board.quadTo(8.1, 0.4, 4, 0.65)
    board.lineTo(-7, 0.65)
    board.closeSubpath()
    p.setPen(stroke('#ae431c', 0.65))
    p.setBrush(QColor('#ff8544'))
    p.drawPath(board)
    # Bent knees on the descent; keep the head in front of the hip.
    down = delta < 0
    shoulder = 0 if down else 1
    sy = -7.7 if down else -8.7
    p.setPen(stroke(NAVY, 1.55))
    p.setBrush(Qt.NoBrush)
    p.drawPolyline(poly((-5.5, -1.8), (-2, -4.9), (2.6, -4.9), (4.4, -1.8)))
    line(p, -2, -4.9, shoulder, sy)
    line(p, shoulder, sy, shoulder + 5.3, sy - 1)
    line(p, shoulder, sy, -5.7, sy + 1.9)
    p.setPen(stroke('#08658c', 2.55))
    line(p, -1.9, -5.5, shoulder, sy)
    head = shoulder + 1.1
    disk(p, head, sy - 2.6, 2.17, '#ffb15e')
    p.setPen(stroke('#c8421f', 1.45))
    line(p, head - 1.5, sy - 4, head + 2.5, sy - 4)
    disk(p, head + 1.05, sy - 2.65, 0.54, NAVY)
    p.restore()
    return dot, delta


def shark(p, center, phase, depth):
    p.save()
    p.translate(center + P(1.6 * math.sin(phase * 3), depth * 9))
    path = QPainterPath(P(-6, 0))
    path.quadTo(-3, -2, -5, -9)
    path.quadTo(3, -7, 5, 0)
    p.fillPath(path, tint(NAVY, 190 * (1 - depth)))
    p.setPen(stroke(tint('white', 230 * (1 - depth)), 1))
    line(p, -11, 0, -4, 0)
    line(p, -9, 2, 1, 2)
    p.restore()


def turtle(p, x, y, angle, side=10.5, flap=0):
    # Top view: the nose points to the left on the starting line.
    p.save()
    p.translate(x, y)
    p.rotate(angle + 180)
    p.scale(side / 30, side / 30)
    dark = '#093f46'
    head = '#a2e55b'
    for rim in (True, False):
        p.setPen(stroke('#f9ffff' if rim else dark, 5.2 if rim else 1.9))
        p.setBrush(QColor('white' if rim else head))
        for sign in (-1, 1):
            p.save()
            # Keep the inner flipper out of the time label at 3 and 9 o'clock.
            p.scale(1, sign * (0.78 if sign == 1 else 1))
            p.translate(2, -5)
            p.rotate(flap)
            path = QPainterPath(P(-4, 0))
            path.cubicTo(-3, -5.2, 2, -9, 6.8, -9.7)
            path.cubicTo(10, -8, 6, -3.5, 3.2, 0.3)
            path.closeSubpath()
            p.drawPath(path)
            p.restore()
            p.drawEllipse(P(-9, 6.2 * sign), 3.65, 2.8)
        p.drawPolygon(poly((-11, -2), (-14, 0), (-11, 2)))
        p.drawEllipse(P(9.4, 0), 5.7, 5.1)
        p.setBrush(QColor('white' if rim else '#08765e'))
        p.drawEllipse(P(-2.6, 0), 9.65, 8.4)
    p.setPen(stroke('#6ef2b2', 1.05))
    for i in range(6):
        a = i * math.pi / 3
        line(p, -2.6 + 4.3 * math.cos(a), 3.7 * math.sin(a), -2.6 + 8.5 * math.cos(a), 7.3 * math.sin(a))
    p.setBrush(QColor('#36bf7b'))
    p.drawPolygon(
        poly(*[(-2.6 + 5 * math.cos(i * math.pi / 3), 4.5 * math.sin(i * math.pi / 3)) for i in range(6)])
    )
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke('#d5ffcd', 1.25))
    curve(p, -9, -2.6, -8, -4.9, -5, -6, -2, -6)
    for sign in (-1, 1):
        disk(p, 11.5, sign * 2.6, 1.55, NAVY)
        disk(p, 12, sign * 2.3, 0.48, 'white')
    p.restore()


def turtle_angle(percent):
    return -360 * (1 - max(0, min(100, percent)) / 100)


def tide(p, box, percent, text, t, count, rise=1, phase=0):
    tide_face(p, box, percent, t, count, rise)
    tide_reading(p, box, percent, text, t, rise, phase)


def tide_face(p, box, percent, t, count, rise):
    p.save()
    p.translate(box.center())
    radius = box.width() / 2 - 1.5
    p.setPen(Qt.NoPen)
    grad = QLinearGradient(0, -15, 0, 15)
    grad.setColorAt(0, QColor('#fafdff'))
    grad.setColorAt(1, QColor('#d7f3fa'))
    p.setBrush(grad)
    p.drawEllipse(P(), radius - 1.4, radius - 1.4)
    r = QRectF(-radius, -radius, 2 * radius, 2 * radius)
    if percent is not None:
        inner = radius - 1.8
        p.save()
        mask = QPainterPath()
        mask.addEllipse(P(), inner, inner)
        p.setClipPath(mask, Qt.IntersectClip)
        level = inner * (1 - 2 * min(1, max(0, percent / 100)) * rise)
        surface = wave(2 * inner, min(0.88, inner - abs(level)), 14).translated(-inner, level)
        water = QPainterPath(surface)
        water.lineTo(inner + 18, inner + 1)
        water.lineTo(-inner, inner + 1)
        p.fillPath(water, QColor(t['tide_water']))
        if abs(level) < inner:
            p.strokePath(surface, stroke(tint('#2188ae', 95), 0.8))
        p.restore()
    step = 360 / count
    gap = math.degrees(2 / radius)
    sweep = step - gap
    for i, f in enumerate(tide_fractions(percent, count)):
        a = 90 + i * step + gap / 2
        p.setPen(QPen(QColor('#91b8cb'), 2.65, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(r, round(a * 16), round(sweep * 16))
        filled = f * min(1, max(0, rise * count - i))
        if filled:
            p.setPen(QPen(QColor(t['tide_ring']), 2.85, Qt.SolidLine, Qt.FlatCap))
            p.drawArc(r, round((a + sweep * (1 - f)) * 16), round(sweep * filled * 16))
    if percent is not None:
        # Finish gate at 12, then a single wave rolls out on refill.
        if 0 < rise < 1:
            p.setBrush(Qt.NoBrush)
            p.setPen(stroke(tint('#139eca', 210 * (1 - rise)), 1.55))
            p.drawEllipse(P(), radius + 3 * rise, radius + 3 * rise)
        else:
            p.setPen(stroke(BLUE, 1.2))
            line(p, 0, -radius - 2.4, 0, -radius + 2.4)
    p.restore()


def tide_reading(p, box, percent, text, t, rise, phase):
    p.save()
    p.translate(box.center())
    if percent is not None:
        radius = box.width() / 2 - 1.5
        a = turtle_angle(percent)
        if rise < 1:
            a = a + 10 * (1 - min(1, rise * 2))
        for delay, offset, b in ((24, 0, 1.05), (33, 0.7, 0.7)):
            rad = math.radians(a + delay)
            disk(p, (radius + offset) * math.sin(rad), -(radius + offset) * math.cos(rad), b, '#fbffff')
        turtle(
            p,
            radius * math.sin(math.radians(a)),
            -radius * math.cos(math.radians(a)),
            a,
            flap=15 * math.sin(phase * math.tau),
        )
    f = QFont('Segoe UI')
    f.setWeight(QFont.DemiBold)
    f.setPixelSize(11 if len(text) > 5 else 12)
    span = QFontMetricsF(f).horizontalAdvance(text)
    stretch = min(1, 24.6 / max(1, span))
    p.scale(stretch, 1)
    p.setFont(f)
    p.setPen(QColor(NAVY if percent is not None else t['muted']))
    p.drawText(QRectF(-20, -9, 40, 18), Qt.AlignCenter, text)
    p.restore()


def channel(p, x, y, width, remaining, ink, segments, t):
    p.save()
    rect = QRectF(x, y, width, 7)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(t['track']))
    p.drawRoundedRect(rect, 3.5, 3.5)
    if remaining:
        p.setBrush(QColor(ink))
        p.drawRoundedRect(QRectF(x, y, width * min(1, remaining / 100), 7), 3.5, 3.5)
    for i in range(1, segments):
        at = x + i * width / segments
        p.setPen(stroke('white', 1.35))
        line(p, at, y, at, y + 6.5)
        disk(p, at, y + 0.5, 2, 'white')
        disk(p, at, y + 0.5, 1.35, CORAL)
    p.restore()


def salted_fish(p, center, pose, phase=None, flip=1, scale=1):
    p.save()
    p.translate(center)
    p.scale(scale, scale)
    p.rotate(flip * 360)
    if pose == 'critical':
        p.rotate(-15)
        drop(p, P(3, -7), 5, BLUE)
    if pose == 'abundant':
        p.rotate(9)
        p.setPen(stroke(BLUE, 1))
        for i in (-1, 0, 1):
            line(p, 12, i * 2, 15 + (i == 0) * 2, i * 2)
    if pose == 'severe':
        for x in (-4, 3):
            star(p, x, -6, 2.4, '#c67c0a')
        p.scale(1, -1)
    if pose == 'normal':
        bubble(p, -6, -6.5, 1.8)
    p.save()
    p.translate(4, 0)
    p.rotate(
        (-19 if pose == 'surplus' else 0) + (12 * math.sin(phase * TAU / 0.6) if phase is not None else 0)
    )
    p.setPen(stroke(NAVY, 1))
    p.setBrush(QColor('#f59a57'))
    p.drawPolygon(poly((-2, 0), (5, -3.6), (4, 0.2), (5, 3.5)))
    p.restore()
    p.setPen(stroke(NAVY, 1))
    p.setBrush(QColor('#fff5d4'))
    p.drawEllipse(P(-2, 0), 6.7, 4.3)
    p.setBrush(QColor('#7ec8d7'))
    p.setPen(Qt.NoPen)
    p.drawChord(QRectF(-8, -4, 12, 8), 0, 180 * 16)
    p.setPen(stroke(NAVY, 0.95))
    for x in (0, 2):
        line(p, x, -2, x - 1, 1)
    if pose in ('normal', 'severe'):
        line(p, -6, -1.4, -4, 1)
        line(p, -6, 1, -4, -1.4)
    else:
        disk(p, -5, -0.5, 1.2, NAVY)
    p.restore()


def bubbles(p, w, h, distance, sway):
    p.save()
    for side in (0, 1):
        for i in range(3):
            height = max(1, h - 53)
            r = (2, 3.4, 2.7)[i]
            travel = (distance + (i + 0.24 + side * 0.34) * height / 3) % height
            x = 8 + 2 * math.sin(travel * 0.04 + i) + sway
            fade = min(1, (height - travel) / 4, travel / 4)
            bubble(p, w - x if side else x, h - 14 - travel, r * (1.4 - 0.4 * fade), fade)
    p.restore()


def waiting(p, rect, ink, phase):
    p.save()
    size = rect.height()
    for i in range(3):
        f = (i / 3 + phase * 0.67) % 1
        x = rect.center().x() + size * 0.17 * math.sin(2 * TAU * f)
        bubble(
            p, x, rect.bottom() - size * (0.18 + 0.64 * f), size * 0.12, (0.65 + 0.35 * math.sin(math.pi * f))
        )
        disk(p, x, rect.bottom() - size * (0.18 + 0.64 * f), size * 0.055, ink)
    p.restore()


class Scene(LayerScene):
    motion_key = 'ocean_motion'
    textures = (sprite, water_light)

    def __init__(self):
        super().__init__()
        self.fin = self.sink = None
        self.distance = 0

    def scenery(self, p, w, h, t, pill, compact, layout):
        if not self.enabled:
            self.fin = None
        self.draw_backdrop(p,w,h,t,pill,compact,depth_stops(h, layout, compact),shell)

    def advance(self):
        now = time.monotonic()
        if self.active_motion:
            self.distance += min(0.15, now - self.last) * min(40, 9 + max(10, self.speed) * 0.31)
        self.last = now

    def margins(self, p, w, h, tool):
        if self.active_motion:
            self.add(
                QRectF(0, 32, 15, h - 34),
                lambda painter, now: bubbles(painter, w, h, self.distance, math.sin(now * 3) if tool else 0),
                extra=(QRectF(w - 15, 32, 15, h - 34),),
            )
        else:
            bubbles(p, w, h, 0, 0)

    def track_fin(self, p, result):
        if not self.enabled or not result:
            self.fin = None
            return
        if result[1] > 0 and self.moving:
            dot, delta = result
            self.fin = dot - P(30 - min(18, self.speed * 0.19), -min(5, delta * 0.55))
            self.sink = None
        elif self.fin is not None:
            if self.sink is None:
                self.sink = self.last
            if self.last - self.sink >= 0.3:
                self.fin = None
        if self.fin is not None:
            pos = self.fin
            self.add(
                QRectF(pos.x() - 16, pos.y() - 11, 27, 24),
                lambda painter, now: shark(painter, pos, now, (now - self.sink) / 0.3 if self.sink else 0),
                self.sink + 0.3 if self.sink else math.inf,
            )

    def meter(self, p, box, t, row, count, fish):
        start = self.reset_at.get(row['window_minutes'], -math.inf)
        reset = self.enabled and self.last - start < 0.5
        percent, text = row['time_left_percent'], row['clock_text']

        def clock(painter, now):
            rise = min(1, (now - start) / 0.4) if reset else 1
            if reset:
                tide_face(painter, box, percent, t, count, rise)
            tide_reading(painter, box, percent, text, t, rise, now)

        if reset or (self.moving and percent is not None):
            # 普通动画只动海龟。水位与刻度留在底层，额度重置时才随帧绘制。
            if not reset:
                tide_face(p, box, percent, t, count, 1)
            self.add(box.adjusted(-6, -6, 6, 6), clock, math.inf if self.moving else start + 0.5)
        else:
            tide(p, box, percent, text, t, count)
        if fish is None:
            return

        def swim(painter, now):
            salted_fish(
                painter,
                fish,
                row['alert_level'],
                now if self.moving else None,
                min(1, (now - start) / 0.5) if reset else 1,
            )

        if self.moving or reset:
            self.add(
                QRectF(fish.x() - 19, fish.y() - 19, 39, 39), swim, math.inf if self.moving else start + 0.5
            )
        else:
            swim(p, self.last)
