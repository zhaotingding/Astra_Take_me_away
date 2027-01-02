"""Deep Cosmos — star atlas artwork in Qt logical coordinates."""

from dataclasses import dataclass
from functools import lru_cache
from math import cos, hypot, pi, radians, sin, tau
from random import Random
import math
import re

from PySide6.QtCore import QPointF as P, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QTextCharFormat,
    QTextLayout,
    QTextOption,
)
import label_layout as labels
from skin_scene import LayerScene, remaining_arcs, tint

ROW_HEIGHT = 62
COST_INSET = 2
SILVER = '#9cb0cc'
ICE = '#85a7dc'
ATLAS_NIGHT = '#040814'


def stroke(color, width=1.35):
    return QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def line(p, x, y, u, v):
    p.drawLine(P(x, y), P(u, v))


def disk(p, point, radius, ink):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ink))
    p.drawEllipse(point, radius, radius)


@lru_cache(maxsize=128)
def star_path(r, inset=0.26):
    path = QPainterPath()
    path.moveTo(0, -r)
    for i in range(1, 8):
        d = r if i % 2 == 0 else r * inset
        path.lineTo(d * sin(pi * i / 4), -d * cos(pi * i / 4))
    path.closeSubpath()
    return path


def star(p, point, r, ink):
    p.fillPath(star_path(r).translated(point), QColor(ink))


def glow(p, point, r, ink, alpha):
    g = QRadialGradient(point, r)
    g.setColorAt(0, tint(ink, alpha))
    g.setColorAt(1, tint(ink, 0))
    p.setBrush(g)
    p.setPen(Qt.NoPen)
    p.drawEllipse(point, r, r)


def chip(p, rect, ink, *, badge=False, radius=6):
    p.save()
    if badge:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ink))
    else:
        p.setPen(stroke(tint(ink, 95), 1))
        p.setBrush(tint(ink, 22))
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


def tile(p, box, t, fill, edge):
    # 常态直接露出星空。指纹悬停只亮起柔光，强不一致保留警示框。
    if edge is None:
        return
    if fill.alpha() != t['tile_alpha']:
        p.setPen(stroke(edge, 0.9))
        p.setBrush(fill)
        p.drawRoundedRect(box, 7, 7)
    else:
        p.translate(box.center())
        p.scale(box.width() / box.height(), 1)
        glow(p, P(), box.height() / 2, edge, 42)


def night_sky(p, w, bottom):
    # 按行固定星位。展开明细不会让上半屏的星星重新随机排列。
    rng = Random(731)
    for y in range(5, int(bottom), 24):
        for _ in range(14):
            pos = P(rng.uniform(5, w - 5), y + rng.uniform(0, 24))
            radius = rng.uniform(0.36, 0.94)
            if pos.y() < bottom:
                disk(p, pos, radius, tint('#e4efff', int(138 * radius ** 1.5)))
    for x, y, r in ((0.73, 35, 3.6), (0.035, 103, 2.7), (0.48, 176, 3.3),
                    (0.94, 241, 2.6), (0.29, 312, 2.6), (0.97, 377, 3.8),
                    (0.61, 408, 2.5), (0.80, 497, 3.1), (0.24, 568, 3.5)):
        if y < bottom:
            pos = P(w * x, y)
            glow(p, pos, r * 3.6, '#a9cbff', 47)
            star(p, pos, r, tint('#e4f3ff', 185))


def moonlit_frame(p, w, h, radius):
    # 纯黑底色下压低外框亮度与色温，避免在面板四周形成刺眼白边。
    p.setBrush(Qt.NoBrush)
    for inset, strength in ((0.95, 1), (3.4, 0.32)):
        rim = QLinearGradient(0, 0, 0, h)
        for stop, alpha in ((0, 72), (0.18, 48), (0.65, 30), (1, 20)):
            rim.setColorAt(stop, tint(ICE, int(alpha * strength)))
        p.setPen(QPen(rim, 0.9))
        p.drawRoundedRect(QRectF(inset, inset, w - 2 * inset, h - 2 * inset), radius - inset, radius - inset)


def shell(p, w, h, t, pill, _compact, _stops):
    p.save()
    path = QPainterPath()
    radius = h / 2 if pill else 14
    path.addRoundedRect(QRectF(0.6, 0.6, w - 1.2, h - 1.2), radius, radius)
    p.setClipPath(path, Qt.IntersectClip)
    p.fillPath(path, QColor(t['surface']))
    if pill:
        for x in (6, w - 6):
            star(p, P(x, h / 2), 2.3, t['accent'])
        p.strokePath(path, stroke(tint(ICE, 76), 1))
    else:
        night_sky(p, w, h)
        moonlit_frame(p, w, h, radius)
    p.restore()


# Polylines in the unit glyph box. Independent strokes never get joined accidentally.
CONSTELLATION_SEGMENTS = {
    '0': (
        ((0.25, 0.14), (0.75, 0.14), (0.84, 0.50), (0.75, 0.86), (0.25, 0.86), (0.16, 0.50), (0.25, 0.14)),
        ((0.25, 0.86), (0.75, 0.14)),
    ),
    '1': (((0.30, 0.28), (0.54, 0.12), (0.54, 0.86)), ((0.28, 0.86), (0.78, 0.86))),
    '2': (((0.22, 0.28), (0.48, 0.13), (0.78, 0.26), (0.76, 0.45), (0.20, 0.86), (0.82, 0.86)),),
    '3': (
        ((0.22, 0.20), (0.76, 0.16), (0.74, 0.42), (0.42, 0.49), (0.80, 0.62), (0.74, 0.86), (0.22, 0.82)),
    ),
    '4': (((0.68, 0.86), (0.68, 0.14), (0.18, 0.62), (0.84, 0.62)),),
    '5': (
        ((0.78, 0.14), (0.26, 0.14), (0.22, 0.47), (0.66, 0.46), (0.82, 0.65), (0.68, 0.86), (0.22, 0.83)),
    ),
    '6': (
        (
            (0.74, 0.16),
            (0.36, 0.20),
            (0.18, 0.56),
            (0.30, 0.86),
            (0.74, 0.84),
            (0.82, 0.58),
            (0.52, 0.48),
            (0.18, 0.56),
        ),
    ),
    '7': (((0.20, 0.15), (0.82, 0.15), (0.40, 0.86)),),
    '8': (
        ((0.28, 0.16), (0.72, 0.16), (0.78, 0.36), (0.50, 0.49), (0.22, 0.36), (0.28, 0.16)),
        ((0.50, 0.49), (0.82, 0.66), (0.72, 0.86), (0.28, 0.86), (0.18, 0.66), (0.50, 0.49)),
    ),
    '9': (
        ((0.80, 0.44), (0.68, 0.14), (0.26, 0.16), (0.18, 0.42), (0.46, 0.52), (0.80, 0.44)),
        ((0.80, 0.44), (0.64, 0.80), (0.26, 0.86)),
    ),
    '~': (((0.12, 0.56), (0.34, 0.36), (0.66, 0.64), (0.88, 0.44)),),
    '-': (((0.21, 0.50), (0.79, 0.50)),),
}


