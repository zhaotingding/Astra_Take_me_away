"""Steam Age artwork, local animations and odometer state for the Qt HUD."""

import math
import re
from random import Random
import time
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF as P, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QImage,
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
)

from skin_scene import LayerScene, tint, trace_surface

LEVEL = '#3ed6af'
IRON = '#151719'
RIM = '#444648'
ROLL_SECONDS = 0.22
LAMP_COLORS = dict(
    match='#21dc80',
    likely_match='#adf3c5',
    uncertain='#ffbb33',
    retry='#ffbb33',
    likely_mismatch='#ff9eac',
    mismatch='#ff4554',
)


@lru_cache(maxsize=24)
def font(size, weight=QFont.Bold, family='Bahnschrift'):
    f = QFont()
    f.setFamilies([family, 'Consolas', 'Segoe UI'])
    f.setPixelSize(round(size))
    f.setWeight(weight)
    return f


def metal(box, horizontal=False):
    g = QLinearGradient(box.topLeft(), box.topRight() if horizontal else box.bottomLeft())
    for stop, color in (
        (0, '#303132'),
        (0.16, '#939495'),
        (0.34, '#d6d4cc'),
        (0.6, '#818384'),
        (0.89, '#474849'),
        (1, '#17191b'),
    ):
        g.setColorAt(stop, QColor(color))
    return g


def enamel(rect):
    # A warm paint film, darkened by oil at the two edges of the drum.
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for stop, color in (
        (0, '#624b34'),
        (0.22, '#aa9474'),
        (0.4, '#eed9a9'),
        (0.56, '#ffe4b4'),
        (0.78, '#ac956c'),
        (1, '#64462b'),
    ):
        g.setColorAt(stop, QColor(color))
    return QPen(QBrush(g), 1)


@lru_cache(maxsize=1)
def worn_glass():
    tile = QPixmap(144, 108)
    tile.setDevicePixelRatio(3)
    tile.fill(Qt.transparent)
    rng = Random(1918)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for _ in range(125):
            x, y = rng.random() * 48, rng.random() * 36
            p.setBrush(tint('#160f09' if rng.random() < 0.84 else '#c2b38c', rng.randrange(18, 65)))
            p.drawEllipse(P(x, y), rng.uniform(0.1, 0.58), rng.uniform(0.12, 0.39))
        for _ in range(3):
            x, y = rng.uniform(0, 48), rng.uniform(0, 36)
            p.setBrush(tint('#853d16', 80))
            p.drawEllipse(P(x, y), 1.6, 0.85)
            p.setBrush(tint('#170f0b', 126))
            p.drawEllipse(P(x + 0.22, y - 0.12), 0.9, 0.56)
        for _ in range(15):
            x, y = rng.random() * 48, rng.random() * 36
            p.setPen(QPen(tint('#180e07', rng.randrange(20, 80)), 0.34))
            p.drawLine(P(x, y), P(x + rng.uniform(2, 11), y + rng.uniform(-1, 1)))
    return QBrush(tile)


def raised_digit(p, rect, text, ink):
    p.setPen(QColor('#0a0604'))
    p.drawText(rect.translated(0.4, 0.92), Qt.AlignCenter, text)
    p.setPen(QColor('#e5d3ae'))
    p.drawText(rect.translated(-0.24, -0.46), Qt.AlignCenter, text)
    p.setPen(ink)
    p.drawText(rect, Qt.AlignCenter, text)
    p.save()
    p.setBrushOrigin(rect.topLeft() + P(11 * ord(text[0]) if text else 0, 0))
    p.setOpacity(0.20)
    p.setPen(QPen(chipped_paint(), 1))
    p.drawText(rect, Qt.AlignCenter, text)
    p.restore()


def draw_drum(p: QPainter, rect: QRectF, curr_d: str, next_d: str | None = None, prog=0.0, direction=1):
    p.save()
    clip = QPainterPath()
    clip.addRect(rect)
    p.setClipPath(clip, Qt.IntersectClip)

    # Cylindrical shading sits beneath the numeral.
    dg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    dg.setColorAt(0.00, QColor('#050607'))
    dg.setColorAt(0.16, QColor('#181a1c'))
    dg.setColorAt(0.46, QColor('#2a2d30'))
    dg.setColorAt(0.54, QColor('#32363a'))
    dg.setColorAt(0.82, QColor('#16181a'))
    dg.setColorAt(1.00, QColor('#040506'))
    p.fillRect(rect, dg)

    # The ratchet teeth travel with the drum, while the glass stays still.
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(168, 162, 148, 130))
    sh_px = round(-direction * prog * rect.height()) % 4
    for ty in range(int(rect.top()) - 4 + sh_px, int(rect.bottom()) + 2, 4):
        p.drawRect(QRectF(rect.right() - 2.2, ty, 2.2, 1.8))

    # Enamel numerals roll beneath the fixed glass.
    num_col = enamel(rect)
    p.setFont(font(min(rect.height() * 0.83, rect.width() * 1.46)))
    h = rect.height()
    if next_d is not None and prog > 0.0:
        dy = -direction * prog * h
        raised_digit(p, rect.translated(-1, dy), curr_d, num_col)
        raised_digit(p, rect.translated(-1, dy + direction * h), next_d, num_col)
        seam_y = (rect.bottom() if direction > 0 else rect.top()) + dy
        p.setPen(QPen(QColor(4, 5, 6, 235), 1.3))
        p.drawLine(P(rect.left(), seam_y), P(rect.right(), seam_y))
    else:
        raised_digit(p, rect.translated(-1, 0), curr_d, num_col)

    # Heavy 3D cylindrical roll-off shadow top & bottom
    sh = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    sh.setColorAt(0.00, QColor(2, 3, 4, 242))
    sh.setColorAt(0.27, QColor(2, 3, 4, 0))
    sh.setColorAt(0.73, QColor(2, 3, 4, 0))
    sh.setColorAt(1.00, QColor(2, 3, 4, 245))
    p.fillRect(rect, sh)
    p.fillRect(QRectF(rect.left(), rect.top() + h * 0.16, rect.width(), 1.4), tint('#eee7dc', 26))
    p.fillRect(rect, grain())
    p.restore()


@lru_cache(maxsize=1)
def aged_lens():
    """One fixed impact pattern for every lamp state, including the unlit bulb."""
    pix = QPixmap(96, 152)
    pix.setDevicePixelRatio(4)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(12, 19)
        rng = Random(1902)
        p.setPen(Qt.NoPen)
        for i in range(84):
            x, y = rng.uniform(-7, 7), rng.uniform(-10, 8)
            if abs(x) < 4 and y > -7:
                continue
            p.setBrush(tint('#dfc8a6', rng.randrange(30, 123)))
            p.drawEllipse(P(x, y), 0.32, 0.28)
        # Dark core and displaced glints where the glass has split.
        for points in (
            [(4.7, -7.3), (2.8, -8.9), (-0.2, -9.5), (-1.8, -11.5)],
            [(4.7, -7.3), (3.7, -5.4), (4.6, -3.6), (3.4, -1.1)],
            [(4.7, -7.3), (6.1, -6.2), (7.4, -6.6)],
            [(4.7, -7.3), (5.1, -9.3), (4.4, -11.3)],
            [(2.8, -8.9), (1.9, -6.9)],
            [(4.6, -3.6), (6.8, -2.3), (7.4, 0.5)],
            [(-7.5, 4.6), (-5, 5.2), (-4, 6.8), (-1, 7.8)],
        ):
            shard = QPolygonF([P(x, y) for x, y in points])
            p.setPen(QPen(tint('#0d0f10', 212), 0.78))
            p.drawPolyline(shard)
            p.setPen(QPen(tint('#ede7d5', 180), 0.4))
            p.drawPolyline(shard.translated(0.25, -0.29))
        p.setPen(QPen(tint('#ebdfc1', 170), 0.47))
        p.setBrush(tint('#150e0b', 195))
        p.drawPolygon(QPolygonF([P(3.7, -7.8), P(4.9, -8.5), P(5.8, -7), P(4.5, -6.4)]))
        for index, box in enumerate(
            (
                QRectF(-11, -10, 3.5, 20),
                QRectF(7.5, -10, 3.5, 19),
                QRectF(-6, -15, 12, 3.3),
                QRectF(-10, 8, 20, 4),
                QRectF(-6.5, 12, 13, 5),
                QRectF(-9.5, -1, 19, 1.6),
            )
        ):
            weather(p, box, index)
        p.setPen(QPen(tint('#301c10', 185), 0.55))
        for y in (12.7, 14.2, 15.7):
            p.drawLine(P(-6, y), P(6, y + 0.5))
        p.setBrush(QColor('#302015'))
        p.drawPolygon(QPolygonF([P(-10, 9), P(-7, 11), P(-6, 10), P(-4, 12), P(-10, 12)]))
    return pix


@lru_cache(maxsize=1)
def tungsten():
    """Wire wound around the curved axis of a hairpin supported by two leads."""
    wire = QPainterPath()
    back = QPainterPath()
    front = QPainterPath()
    for i in range(241):
        u = i / 240
        angle = math.pi * u
        phase = math.tau * 19 * u
        x = -3.65 * math.cos(angle)
        y = 3.65 - 10.3 * math.sin(angle)
        dx = 3.65 * math.sin(angle)
        dy = -10.3 * math.cos(angle)
        norm = math.hypot(dx, dy)
        point = P(
            x + 0.55 * math.sin(phase) * dy / norm + 0.17 * math.cos(phase),
            y - 0.55 * math.sin(phase) * dx / norm + 0.19 * math.cos(phase),
        )
        if i:
            prev=wire.currentPosition()
            wire.lineTo(point)
            dest = front if math.cos(phase) > 0 else back
            dest.moveTo(prev)
            dest.lineTo(point)
        else:
            wire.moveTo(point)
    return wire, back, front