def advance(ch):
    return 0.26 if ch == '.' else 0.62


@lru_cache(maxsize=256)
def glyph(ch, h, width=None):
    lines, stars = QPainterPath(), QPainterPath()
    w = h * advance(ch) if width is None else width
    if ch == '.':
        if h >= 30:
            stars.addPath(star_path(h * 0.105).translated(w / 2, h * 0.82))
        else:
            stars.addEllipse(P(w / 2, h * 0.82), 1.5, 1.5)
        return lines, stars
    seen = set()
    segments = CONSTELLATION_SEGMENTS.get(ch, CONSTELLATION_SEGMENTS['-'])
    small = width is not None and h < 21
    if small and ch == '0':
        segments = segments[:1]
    for stroke_points in segments:
        for n, (x, y) in enumerate(stroke_points):
            if small:
                x = 0.5 + (x - 0.5) * 1.1
            pt = P(x * w, y * h)
            (lines.lineTo if n else lines.moveTo)(pt)
            if (x, y) in seen:
                continue
            seen.add((x, y))
            if (ch == '~' and len(seen) % 2 == 1) or (ch != '~' and h >= 30 and len(seen) % 3 == 0):
                stars.addPath(star_path(max(2.2 if ch == '~' else 3.2, h * 0.072)).translated(pt))
            else:
                r = min(1.25, h * 0.066) if h < 30 else max(1.7, h * 0.032)
                stars.addEllipse(pt, r, r)
    return lines, stars


@lru_cache(maxsize=128)
def stat_layout(text, font, width, flags):
    """让 Qt 排版混合文本，星座字形沿用原数字的字宽、基线和换行位置。"""
    numbers = list(re.finditer('[0-9]+', text))
    layout = QTextLayout(text.replace('\n', '\u2028'), font)
    layout.setCacheEnabled(True)
    option = QTextOption()
    option.setAlignment(Qt.Alignment(flags & int(Qt.AlignHorizontal_Mask)))
    if flags & int(Qt.TextWrapAnywhere):
        option.setWrapMode(QTextOption.WrapAnywhere)
    elif flags & int(Qt.TextWordWrap):
        option.setWrapMode(QTextOption.WordWrap)
    else:
        option.setWrapMode(QTextOption.NoWrap)
    layout.setTextOption(option)
    hidden = QTextCharFormat()
    hidden.setForeground(Qt.transparent)
    spans = []
    for match in numbers:
        span = QTextLayout.FormatRange()
        span.start = len(text[:match.start()].encode('utf-16-le')) // 2
        span.length = len(match[0])
        span.format = hidden
        spans.append(span)
    layout.setFormats(spans)
    layout.beginLayout()
    height = 0
    while (row := layout.createLine()).isValid():
        row.setLineWidth(width)
        row.setPosition(P(0, height))
        height += row.height()
    layout.endLayout()
    h = QFontMetricsF(font).capHeight() / 0.72
    strokes, nodes = QPainterPath(), QPainterPath()
    nodes.setFillRule(Qt.WindingFill)
    for match, span in zip(numbers, spans):
        for index, ch in enumerate(match[0], span.start):
            row = layout.lineForTextPosition(index)
            x = row.cursorToX(index)[0]
            lines, stars = glyph(ch, h, row.cursorToX(index + 1)[0] - x)
            pos = P(x, row.y() + row.ascent() - 0.86 * h)
            strokes.addPath(lines.translated(pos))
            nodes.addPath(stars.translated(pos))
    return layout, height, strokes, nodes, max(0.9, h * 0.072)


def draw_stat(p, rect, flags, text):
    if not re.search('[0-9]', text):
        p.drawText(rect, flags, text)
        return
    layout, height, lines, stars, weight = stat_layout(text, labels.direct(p.font(), text, scene=True), rect.width(), int(flags))
    p.save()
    p.setClipRect(rect, Qt.IntersectClip)
    p.translate(rect.left(), rect.center().y() - height / 2)
    layout.draw(p, P())
    ink = p.pen().color()
    p.strokePath(lines, stroke(tint(ink, 220), weight))
    p.fillPath(stars, ink)
    p.restore()


def draw_number(p, rect, text, ink, right=False):
    p.save()
    units = sum(map(advance, text))
    h = (
        min(rect.height(), rect.width() / max(units, 4 * 0.62 + 0.26))
        if text != '~'
        else min(rect.height(), rect.width() / 0.62)
    )
    if right:
        origin = rect.right() - units * h
    else:
        origin = rect.left()
    p.translate(origin, rect.center().y() - h / 2)
    for ch in text:
        lines, stars = glyph(ch, h)
        p.strokePath(lines, stroke(tint(ink, 210), max(1.5, h * 0.032)))
        p.fillPath(stars, QColor(ink))
        p.translate(advance(ch) * h, 0)
    p.restore()