def filament(p, col, lit, intensity):
    # The cool lead-in wires meet the coil below its incandescent arc.
    p.setBrush(Qt.NoBrush)
    for side in (-1, 1):
        lead = QPainterPath(P(side * 1.3, 8.4))
        lead.lineTo(side * 1.4, 6.9)
        lead.lineTo(side * 3.7, 5.2)
        lead.lineTo(side * 3.65, 3.3)
        p.strokePath(lead, QPen(QColor('#111212'), 1.25))
        p.strokePath(lead.translated(-0.16, 0), QPen(QColor('#a2947f'), 0.52))
        p.setPen(QPen(QColor('#765838'), 0.62))
        p.drawEllipse(P(side * 3.65, 3.6), 0.6, 0.48)
    wire, back, front = tungsten()
    if not lit:
        p.strokePath(back, QPen(QColor('#635c53'), 0.43))
        p.strokePath(front, QPen(QColor('#998672'), 0.35))
        return
    # Thin incandescent wire with cooler ends. Keep the winding visible at high DPI.
    for width, alpha in ((5.6, 18), (3.4, 36), (1.8, 88), (0.96, 185)):
        p.strokePath(wire, QPen(tint(col, alpha * intensity), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    heat = QLinearGradient(0, -7, 0, 4)
    heat.setColorAt(0, tint('#fff4cc', 236 * intensity))
    heat.setColorAt(0.32, tint('#fff2c6', 245 * intensity))
    heat.setColorAt(0.7, tint(QColor(col).lighter(150), 204 * intensity))
    heat.setColorAt(1, tint('#bf6431', 145 * intensity))
    p.strokePath(back, QPen(heat, 0.32, Qt.SolidLine, Qt.RoundCap))
    p.strokePath(front, QPen(heat, 0.62, Qt.SolidLine, Qt.RoundCap))


def lamp(p, center, state, ink, now=None):
    cx, cy, size = center.x(), center.y(), 36
    if now is not None:
        state, ink = 'testing', LAMP_COLORS['uncertain']
    col = QColor(ink)
    intensity = 1 if now is None else 0.72 + 0.27 * math.sin(now * math.tau / 1.3)
    s = size / 38.0
    idle = state == 'idle'

    # The filament sits behind a smoke-stained window.
    p.save()
    p.translate(cx, cy)
    p.scale(s, s)
    glass = QPainterPath()
    glass.moveTo(-7.5, 8.8)
    glass.lineTo(-7.5, -6.8)
    glass.cubicTo(-7.5, -13.8, 7.5, -13.8, 7.5, -6.8)
    glass.lineTo(7.5, 8.8)
    glass.closeSubpath()

    cage = QPainterPath()
    cage.moveTo(-9.4, 9)
    cage.lineTo(-9.4, -6.5)
    cage.cubicTo(-9.4, -17.6, 9.4, -17.6, 9.4, -6.5)
    cage.lineTo(9.4, 9)
    cage.closeSubpath()
    p.fillPath(cage, QColor(IRON))
    p.strokePath(cage, QPen(tint('#070808', 150), 6))
    p.strokePath(cage, QPen(QColor('#dedbce'), 3.1))

    gg = QLinearGradient(-7.5, 0, 7.5, 0)
    gg.setColorAt(0.00, QColor(10, 12, 13, 245))
    gg.setColorAt(0.22, QColor(28, 33, 35, 235))
    gg.setColorAt(0.55, QColor(16, 20, 22, 240))
    gg.setColorAt(0.85, QColor(36, 42, 44, 235))
    gg.setColorAt(1.00, QColor(8, 10, 12, 248))
    p.setBrush(gg)
    p.setPen(QPen(QColor(55, 60, 64, 220), 1.1))
    p.drawPath(glass)

    # Internal glass pinch-stem, mica support disc & lead-in nickel wires
    p.setBrush(QColor(46, 50, 52, 220))
    p.setPen(QPen(QColor(85, 90, 94, 180), 0.7))
    p.drawRect(QRectF(-2.2, 3.2, 4.4, 5.4))
    p.drawEllipse(P(0, -7.2), 4.6, 1.1)  # top mica spacer disc!
    p.setPen(QPen(QColor(115, 120, 124, 180), 0.8))
    p.drawLine(P(0, 3.2), P(0, -8.2))

    if not idle:
        halo = QRadialGradient(P(0, -3), 9.8)
        halo.setColorAt(0, tint(col, 95 * intensity))
        halo.setColorAt(0.7, tint(col, 40 * intensity))
        halo.setColorAt(1, tint(col, 0))
        p.fillPath(glass, halo)
    filament(p, col, not idle, intensity)

    # Thick borosilicate glass wall specular reflection streaks
    p.setPen(QPen(QColor(235, 240, 242, 145), 1.35, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(P(-5.1, -6.2), P(-5.1, 5.8))
    p.setPen(QPen(QColor(210, 220, 225, 70), 0.8, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(P(5.3, -5.5), P(5.3, 5.5))

    p.strokePath(cage, QPen(QColor('#44474a'), 1.8))
    if not idle:
        g = QRadialGradient(0, -2, 17)
        g.setColorAt(0, tint(ink, round(68 * intensity)))
        g.setColorAt(1, tint(ink, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(P(0, -2), 17, 17)
    for rect in (
        QRectF(-9.5, -1, 19, 1.6),
        QRectF(-10, 8, 20, 4),
        QRectF(-6.5, 12, 13, 5),
        QRectF(-3, -17, 6, 2.5),
    ):
        p.fillRect(rect, metal(rect))
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawPixmap(P(-12, -19), aged_lens())
    if state in ('uncertain', 'retry', 'mismatch'):
        p.setFont(font(12))
        p.setPen(QColor('#83100a' if state == 'mismatch' else '#683602'))
        p.drawText(QRectF(10, -18, 10, 14), Qt.AlignCenter, '!' if state == 'mismatch' else '?')
    p.restore()


@lru_cache(maxsize=1)
def chipped_paint():
    tile = QPixmap(str(Path(__file__).with_name('steam-chips.png')))
    tile.setDevicePixelRatio(3)
    return QBrush(tile)


@lru_cache(maxsize=96)
def stamped_label(text, face, rgb, w, h, flags, scale):
    """Raised steel lettering with an upper rim and a short cast shadow."""
    mask = QPixmap(math.ceil(w * scale), math.ceil(h * scale))
    mask.setDevicePixelRatio(scale)
    mask.fill(Qt.transparent)
    rect = QRectF(0, 0, w, h)
    with QPainter(mask) as p:
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(face)
        p.setPen(Qt.white)
        # Preserve the fixed column widths when a bold label needs a little extra room.
        width = max(w, QFontMetricsF(face).horizontalAdvance(text) + 1)
        p.scale(w / width, 1)
        p.drawText(QRectF(0, 0, width, h), flags, text)

    def wall(offset, subtract, color):
        result = QPixmap(mask.size())
        result.setDevicePixelRatio(scale)
        result.fill(Qt.transparent)
        with QPainter(result) as q:
            q.drawPixmap(offset, mask)
            if subtract is not None:
                q.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                q.drawPixmap(subtract, mask)
            q.setCompositionMode(QPainter.CompositionMode_SourceIn)
            q.fillRect(rect, color)
        return result

    bevel = 0.52 if face.pixelSize() >= 13 else 0.2
    d = P(bevel * 0.7, bevel)
    c = QColor.fromRgba(rgb)
    metal_ink = c.darker(117 if c.saturation() > 98 else 142)
    result = wall(d, P(), QColor(14, 9, 6, 184))
    with QPainter(result) as p:
        p.drawPixmap(P(), wall(-d, P(), QColor(255, 251, 224, 200)))
        p.drawPixmap(P(), wall(P(), None, tint(metal_ink, 241)))
        p.drawPixmap(P(), wall(P(), -d, QColor(3, 4, 5, 153)))
        # Wear only the relief itself. The background steel and the label bounds stay intact.
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        p.setBrushOrigin(P(w, h))
        p.setOpacity(0.08)
        p.fillRect(rect, chipped_paint())
    return result


class StampedPainter(QPainter):
    def setFont(self, face):
        if face.weight() < QFont.Bold:
            face = QFont(face)
            face.setWeight(QFont.Bold)
        super().setFont(face)

    def drawText(self, *args):
        if len(args) == 3 and isinstance(args[0], QRectF):
            rect, flags, text = args
            color = self.pen().color()
            if self.font().pixelSize() >= 13 and not rect.isEmpty() and color.lightness() < 130 and rect.height() <= 58 and rect.width() <= 330:
                scale = self.deviceTransform().m11()
                pix = stamped_label(
                    text,
                    self.font(),
                    color.rgba(),
                    rect.width(),
                    rect.height(),
                    flags,
                    max(2, round(scale * 2) / 2),
                )
                self.save()
                self.setRenderHint(QPainter.SmoothPixmapTransform)
                self.drawPixmap(rect.topLeft(), pix)
                self.restore()
                return
        return super().drawText(*args)


@lru_cache(maxsize=3)
def steel_texture(name='steam-steel.jpg'):
    return QImage(str(Path(__file__).with_name(name)))


@lru_cache(maxsize=1)
def grain():
    image = QImage(str(Path(__file__).with_name('steam-grain.png')))
    image.setDevicePixelRatio(1.65)
    return QBrush(image)


@lru_cache(maxsize=1)
def oxidation():
    # 八种固定锈斑按原始种子 0–7 横排，每格 96 个物理像素。
    return QPixmap(str(Path(__file__).with_name('steam-rust.png')))


def weather(p, box, seed):
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setOpacity(0.22)
    p.drawPixmap(box, oxidation(), QRectF(seed * 96, 0, 96, 96))
    p.restore()


@lru_cache(maxsize=28)
def gear_path(radius, teeth):
    g = QPainterPath()
    for i in range(teeth):
        for phase, ratio in ((0, 0.78), (0.18, 0.99), (0.52, 0.99), (0.68, 0.78)):
            if teeth == 9:
                if i == 5:
                    ratio *= 0.70
                if i == 1 and phase == 0.52:
                    ratio *= 0.69
            a = math.tau * (i + phase) / teeth
            xy = P(math.cos(a) * radius * ratio, math.sin(a) * radius * ratio)
            if not i and not phase:
                g.moveTo(xy)
            else:
                g.lineTo(xy)
    g.closeSubpath()
    if radius > 10:
        for i in range(5):
            window = QPainterPath()
            r = 0.65 * radius
            window.arcMoveTo(QRectF(-r, -r, 2 * r, 2 * r), i * 72 + 6)
            window.arcTo(QRectF(-r, -r, 2 * r, 2 * r), i * 72 + 6, 57)
            r = 0.32 * radius
            window.arcTo(QRectF(-r, -r, 2 * r, 2 * r), i * 72 + 63, -57)
            window.closeSubpath()
            g.addPath(window)
    g.addEllipse(P(), radius * 0.18, radius * 0.18)
    return g


@lru_cache(maxsize=24)
def gear_raster(radius, teeth, ink):
    side = math.ceil(radius + 2)
    pix = QPixmap(side * 6, side * 6)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(side, side)
        path = gear_path(radius, teeth)
        p.strokePath(path, QPen(QColor('#151516'), 1.55))
        p.fillPath(path, QColor(ink) if ink else metal(path.boundingRect()))
        p.fillPath(path, grain())
        p.strokePath(path, QPen(tint('#eee6d2', 155), 0.5))
        if not ink:
            p.setClipPath(path, Qt.IntersectClip)
            weather(p, path.boundingRect(), 2)
    return pix


def gear(p, center, radius, teeth, angle=0, ink=None):
    p.save()
    p.translate(center)
    p.rotate(angle)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    side = math.ceil(radius + 2)
    p.drawPixmap(P(-side, -side), gear_raster(radius, teeth, QColor(ink).name() if ink else None))
    p.restore()


def waiting(p, box, now):
    """Keep the rate wheels in motion. No decimal or unit until an actual sample arrives."""
    if box.width() < 24:
        return
    # Space the phases by a third of a digit so the drums never form a settled reading.
    slots, _ = drum_boxes(box, '00.0')
    for index, key in enumerate((1, 0, -1)):
        rect = slots[key]
        inset(p, rect, 1.5)
        if now is None:
            draw_drum(p, rect, '–')
        else:
            pos = now * 3.6 + index * (3 + 1 / 3)
            digit = int(pos)
            draw_drum(p, rect, str(digit % 10), str((digit + 1) % 10), pos - digit)
        p.fillRect(rect, worn_glass())


def bolt(p, x, y, r=2.1):
    p.save()
    g = QRadialGradient(x - r * 0.35, y - r * 0.43, r * 1.35)
    for stop, color in ((0, '#e1ded2'), (0.5, '#727373'), (1, '#24272a')):
        g.setColorAt(stop, QColor(color))
    p.setBrush(g)
    p.setPen(QPen(QColor('#262525'), 0.7))
    p.drawEllipse(P(x, y), r, r)
    if r < 5:
        p.setBrush(tint('#5c3014', 145))
        p.setPen(Qt.NoPen)
        p.drawEllipse(P(x - 0.4 * r, y + 0.38 * r), r * 0.43, r * 0.37)
        p.setPen(QPen(tint('#160e07', 219), 0.8))
    p.drawLine(P(x - r * 0.5, y + r * 0.5), P(x + r * 0.5, y - r * 0.5))
    p.restore()


@lru_cache(maxsize=8)
def steel_blank(w, h, bolts):
    pix = QPixmap(math.ceil(w * 2 + 10), math.ceil(h * 2 + 10))
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        draw_plate(p, QRectF(2, 2, w, h), None, None, bolts)
    return pix


def plate(p, box, t, fill, edge=None, bolts=True):
    if box.height() > 108 or edge or (fill and fill.alpha() < 128):
        draw_plate(p, box, fill, edge, bolts)
    else:
        p.drawPixmap(box.topLeft() - P(2, 2), steel_blank(box.width(), box.height(), bolts))


def draw_plate(p, box, fill, edge, bolts):
    p.save()
    p.fillRect(box.translated(0.8, 1.3), tint(IRON, 162))
    brushed_steel(p, box, 'steam-plates.jpg', QRectF(34, 281, 604, 132))
    if fill and fill.alpha() < 128:
        p.fillRect(box, fill)
    p.setPen(QPen(edge or QColor(RIM), 1))
    p.setBrush(Qt.NoBrush)
    p.drawRect(box)
    p.setPen(QPen(tint('#fff9ea', 150), 0.8))
    p.drawRect(box.adjusted(1, 1, -1, -1))
    if bolts:
        for x in (box.left() + 4, box.right() - 4):
            for y in (box.top() + 4, box.bottom() - 4):
                bolt(p, x, y, 1.6)
    p.restore()


def chip(p, box, t, color, badge):
    p.save()
    p.setPen(QPen(QColor(IRON if badge else color), 1.3))
    p.setBrush(QColor(color) if badge else QColor(t['surface'] if t['dark'] else '#c6c5bc'))
    p.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
    if not badge and not t.get('scene_transparent'):
        p.fillRect(box.adjusted(1, 1, -1, -1), grain())
    p.restore()


def scuff(p, x, y, dx, dy, depth):
    # Dark incision, exposed steel lip and a taper at the free end.
    mid = P(x + dx * 0.38, y + dy * 0.38 + 0.6)
    mark = QPainterPath(P(x, y))
    mark.lineTo(mid)
    mark.lineTo(P(x + dx, y + dy))
    shadow = QLinearGradient(x, y, x + dx, y + dy)
    shadow.setColorAt(0, tint('#26150b', depth))
    shadow.setColorAt(0.53, tint('#331d10', depth * 0.72))
    shadow.setColorAt(1, tint('#251b15', 10))
    p.strokePath(mark.translated(0.35, 0.72), QPen(tint('#ffffee', depth), 0.74))
    p.strokePath(mark, QPen(shadow, 0.85))


def brass(box):
    g = QLinearGradient(box.topLeft(), box.bottomRight())
    for stop, color in ((0, '#56391f'), (.26, '#bd9355'), (.42, '#f5db9c'),
                        (.58, '#8d6336'), (.83, '#c8a165'), (1, '#513620')):
        g.setColorAt(stop, QColor(color))
    return g


@lru_cache(maxsize=1)
def patina():
    # 细拉丝和浅氧化斑按固定种子平铺，避免边框堆积暗锈，也不随数据刷新而闪动。
    tile = QPixmap(408, 360)
    tile.setDevicePixelRatio(2)
    tile.fill(Qt.transparent)
    rng = Random(1921)
    with QPainter(tile) as q:
        q.setRenderHint(QPainter.Antialiasing)
        for _ in range(580):
            x, y = rng.uniform(-8, 204), rng.uniform(0, 180)
            ink = rng.choice(('#5b4631', '#fffbea'))
            q.setPen(QPen(tint(ink, rng.randint(10, 42)), .42))
            q.drawLine(P(x, y), P(x + rng.uniform(4, 40), y + .28))
        q.setPen(Qt.NoPen)
        for _ in range(28):
            x, y = rng.uniform(4, 200), rng.uniform(4, 176)
            for _ in range(12):
                q.setBrush(tint('#85411e', rng.randint(22, 80)))
                q.drawEllipse(P(rng.gauss(x, 1.2), rng.gauss(y, .86)), rng.uniform(.2, .9), rng.uniform(.2, .66))
    return QBrush(tile)


def brushed_steel(p, box, name, source):
    p.save()
    g = QLinearGradient(box.topLeft(), box.bottomRight())
    for pos, color in ((0, '#998e79'), (.22, '#d5cbb2'), (.43, '#aba699'),
                       (.72, '#c9bfa7'), (1, '#898275')):
        g.setColorAt(pos, QColor(color))
    p.fillRect(box, g)
    p.setOpacity(.21)
    p.drawImage(box, steel_texture(name), source)
    p.setOpacity(1)
    p.fillRect(box, patina())
    p.restore()


def shell(p, w, h, t, pill, compact, stops):
    p.save()
    outer = QRectF(1, 1, w - 2, h - 2)
    mask = QPainterPath()
    mask.addRoundedRect(outer, 4, 4)
    p.setClipPath(mask, Qt.IntersectClip)
    brushed_steel(p, outer, 'steam-steel.jpg', QRectF(70, 95, 548, 990))
    if not pill:
        rim = outer.adjusted(3, 3, -3, -3)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor('#39332a'), 5.4))
        p.drawRoundedRect(rim, 3, 3)
        p.setPen(QPen(QBrush(brass(rim)), 1.2))
        p.drawRoundedRect(rim, 3, 3)
        p.setPen(QPen(tint('#463421',170),.6))
        p.drawRoundedRect(rim.adjusted(4,4,-4,-4),2,2)
        for x in (8, w - 8):
            for y in (8, h - 8):
                bolt(p, x, y, 2.65)
    p.strokePath(mask, QPen(QColor('#464441'), 2))
    p.strokePath(mask, QPen(tint('#faf6e9', 130), 0.65))
    p.restore()


def bakelite(rect):
    # 边缘保留胶木在抛光后形成的窄亮线，中心压暗。
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for pos, ink in (
        (0, '#171411'),
        (0.045, '#75604c'),
        (0.10, '#362b24'),
        (0.60, '#241d1a'),
        (0.94, '#433428'),
        (1, '#130f0c'),
    ):
        g.setColorAt(pos, QColor(ink))
    return g


def knurl(p, radius, count):
    # 在静态底图上刻出滚花，避免动画帧重复绘制整圈。
    p.save()
    for i in range(count):
        p.setPen(QPen(tint('#392415', 185), 0.52))
        p.drawLine(P(0, -radius), P(0.28, 1.9 - radius))
        p.setPen(QPen(tint('#f6dfa6', 150), 0.38))
        p.drawLine(P(0.66, -radius), P(0.94, 1.9 - radius))
        p.rotate(360 / count)
    p.restore()


def telegraph(p, rect, code, fast):
    # 保留状态文字，操纵杆的槽位只跟随已知状态，不从 tok/s 猜测订阅档位。
    angle = {
        'error': -66,
        'timeout': -66,
        'warning': -66,
        'waiting': -34,
        'loading': -34,
        'tool': 66,
        'running': 48 if fast else 25,
    }.get(code, 0)
    p.save()
    p.setPen(QPen(QColor('#352419'), 1))
    p.setBrush(brass(rect))
    p.drawRoundedRect(rect, 3, 3)
    p.setBrush(bakelite(rect))
    p.drawRoundedRect(rect.adjusted(1.6, 1.6, -1.6, -1.6), 2, 2)
    p.translate(rect.left() + 16, rect.bottom() - 4)
    p.setBrush(Qt.NoBrush)
    for a, c in (
        (-67, '#c45a47'),
        (-33, '#c19c61'),
        (0, '#e4daba'),
        (25, '#729b81'),
        (48, '#79af92'),
        (67, '#ba9250'),
    ):
        p.setPen(QPen(QColor(c), 2.6))
        p.drawLine(dial_vector(a) * 8.5, dial_vector(a) * 11)
    axis = dial_vector(angle)
    p.setPen(QPen(QColor('#f0cf87'), 1.6))
    p.drawLine(P(), axis * 10)
    p.setBrush(QColor('#9e3822'))
    p.setPen(QPen(QColor('#ffe0a7'), 0.8))
    p.drawEllipse(axis * 10, 2, 2)
    bolt(p, 0, 0, 1.95)
    p.restore()


@lru_cache(maxsize=1)
def disc_case():
    tile = QPixmap(162, 132)
    tile.setDevicePixelRatio(3)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(1, 1, 52, 42)
        p.setPen(QPen(QColor('#423021'), 1))
        p.setBrush(bakelite(box))
        p.drawRoundedRect(box, 5, 5)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(brass(box)), 0.75))
        p.drawRoundedRect(box.adjusted(2, 2, -2, -2), 3, 3)
        p.setPen(QColor('#e9cea1'))
        p.setFont(font(8, QFont.Bold, 'Georgia'))
        p.drawText(QRectF(0, 3, 54, 11), Qt.AlignCenter, 'U.S.D.')
        for x in (7, 47):
            bolt(p, x, 8, 1.65)
        p.setPen(QPen(QColor('#9a8157'), 0.65))
        p.setBrush(QColor('#100f0d'))
        p.drawRoundedRect(QRectF(5, 14, 44, 17), 2, 2)
        p.fillRect(QRectF(25, 15, 4, 14), metal(box, True))
        p.setPen(QPen(QColor('#d1b07b'), 0.8))
        for i in range(11):
            x = 10 + i * 3.4
            p.drawLine(P(x, 34), P(x, 38 if i % 5 == 0 else 36))
    return tile


def meter_disc(p, origin, angle):
    # 从斜上方看铝盘。刻线和朱红标记沿椭圆运动，背面的侧壁被盘面遮住。
    p.save()
    p.translate(origin + P(27, 21))
    p.setBrush(metal(QRectF(-20, -4, 40, 12)))
    p.setPen(QPen(QColor('#080704'), 0.6))
    p.drawEllipse(QRectF(-20, -1, 40, 8))
    p.setPen(Qt.NoPen)
    p.drawRect(QRectF(-20, 0, 40, 3))
    p.setBrush(metal(QRectF(-20, -5, 40, 10)))
    p.drawEllipse(P(), 20, 4)
    for i in range(24):
        a = math.radians(angle + i * 15)
        x, y = math.sin(a), math.cos(a)
        marker = i == 0
        p.setPen(QPen(QColor('#a52213' if marker else '#514537'), 2.6 if marker else 0.55))
        p.drawLine(P(x * (6 if marker else 16), y * (1.2 if marker else 3.2)), P(x * 20, y * 4))
        if marker and y > 0:
            p.drawLine(P(x * 20, y * 4), P(x * 20, y * 4 + 2.9))
    bolt(p, 0, 0, 2.25)
    p.restore()


def clockwork_ant(p, center):
    p.save()
    p.translate(center)
    p.setPen(QPen(QColor('#352b20'), 1.15, Qt.SolidLine, Qt.RoundCap))
    for side in (-1, 1):
        for x in (-4, 0, 4):
            p.drawPolyline(QPolygonF([P(x*.55, 1), P(x*1.45, side*5), P(x*2+1, side*8)]))
        p.drawPolyline(QPolygonF([P(6, 0), P(10, side*5), P(14, side*4)]))
    for x, r in ((-7, 4.6), (0, 3), (6, 3.6)):
        body = QRectF(x-r, -r*.82, 2*r, 1.64*r)
        p.setBrush(brass(body))
        p.drawEllipse(body)
    bolt(p, 0, 0, 1.8)
    p.restore()


def inset(p, rect, radius=2):
    p.save()
    p.setPen(QPen(tint('#fff7df', 200), 1.5))
    p.setBrush(metal(rect))
    p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), radius + 1, radius + 1)
    p.setPen(QPen(QColor('#343231'), 1.1))
    p.setBrush(QColor('#111315'))
    p.drawRoundedRect(rect, radius, radius)
    p.fillRect(rect, grain())
    p.restore()


@lru_cache(maxsize=48)
def bubble_strip(height, frame):
    # The moving texture is only 120 logical pixels wide. Repeat it within the liquid mask.
    img = QPixmap(240, height * 2)
    img.setDevicePixelRatio(2)
    img.fill(Qt.transparent)
    rng = Random(1908 + height)
    with QPainter(img) as p:
        p.setRenderHint(QPainter.Antialiasing)
        for i in range(24 if height > 10 else 18):
            origin = rng.uniform(1, 119)
            u = (rng.random() + frame / 24 * (1 + i % 3)) % 1
            x = origin + math.sin(u * math.tau + i) * 1.35
            radius = rng.uniform(0.55, 1.85 if height > 10 else 1.25) * (0.5 + u)
            y = height - 1 - (height - 2) * u
            p.setOpacity(min(1, u * 6, (1 - u) * 7))
            p.setBrush(tint('#00180e', 52))
            p.setPen(QPen(tint('#fbf6cf', 145), 0.62))
            if u > 0.83:
                p.drawArc(QRectF(x - radius, y - radius * 0.5, 2 * radius, radius), 10 * 16, 160 * 16)
            else:
                p.drawEllipse(P(x, y), radius, radius)
                p.setPen(Qt.NoPen)
                p.setBrush(tint('white', 198))
                p.drawEllipse(P(x - 0.32 * radius, y - 0.41 * radius), 0.44, 0.4)
    return img


def boil(p, rect, now):
    if rect.width() < 2:
        return
    p.save()
    p.setClipRect(rect, Qt.IntersectClip)
    p.setOpacity(0.50 if now is None else 0.71)
    tile = bubble_strip(round(rect.height()), int((now or 0) * 13) % 24)
    p.drawTiledPixmap(rect, tile, P(0, 0))
    p.restore()


@dataclass(frozen=True)
class DrumSlot:
    previous: str
    target: str
    start: float
    direction: int

    def progress(self, now):
        u = min(1, max(0, (now - self.start) / ROLL_SECONDS)) - 1
        return 1 + 1.85 * u**3 + 0.85 * u**2


def drum_boxes(box, text):
    # Align the units/tenths to the same screw. Only the integer slots narrow at 100+.
    digits, _, fraction = text.partition('.')
    unit = (box.width() - 9) / 3
    step = min(unit, (box.width() - 9 - unit) / len(digits))
    anchor = box.right() - unit - 9
    slots = {
        i: QRectF(anchor - (i + 1) * step + 2, box.y(), step - 4, box.height()) for i in range(len(digits))
    }
    if fraction:
        slots[-1] = QRectF(anchor + 11, box.y(), unit - 4, box.height())
    return slots, anchor + 4.5


class DrumRollState:
    def __init__(self):
        self.text = ''
        self.slots = {}

    def sync(self, text, now, enabled):
        if not enabled:
            self.slots.clear()
        if text == self.text:
            return
        old = self.text
        self.text = text
        pending = self.slots
        self.slots = {}
        if not enabled or not old:
            return
        direction = 1 if float(text) > float(old) else -1
        prev = old.replace('.', '')
        for i, ch in enumerate(reversed(text.replace('.', ''))):
            before = prev[-i - 1] if i < len(prev) else ''
            if before != ch:
                self.slots[i - 1] = DrumSlot(before, ch, now, direction)
            elif i - 1 in pending and now < pending[i - 1].start + ROLL_SECONDS:
                self.slots[i - 1] = pending[i - 1]


@lru_cache(maxsize=120)
def glyph_strip(ch, width, height):
    # Shared by the counters and the two quota clocks. Use 3x sampling on the tiny dials.
    pix = QPixmap(round(width * 3), round(height * 3))
    pix.setDevicePixelRatio(3)
    pix.fill(QColor('#101112'))
    with QPainter(pix) as painter:
        bounds = QRectF(0, 0, width, height)
        g = QLinearGradient(bounds.topLeft(), bounds.bottomLeft())
        for k, c in ((0, '#040404'), (0.18, '#161719'), (0.49, '#353738'), (0.8, '#151618'), (1, '#050506')):
            g.setColorAt(k, QColor(c))
        painter.fillRect(bounds, g)
        painter.fillRect(bounds, grain())
        painter.fillRect(QRectF(0.1, height * 0.18, width, 0.55), tint('white', 45))
        painter.setPen(QColor('#dfc898'))
        f = font(height * (0.80 if ch.isdigit() else 0.69))
        painter.setFont(f)
        painter.translate(bounds.center())
        painter.scale(min(1, (width - 0.1) / max(1, QFontMetricsF(f).horizontalAdvance(ch))), 1)
        if ch.isdigit():
            painter.setPen(enamel(QRectF(-18, -height / 2, 36, height)))
        raised_digit(painter, QRectF(-18, -height / 2, 36, height), ch, painter.pen())
        painter.resetTransform()
        if height == 21 and ch.isdigit():
            painter.setFont(font(11))
            painter.setPen(tint('#e7d5aa',135))
            for direction in (-1,1):
                painter.drawText(bounds.translated(0, direction*14), Qt.AlignCenter, str((int(ch)+direction)%10))
            painter.fillRect(QRectF(0,0,.8,height),tint('#000000',185))
    return pix


def readout_slots(text):
    # Match digits by unit and place rather than string index when a minute rolls over.
    parts = re.findall(r'(\d+(?:\.\d+)?)(ms|[dhms%轮]?)', text)
    for value, unit in parts:
        whole, dot, frac = value.partition('.')
        for i, ch in enumerate(whole):
            yield (unit, len(whole) - i - 1), ch
        if dot:
            yield (unit, 'dot'), '.'
            for i, ch in enumerate(frac):
                yield (unit, -i - 1), ch
        if unit:
            yield (unit, None), unit


def counter_cell(p, rect, ch, slot=None, now=0):
    if ch in ('轮', 'ms'):
        p.save()
        p.setFont(font(min(12, rect.width() * 0.72)))
        p.setPen(QColor('#bfa782'))
        p.drawText(rect, Qt.AlignCenter, ch)
        p.restore()
        return
    pix = glyph_strip(ch, rect.width(), rect.height())
    if slot is None:
        p.drawPixmap(rect.topLeft(), pix)
    else:
        p.save()
        p.setClipRect(rect, Qt.IntersectClip)
        dy = rect.height() * slot.direction
        here = rect.topLeft() - P(0, dy * slot.progress(now))
        p.drawPixmap(here, glyph_strip(slot.previous, rect.width(), rect.height()))
        p.drawPixmap(here + P(0, dy), pix)
        p.restore()
    # Keep the scratches on the fixed window while the numbers roll behind it.
    p.fillRect(rect, worn_glass())


def level_height(percent, fill=1):
    # 时间直接按剩余秒数的百分比换算，不取整到小时或天。
    return 30 * max(0, min(100, (percent or 0) * fill)) / 100


@lru_cache(maxsize=2)
def gauge_face(ticks):
    pix = QPixmap(132, 126)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(22, 21)
        frame = QRectF(-21, -19, 42, 38)
        p.setPen(QPen(QColor('#423925'), .9))
        p.setBrush(brass(frame))
        p.drawRoundedRect(frame, 4, 4)
        p.setBrush(QColor('#ddd1b1'))
        p.setPen(QPen(QColor('#fff2bd'), .6))
        p.drawRoundedRect(frame.adjusted(1.6, 1.6, -1.6, -1.6), 3, 3)
        p.fillRect(QRectF(-18.5, -15.6, 5.5, 31.2), QColor('#080e10'))
        for i in range(2*ticks+1):
            y = 15 - 15*i/ticks
            p.setPen(QPen(QColor('#563619' if not i%2 else '#78643e'), .86 if not i%2 else .5))
            p.drawLine(P(-12.6, y), P(-9 if not i%2 else -11, y))
        for y in (-11, 11):
            p.setPen(QPen(QColor('#755537'), .7))
            p.drawLine(P(-6, y), P(16, y))
            bolt(p, 5, y, 1.9)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor('#aa8953'), .7))
        p.drawRoundedRect(QRectF(-9, -6.7, 28.5, 13.4), 1, 1)
    return pix