def slopes(points):
    """Monotone Hermite tangents using the actual distance between readings."""
    if len(points) < 2:
        return [0.0] * len(points)
    sec = [(b.y() - a.y()) / (b.x() - a.x()) for a, b in zip(points, points[1:])]
    # The harmonic mean eases into plateaus
    # without overshooting or pulling the slow side of a corner towards a steep neighbour.
    m = [sec[0]] + [0.0 if a * b <= 0 else 2 * a * b / (a + b) for a, b in zip(sec, sec[1:])] + [sec[-1]]
    return m


def spline(points):
    path = QPainterPath(points[0])
    m = slopes(points)
    for i, (a, b) in enumerate(zip(points, points[1:])):
        dx = (b.x() - a.x()) / 3
        path.cubicTo(a + P(dx, dx * m[i]), b - P(dx, dx * m[i + 1]), b)
    return path, m[-1]


def reticle(p, center, r, color):
    p.save()
    p.setPen(stroke(color, 1.05))
    p.setBrush(Qt.NoBrush)
    p.translate(center)
    p.drawEllipse(P(), r, r)
    for _ in range(4):
        line(p, 0, r - 1.4, 0, r + 2.5)
        p.rotate(90)
    p.restore()


def sample_tail_arc(dots, tail_len, steps=18):
    """Sample the last part of the same cubic used by spline, starting at the nucleus."""
    if len(dots) < 2 or tail_len <= 0 or steps < 1:
        return []
    m = slopes(dots)
    previous = dots[-1]
    distance = 0.0
    dense = [(distance, previous, m[-1])]
    for i in range(len(dots) - 2, -1, -1):
        a, b = dots[i], dots[i + 1]
        dx, dy = b.x() - a.x(), b.y() - a.y()
        # The cubic's x coordinate is linear in t. Differentiate y for its tangent.
        c1 = dx * m[i]
        c2 = 3 * dy - 2 * c1 - dx * m[i + 1]
        c3 = c1 + dx * m[i + 1] - 2 * dy
        for k in range(11, -1, -1):
            u = k / 12
            pos = P(a.x() + u * dx, a.y() + u * (c1 + u * (c2 + u * c3)))
            slope = (c1 + u * (2 * c2 + 3 * u * c3)) / dx
            distance += hypot(pos.x() - previous.x(), pos.y() - previous.y())
            dense.append((distance, pos, slope))
            previous = pos
        if distance >= tail_len:
            break

    span = min(tail_len, distance * 0.94)
    samples = []
    j = 0
    for k in range(steps + 1):
        u = k / steps
        target = span * u
        while dense[j + 1][0] < target:
            j += 1
        d0, a, m0 = dense[j]
        d1, b, m1 = dense[j + 1]
        f = (target - d0) / (d1 - d0)
        slope = m0 + f * (m1 - m0)
        tangent = P(1, slope) / hypot(1, slope)
        samples.append((u, a + (b - a) * f, tangent, P(-tangent.y(), tangent.x())))
    return samples


def blend(a, b, u, alpha):
    return QColor.fromRgbF(
        a.redF() + u * (b.redF() - a.redF()),
        a.greenF() + u * (b.greenF() - a.greenF()),
        a.blueF() + u * (b.blueF() - a.blueF()),
        alpha / 255,
    )


@lru_cache(maxsize=4)
def tail_strokes(ink, steps):
    # The falloff is independent of the readings; reuse the four feathered pen sets.
    ice, hot, base = QColor('#9bf8e3'), QColor('#f5fffc'), QColor(ink)
    result = []
    for width, alpha, taper, fade, start, end, rate in (
        (13.5, 30, 0.72, 1.95, base, QColor('#3cc8e8'), 1),
        (7.2, 72, 0.95, 1.70, base, QColor('#45c4c8'), 1.2),
        (3.6, 148, 1.20, 1.48, ice, base, 1.4),
        (1.7, 242, 1.45, 1.30, hot, ice, 2),
    ):
        for i in range(steps, 0, -1):
            u = (i - 0.5) / steps
            opacity = alpha * (1 - u) ** fade
            if opacity > 1:
                color = blend(start, end, min(1, u * rate), opacity)
                result.append((i, stroke(color, max(0.35, width * (1 - u) ** taper))))
    return result


def comet_tail(p, samples, ink):
    for i, pen in tail_strokes(ink, len(samples) - 1):
        p.setPen(pen)
        p.drawLine(samples[i][1], samples[i - 1][1])
    # Shorten the straight ion ray on bends.
    _, head, tangent, _ = samples[0]
    straight = max(0, P.dotProduct(tangent, samples[round(0.4 * (len(samples) - 1))][2]))
    distance = min(96, head.x() - samples[-1][1].x()) * (0.24 + 0.36 * straight**4)
    delta = tangent * (distance / 8)
    for i in range(8):
        u = (i + 0.5) / 8
        color = blend(QColor('#f5fffc'), QColor('#9beeff'), u, (60 + 30 * straight) * (1 - u) ** 1.9)
        p.setPen(stroke(color, max(0.3, 1.5 * (1 - u) ** 1.35)))
        p.drawLine(head - delta * i, head - delta * (i + 1))


def stardust(p, samples, phase):
    p.save()
    for start, spread, radius, spark in (
        (0.14, -0.72, 1.05, False),
        (0.22, 0.85, 0.85, False),
        (0.32, -1.15, 1.25, True),
        (0.43, 1.05, 0.90, False),
        (0.55, -1.32, 0.85, False),
        (0.66, 1.42, 1.10, True),
        (0.77, -1.25, 0.75, False),
        (0.86, 1.15, 0.70, False),
    ):
        u = (start + phase) % 0.90
        if u < 0.1:
            continue
        offset = u * (len(samples) - 1)
        i = int(offset)
        f = offset - i
        _, a, _, n = samples[i]
        _, b, _, m = samples[i + 1]
        pos = a + (b - a) * f + (n + (m - n) * f) * (spread * (2.2 + 4.4 * u))
        color = blend(QColor('#f5fffc'), QColor('#9bf8e3'), u, 195 * (1 - u) ** 1.35)
        if spark:
            star(p, pos, radius * 2.1, color)
        else:
            disk(p, pos, radius, color)
    p.restore()