def countdown_gauge(p, box, percent, ticks, fill=1):
    p.save()
    p.translate(box.center())
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawPixmap(P(-22, -21), gauge_face(ticks))
    height = level_height(percent, fill)
    if height:
        p.fillRect(QRectF(-18, 15-height, 4.5, height), QColor(LEVEL))
        p.fillRect(QRectF(-18, 15-height, 4.5, min(height, .85)), QColor('#ccffe7'))
    p.fillRect(QRectF(-17.4, -15, .76, 30), tint('#ffffff', 110))
    p.restore()


def liquid(p, box, ink, empty):
    c = QColor('#242524') if empty else QColor(ink).lighter(140)
    g = QLinearGradient(box.topLeft(), box.bottomLeft())
    for k, color in (
        (0, c.darker(170)),
        (0.25, c.lighter(121)),
        (0.5, c),
        (0.84, c.darker(130)),
        (1, c.darker(190)),
    ):
        g.setColorAt(k, color)
    p.fillRect(box, g)


@lru_cache(maxsize=8)
def sight_glass(w, h, seed):
    """Fixed mineral haze, scale along the seals and fractures in the outer sleeve."""
    pix = QPixmap(w * 3, h * 3)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.transparent)
    rand = Random(1922 + seed)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(0, 0, w, h)
        g = QLinearGradient(0, 0, 0, h)
        for pos, color, opacity in (
            (0, '#2c1e0d', 203), (0.19, '#c1aa80', 65), (0.42, '#e4dcc8', 24),
            (0.79, '#69421e', 57), (1, '#1c1109', 195),
        ):
            g.setColorAt(pos, tint(color, opacity))
        p.fillRect(bounds, g)
        p.fillRect(bounds, worn_glass())
        p.setPen(Qt.NoPen)
        for _ in range(w // 44):
            x, y = rand.uniform(0, w), rand.choice((0, h))
            fog = QRadialGradient(P(x, y), rand.uniform(4, 13))
            fog.setColorAt(0, tint('#c6ad81', 110))
            fog.setColorAt(1, tint('#a69672', 0))
            p.fillRect(bounds, fog)
            for _ in range(22):
                spot = P(rand.gauss(x, 3.1), rand.gauss(y, 1.55))
                p.setBrush(tint(rand.choice(('#421e0c', '#a55d25', '#eddab0')), rand.randrange(32, 93)))
                p.drawEllipse(spot, rand.uniform(0.25, 1.1), rand.uniform(0.2, 0.68))
        for x in (0, w - 11):
            weather(p, QRectF(x, 0, 11, h), seed)
        for _ in range(w // 36):
            scuff(p, rand.uniform(0, w), rand.uniform(0, h), rand.uniform(5, 20), rand.uniform(-5, 5), 128)
    return pix


def cylinder(p, box, percent):
    p.save()
    x, y, w, h = box.getRect()
    critical = percent >= 95
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor('#951b13' if critical else '#252627'), 1.45))
    p.drawRoundedRect(box, 4, 4)
    mx = x + w * min(1, percent / 100)
    if x + 2 < mx < x + w - 1:
        path = QPainterPath(P(mx + 1, y))
        path.quadTo(mx - 2, y + h / 2, mx + 1, y + h)
        p.strokePath(path, QPen(tint('#fff5d8', 200), 1.4))
    if critical:
        p.fillRect(QRectF(x + w * 0.9, y, w * 0.1, h), tint('#a82316', 90))
    p.fillRect(QRectF(x + 1, y + 1, w - 2, 2), tint('#fffef9', 73))
    p.fillRect(QRectF(x + 1, y + h - 2, w - 2, 1), tint('#ffffff', 64))
    for i in range(1, 20):
        u = x + w * i / 20
        p.setPen(QPen(tint('white', 165), 0.85))
        p.drawLine(P(u, y + h - 1), P(u, y + h - (6 if i % 5 == 0 else 3)))
        if i in (5, 15):
            p.setPen(QPen(QColor('#54514c'), 1.5))
            p.drawLine(P(u, y - 1), P(u, y + h + 1))
    for left in (x - 8, x + w - 1):
        cap = QRectF(left, y - 2, 9, h + 4)
        p.setPen(QPen(QColor(IRON), 0.85))
        p.setBrush(brass(cap))
        edge = QPainterPath()
        edge.addRoundedRect(cap, 1, 1)
        nick = QPainterPath()
        nick.addPolygon(
            QPolygonF(
                [
                    cap.topRight() - P(3, 0),
                    cap.topRight() + P(1, -1),
                    cap.topRight() + P(0, 4),
                    cap.topRight() + P(-1.8, 2.5),
                ]
            )
        )
        edge = edge.subtracted(nick)
        p.drawPath(edge)
        p.save()
        p.setClipPath(edge, Qt.IntersectClip)
        weather(p, cap, 3 if left < x else 7)
        scuff(p, left + 0.6, y + h - 3, 6, -6, 206)
        p.restore()
        for dy in (1, h - 1):
            bolt(p, left + 4.5, y + dy, 1.4)
    if critical:
        p.setPen(QPen(QColor('#4a180b'), 0.8))
        p.setBrush(QColor('#bd2917'))
        p.drawRoundedRect(QRectF(x + w + 1, y - 5, 5, 5), 1, 1)
    p.restore()