def comet_head(p, end, ink, back):
    glow(p, end - back * 1.2, 12.5, ink, 95)
    coma = QRadialGradient(end, 6.2)
    for f, color, alpha in ((0, 'white', 245), (0.32, '#d8fff3', 210), (0.65, ink, 115), (1, ink, 0)):
        coma.setColorAt(f, tint(color, alpha))
    p.setBrush(coma)
    p.drawEllipse(end, 6.2, 6.2)
    p.fillPath(star_path(6.8, 0.14).translated(end), tint('#f0fffa', 165))
    disk(p, end, 2.05, 'white')


def comet_plot(p, runs, box, ink, t, selected, hovering, latest, scene=None):
    p.save()
    # 缺测轮保留横坐标和悬停区，只连接实际测速点。
    run = [point for section in runs for point in section]
    if run:
        dots = [pt for _, pt in run]
        peak = min(dots, key=lambda pt: pt.y())
        end = dots[-1]
        samples = []
        if len(dots) > 1:
            path, slope = spline(dots)
            trace = QLinearGradient(dots[0].x(), 0, end.x(), 0)
            for stop, alpha in ((0, 62), (0.55, 148), (1, 223)):
                trace.setColorAt(stop, tint(ink, alpha))
            # 使用同一条曲线分层加粗，尾端保持细而透明，弯折处不切角。
            p.strokePath(path, QPen(trace, 0.85, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            trace.setColorAt(0, tint(ink, 0))
            trace.setColorAt(0.55, tint(ink, 48))
            p.strokePath(path, QPen(trace, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            length = 74 + 22 * max(-1, min(1, -slope * 1.4))
            samples = sample_tail_arc(dots, length)
            comet_tail(p, samples, ink)
            if scene and scene.moving and not hovering:
                region = QRectF(samples[-1][1].x(), box.top(), end.x() - samples[-1][1].x(), box.height())
                scene.add(
                    region.adjusted(-12, -11, 12, 11),
                    lambda painter, now: stardust(painter, samples, now * 0.0875),
                )
            else:
                stardust(p, samples, 0)
        if end.x() - peak.x() > 18:
            point = P(peak.x(), max(box.top() - 4, peak.y() - 9))
            glow(p, point, 6.5, '#e6f4ff', 70)
            star(p, point, 3.8, '#f0f7ff')
        comet_head(p, end, ink, samples[0][2] if samples else P())
        if hovering:
            for idx, pt in run:
                if idx == selected:
                    reticle(p, pt, 7 if idx == latest else 5.6, tint(t['fg'], 172))
    p.restore()


# Coordinates and aspect ratios as projected in the supplied J2000 reference.
CASSIOPEIA_5 = ((0, 0.107), (0.307, 0.703), (0.549, 0.323), (0.823, 1), (1, 0))
BIG_DIPPER_7 = (
    (0, 0.860),
    (0.231, 0.430),
    (0.399, 0.503),
    (0.608, 0.537),
    (0.708, 1),
    (1, 0.673),
    (0.971, 0),
)


def rotate_dipper():
    # Rotate in physical coordinates before normalizing. At 10° the two
    # upper stars nearly align, so a taller scale fits the same chart.
    angle = radians(10)
    c, s = cos(angle), sin(angle)
    points = [(3.219 * x * c - y * s, 3.219 * x * s + y * c) for x, y in BIG_DIPPER_7]
    xs, ys = zip(*points)
    left, top = min(xs), min(ys)
    width, height = max(xs) - left, max(ys) - top
    return width / height, tuple(((x - left) / width, (y - top) / height) for x, y in points)


DIPPER_VIEW = rotate_dipper()


def fit_true_aspect(rect, aspect):
    h = min(rect.height(), rect.width() / aspect)
    box = QRectF(0, 0, h * aspect, h)
    box.moveCenter(rect.center())
    return box


def sky_points(box, ticks):
    if ticks == 5:
        aspect, stars = 3.068, CASSIOPEIA_5
    elif ticks == 7:
        aspect, stars = DIPPER_VIEW
    else:
        aspect = 3.2
        stars = tuple((i / max(1, ticks - 1), 0.25 + 0.5 * (i % 2)) for i in range(ticks))
    area = fit_true_aspect(box.adjusted(6, 6, -6, -6), aspect)
    if ticks == 7 and area.width() + 65 <= box.width():
        area.moveLeft(max(area.left(), box.left() + 59))  # preserve space for Ursa Major
    return [P(area.x() + area.width() * x, area.y() + area.height() * y) for x, y in stars]


def lit_chain(points, percent):
    """Return the lit polyline and number of stars reached, excluding the dotted bowl closure."""
    if not points or not percent or percent <= 0:
        return [], 0
    if percent >= 100:
        return points, len(points)
    lengths = [hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(points, points[1:])]
    remaining = sum(lengths) * percent / 100
    path = [points[0]]
    for a, b, d in zip(points, points[1:], lengths):
        if remaining < d - 1e-9:
            reached = len(path)
            if remaining > 1e-9:
                path.append(a + (b - a) * (remaining / d))
            return path, reached
        path.append(b)
        remaining -= d
    return path, len(path)


def constellation_bar(p, box, percent, ticks, band, t):
    p.save()
    points = sky_points(box, ticks)
    color = t['quota_bar'][band]
    p.setFont(font(9))
    p.setPen(QColor(t['muted']))
    caption = {5: 'Cassiopeia', 7: 'Ursa Major'}.get(ticks, '')
    if points and points[0].x() - box.left() > 58:
        p.drawText(box.adjusted(5, 0, 0, -4), Qt.AlignLeft | Qt.AlignBottom, caption)
    if ticks == 7:
        full = percent is not None and percent >= 100
        p.setPen(QPen(tint(color if full else '#6884ac', 155 if full else 85), 1.1, Qt.DashLine))
        p.drawLine(points[3], points[6])
    p.setPen(stroke('#334968', 1.5))
    p.drawPolyline(QPolygonF(points))
    lit, n = lit_chain(points, percent)
    if len(lit) > 1:
        p.setPen(stroke(color, 2.2))
        p.drawPolyline(QPolygonF(lit))
    for i, pt in enumerate(points):
        if i >= n:
            p.setBrush(QColor(t['surface']))
            p.setPen(stroke('#607da2', 1.1))
            p.drawEllipse(pt, 2.2, 2.2)
        elif i in (0, 2, ticks - 1):
            star(p, pt, 4.8, color)
            disk(p, pt, 1.35, t['fg'])
        else:
            p.setPen(stroke(t['fg'], 0.8))
            p.setBrush(QColor(color))
            p.drawEllipse(pt, 2.6, 2.6)
    if lit and percent < 100:
        p.setPen(stroke(color, 1.15))
        p.setBrush(QColor(t['fg']))
        p.drawEllipse(lit[-1], 2.3, 2.3)
        if band == 'severe':
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(lit[-1], 5.2, 5.2)
    p.restore()


@lru_cache(maxsize=20)
def font(size, bold=False):
    f = QFont('Segoe UI')
    f.setPixelSize(size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return f


# 从 sky_catalog.json.gz 的 HYG J2000 星位预投影，按原星图连线逆时针排列。
# 每项为 x、y、视星等。球面中心立体投影后等比缩放，仙王座旋转 24°，西鱼环北朝上。
# 来源及许可见 installer/THIRD-PARTY.md。仅用这 12 颗星，不为倒计时加载整份星表。
DIAL_STARS = {
    5: (
        (0.0257, -23.5000, 3.21),
        (-9.8084, 2.3839, 3.50),
        (-9.5595, 23.5000, 3.39),
        (7.7386, 18.6883, 2.45),
        (9.8084, 0.3097, 3.23),
    ),
    7: (
        (4.2833, -11.5881, 4.27),
        (-9.1995, -8.1943, 4.13),
        (-16.5000, 1.4623, 4.95),
        (-11.6124, 9.2043, 4.49),
        (5.4794, 11.5881, 4.95),
        (16.5000, 2.3903, 3.70),
        (12.8768, -7.0965, 5.05),
    ),
}


@lru_cache(maxsize=2)
def dial_vertices(ticks):
    return tuple(P(x, y) for x, y, _ in DIAL_STARS[ticks])


def compass_star(p, pt, radius, brass, fill='#eef5ff'):
    p.save()
    p.translate(pt)
    p.rotate(45)
    p.fillPath(star_path(radius * 0.58, 0.24), QColor(brass))
    p.rotate(-45)
    p.setPen(stroke(brass, 0.6))
    p.setBrush(QColor(fill))
    p.drawPath(star_path(radius, 0.22))
    p.restore()


def polar_dial(p, box, percent, ticks, text, t, rise=1, *, digits=True):
    p.save()
    p.translate(box.center())
    scale = min(box.width() / 38, box.height() / (56 if ticks == 5 else 38))
    p.scale(scale, scale)
    points = dial_vertices(ticks)
    fractions = remaining_arcs(percent, ticks)
    silver = t['quota_ring'] if t['dark'] else '#135b84'
    faint = tint(silver, 85)
    light = '#f1f8ff' if t['dark'] else t['fg']
    front = None
    # 亮线表示剩余时间。只在当前边上插值，跨过顶点时不会跳到外接圆上。
    for i, fraction in enumerate(fractions):
        a, b = points[i], points[(i + 1) % ticks]
        p.setPen(stroke(faint, 0.75))
        p.drawLine(a, b)
        if fraction <= 0:
            continue
        start = b + (a - b) * fraction
        if front is None:
            front = start
        reveal = min(1, max(0, rise * ticks - i))
        if reveal:
            p.setPen(stroke(silver, 0.95))
            p.drawLine(start, start + (b - start) * reveal)

    # 节点随重置依次点亮，靠近主星时合并星芒，避免叠成两颗。
    for i, point in enumerate(points):
        if front is not None and rise >= 1 and (point - front).manhattanLength() < 3:
            continue
        lit = fractions[i - 1] > 0 and rise * ticks >= i
        # 压缩真实星等的亮度范围，让小尺寸下的暗星仍可辨认。
        brightness = (5.5 - DIAL_STARS[ticks][i][2]) / 3.1
        if lit:
            glow(p, point, 2.4 + brightness, silver, 65 + 95 * brightness)
            star(p, point, 1.6 + 1.35 * brightness, tint(light, 170 + 85 * brightness))
            disk(p, point, 0.68 + 0.34 * brightness, light)
        else:
            disk(p, point, 0.72 + 0.45 * brightness, tint(silver, 115 + 45 * brightness))
    if front is not None and rise >= 1:
        glow(p, front, 4.6, silver, 185)
        star(p, front, 3.35, light)
        disk(p, front, 1.1, '#ffffff' if t['dark'] else light)
    # 仙王座纵向较窄，将读数放进屋身的两行，西鱼环保留单行。
    parts = re.findall(r'\d+[hms]', text) if ticks == 5 else []
    rows = parts if len(parts) == 2 else [text]
    f = font(10 if ticks == 5 else 11, True)
    p.setFont(f)
    p.setPen(QColor(t['fg'] if percent is not None else t['muted']))
    metrics = QFontMetricsF(f)
    for j, part in enumerate(rows):
        p.save()
        if ticks == 5:
            p.translate(-0.5, 4.5 + (j - (len(rows) - 1) / 2) * 10)
        width = 12 if ticks == 5 else 21
        p.scale(min(1, width / max(1, metrics.horizontalAdvance(part))), 1)
        rect = QRectF(-21, -9, 42, 18)
        if digits:
            draw_stat(p, rect, Qt.AlignCenter, part)
        else:
            p.drawText(rect, Qt.AlignCenter, part)
        p.restore()
    p.restore()


def black_hole(p, center, color):
    p.save()
    p.translate(center)
    p.rotate(-26)
    disk(p, P(), 4.3, '#02030a')
    p.setPen(stroke(color, 1.3))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(P(), 4, 4)
    p.drawArc(QRectF(-7, -1.8, 14, 3.6), 155 * 16, 230 * 16)
    p.restore()


def atlas_void(p, track):
    # 空余区只留星点刻度，透出真实背景。
    cy = track.center().y()
    for i in range(1, 20):
        pt = P(track.left() + track.width() * i / 20, cy)
        disk(p, pt, 0.95 if i % 2 == 0 else 0.6, tint(SILVER, 140 if i % 2 == 0 else 88))
    star(p, P(track.right() - 3, cy), 3, tint(SILVER, 178))


def atlas_wash(p, bar, color, alpha):
    wash = QLinearGradient(bar.topLeft(), bar.bottomLeft())
    for pos, intensity in ((0, 0), (0.32, 0.78), (0.5, 1), (0.68, 0.78), (1, 0)):
        wash.setColorAt(pos, tint(color, alpha * intensity))
    p.fillRect(bar, wash)


@lru_cache(maxsize=16)
def atlas_band(width, height, color, index):
    # Bake the engraving at high resolution. The same segment always has the same stars.
    tile = QPixmap(math.ceil(width * 3), math.ceil(height * 3))
    tile.setDevicePixelRatio(3)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        atlas_wash(p, QRectF(0, 0, width, height), color, 235)
        if width > 16:
            rng = Random(1710 + index * 53)
            count = max(2, 1 + round((width - 10) / 15))
            stars = QPolygonF([
                P(5 + (width - 10) * i / (count - 1),
                  height * (0.5 + (1 if (i + index) % 2 else -1) * rng.uniform(0.14, 0.29)))
                for i in range(count)
            ])
            p.setPen(stroke(tint('#e4eefc', 165), 0.85))
            p.drawPolyline(stars)
            for i, pt in enumerate(stars):
                if i % 3 == 0:
                    compass_star(p, pt, 3, '#e4eefc', '#cca76d' if index == i == 0 else '#eef5ff')
                else:
                    p.setPen(stroke('#e4eefc', 0.75))
                    p.setBrush(QColor('#071024'))
                    p.drawEllipse(pt, 1.7, 1.7)
                    disk(p, pt, 0.72, '#e4eefc')
    return tile


def atlas_segment(p, bar, color, index):
    p.save()
    p.setClipRect(bar, Qt.IntersectClip)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawPixmap(bar.topLeft(), atlas_band(bar.width(), bar.height(), color, index))
    p.restore()


def eclipse(p, center, color):
    p.save()
    p.translate(center)
    p.setPen(stroke(color, 0.75))
    for i in range(16):
        line(p, 0, -3.9, 0, -5.22 if i % 2 == 0 else -4.5)
        p.rotate(22.5)
    p.setPen(stroke(color, 1.05))
    p.setBrush(QColor(ATLAS_NIGHT))
    p.drawEllipse(P(), 3.6, 3.6)
    p.restore()


def spectrum_bar(p, box, fraction, t):
    p.save()
    critical = fraction >= 0.95
    accent = t['danger'] if critical else t['warn']
    cy = box.center().y()
    ax = box.left() + max(2, min(box.width() - 2, box.width() * fraction))
    if critical:
        # Keep the last few percent readable when the sight crosses the corona.
        ex = box.right() - 8.5
        if abs(ax - ex) < 9:
            ex = ax + 9 if ax + 15 <= box.right() else ax - 10
        eclipse(p, P(ex, cy), accent)
    p.setPen(stroke(accent, 1.1))
    line(p, ax, box.top() - 1.5, ax, box.bottom() + 1.5)
    p.setPen(stroke('#eef5ff', 1))
    p.setBrush(QColor('#071024'))
    p.drawPolygon(QPolygonF([P(ax, cy - 3.6), P(ax + 3, cy), P(ax, cy + 3.6), P(ax - 3, cy)]))
    disk(p, P(ax, cy), 1.15, accent)
    p.restore()


def binary_star(p, center, state, color, now=None):
    p.save()
    p.translate(center)
    lit = state in ('match', 'likely_match', 'uncertain', 'retry', 'likely_mismatch', 'mismatch')
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke(tint('#9cb7e5', 120 if lit else 66), 1))
    p.rotate(-24)
    p.drawEllipse(P(), 13.4, 5.8)
    ang = (
        now * pi
        if now is not None
        else {'mismatch': pi, 'likely_mismatch': pi, 'retry': 1.24, 'uncertain': 1.24}.get(state, -0.26)
    )
    disk(p, P(13.4 * cos(ang), 5.8 * sin(ang)), 2.45, color if lit or now is not None else '#647894')
    p.rotate(24)
    if lit:
        glow(p, P(), 13, color, 66)
        star(p, P(), 10, color)
        disk(p, P(), 2.1, '#f8fffd')
        if state in ('uncertain', 'retry'):
            p.setPen(QColor(color))
            p.setFont(font(11, True))
            p.drawText(P(8, -5), '?')
        if state == 'mismatch':
            p.rotate(45)
            p.setPen(stroke(color, 1.35))
            for _ in range(4):
                line(p, 6, 0, 10, 0)
                p.rotate(90)
    else:
        p.setPen(stroke(color, 1.25))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(P(), 5.1, 5.1)
    p.restore()


def price_cells(width):
    # 费用读数避开右侧小蚂蚁的点击区域。
    available = width - 103
    split = round(available * 0.43)
    return ((0, split - 2), (split, available - split))


def space_ant(p, box, phase=0):
    # Side view. The helmet and the body move together, the feet swing in opposition.
    p.save()
    p.translate(box.center())
    scale = min(1.0, box.height() / 38.0)
    if scale < 1.0:
        p.scale(scale, scale)
    step = sin(phase * 4 * pi)
    p.translate(-2 * phase, -abs(step) * 1.3)
    outline = '#0a1221'
    suit = QLinearGradient(0, 0, 0, 12)
    suit.setColorAt(0, QColor('#98adc6'))
    suit.setColorAt(0.53, QColor('#556b89'))
    suit.setColorAt(1, QColor('#24354f'))
    p.setBrush(Qt.NoBrush)
    for side in (-1, 1):
        foot = P(2 + side * (7 + 2.6 * step), 16.8 - max(0, step * side) * 2)
        knee = P(2 + side * 4 - 1.5, 12 - step * side)
        p.setPen(stroke(outline, 1.65))
        p.drawPolyline(QPolygonF([P(2, 7), knee, foot]))
        p.setPen(stroke('#6b7d97', 0.5))
        p.drawLine(knee + P(-0.6, 0), foot + P(-0.6, -1))
        p.setPen(stroke(outline, 2.7))
        p.drawLine(foot, foot + P(-2.4, 0))
    p.setPen(stroke(outline, 1.15))
    p.setBrush(suit)
    p.drawEllipse(P(10, 5), 7.7, 5.3)
    p.setBrush(Qt.NoBrush)
    for x in (7, 11):
        stripe = QPainterPath(P(x, 0.4))
        stripe.cubicTo(x + 4, 2, x + 4, 8, x + 1, 9.8)
        p.strokePath(stripe, stroke('#233248', 1.25))
    p.setBrush(suit)
    p.drawEllipse(P(2, 5.1), 4.6, 5.3)
    for x, y, u, v in ((-5, 6, -12, 5 - step), (-1, 10, -5, 11 + step)):
        p.setPen(stroke(outline, 1.5))
        p.drawPolyline(QPolygonF([P(1, 5), P(x, y), P(u, v)]))
        disk(p, P(u, v), 1.35, outline)

    # The face and antennae sit behind the glass and its reflected crescent.
    p.translate(-6, -8)
    glass = QRadialGradient(P(-4, -5), 17)
    for pos, color in ((0, '#6a87a4'), (0.68, '#31465f'), (1, '#122036')):
        glass.setColorAt(pos, QColor(color))
    p.setPen(stroke(outline, 2.3))
    p.setBrush(glass)
    p.drawEllipse(P(), 11, 11)
    p.setPen(stroke(outline, 0.95))
    for x, u, v in ((-4, -7, -4), (0, -1.8, -7)):
        antenna = QPainterPath(P(x, -0.4))
        antenna.quadTo(x + 1, v, u, v)
        p.strokePath(antenna, stroke(outline, 0.95))
        disk(p, P(u, v), 1, outline)
    face = QRadialGradient(P(-4, 0), 10)
    face.setColorAt(0, QColor('#a0b2cb'))
    face.setColorAt(1, QColor('#536580'))
    p.setPen(stroke('#19273f', 0.95))
    p.setBrush(face)
    p.drawEllipse(P(-2, 3.1), 7.3, 5.9)
    for x in (-6.2, 1.5):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(outline))
        p.drawEllipse(P(x, 2.4), 0.93, 1.45)
    smile = QPainterPath(P(-4.8, 4.8))
    smile.quadTo(-2.6, 7.3, -0.25, 4.6)
    p.strokePath(smile, stroke(outline, 1))
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke('#9fbdd0', 1.05))
    p.drawEllipse(P(), 11, 11)
    p.setPen(stroke(tint('#d1e4ed', 185), 1.5))
    p.drawArc(QRectF(-9, -9, 18, 18), 119 * 16, 41 * 16)
    p.setPen(stroke(tint('#a1c4da', 140), 0.85))
    p.drawArc(QRectF(-9, -9, 18, 18), -58 * 16, 43 * 16)
    p.restore()


def icon(p, kind, center, size, ink, now=0):
    p.save()
    p.translate(center)
    p.scale(size / 20, size / 20)
    p.setPen(stroke(ink, 1.45))
    p.setBrush(Qt.NoBrush)
    if kind == 'theme':
        moon = QPainterPath()
        moon.addEllipse(P(), 7.2, 7.2)
        shadow = QPainterPath()
        shadow.addEllipse(P(3.4, -2.8), 6.7, 6.7)
        p.fillPath(moon.subtracted(shadow), QColor(ink))
        star(p, P(5, -4), 2.75, ICE)
    elif kind == 'settings':
        p.drawEllipse(P(), 7.3, 7.3)
        p.rotate(45)
        for _ in range(2):
            p.drawEllipse(P(), 9.2, 3.2)
            p.rotate(90)
        disk(p, P(), 1.65, ink)
    elif kind == 'collapse':
        line(p, -5, -5, 5, 5)
        line(p, -5, 5, 5, -5)
        star(p, P(), 3.6, ICE)
    elif kind == 'satellite':
        p.rotate(-30)
        p.setBrush(QColor('#368bd8'))
        for x in (-9, 4):
            p.drawRect(QRectF(x, -2, 5, 5))
            line(p, x + 2.5, -2, x + 2.5, 3)
        p.setBrush(QColor(SILVER))
        p.drawRoundedRect(QRectF(-2, -4, 4, 9), 1, 1)
        for r in (4, 7):
            p.drawArc(QRectF(1 - r, -2 - r, 2 * r, 2 * r), 32 * 16, 55 * 16)
    elif kind == 'guard':
        p.drawEllipse(P(), 4.8, 4.8)
        p.rotate(-30)
        p.drawEllipse(P(), 9, 2.6)
        for angle in (38, 218):
            p.drawArc(QRectF(-8, -8, 16, 16), angle * 16, 104 * 16)
    elif kind == 'lock':
        reticle(p, P(), 6.1, ink)
        disk(p, P(), 1.9, '#2ed89a')
    elif kind == 'coin':
        p.setBrush(QColor('#203049'))
        p.setPen(stroke('#8095b0', 1.65))
        p.drawEllipse(P(), 8.4, 8.4)
        star(p, P(), 6, '#b1c5db')
    elif kind == 'dish':
        line(p, -5, 8, 0, 1)
        line(p, 5, 8, 0, 1)
        line(p, -6, 8, 6, 8)
        p.rotate(-33 + 14 * sin(now * tau / 1.6))
        p.setBrush(tint(ink, 60))
        p.drawChord(QRectF(-8, -10, 16, 13), 180 * 16, 180 * 16)
        line(p, 0, -4, 0, -9)
        disk(p, P(0, -9), 1.4, ink)
    elif kind == 'waiting':
        for i in range(3):
            amplitude = 0.62 + 0.38 * sin(tau * now - i * 1.7) if now else 1
            star(p, P(-6 + i * 6, 0), 3.4 * amplitude, ink)
    elif kind == 'pulse':
        draw_number(p, QRectF(-7, -10, 14, 20), '~', ink)
    p.restore()


def lock_icon():
    pix = QPixmap(36, 36)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        icon(p, 'lock', P(9, 9), 18, ICE)
    return QIcon(pix)


class Scene(LayerScene):
    motion_key = 'cosmos_motion'
    textures = (glyph, stat_layout, atlas_band)

    def __init__(self):
        super().__init__()
        self.rng = Random()
        self.next_meteor = None
        self.flight = None
        self.meteor_active = None

    def meteor_due(self, now):
        return self.next_meteor is not None and now >= self.next_meteor

    def meteor_gap(self):
        return self.rng.uniform(6, 14) if self.active_motion else self.rng.uniform(20, 45)

    def scenery(self, p, w, h, t, pill, compact, layout):
        self.draw_backdrop(p, w, h, t, pill, compact, None, shell)
        bands = meteor_bands(w, h, layout) if self.enabled and not pill and h >= 80 and not t.get('scene_transparent') else []
        if not bands:
            self.flight = self.next_meteor = self.meteor_active = None
            return

        if self.flight and (self.last >= self.flight.end or self.flight.band not in bands):
            self.flight = None
        # A turn changes the waiting interval, never the trajectory already on screen.
        if self.next_meteor is None or self.meteor_active != self.active_motion:
            self.meteor_active = self.active_motion
            start = self.flight.end if self.flight else self.last
            self.next_meteor = start + self.meteor_gap()
        if self.meteor_due(self.last):
            self.flight = new_meteor(self.rng, self.rng.choice(bands), self.last)
            self.next_meteor = self.flight.end + self.meteor_gap()
        if self.flight:
            self.add(self.flight.band, self.flight.paint, self.flight.end)

    def ant(self, p, box):
        start = getattr(self, 'walk_start', -math.inf)
        if self.enabled and self.last - start < 1.6:
            self.add(
                box.adjusted(-2, -4, 2, 4),
                lambda painter, now: space_ant(painter, box, sin((now - start) * pi / 1.6)),
                start + 1.6,
            )
        else:
            space_ant(p, box)

    def meter(self, p, box, chart, row, count, t, *, digits=True):
        start = self.reset_at.get(row['window_minutes'], -math.inf)

        def paint(painter, now):
            percent = row['remaining_percent']
            fraction = min(1, (now - start) / 0.45)
            polar_dial(
                painter,
                box,
                row['time_left_percent'],
                count,
                row['clock_text'],
                t,
                min(1, (now - start) / 0.4),
                digits=digits,
            )
            constellation_bar(
                painter,
                chart,
                percent * fraction if percent is not None else None,
                count,
                row['alert_level'],
                t,
            )

        if self.enabled and self.last - start < 0.45:
            self.add(box.united(chart).adjusted(-5, -8, 3, 3), paint, start + 0.45)
        else:
            paint(p, self.last)


def meteor_bands(w, h, layout):
    # Stay clear of the rate, cache, turn count, reset clock and chart captions.
    if layout is None:
        return [QRectF(19, 31, w - 38, 10), QRectF(22, 70, w - 44, 13)] if h >= 100 else []
    bands = []
    if layout.speed.height:
        bands.append(QRectF(18, layout.turn_heading.top - 7, w - 36, 10))
        bands.append(QRectF(148, layout.speed.top + 38, w - 170, 12))
    for row in range(int(layout.quotas.height // ROW_HEIGHT)):
        bands.append(QRectF(75, layout.quotas.top + 21 + row * ROW_HEIGHT, w - 98, 32))
    return bands


@dataclass(frozen=True)
class Meteor:
    band: QRectF
    start: float
    duration: float
    origin: P
    control: P
    destination: P
    size: float
    opacity: float
    trail: float

    @property
    def end(self):
        return self.start + self.duration

    def point(self, u):
        return self.origin * (1 - u) ** 2 + self.control * (2 * u * (1 - u)) + self.destination * u**2

    def paint(self, p, now):
        if not self.start < now < self.end:
            return
        u = (now - self.start) / self.duration
        head = self.point(u)
        a = max(0, u - self.trail)
        tail = self.point(a)
        # Restrict the same quadratic to the visible tail, tangent to the head.
        tangent = (self.control - self.origin) * (1 - u) + (self.destination - self.control) * u
        path = QPainterPath(tail)
        path.quadTo(head - tangent * (u - a), head)
        alpha = self.opacity * sin(pi * u) ** 1.5
        p.save()
        p.setClipRect(self.band, Qt.IntersectClip)
        gradient = QLinearGradient(tail, head)
        gradient.setColorAt(0, tint(ICE, 0))
        gradient.setColorAt(0.75, tint(SILVER, alpha * 0.48))
        gradient.setColorAt(1, tint('#c3dbfa', alpha * 0.82))
        p.strokePath(path, QPen(gradient, self.size * 0.85, Qt.SolidLine, Qt.RoundCap))
        glow(p, head, 3.4 * self.size, ICE, alpha * 0.24)
        disk(p, head, self.size, tint('#d9e8ff', alpha))
        p.restore()


def new_meteor(rng, band, now):
    # Draw parameters once per flight, never per paint or per telemetry sample.
    width, height = band.width(), band.height()
    distance = rng.uniform(0.30, 0.64) * width
    left = band.left() + rng.uniform(4, width - distance - 4)
    x1, x2 = left, left + distance
    if rng.random() < 0.65:
        x1, x2 = x2, x1
    start = P(x1, band.top() + height * rng.uniform(0.12, 0.42))
    end = P(x2, band.top() + height * rng.uniform(0.66, 0.88))
    control = P(x1 + (x2 - x1) * rng.uniform(0.38, 0.62), band.top() + height * rng.uniform(0.1, 0.9))
    return Meteor(
        band,
        now,
        rng.uniform(0.75, 1.45),
        start,
        control,
        end,
        rng.uniform(0.67, 1.32),
        rng.uniform(68, 120),
        rng.uniform(0.17, 0.36),
    )