@lru_cache(maxsize=3)
def paper_surface(w, h):
    pix = QPixmap(math.ceil(2 * w + 12), math.ceil(2 * h + 12))
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        paint_paper(p, QRectF(3, 3, w, h))
    return pix


def paper(p, box):
    p.drawPixmap(box.topLeft() - P(3, 3), paper_surface(box.width(), box.height()))


def paint_paper(p, box):
    inset(p, box)
    p.save()
    p.setClipRect(box, Qt.IntersectClip)
    x, y, w, h = box.getRect()
    parchment = QLinearGradient(box.topLeft(), box.topRight())
    for k, c in ((0, '#81552d'), (.05, '#dbb77b'), (.28, '#f3dca0'), (.54, '#ebce8e'),
                 (.79, '#f4dda7'), (.96, '#d9b77b'), (1, '#81552d')):
        parchment.setColorAt(k, QColor(c))
    p.fillRect(box, parchment)
    rng = Random(1910)
    p.setPen(Qt.NoPen)
    for _ in range(900):
        p.setBrush(tint(rng.choice(('#7e491e','#fffde1')), rng.randrange(12,52)))
        p.drawEllipse(P(x+rng.random()*w, y+rng.random()*h),rng.uniform(.12,.97),.27)
    # 折痕的两侧分别受光、背光，细小分叉只出现在折点附近。
    for start, tilt in ((.19,-13), (.47,7), (.76,-6), (.88,16)):
        a = x + start*w
        fold = QPainterPath(P(a,y))
        for v in (.23, .52, .77, 1):
            fold.lineTo(a+v*tilt+rng.uniform(-2,2), y+h*v)
        for dx, width, color, opacity in ((0, 6, '#89552d', 15), (-1, 2.2, '#fff5c7', 75),
                                          (.8, 1.4, '#80431a', 46), (0,.65,'#fffbe0',103)):
            p.strokePath(fold.translated(dx,0),QPen(tint(color, opacity),width))
        for v in (.23, .52, .77):
            pt = fold.pointAtPercent(v)
            scuff(p, pt.x(), pt.y(), rng.uniform(-14,14), rng.uniform(-13,13), 42)
    for dy in (y, y+h-5):
        p.fillRect(QRectF(x, dy, w, 5), tint('#896031', 62))
    for a in (x, x+w-6):
        roller = QRectF(a, y, 6, h)
        p.fillRect(roller, metal(roller, True))
        for v in (y+1,y+h-7):
            collar=QRectF(a-.5,v,7,6)
            p.fillRect(collar,brass(collar))
            bolt(p,a+3,v+3,1.7)
    p.restore()


def recorder_axes(p, plot, samples, floor, ceiling, *, dark=False):
    # 纵轴用与笔尖相同的速率上下界，横轴不压缩缺测轮次。
    x, y, w, h = plot.getRect()
    bottom = plot.bottom()
    p.save()
    p.setPen(QPen(tint('#945126', 76), .5))
    for i in range(1, 8):
        v = y + h*i/8
        p.drawLine(P(x, v), P(x+w, v))
    n = max(1, len(samples)-1)
    for i in range(1, 4*n):
        u = x + w*i/(4*n)
        p.setPen(QPen(tint('#8c4d26', 92 if i%4 == 0 else 51), .7 if i%4 == 0 else .42))
        p.drawLine(P(u, y), P(u, bottom))
    p.setPen(QPen(QColor('#d1ba99' if dark else '#604329'), .85))
    p.drawLine(P(x, y-2), P(x, bottom+1))
    p.drawLine(P(x, bottom), P(x+w+1, bottom))
    p.setFont(font(7, QFont.DemiBold))
    for i in range(5):
        v = bottom - h*i/4
        p.drawLine(P(x-2.5, v), P(x, v))
        if i%2 == 0:
            rate = floor + (ceiling-floor)*i/4
            QPainter.drawText(p, QRectF(x-21,v-4.5,17,9), Qt.AlignRight|Qt.AlignVCenter, f'{rate:.0f}')
    for i, item in enumerate(samples):
        u = x + (w*i/n if len(samples)>1 else w/2)
        p.drawLine(P(u,bottom),P(u,bottom+2))
        QPainter.drawText(p, QRectF(u-11,bottom+1,22,9), Qt.AlignCenter, str(item.get('number',i+1)))
    p.restore()


@lru_cache(maxsize=4)
def recorder_glass(width, height):
    pix = QPixmap(math.ceil(width*2), math.ceil(height*2))
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        g = QLinearGradient(0, 0, 0, height)
        for stop, alpha in ((0, 70), (.15, 0), (.84, 0), (1, 59)):
            g.setColorAt(stop, tint('#5f3714', alpha))
        p.fillRect(QRectF(0,0,width,height),g)
    return pix


def pen_trace(coords):
    """The recorder vibrates between readings but lands on every measured turn."""
    trace = QPainterPath(P(*coords[0]))
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        count = max(2, round((x1 - x0) * 1.47))
        rng = Random(round(x0 * 16) + 1912)
        side = 1
        for j in range(1, count):
            u = (j + rng.uniform(-0.22, 0.22)) / count
            if rng.random() < 0.80:
                side = -side
            # Fine carriage chatter, with occasional larger excursions from the pen nib.
            amp = rng.uniform(0.19, 1.32)
            if rng.random() < 0.11:
                amp += rng.uniform(0.65, 1.85)
            trace.lineTo(x0 + (x1 - x0) * u, y0 + (y1 - y0) * u + side * amp)
        trace.lineTo(x1, y1)
    return trace


@lru_cache(maxsize=6)
def trace_image(coords, rgb, scale):
    # 只缓存连续数据段的双层墨迹。指针、焦点和齿轮仍随当前读数绘制。
    path = pen_trace(coords)
    origin, image = trace_surface(path, scale)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-origin)
        ink = QColor.fromRgba(rgb)
        painter.strokePath(path, QPen(tint(ink, 60), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.strokePath(path, QPen(ink, 0.94, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    return origin, image


def recorder_ink(color):
    # Preserve the selected hue, but limit saturation and lightness on yellowed paper.
    ink = QColor(color)
    return QColor.fromHsl(ink.hslHue(), min(82, ink.hslSaturation()), min(65, ink.lightness()))


def recorder(p, runs, box, ink, selected, hover, latest, scene, provisional, theme):
    ink = QColor(ink) if theme['dark'] else recorder_ink(ink)
    bottom = box.bottom() - 6
    rod = box.right() - 14
    rail = QRectF(rod - 1.6, box.top() + 6, 3.4, box.height() - 12)
    p.fillRect(rail, metal(rail, True))
    weather(p, rail.adjusted(-0.55, 0, 0.55, 0), 4)
    for run in runs:
        if len(run) > 1:
            coords = tuple((pt.x(), pt.y()) for _, pt in run)
            scale = p.deviceTransform().m11()
            # 本轮估算只改变最后一段。其余历史连成完整路径，保留各个转折处的笔触。
            if provisional and run[-1][0] == latest and len(coords) > 2:
                p.drawPixmap(*trace_image(coords[:-1], ink.rgba(), scale))
                coords = coords[-2:]
            p.drawPixmap(*trace_image(coords, ink.rgba(), scale))
        else:
            x, y = run[0][1].x(), run[0][1].y()
            p.fillRect(QRectF(x - 2, y - 0.8, 4, 1.6), QColor(ink))
        for i, pt in run:
            focus = hover and selected == i
            if i == latest:
                y = pt.y()
                # 黄铜笔架停在最后一个有效点，断轮不影响笔尖位置。
                arm = QRectF(pt.x(), y-1.4, rod-pt.x(), 2.8)
                p.fillRect(arm,metal(arm))
                p.fillRect(QRectF(pt.x()+3,y-2,5,4),brass(arm))
                slot = QRectF(rod - 4, y - 4, 8, 8)
                p.fillRect(slot, metal(slot))
                weather(p, slot, 1)
                bolt(p, rod, y, 1.7)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor('#442b1b'))
                p.drawPolygon(QPolygonF([pt, pt + P(5, -2.7), pt + P(5, 2.7)]))
                p.setBrush(ink)
                p.drawEllipse(pt,1.4,1.4)
            if focus:
                p.fillRect(QRectF(pt.x() - 0.65, pt.y() - 4, 1.3, 8), QColor('#63240c'))
    center = P(rod, bottom - 7)
    if scene.moving:
        scene.add(
            QRectF(rod - 9, bottom - 16, 18, 18),
            lambda painter, now: gear(painter, center, 7.8, 9, scene.angle),
        )
    else:
        gear(p, center, 7.8, 9)

    if not theme.get('scene_transparent'):
        p.drawPixmap(box.topLeft(), recorder_glass(box.width(), box.height()))


def piston(p, x, y, w, percent, count, band, color):
    p.save()
    rect = QRectF(x, y, w, 8)
    inset(p, rect, 1)
    end = w * (percent or 0) / 100
    if end > 0:
        liquid(p, QRectF(x, y, end, 8), color, False)
    for i in range(1, count):
        a = x + w * i / count
        p.fillRect(QRectF(a - 0.6, y, 1.3, 8), tint('#ede7dc', 180))
    if percent is not None:
        u = x + min(w - 5, max(5, end))
        slider = QRectF(u - 5, y - 2, 10, 12)
        p.setPen(QPen(QColor(IRON), 0.8))
        p.setBrush(metal(slider, True))
        p.drawRect(slider)
        for dx in (-4, 2.6):
            collar = QRectF(u+dx,y-1.4,1.4,10.8)
            p.fillRect(collar,brass(collar))
        weather(p, slider, 3 if count == 5 else 6)
        p.fillRect(QRectF(u - 2, y - 0.9, 0.8, 9.6), tint('#ebdfc6', 155))
        scuff(p, u - 4.6, y + 6, 8, -4, 218)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#45270c'))
        p.drawPolygon(QPolygonF([P(u + 2, y - 2), P(u + 5, y - 2), P(u + 5, y + 2), P(u + 3, y + 1)]))
        p.setPen(QPen(QColor(IRON), 0.8))
        if band in ('critical', 'severe'):
            p.setBrush(QColor('#b42615' if band == 'severe' else '#b56932'))
            p.drawRect(QRectF(u - 2, y - 6, 4, 5))
        else:
            bolt(p, u, y + 4, 1.9)
    p.restore()


def icon(p, kind, center, size, ink=None, now=0):
    p.save()
    p.translate(center)
    p.scale(size / 18, size / 18)
    p.setPen(QPen(QColor(IRON), 1.2))
    p.setBrush(QColor('#57595b'))
    if kind in ('settings', 'theme', 'tool', 'status'):
        gear(p, P(), 8, 10 if kind == 'theme' else 8, now * 360 if kind in ('tool', 'status') else 18, ink)
        if kind == 'theme':
            p.setBrush(QColor('#242526'))
            p.drawPie(QRectF(-4, -4, 8, 8), 90 * 16, 180 * 16)
    elif kind in ('coin', 'cost'):
        variant = int(center.x()) % 7
        p.rotate(-17 if variant < 3 else 26)
        bolt(p, 0, 0, 7.8)
        weather(p, QRectF(-8, -8, 16, 16), variant)
        p.setPen(QPen(QColor('#312016'), 1.7))
        p.drawLine(P(-5, 5), P(5, -5))
        p.setPen(QPen(tint('#cfa77e', 195), 0.8))
        p.drawLine(P(-4.5, 6), P(5.3, -3.8))
        p.setBrush(QColor('#40220f'))
        p.drawPolygon(QPolygonF([P(-6, 2), P(-3, 3), P(-6, 5)]))
    elif kind == 'screw':
        p.setPen(QPen(tint('#f9edd6', 210), 1))
        p.drawEllipse(P(0.5, 0.7), 7.7, 7.7)
        bolt(p, 0, 0, 7.5)
        weather(p, QRectF(-8, -8, 16, 16), 0)
        p.rotate(-40)
        p.setBrush(QColor('#3a2215'))
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([P(-7, -2.4), P(-3, -1), P(-5, 1), P(-8, 0.8)]))
        p.fillRect(QRectF(-5.5, -1.35, 11, 2.7), QColor('#131311'))
        p.fillRect(QRectF(-5.5, 1.25, 11, 0.6), QColor('#cdc5b3'))
        if ink:
            p.fillRect(QRectF(-5, -1, 10, 2), QColor(ink))
    elif kind == 'guard':
        outline = QPolygonF(
            [P(8.6 * math.sin(i * math.pi / 3), -8.6 * math.cos(i * math.pi / 3)) for i in range(6)]
        )
        p.setPen(QPen(QColor('#231f1c'), 1))
        p.setBrush(metal(QRectF(-8, -9, 16, 18)))
        p.drawPolygon(outline)
        for i, col in enumerate(('#ada99f', '#474443', '#2a2827', '#655344', '#979990', '#dedacb')):
            a, b = outline[i], outline[(i + 1) % 6]
            p.setBrush(QColor(col))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([a, b, b * 0.76, a * 0.76]))
        weather(p, QRectF(-8, -8, 16, 16), 5)
        p.setBrush(QColor('#442516'))
        p.drawPolygon(QPolygonF([P(1, -8), P(3, -5), P(5, -6)]))
        p.setPen(QPen(QColor('#a28e76'), 0.8))
        p.setBrush(QColor('#171717'))
        p.drawEllipse(P(), 4.4, 4.4)
        p.setBrush(Qt.NoBrush)
        for radius, color in ((3.8, '#726152'), (2.8, '#524841')):
            p.setPen(QPen(QColor(color), 0.9))
            p.drawArc(QRectF(-radius, -radius, radius * 2, radius * 2), -140 * 16, 225 * 16)
    elif kind == 'lock':
        p.drawArc(QRectF(-5, -8, 10, 12), 0, 180 * 16)
        p.drawRect(QRectF(-7, -2, 14, 10))
        bolt(p, 0, 3, 2.4)
    elif kind == 'collapse':
        for angle in (45, -45):
            p.save()
            p.rotate(angle)
            p.setPen(QPen(QColor(ink or '#353636'), 2.7, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(P(-7, 0), P(7, 0))
            for x in (-7, 7):
                p.drawEllipse(P(x, 0), 1.1, 1.6)
            p.restore()
        bolt(p, 0, 0, 2.2)
    elif kind == 'update':
        p.drawRect(QRectF(-7, -2, 9, 7))
        p.drawRect(QRectF(1, -2, 4, 10))
        p.setPen(QPen(QColor('#8b260d'), 1.5))
        for r in (4, 7):
            p.drawArc(QRectF(-r + 1, -r - 2, r * 2, r * 2), 15 * 16, 58 * 16)
    p.restore()


def lock_icon():
    pix = QPixmap(18, 18)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        icon(p, 'lock', P(9, 9), 17)
    return QIcon(pix)


def clock_seconds(text):
    return sum(
        int(d) * {'d': 86400, 'h': 3600, 'm': 60, 's': 1}[u] for d, u in re.findall(r'(\d+)([dhms])', text)
    )


# 表盘底图只按量程缓存，不随每一笔读数重新生成。
SPEED_HEIGHT = 120
RULER_HEIGHT = 84


def pressure_limit(value):
    """每档五个大格，超量程换盘，不能把高速读数截成满刻度。"""
    limit = 100
    while value is not None and math.isfinite(value) and value > limit:
        limit *= 2
    return limit


def dial_vector(angle):
    a = math.radians(angle)
    return P(math.sin(a), -math.cos(a))


def ivory(rect):
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for stop, ink in (
        (0, '#bca475'),
        (0.12, '#e2c997'),
        (0.43, '#fff1cc'),
        (0.77, '#f0deb5'),
        (1, '#c5a572'),
    ):
        g.setColorAt(stop, QColor(ink))
    return g


def calibrate(p, center, sweep, radius, limit, fan):
    # 两块表盘分别用黑色蚀刻、分区色带标明量程，数字始终正向。
    p.save()
    p.translate(center)
    p.setBrush(Qt.NoBrush)
    p.setFont(font(8 if fan or limit < 1000 else 7, QFont.Bold, 'Georgia'))
    for i in range(51):
        axis = dial_vector(sweep * (i / 25 - 1))
        major = i % 10 == 0
        depth = 6 if major else 4 if i % 5 == 0 else 2.25
        p.setPen(QPen(QColor('#31271c'), 1.25 if major else 0.62))
        p.drawLine(axis * radius, axis * (radius - depth))
        if major:
            pt = axis * (radius + 10 if fan else radius - 12)
            label = str(limit * i // 50)
            if len(label) > 3:
                label = f'{limit * i / 50000:g}k'
            p.drawText(QRectF(pt.x() - 11, pt.y() - 5, 22, 10), Qt.AlignCenter, label)
    p.restore()


@lru_cache(maxsize=3)
def pressure_face(limit):
    face = QPixmap(224, 224)
    face.setDevicePixelRatio(2)
    face.fill(Qt.transparent)
    with QPainter(face) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(56, 56)
        rim = QRectF(-54, -54, 108, 108)
        # 双层车削黄铜压圈，内沿保留一圈暗色倒角。
        for r, paint, edge in (
            (55, metal(rim), '#342b20'),
            (53, brass(rim), '#ffe5a1'),
            (49, metal(rim), '#71461a'),
            (46, ivory(rim), '#3c2916'),
        ):
            p.setPen(QPen(QColor(edge), 0.85))
            p.setBrush(paint)
            p.drawEllipse(P(), r, r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint('#563616', 155), 0.55))
        p.drawEllipse(P(), 43.8, 43.8)
        # 不规则氧化斑只留在表盘边缘，读数区保持干净。
        grain_rng = Random(1884)
        p.setPen(Qt.NoPen)
        p.setBrush(tint('#794819', 46))
        for _ in range(190):
            point = dial_vector(grain_rng.uniform(0, 360)) * grain_rng.uniform(36, 45)
            p.drawEllipse(point, grain_rng.uniform(0.1, 0.54), 0.32)
        knurl(p,53,144)
        calibrate(p, P(), 96, 42, limit, False)
        for a in (-135, -45, 45, 135):
            v = dial_vector(a) * 51
            bolt(p, v.x(), v.y(), 1.6)
        p.setFont(font(7,QFont.Bold,'Georgia'))
        p.setPen(QColor('#624224'))
        p.drawText(QRectF(-22,-20,44,10),Qt.AlignCenter,'ASTRA')
        p.setPen(QPen(tint('#866238',155),.55))
        p.drawLine(P(-11,-10),P(11,-10))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint('#fff9de',110),1.2))
        p.drawArc(QRectF(-44,-44,88,88),35*16,97*16)
    return face


@lru_cache(maxsize=1)
def voltmeter_face():
    face = QPixmap(316, 148)
    face.setDevicePixelRatio(2)
    face.fill(Qt.transparent)
    with QPainter(face) as p:
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(1, 1, 156, 72)
        p.setPen(QPen(QColor('#17100d'), 1.2))
        p.setBrush(bakelite(rect))
        p.drawRoundedRect(rect, 7, 7)
        p.setPen(QPen(tint('#d3b889', 95), 0.7))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 5, 5)
        # 胶木表壳内嵌弧形刻度纸，保留两角的调校螺钉。
        window = QPainterPath(P(12, 47))
        window.cubicTo(26, -7, 132, -7, 146, 47)
        window.lineTo(111, 52)
        window.quadTo(79, 38, 47, 52)
        window.closeSubpath()
        p.strokePath(window, QPen(QColor('#92774d'), 2.6))
        p.fillPath(window, ivory(window.boundingRect()))
        arc = QRectF(32, 17, 94, 94)
        for start, span, ink in ((-65, 39, '#9d3825'), (-26, 52, '#aa7b34'), (26, 39, '#245945')):
            p.setPen(QPen(QColor(ink), 2.4))
            p.drawArc(arc, (90 - start) * 16, -span * 16)
        calibrate(p, P(79, 64), 65, 44, 100, True)
        p.setPen(QPen(tint('#472b14', 175), 0.5))
        for i in range(31):
            axis = dial_vector(-65 + 130 * i / 30)
            p.drawLine(P(79, 64) + axis * 36, P(79, 64) + axis * (32 if i % 5 == 0 else 34))
        p.setPen(QPen(tint('#fffbe9', 110), 0.8))
        p.drawArc(QRectF(20, 6, 118, 116), 44 * 16, 85 * 16)
        for x in (10, 148):
            bolt(p, x, 10, 2.15)
    return face


def needle(p, center, angle, fan):
    p.save()
    p.translate(center)
    p.rotate(angle)
    radius = 46 if fan else 40
    width = 0.96 if fan else 1.55
    hand = QPolygonF([P(0, -radius), P(width, 0), P(0, 4 if fan else 8), P(-width, 0)])
    p.setPen(Qt.NoPen)
    p.setBrush(tint('#4c3219', 70))
    p.drawPolygon(hand.translated(1.2, 1))
    if fan:
        p.setPen(QPen(QColor('#c5a473'), 0.48))
    else:
        p.setBrush(QColor('#7a2316'))
        p.drawEllipse(P(0, 7), 2.45, 2.45)
    p.setBrush(QColor('#101615' if fan else '#98281c'))
    p.drawPolygon(hand)
    p.setPen(QPen(QColor('#392611'), 0.85))
    p.setBrush(brass(QRectF(-4, -4, 8, 8)))
    r = 3.2 if fan else 4.5
    p.drawEllipse(P(), r, r)
    bolt(p, 0, 0, r * 0.5)
    p.restore()


def fare_window(p, rect, label, selected, previous='', progress=1):
    p.save()
    window = rect.adjusted(0, 1, -2, -1)
    p.setPen(QPen(QColor('#89491b' if selected else '#41372a'), 1.2))
    p.setBrush(brass(window) if selected else metal(window))
    p.drawRoundedRect(window, 2, 2)
    face = window.adjusted(2, 2, -2, -2)
    p.fillRect(face, ivory(face))
    # 将小数位印成暗红色，不重算或截断金额，完整值始终在原悬停提示中。
    match = re.search(r'\$[\d,]+(\.\d+)', label)
    metrics = QFontMetricsF(p.font())
    x = face.center().x() - metrics.horizontalAdvance(label) / 2
    chunks = (
        [(label, IRON)]
        if not match
        else [(label[: match.start(1)], IRON), (match[1], '#8b271c'), (label[match.end(1) :], IRON)]
    )
    p.setClipRect(face, Qt.IntersectClip)
    old = re.search(r'\$[\d,]+\.(\d+)', previous)
    flags = Qt.AlignLeft | Qt.AlignVCenter
    for text, ink in chunks:
        p.setPen(QColor(ink))
        if not text.startswith('.'):
            QPainter.drawText(p, QRectF(x, face.y(), face.width(), face.height()), flags, text)
            x += metrics.horizontalAdvance(text)
            continue
        QPainter.drawText(p, QRectF(x, face.y(), face.width(), face.height()), flags, '.')
        x += metrics.horizontalAdvance('.')
        for index, digit in enumerate(text[1:]):
            width = metrics.horizontalAdvance(digit)
            r = QRectF(x, face.y(), width, face.height())
            p.fillRect(r, tint('#a35425', 32))
            p.fillRect(QRectF(x, face.y(), 0.5, face.height()), tint('#613923', 140))
            if old and index < len(old[1]) and old[1][index] != digit:
                dy = face.height() * (1 - progress) ** 2
                QPainter.drawText(
                    p, r.translated(0, dy - face.height()), flags | Qt.TextDontClip, old[1][index]
                )
                r = r.translated(0, dy)
            QPainter.drawText(p, r, flags | Qt.TextDontClip, digit)
            x += width
    p.restore()


@lru_cache(maxsize=1)
def watch_face():
    tile = QPixmap(152, 168)
    tile.setDevicePixelRatio(2)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(38, 46)
        p.setPen(QPen(QColor('#412b17'), 0.85))
        p.setBrush(brass(QRectF(-5, -44, 10, 10)))
        p.drawRoundedRect(QRectF(-5, -44, 10, 9), 1, 1)
        for i in range(-3, 4, 2):
            p.drawLine(P(i, -43), P(i, -39))
        frame = QRectF(-35, -35, 70, 70)
        for r, paint in ((35, brass(frame)), (31, ivory(frame))):
            p.setBrush(paint)
            p.drawEllipse(P(), r, r)
        knurl(p, 34, 84)
        p.setFont(font(7, QFont.Bold, 'Georgia'))
        for i in range(60):
            a = dial_vector(6 * i)
            p.setPen(QPen(QColor('#3c3125'), 1 if i % 5 == 0 else 0.5))
            p.drawLine(a * 29, a * (25.5 if i % 5 == 0 else 27.5))
            if i % 10 == 0:
                pt = a * 21
                p.drawText(QRectF(pt.x() - 7, pt.y() - 5, 14, 10), Qt.AlignCenter, str(i or 60))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint('#755022', 145), 0.55))
        p.drawEllipse(P(), 15, 15)
        for i in range(12):
            a = dial_vector(i * 30)
            p.drawLine(a * 15, a * 13.2)
    return tile


def stopwatch(p, ms):
    # 使用已有快照中的毫秒数。外针每分钟一圈，内针每小时一圈。
    p.drawPixmap(P(2, 0), watch_face())
    if ms is None:
        return
    center = P(40, 46)
    for period, radius, color, width in ((3600000, 14, '#1b3a50', 2.1), (60000, 27, '#962e20', 1.1)):
        axis = dial_vector(360 * (ms % period) / period)
        p.setPen(QPen(QColor(color), width))
        p.drawLine(center - axis * 4, center + axis * radius)
    bolt(p, 40, 46, 2.6)


def time_rulers(p, box, entries, ui):
    # 左侧独立怀表，右侧读数统一右对齐，下面三条尺共用最大时长。
    p.save()
    p.translate(box.topLeft())
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    stopwatch(p, entries[0][1])
    plate = QRectF(80, 3, box.width() - 83, box.height() - 6)
    p.setPen(QPen(QColor('#452d18'), 1))
    p.setBrush(ivory(plate))
    p.drawRoundedRect(plate, 2, 2)
    maximum = max([ms for _, ms, _ in entries[1:] if ms is not None] + [1])
    for i, (label, ms, text) in enumerate(entries):
        y = 4 + 19 * i
        if i:
            p.fillRect(QRectF(82, y, plate.width() - 4, 0.6), tint('#624425', 110))
        else:
            p.fillRect(QRectF(81, y, plate.width() - 2, 19), QColor('#453628'))
        p.setPen(QColor('#f6deb0' if not i else '#473522'))
        p.setFont(font(11))
        QPainter.drawText(p, QRectF(86, y, 74, 19), Qt.AlignVCenter | Qt.AlignLeft, ui(label))
        p.setFont(font(13 if QFontMetricsF(font(13)).horizontalAdvance(text) < 75 else 10))
        QPainter.drawText(p, QRectF(232, y, 75, 19), Qt.AlignVCenter | Qt.AlignRight, text)
        if not i:
            p.setPen(QColor('#d4b57c'))
            p.setFont(font(8, QFont.Bold, 'Georgia'))
            QPainter.drawText(p, QRectF(146, y, 80, 19), Qt.AlignCenter, 'CHRONOMETER')
            continue
        p.setPen(QPen(QColor('#594424'), 0.7))
        p.drawLine(P(158, y + 13), P(232, y + 13))
        for j in range(11):
            x = 158 + j * 7.4
            p.drawLine(P(x, y + 13), P(x, y + (5 if j % 5 == 0 else 9)))
        if ms is not None:
            u = 158 + 74 * ms / maximum
            p.setBrush(brass(QRectF(u - 3, y + 4, 6, 10)))
            p.setPen(QPen(QColor('#67421a'), 0.8))
            p.drawPolygon(
                QPolygonF(
                    [
                        P(u - 3.5, y + 4),
                        P(u + 3.5, y + 4),
                        P(u + 3.5, y + 9),
                        P(u, y + 14),
                        P(u - 3.5, y + 9),
                    ]
                )
            )
            p.fillRect(QRectF(u - 0.65, y + 5, 1.3, 6), QColor('#a3291b'))
    p.restore()


class Scene(LayerScene):
    motion_key = 'steam_motion'
    textures = (worn_glass, aged_lens, chipped_paint, stamped_label, steel_texture,
                grain, oxidation, gear_raster, disc_case, watch_face, steel_blank, bubble_strip, glyph_strip, gauge_face, patina,
                sight_glass, paper_surface, recorder_glass, trace_image, pressure_face, voltmeter_face)

    def __init__(self):
        super().__init__()
        self.drums = DrumRollState()
        self.clocks = {}
        self.angle = 0
        self.disc_velocity = 0
        self.disc_angle = 0
        self.fast_until = -math.inf
        self.source = None

    def begin(self, options, snap, w, h, pixel_scale, widget_scale):
        if self.motion_key not in options:
            options = dict(options, steam_motion=options.get('margin_motion', True))
        super().begin(options, snap, w, h, pixel_scale, widget_scale)
        self.roll = self.enabled and options.get('drum_motion', True)
        self.fast_until = -math.inf
        if snap['turn'].get('first_wait') or not self.roll:
            self.drums = DrumRollState()
        for period in tuple(self.clocks):
            if isinstance(period, int) and not any(row['window_minutes'] == period for row in snap['quotas']):
                del self.clocks[period]

    def advance(self):
        now = time.monotonic()
        if self.moving:
            self.angle = (
                self.angle + min(0.15, now - self.last) * min(95, max(15, 12 + 0.9 * self.speed))
            ) % 3600
        # 按已经过的实际时间积分。停机时短暂滑行，关闭动效时立即停下。
        dt = max(0, min(0.15, now - self.last))
        if not self.enabled:
            self.disc_velocity = 0
        elif self.moving:
            self.disc_velocity = min(270, 52 + 2 * self.speed)
        else:
            self.disc_velocity=max(0,self.disc_velocity-480*dt)
        self.disc_angle=(self.disc_angle+self.disc_velocity*dt)%360
        self.last = now

    def scenery(self, p, w, h, t, pill, compact, layout):
        self.draw_backdrop(p, w, h, t, pill, compact, (), shell)
        if pill or compact:
            return
        clear = t.get('scene_transparent')
        if layout.quota_title.height and not clear:
            title = QRectF(15, layout.quota_title.top - 3, 145, 21)
            patina = QLinearGradient(title.topLeft(), title.topRight())
            for pos, a in ((0, 0), (0.14, 54), (0.65, 99), (0.99, 0)):
                patina.setColorAt(pos, tint('#dfd6c9', a))
            p.fillRect(title, patina)
        if layout.quotas.height and not clear:
            panel = QRectF(60, layout.quotas.top - 3, w - 75, layout.quotas.height + 2)
            plate(p, panel, t, None, bolts=False)
        if layout.cost_title.height or layout.ant_footer.height:
            top = layout.scenery_top
            origin = P(10, top - 1)
            p.drawPixmap(origin, disc_case())
            if self.moving or self.disc_velocity:
                end = math.inf if self.moving else self.last + self.disc_velocity / 480
                self.add(
                    QRectF(origin + P(5, 14), origin + P(49, 30)),
                    lambda painter, now: meter_disc(painter, origin, self.disc_angle),
                    end,
                )
            else:
                meter_disc(p,origin,self.disc_angle)
            if clear:
                clockwork_ant(p, P(w-34, top+20))
                return
            # 铭牌与表壳共用拉丝钢面，单独绘制黄铜蚂蚁，避免锈斑覆盖入口。
            plate_box = QRectF(64, top - 1, w - 78, 44)
            p.save()
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            brushed_steel(p, plate_box, 'steam-nameplate.jpg', QRectF(68, 36, 606, 110))
            p.setPen(QPen(QColor('#61574b'), .85))
            p.setBrush(Qt.NoBrush)
            p.drawRect(plate_box)
            p.setPen(QPen(tint('#fff5d7', 181), .75))
            p.drawRect(plate_box.adjusted(1,1,-1,-1))
            clockwork_ant(p, P(w-34, top+20))
            p.restore()

    def feed_paper(self, p, box, samples):
        # 每次增加一轮才走纸一格，实时估算更新不会反复触发。坐标和命中区不跟着滚动。
        paper(p, box)
        number = samples[-1].get('number') if samples else None
        previous, start = self.clocks.get('paper', (None, -math.inf))
        if self.enabled and isinstance(previous, int) and number == previous + 1:
            start = self.last
        if not self.enabled or number is None:
            start = -math.inf
        self.clocks['paper'] = number, start

        def holes(painter, now):
            shift = 12 * max(0, 1 - (now - start) / 0.32) ** 2
            painter.save()
            painter.setClipRect(box.adjusted(7, 0, -7, 0), Qt.IntersectClip)
            for offset in range(0, int(box.width()), 12):
                for y in (box.top() + 1.5, box.bottom() - 3.5):
                    painter.fillRect(QRectF(box.left() + offset + shift, y, 2.6, 2.3), QColor('#61462d'))
            painter.restore()

        if self.last < start + 0.32:
            self.add(
                QRectF(box.left(), box.top(), box.width(), 5),
                holes,
                start + 0.32,
                extra=(QRectF(box.left(), box.bottom() - 5, box.width(), 5),),
            )
        else:
            holes(p, self.last)

    def fare(self, p, rect, key, label, selected):
        # 小数轮只滚动变化的数字，金额格式、缺测和部分费用沿用外层原文。
        previous, old, start = self.clocks.get(key, (label, label, -math.inf))
        if previous != label:
            old, start = previous, self.last
        if not self.roll or '$' not in label or '$' not in old:
            start = -math.inf
        self.clocks[key] = (label, old, start)
        if self.last < start + ROLL_SECONDS:
            face = p.font()

            def roll(painter, now):
                painter.save()
                painter.setFont(face)
                fare_window(painter, rect, label, selected, old, (now - start) / ROLL_SECONDS)
                painter.restore()

            self.add(rect, roll, start + ROLL_SECONDS)
            self.fast_until = max(self.fast_until, start + ROLL_SECONDS)
        else:
            fare_window(p, rect, label, selected)

    def point_gauge(self, p, key, center, value, limit, fan=False):
        # 只重绘指针区域。频繁到来的读数从上一帧的实际位置接续。
        if value is None or not math.isfinite(value):
            self.clocks.pop(key, None)
            bolt(p, center.x(), center.y(), 3)
            return
        sweep = 65 if fan else 96
        target = (2 * max(0, min(1, value / limit)) - 1) * sweep

        def position(start, end, began, now):
            return end + (start - end) * max(0, 1 - (now - began) / ROLL_SECONDS) ** 3

        start, end, began = self.clocks.get(key, (target, target, -math.inf))
        if not self.enabled:
            start, end, began = target, target, -math.inf
        elif end != target:
            start, end, began = position(start, end, began, self.last), target, self.last
        self.clocks[key] = start, end, began
        until = began + ROLL_SECONDS
        if self.last < until:
            bounds = (
                QRectF(center.x() - 53, center.y() - 56, 106, 62)
                if fan
                else QRectF(center.x() - 43, center.y() - 43, 86, 62)
            )
            self.add(
                bounds,
                lambda painter, now: needle(painter, center, position(start, end, began, now), fan),
                until,
            )
            self.fast_until = max(self.fast_until, until)
        else:
            needle(p, center, target, fan)

    def instruments(self, p, y, turn, session, count, spinning, ui):
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        speed = turn.get('speed_numeric') if not spinning and not turn.get('first_wait') else None
        limit = pressure_limit(speed)
        center = P(99, y + 59)
        p.drawPixmap(center - P(56, 56), pressure_face(limit))
        self.point_gauge(p, 'pressure', center, speed, limit)
        readout = QRectF(center.x() - 27, center.y() + 11, 54, 18)
        if speed is not None:
            p.setPen(QColor('#4b3924'))
            p.setFont(font(8,QFont.Bold,'Georgia'))
            QPainter.drawText(p, QRectF(center.x() - 22, center.y() + 30, 44, 10), Qt.AlignCenter, 'tok/s')
        if spinning:
            self.spin(p, readout)
        elif not turn.get('first_wait'):
            self.number(p, readout, turn['speed_value'].removeprefix('~'))
            if turn['speed_value'].startswith('~'):
                p.setPen(QColor('#72291d'))
                p.setFont(font(11))
                QPainter.drawText(p,QRectF(center.x()-28,center.y()+29,14,11),Qt.AlignCenter,'≈')

        # 扇形电表的标度固定为百分比，缺样时不显示误导性的零位指针。
        origin = P(174, y + 4)
        p.drawPixmap(origin, voltmeter_face())
        self.point_gauge(p, 'cache', origin + P(79, 64), session.get('cache_hit_percent'), 100, True)
        p.setPen(QColor('#f2ddb2'))
        p.setFont(font(11))
        QPainter.drawText(p, QRectF(180, y + 55, 64, 16), Qt.AlignCenter, ui('缓存命中'))
        p.setFont(font(13))
        QPainter.drawText(p, QRectF(263, y + 54, 61, 18), Qt.AlignCenter, session['cache_hit_text'])

        # 里程计对齐个位，过万时扩位，不截断轮数。
        panel = QRectF(175, y + 83, 156, 29)
        p.setPen(QPen(QColor('#49351f'), 1))
        p.setBrush(brass(panel))
        p.drawRoundedRect(panel, 2, 2)
        p.fillRect(panel.adjusted(2, 2, -2, -2), QColor('#342f27'))
        p.setPen(QColor('#ffe8b6'))
        p.setFont(font(12))
        p.drawText(QRectF(182, y + 86, 61, 22), Qt.AlignCenter, ui('已完成'))
        self.counter(
            p,
            QRectF(248, y + 87, 71, 21),
            'turns',
            str(count).zfill(4) if count is not None else '—',
            count,
        )
        bolt(p, 324, y + 97, 1.65)
        p.restore()

    def spin(self, p, box):
        self.drums = DrumRollState()
        if self.roll:
            self.add(box.adjusted(-3, -3, 3, 3), lambda painter, now: waiting(painter, box, now))
        else:
            waiting(p, box, None)

    def number(self, p, box, text):
        if not re.fullmatch(r'\d+\.\d', text):
            self.drums = DrumRollState()
            p.setPen(QColor(IRON))
            p.setFont(font(12))
            QPainter.drawText(p, box, Qt.AlignCenter, text)
            return
        state = self.drums
        state.sync(text, self.last, self.roll)
        # 窗内只移动发生进位的滚筒，小数点单独固定在玻璃上。
        chars = text.replace('.', '')
        width = min(12.5, (box.width() - 4) / len(chars))
        strip = QRectF(0, 0, width * len(chars) + 4, box.height())
        strip.moveCenter(box.center())
        inset(p, strip, 1.5)
        decimal = strip.right() - width - 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#ffe6a4'))
        p.drawEllipse(P(decimal, strip.bottom() - 4), 1.45, 1.45)
        for i, ch in enumerate(chars):
            key = len(chars) - 2 - i
            rect = QRectF(
                strip.left() + i * width + (4 if key == -1 else 0),
                strip.top(),
                width - 0.45,
                strip.height(),
            )
            slot = state.slots.get(key)
            if slot and self.last < slot.start + ROLL_SECONDS:
                until = slot.start + ROLL_SECONDS
                self.add(
                    rect.adjusted(-1, -1, 1, 1),
                    lambda painter, now, b=rect, c=ch, s=slot: counter_cell(painter, b, c, s, now),
                    until,
                )
                self.fast_until = max(self.fast_until, until)
            else:
                counter_cell(p, rect, ch)

    def counter(self, p, box, key, text, value, *, cover_until=0):
        cells = list(readout_slots(text))
        prev, number, transitions = self.clocks.get(key, ('', None, {}))
        if not self.roll or value is None or number is None:
            transitions = {}
        elif prev != text:
            old = dict(readout_slots(prev))
            direction = 1 if value > number else -1
            transitions = {
                k: DrumSlot(old.get(k, ''), v, self.last, direction)
                for k, v in cells
                if v.isdigit() and old.get(k) != v
            }
        self.clocks[key] = (text, value, transitions)
        if not cells:
            cells = [(('missing', None), '—')]
        height = box.height()
        sizes = [
            0.32 if ch == '.' else 0.72 if ch in ('%', '轮', 'ms') else 0.55 if ch.isdigit() else 0.47
            for _, ch in cells
        ]
        step = min(height, box.width() / sum(sizes))
        x = box.center().x() - sum(sizes) * step / 2
        if height > 12:
            frame = QRectF(x - 1, box.y() - 1, sum(sizes) * step + 2, height + 2)
            p.fillRect(frame.adjusted(-0.8, -0.8, 0.8, 0.8), QColor('#ddd7c9'))
            p.fillRect(frame, QColor('#393b3c'))
        for (slot_id, ch), size in zip(cells, sizes):
            rect = QRectF(x, box.y(), step * size - 0.48, height)
            x += size * step
            slot = transitions.get(slot_id)
            until = slot.start + ROLL_SECONDS if slot else -math.inf
            if self.last < max(until, cover_until):

                def draw(painter, now, rect=rect, ch=ch, slot=slot):
                    counter_cell(painter, rect, ch, slot, now)

                self.add(rect.adjusted(-1, -1, 1, 1), draw, max(until, cover_until))
                self.fast_until = max(self.fast_until, until)
            else:
                counter_cell(p, rect, ch)

    def sleeve(self, p, rect, seed, until=0):
        glass = sight_glass(round(rect.width()), round(rect.height()), seed)
        if self.active_motion or self.last < until:
            self.add(rect, lambda painter, now: painter.drawPixmap(rect.topLeft(), glass),
                     math.inf if self.active_motion else until)
        else:
            p.drawPixmap(rect.topLeft(), glass)

    def boiling(self, p, rect, percent, clearance=0):
        area = QRectF(rect)
        area.setWidth(rect.width() * max(0, min(100, percent or 0)) / 100 - clearance)
        if area.width() < 2:
            return
        if self.active_motion:
            self.add(area, lambda painter, now: boil(painter, area, now))
        else:
            boil(p, area, None)

    def meter(self, p, box, row, ticks, x, y, width, color):
        period = row['window_minutes']
        text = row['clock_text']
        start = self.reset_at.get(period, -math.inf)

        def paint(painter, now):
            elapsed = now - start
            fill = min(1, elapsed / 0.4)
            countdown_gauge(painter, box, row['time_left_percent'], ticks, 1 - (1 - fill) ** 3)
            percent = row['remaining_percent']
            if percent is not None and elapsed < 0.5:
                percent *= 1 - (1 - elapsed / 0.5) ** 3
            piston(painter, x, y, width, percent, ticks, row['alert_level'], color)

        resetting = self.enabled and self.last < start + 0.5
        if resetting:
            self.add(
                box.adjusted(-4, -4, 4, 4).united(QRectF(x - 8, y - 12, width + 13, 27)), paint, start + 0.5
            )
        else:
            paint(p, self.last)
        if resetting:

            def rising(painter, now):
                area = QRectF(
                    x, y, width * (row['remaining_percent'] or 0) / 100 * min(1, (now - start) / 0.5) - 6, 8
                )
                boil(painter, area, now)

            self.add(QRectF(x, y, width, 8), rising, start + 0.5)
        else:
            self.boiling(p, QRectF(x, y, width, 8), row['remaining_percent'], 6)
        self.sleeve(p, QRectF(x, y, width, 8), ticks, start + 0.5 if resetting else 0)
        self.counter(
            p,
            QRectF(box.center().x() - 8.5, box.center().y() - 6, 27.5, 12),
            period,
            text,
            clock_seconds(text) if text != '—' else None,
            cover_until=start + 0.5 if resetting else 0,
        )
