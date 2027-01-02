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

import label_layout as labels
import steam_material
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
    # 滚筒暖金色漆面，随圆柱曲面向两端受油污压暗，中间呈压印金光。
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for stop, color in (
        (0, '#684a26'),
        (0.20, '#ba9350'),
        (0.40, '#f0ce80'),
        (0.56, '#ffe69e'),
        (0.78, '#b68c48'),
        (1, '#624220'),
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
    big = rect.height() >= 30
    # 深底投影 + 左上暖金高光脊线，还原经典机械滚筒的凸起压印质感。
    p.setPen(QColor('#070402'))
    p.drawText(rect.translated(0.75 if big else 0.4, 1.35 if big else 0.92), Qt.AlignCenter, text)
    p.setPen(QColor('#fff0c2' if big else '#e5d3ae'))
    p.drawText(rect.translated(-0.45 if big else -0.24, -0.75 if big else -0.46), Qt.AlignCenter, text)
    p.setPen(ink)
    p.drawText(rect, Qt.AlignCenter, text)
    p.save()
    p.setBrushOrigin(rect.topLeft() + P(11 * ord(text[0]) if text else 0, 0))
    p.setOpacity(0.22 if big else 0.20)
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

    # 滚筒右侧齿轮刻度小横线随数字一同转动，表窗玻璃保持静止。
    p.setPen(Qt.NoPen)
    big = rect.height() >= 30
    tick_w = 2.8 if big else 2.2
    tick_h = 1.55 if big else 1.8
    p.setBrush(QColor(206, 186, 142, 168) if big else QColor(168, 162, 148, 130))
    sh_px = round(-direction * prog * rect.height()) % 4
    for idx, ty in enumerate(range(int(rect.top()) - 4 + sh_px, int(rect.bottom()) + 2, 4)):
        w_tick = tick_w + (1.0 if big and idx % 3 == 0 else 0.0)
        p.drawRect(QRectF(rect.right() - w_tick, ty, w_tick, tick_h))

    # Enamel numerals roll beneath the fixed glass.
    num_col = enamel(rect)
    # 等待动画直接画在普通 QPainter 上，需同时检查当前和下一位。
    face = font(min(rect.height() * 0.83, rect.width() * 1.44))
    p.setFont(labels.direct(face, curr_d + (next_d or '')))
    h = rect.height()
    if next_d is not None and prog > 0.0:
        dy = -direction * prog * h
        raised_digit(p, rect.translated(-1.4 if big else -1, dy), curr_d, num_col)
        raised_digit(p, rect.translated(-1.4 if big else -1, dy + direction * h), next_d, num_col)
        seam_y = (rect.bottom() if direction > 0 else rect.top()) + dy
        p.setPen(QPen(QColor(4, 5, 6, 235), 1.3))
        p.drawLine(P(rect.left(), seam_y), P(rect.right(), seam_y))
    else:
        raised_digit(p, rect.translated(-1.4 if big else -1, 0), curr_d, num_col)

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


@lru_cache(maxsize=64)
def drum_tile(ch, width, height):
    """缓存单只大号金属凹框黑底滚筒，保留金色凸字与右侧刻度齿。"""
    pix = QPixmap(math.ceil((width + 6) * 2), math.ceil((height + 6) * 2))
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(3, 3, width, height)
        inset(p, box, 1.5)
        draw_drum(p, box, ch)
    return pix


def speed_drum_slots(box, count):
    """独立凹框大滚筒布局：左起第一只外框紧贴面板左边距，末位前留小数铆钉位。"""
    gap = 5.0
    decimal_gap = 11.0
    width = (box.width() - gap * (count - 2) - decimal_gap) / count
    rects = []
    x = box.left()
    for i in range(count):
        rects.append(QRectF(x, box.top(), width, box.height()))
        x += width + (decimal_gap if i == count - 2 else gap)
    decimal_x = rects[-2].right() + decimal_gap / 2
    return rects, decimal_x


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
        p.setFont(labels.direct(font(12), '!?'))
        p.setPen(QColor('#83100a' if state == 'mismatch' else '#683602'))
        p.drawText(QRectF(10, -18, 10, 14), Qt.AlignCenter, '!' if state == 'mismatch' else '?')
    p.restore()


@lru_cache(maxsize=1)
def chipped_paint():
    image = steam_material.image('steam-chips.png')
    if image is None:
        tile = QPixmap(str(Path(__file__).with_name('steam-chips.png')))
        tile.setDevicePixelRatio(3)
    else:
        tile = QPixmap.fromImage(image)
    return QBrush(tile)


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
        width = max(w, labels.advance(face,text) + 1)
        p.scale(w / width, 1)
        labels.draw(p, QRectF(0, 0, width, h), flags, text)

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

    bevel = 0.65 if face.pixelSize() >= 13 else 0.46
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
    def __init__(self, layer, scene=None):
        super().__init__(layer)
        # 完整绘制时复用上一帧的铭文，结束后只保留本帧用到的文字和读数。
        self._previous = scene.stamps if scene is not None else {}
        self._stamps = {}
        if scene is not None:
            scene.stamps = self._stamps

    def setFont(self, face):
        if face.weight() < QFont.Bold:
            face = QFont(face)
            face.setWeight(QFont.Bold)
        super().setFont(face)

    def drawText(self, *args):
        if len(args) == 3 and isinstance(args[0], QRectF):
            rect, flags, text = args
            color = self.pen().color()
            if not rect.isEmpty() and color.lightness() < 130 and rect.height() <= 58 and rect.width() <= 330:
                scale = self.deviceTransform().m11()
                key = (
                    text,
                    self.font(),
                    color.rgba(),
                    rect.width(),
                    rect.height(),
                    flags,
                    max(2, round(scale * 2) / 2),
                )
                pix = self._stamps.get(key)
                if pix is None:
                    pix = self._previous.get(key)
                    if pix is None:
                        pix = stamped_label(*key)
                    self._stamps[key] = pix
                self.save()
                self.setRenderHint(QPainter.SmoothPixmapTransform)
                self.drawPixmap(rect.topLeft(), pix)
                self.restore()
                return
        if len(args)==3 and isinstance(args[0],QRectF):
            return labels.draw(self,*args)
        return super().drawText(*args)


@lru_cache(maxsize=3)
def steel_texture(name='steam-steel.jpg'):
    image = steam_material.image(name)
    return image if image is not None else steam_material.decode_steel(Path(__file__).with_name(name))


@lru_cache(maxsize=1)
def grain():
    image = steam_material.image('steam-grain.png')
    if image is None:
        image = QImage(str(Path(__file__).with_name('steam-grain.png')))
        image.setDevicePixelRatio(1.65)
    return QBrush(image)


@lru_cache(maxsize=1)
def oxidation():
    # 八种固定锈斑按原始种子 0–7 横排，每格 96 个物理像素。
    image = steam_material.image('steam-rust.png')
    return QPixmap.fromImage(image) if image is not None else QPixmap(str(Path(__file__).with_name('steam-rust.png')))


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
    # 完整面板与 settled 读数共用四格独立凹框几何，胶囊窄窗保持三格紧凑滚筒。
    four = box.width() >= 90
    if four:
        rects, _ = speed_drum_slots(box, 4)
    else:
        slots, _ = drum_boxes(box, '00.0')
        rects = [slots[k] for k in (1, 0, -1)]
    phase_step = 2.5 if four else (3 + 1 / 3)
    for index, rect in enumerate(rects):
        inset(p, rect, 1.5)
        if now is None:
            draw_drum(p, rect, '–')
        else:
            pos = now * 3.6 + index * phase_step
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


@steam_material.art_cache(maxsize=8, variable_width=True)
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
    brushed_steel(p, box, 'steam-plates.jpg')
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
    for stop, color in ((0, '#795022'), (.26, '#e5b867'), (.42, '#fff2bb'),
                        (.58, '#ad7736'), (.83, '#e3ba73'), (1, '#735022')):
        g.setColorAt(stop, QColor(color))
    return g


@steam_material.art_cache(maxsize=1, brush=True)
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


def brushed_steel(p, box, name):
    p.save()
    g = QLinearGradient(box.topLeft(), box.bottomRight())
    for pos, color in ((0, '#b2afa5'), (.22, '#e8e4d6'), (.43, '#c4c5be'),
                       (.72, '#e1ded4'), (1, '#aaa9a3')):
        g.setColorAt(pos, QColor(color))
    p.fillRect(box, g)
    p.setOpacity(.27)
    image = steel_texture(name)
    p.drawImage(box, image, QRectF(steam_material.SOURCES[name].translated(-image.offset())))
    p.setOpacity(1)
    p.fillRect(box, patina())
    p.restore()


def shell(p, w, h, t, pill, compact, stops):
    p.save()
    outer = QRectF(1, 1, w - 2, h - 2)
    mask = QPainterPath()
    mask.addRoundedRect(outer, 4, 4)
    p.setClipPath(mask, Qt.IntersectClip)
    brushed_steel(p, outer, 'steam-steel.jpg')
    if not pill:
        rim = outer.adjusted(3, 3, -3, -3)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor('#514636'), 2))
        p.drawRoundedRect(rim, 3, 3)
        p.setPen(QPen(QBrush(brass(rim)), 1.2))
        p.drawRoundedRect(rim, 3, 3)
        for x in (8, w - 8):
            for y in (8, h - 8):
                bolt(p, x, y, 2.65)
    p.strokePath(mask, QPen(QColor('#464441'), 2))
    p.strokePath(mask, QPen(tint('#faf6e9', 130), 0.65))
    p.restore()


# 机芯采用同一模数，每枚轮的节圆半径为齿数的一半。
TRAIN = ((13, 13, 24, 0), (33, 13, 16, 0.5), (33, 31, 20, 0), (17, 31, 12, 0.5), (47, 13, 12, 0))


@steam_material.art_cache(maxsize=4)
def wheel_tile(teeth):
    r = teeth / 2
    side = int(r) + 2
    tile = QPixmap(side * 8, side * 8)
    tile.setDevicePixelRatio(4)
    tile.fill(Qt.transparent)
    path = QPainterPath()
    for i in range(teeth):
        for u, dr in ((-.5, -.95), (-.30, -.95), (-.16, .8), (.16, .8), (.30, -.95)):
            a = math.tau * (i+u) / teeth
            pt = P(math.cos(a)*(r+dr), math.sin(a)*(r+dr))
            (path.lineTo if path.elementCount() else path.moveTo)(pt)
    path.closeSubpath()
    path.addEllipse(P(), r*.70, r*.70)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(side, side)
        alloy = metal(path.boundingRect()) if teeth == 16 else brass(path.boundingRect())
        p.strokePath(path, QPen(QColor('#261b0b'), .75))
        p.fillPath(path, alloy)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint('#fff1bd', 205), .35))
        p.drawEllipse(P(), r*.79, r*.79)
        p.setPen(QPen(QBrush(alloy), r*.13))
        for _ in range(6):
            p.drawLine(P(), P(r*.76, 0))
            p.rotate(60)
        p.setBrush(alloy)
        p.setPen(QPen(QColor('#4d341a'), .5))
        p.drawEllipse(P(), r*.29, r*.29)
    return tile


@lru_cache(maxsize=1)
def movement_window():
    # 沿钢板下沿铣开缺口，露出半藏在外壳下的轮组，左侧和底部与机箱接缝齐平。
    cut = QPainterPath(P(-4, 10))
    cut.lineTo(6, 10)
    cut.cubicTo(16, 10, 13, 1, 24, 1)
    cut.lineTo(34, 1)
    cut.cubicTo(45, 1, 37, 12, 50, 14)
    cut.lineTo(54, 14)
    cut.lineTo(54, 22)
    cut.cubicTo(39, 26, 49, 38, 34, 40)
    cut.cubicTo(28, 40, 27, 43, 27, 46)
    cut.lineTo(14, 46)
    cut.cubicTo(14, 35, 7, 34, -4, 33)
    cut.closeSubpath()
    return cut


def movement(p, origin, angle):
    p.save()
    p.translate(origin)
    cut = movement_window()
    p.setClipPath(cut, Qt.IntersectClip)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    for x, y, teeth, phase in TRAIN:
        p.save()
        p.translate(x, y)
        p.rotate(((-1 if phase else 1) * angle * 24 + 360 * phase) / teeth)
        tile = wheel_tile(teeth)
        side = tile.width() / (2 * tile.devicePixelRatio())
        p.drawPixmap(P(-side, -side), tile)
        p.restore()
    # 蓝钢游丝和摆轮嵌在大轮内，跟随现有机芯时钟往复摆动。
    p.save()
    p.translate(13,13)
    p.rotate(38*math.sin(math.radians(angle*12)))
    p.setPen(QPen(QColor('#9ab7cf'),.55))
    p.setBrush(Qt.NoBrush)
    for i in range(3):
        r = 4 + 1.3*i
        p.drawArc(QRectF(-r,-r,2*r,2*r),20*16,315*16)
    p.setPen(QPen(QColor('#dac089'),1.2))
    p.drawLine(P(-8,0),P(8,0))
    p.restore()
    # 桥板固定在机壳上，不随轮组旋转。
    bridge = QPainterPath(P(0, 7))
    bridge.cubicTo(13, 6, 9, 19, 21, 20)
    bridge.cubicTo(31, 21, 26, 33, 44, 34)
    p.strokePath(bridge.translated(0, 1), QPen(tint('#070a0d', 198), 4.8))
    p.strokePath(bridge, QPen(QBrush(metal(bridge.boundingRect())), 3.4))
    p.strokePath(bridge.translated(0, -.7), QPen(tint('#fff5d4', 182), .55))
    for x, y, teeth, _ in TRAIN:
        if teeth >= 20:
            p.setPen(QPen(QColor('#6c4e23'), .55))
            p.setBrush(brass(QRectF(x-3, y-3, 6, 6)))
            p.drawEllipse(P(x,y), 3, 3)
            p.setBrush(QColor('#842038'))
            p.drawEllipse(P(x,y), 1.64, 1.64)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#ffc0ae'))
            p.drawEllipse(P(x-.6, y-.7), .54, .54)
        else:
            p.setPen(QPen(QColor('#a8bdc8'),.45))
            p.setBrush(QColor('#18334a'))
            p.drawEllipse(P(x,y),1.85,1.85)
            p.drawLine(P(x-1,y+.7),P(x+1,y-.7))
    p.fillPath(cut,tint('#1e2429',48))
    p.strokePath(cut, QPen(tint('#080808', 160), 3.5))
    p.restore()


def clockwork_ant(p, center, scale=1.0):
    p.save()
    p.translate(center)
    if scale != 1.0:
        p.scale(scale, scale)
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


def render_bubbles(height, frame):
    # The moving texture is only 120 logical pixels wide. Repeat it within the liquid mask.
    img = QImage(240, height * 2, QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(2)
    img.fill(Qt.transparent)
    rng = Random(1908 + height)
    with QPainter(img) as p:
        p.setRenderHint(QPainter.Antialiasing)
        for i in range(24 if height > 10 else 18):
            origin = rng.uniform(1, 119)
            u = (rng.random() + frame / steam_material.FRAME_COUNT * (1 + i % 3)) % 1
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


@lru_cache(maxsize=48)
def bubble_strip(height, frame):
    image = steam_material.bubble(height, frame)
    if image is None:
        image = render_bubbles(height, frame)
    tile = QPixmap.fromImage(image)
    tile._source = image
    return tile


def boil(p, rect, now):
    if rect.width() < 2:
        return
    p.save()
    p.setClipRect(rect, Qt.IntersectClip)
    p.setOpacity(0.50 if now is None else 0.71)
    tile = bubble_strip(round(rect.height()), int((now or 0) * 13) % steam_material.FRAME_COUNT)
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
        for k, c in (
            (0, '#040404'),
            (0.18, '#161719'),
            (0.49, '#353738'),
            (0.8, '#151618'),
            (1, '#050506'),
        ):
            g.setColorAt(k, QColor(c))
        painter.fillRect(bounds, g)
        # 大号窗口直接印刷浅色数字，避免做旧纹理、阴影和上下余字影响辨认。
        if height >= 27 and ch.isdigit():
            f = font(height * 0.88)
            painter.setFont(labels.direct(f, ch))
            painter.setPen(QColor('#fff2cf'))
            painter.translate(bounds.center())
            painter.scale(min(1, (width - 1) / labels.advance(f, ch)), 1)
            painter.drawText(QRectF(-20, -height / 2, 40, height), Qt.AlignCenter, ch)
            return pix
        painter.fillRect(bounds, grain())
        painter.fillRect(QRectF(0.1, height * 0.18, width, 0.55), tint('white', 45))
        painter.setPen(QColor('#dfc898'))
        f = font(height * (0.80 if ch.isdigit() else 0.69))
        painter.setFont(labels.direct(f,ch))
        painter.translate(bounds.center())
        painter.scale(min(1, (width - 0.1) / max(1, labels.advance(f,ch))), 1)
        if ch.isdigit():
            painter.setPen(enamel(QRectF(-18, -height / 2, 36, height)))
        raised_digit(painter, QRectF(-18, -height / 2, 36, height), ch, painter.pen())
        painter.resetTransform()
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
        labels.draw(p, rect, Qt.AlignCenter, ch)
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
    if rect.height()<27:
        p.fillRect(rect, worn_glass())


def level_height(percent, fill=1):
    # 时间直接按剩余秒数的百分比换算，不取整到小时或天。
    return 30 * max(0, min(100, (percent or 0) * fill)) / 100


@steam_material.art_cache(maxsize=2)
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
        p.setBrush(QColor('#222728'))
        p.setPen(QPen(QColor('#fff2bd'), .6))
        p.drawRoundedRect(frame.adjusted(1.6, 1.6, -1.6, -1.6), 3, 3)
        p.fillRect(QRectF(-18.5, -15.6, 5.5, 31.2), QColor('#080e10'))
        for i in range(2*ticks+1):
            y = 15 - 15*i/ticks
            p.setPen(QPen(QColor('#f2d397' if not i%2 else '#878273'), .86 if not i%2 else .5))
            p.drawLine(P(-12.6, y), P(-9 if not i%2 else -11, y))
        for y in (-11, 11):
            p.setPen(QPen(QColor('#98805a'), .7))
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


@steam_material.art_cache(maxsize=8, variable_width=True)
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


@steam_material.art_cache(maxsize=3, variable_width=True)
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
        for a in range(12, int(w)-8, 12):
            p.fillRect(QRectF(x+a, dy+1.5, 2.6, 2.3), QColor('#61462d'))
    for a in (x, x+w-6):
        roller = QRectF(a, y, 6, h)
        p.fillRect(roller, metal(roller, True))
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
            labels.draw(p, QRectF(x-21,v-4.5,17,9), Qt.AlignRight|Qt.AlignVCenter, f'{rate:.0f}')
    for i, item in enumerate(samples):
        u = x + (w*i/n if len(samples)>1 else w/2)
        p.drawLine(P(u,bottom),P(u,bottom+2))
        labels.draw(p, QRectF(u-11,bottom+1,22,9), Qt.AlignCenter, str(item.get('number',i+1)))
    p.restore()


@steam_material.art_cache(maxsize=4, variable_width=True)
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


# 纯黑四位机械速率滚筒（左对齐面板边距，三位整数不足置 0 + 一位小数）与紧凑副仪表行高。
SPEED_HEIGHT = 57
RULER_HEIGHT = 50
SPEED_WINDOW = QRectF(18, 2, 150, 51)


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


def meter_brass(box):
    g = QLinearGradient(box.topLeft(), box.bottomRight())
    for stop, color in ((0, '#56391f'), (.26, '#bd9355'), (.42, '#f5db9c'),
                        (.58, '#8d6336'), (.83, '#c8a165'), (1, '#513620')):
        g.setColorAt(stop, QColor(color))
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


def cache_thermometer(p, plaque, session, ui):
    """固定 60%–100% 刻度，低于下限时只保留红色球泡，缺测时完全留空。"""
    p.save()
    p.translate(plaque.topLeft())
    w, h = plaque.width(), plaque.height()
    bounds = QRectF(0, 0, w, h)
    p.setPen(QPen(QColor('#60452b'), 0.9))
    p.setBrush(meter_brass(bounds))
    p.drawRoundedRect(bounds, 2, 2)
    p.setPen(QPen(QColor('#886a40'), 0.6))
    p.setBrush(ivory(bounds))
    p.drawRect(bounds.adjusted(1.7, 1.7, -1.7, -1.7))
    p.setPen(QColor('#382816'))
    p.setFont(font(10.5))
    labels.draw(p, QRectF(6, 0.5, 64, 13), Qt.AlignLeft | Qt.AlignVCenter, ui('缓存命中'))
    p.setFont(font(12.5))
    labels.draw(
        p, QRectF(w - 62, 0.5, 56, 13), Qt.AlignRight | Qt.AlignVCenter, session['cache_hit_text']
    )

    # 主刻度每 10%，分刻度每 2%。刻度和液柱使用同一段有效管长。
    start, end, y = 18, w - 10, h - 6.5
    p.setFont(font(7.2))
    for i in range(21):
        x = start + (end - start) * i / 20
        major = i % 5 == 0
        p.setPen(QPen(QColor('#4e3924'), 0.9 if major else 0.55))
        p.drawLine(P(x, y - 3.0), P(x, y - (6.0 if major else 4.6)))
        if major:
            labels.draw(p, QRectF(x - 10, y - 14.5, 20, 8.5), Qt.AlignCenter, str(60 + i * 2))

    bulb = P(10, y)
    tube = QRectF(bulb.x(), y - 2.6, end - bulb.x() + 2.6, 5.2)
    p.setPen(QPen(QColor('#65533e'), 0.8))
    p.setBrush(QColor('#d3c3a5'))
    p.drawRoundedRect(tube, 2.6, 2.6)
    p.drawEllipse(bulb, 4.6, 4.6)
    percent = session.get('cache_hit_percent')
    if percent is not None:
        level = start + (end - start) * max(0, min(1, (percent - 60) / 40))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#9c271b'))
        p.drawEllipse(bulb, 3.6, 3.6)
        if percent >= 60:
            p.drawRoundedRect(QRectF(bulb.x(), y - 1.55, level - bulb.x(), 3.1), 1.5, 1.5)
    p.setPen(Qt.NoPen)
    p.setBrush(tint('#fff8df', 175))
    p.drawEllipse(bulb - P(1.2, 1.4), 1.2, 0.8)
    p.fillRect(tube.adjusted(5, 1.1, -2, -3.3), tint('#fffdf6', 128))
    p.restore()


def fare_window(p, rect, label, selected):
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
    # 中英文与小数位按整行排版，长金额仅横向收窄，两个窗共用同一基线。
    width = metrics.horizontalAdvance(label)
    p.setClipRect(face, Qt.IntersectClip)
    p.translate(face.center().x(), 0)
    p.scale(min(1, (face.width() - 4) / max(1, width)), 1)
    x = -width / 2
    p.setPen(QColor(IRON))
    if match:
        left = x + metrics.horizontalAdvance(label[: match.start(1)])
        right = x + metrics.horizontalAdvance(label[: match.end(1)])
        p.fillRect(QRectF(left, face.top(), right - left, face.height()), tint('#a35425', 25))
        ink = QLinearGradient(left, 0, right, 0)
        for pos, color in ((0, IRON), (0.001, '#8b271c'), (0.999, '#8b271c'), (1, IRON)):
            ink.setColorAt(pos, QColor(color))
        p.setPen(QPen(QBrush(ink), 1))
    QPainter.drawText(p, P(x, face.center().y() + metrics.capHeight() / 2), label)
    p.restore()


@lru_cache(maxsize=1)
def watch_face():
    tile = QPixmap(100, 100)
    tile.setDevicePixelRatio(2)
    tile.fill(Qt.transparent)
    with QPainter(tile) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(25, 27)
        p.setPen(QPen(QColor('#412b17'), 0.8))
        p.setBrush(brass(QRectF(-3.8, -26, 7.6, 6)))
        p.drawRoundedRect(QRectF(-3.8, -26, 7.6, 5.5), 1, 1)
        for i in (-2, 0, 2):
            p.drawLine(P(i * 1.0, -25.2), P(i * 1.0, -22))
        frame = QRectF(-21.5, -21.5, 43, 43)
        for r, paint in ((21.5, brass(frame)), (19, ivory(frame))):
            p.setBrush(paint)
            p.drawEllipse(P(), r, r)
        knurl(p, 20.7, 68)
        p.setFont(labels.direct(font(7.5), "0123456789"))
        for i in range(60):
            a = dial_vector(6 * i)
            p.setPen(QPen(QColor('#3c3125'), 0.85 if i % 5 == 0 else 0.42))
            p.drawLine(a * 17.8, a * (15.2 if i % 5 == 0 else 16.5))
            if i % 15 == 0:
                pt = a * 11.8
                p.drawText(QRectF(pt.x() - 6.5, pt.y() - 4, 13, 8), Qt.AlignCenter, str(i or 60))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint('#755022', 140), 0.5))
        p.drawEllipse(P(), 8.8, 8.8)
        for i in range(12):
            a = dial_vector(i * 30)
            p.drawLine(a * 8.8, a * 7.6)
    return tile


def stopwatch(p, ms):
    # 使用已有快照中的毫秒数。外针每分钟一圈，内针每小时一圈。
    p.drawPixmap(P(0, 0), watch_face())
    if ms is None:
        return
    center = P(25, 27)
    for period, radius, color, width in ((3600000, 9.0, '#1b3a50', 1.8), (60000, 16.5, '#962e20', 1.0)):
        axis = dial_vector(360 * (ms % period) / period)
        p.setPen(QPen(QColor(color), width))
        p.drawLine(center - axis * 2.8, center + axis * radius)
    bolt(p, 25, 27, 2.0)


def time_rulers(p, box, entries, ui):
    # 左侧满高怀表，本轮标题与时长排在怀表右侧；再向右为三行单列横向标尺。
    p.save()
    p.translate(box.topLeft())
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    stopwatch(p, entries[0][1])
    name, _, text = entries[0]
    title = ui(name)
    p.setPen(QColor('#48331f'))
    p.setFont(font(11))
    labels.draw(p, QRectF(51, 7, 54, 15), Qt.AlignLeft | Qt.AlignVCenter, title)
    p.setPen(QColor(IRON))
    p.setFont(font(14 if labels.advance(font(14), text) <= 54 else 11.5))
    labels.draw(p, QRectF(51, 23, 56, 19), Qt.AlignLeft | Qt.AlignVCenter, text)

    panel = QRectF(110, 2, box.width() - 113, box.height() - 4)
    p.setPen(QPen(QColor('#5d4324'), 0.85))
    p.setBrush(ivory(panel))
    p.drawRoundedRect(panel, 2, 2)
    maximum = max([ms for _, ms, _ in entries[1:] if ms is not None] + [1])
    x, span = 179, panel.right() - 179 - 46
    for i, (label, ms, value) in enumerate(entries[1:]):
        y = 3.0 + i * 14.5
        if i:
            p.fillRect(QRectF(panel.left() + 2, y, panel.width() - 4, 0.65), tint('#775433', 105))
        caption = ui(label)
        p.setPen(QColor('#48331f'))
        p.setFont(font(10 if labels.advance(font(10), caption) <= 63 else 8.8))
        labels.draw(p, QRectF(panel.left() + 5, y, 64, 14), Qt.AlignVCenter | Qt.AlignLeft, caption)
        p.setPen(QColor('#132733'))
        p.setFont(font(11.5))
        labels.draw(p, QRectF(x + span + 3, y, panel.right() - (x + span + 6), 14), Qt.AlignVCenter | Qt.AlignRight, value)
        base = y + 11.2
        p.setPen(QPen(QColor('#604523'), 0.65))
        p.drawLine(P(x, base), P(x + span, base))
        for j in range(21):
            u = x + span * j / 20
            p.drawLine(P(u, base), P(u, base - (4.6 if j % 5 == 0 else 2.5)))
        if ms is not None:
            u = x + span * ms / maximum
            p.setBrush(brass(QRectF(u - 3.0, base - 6.4, 6.0, 7.2)))
            p.setPen(QPen(QColor('#67421a'), 0.72))
            p.drawPolygon(
                QPolygonF(
                    [P(u - 3.0, base - 6.4), P(u + 3.0, base - 6.4), P(u + 3.0, base - 2.6), P(u, base + 0.8), P(u - 3.0, base - 2.6)]
                )
            )
            p.fillRect(QRectF(u - 0.55, base - 5.6, 1.1, 4.0), QColor('#a3291b'))
    p.restore()


class Scene(LayerScene):
    motion_key = 'steam_motion'
    textures = (worn_glass, aged_lens, chipped_paint, steel_texture, drum_tile,
                grain, oxidation, gear_raster, wheel_tile, steel_blank, bubble_strip, glyph_strip, gauge_face, patina,
                sight_glass, paper_surface, recorder_glass, trace_image, watch_face,
                steam_material.cached_materials, steam_material.bubble_pixels)

    def __init__(self):
        super().__init__()
        self.drums = DrumRollState()
        self.stamps = {}
        self.clocks = {}
        self.angle = 0
        self.fast_until = -math.inf
        self.source = None
        self._plate_key = self._plate_after = self._plate_job = None

    def sync_backdrop(self, pool):
        # 等布局稳定后再映射，不在收放过程中保存过渡尺寸。
        key = self.backdrop[0] if self.backdrop else None
        # 同尺寸收起再展开时，LayerScene 也会创建一个新的底板键。
        if key is not self._plate_key:
            if self._plate_job is not None:
                self._plate_job.cancel()
                self._plate_job = None
            self._plate_key = key
            self._plate_after = time.monotonic() + 2 if key else None
        elif self._plate_after is not None and time.monotonic() >= self._plate_after:
            self._plate_after = None
            self._plate_job = pool.submit(steam_material.map_backdrop, key, self.backdrop[1].toImage())
        elif self._plate_job is not None and self._plate_job.done():
            job, self._plate_job = self._plate_job, None
            if not job.cancelled():
                image = job.result()
                if image is not None:
                    self.backdrop = key, steam_material.texture(image)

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
        if layout.cost_title.height:
            top = layout.cost_title.top
            origin = P(10, top - 3)
            cut = movement_window().translated(origin)
            p.strokePath(cut.translated(0,.7), QPen(tint('#fff6df',185),2.1))
            p.strokePath(cut, QPen(QColor('#454340'),1.35))
            p.fillPath(cut, QColor('#161b20'))
            if self.moving:
                self.add(cut.boundingRect().adjusted(-2,-2,2,2),
                         lambda painter, now: movement(painter, origin, self.angle))
            else:
                movement(p, origin, self.angle)
            if clear:
                clockwork_ant(p, P(w-34, top+18))
                return
            # 铭牌与表壳共用拉丝钢面，单独绘制黄铜蚂蚁，避免锈斑覆盖入口。
            plate_box = QRectF(64, top - 1, w - 78, 39)
            p.save()
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            brushed_steel(p, plate_box, 'steam-nameplate.jpg')
            p.setPen(QPen(QColor('#61574b'), .85))
            p.setBrush(Qt.NoBrush)
            p.drawRect(plate_box)
            p.setPen(QPen(tint('#fff5d7', 181), .75))
            p.drawRect(plate_box.adjusted(1,1,-1,-1))
            clockwork_ant(p, P(w-34, top+18))
            p.restore()

    def instruments(self, p, y, turn, session, count, spinning, ui):
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        self.clocks.pop('pressure', None)
        readout = SPEED_WINDOW.translated(0, y)
        if spinning:
            self.spin(p, readout)
        elif turn.get('first_wait'):
            inset(p, readout, 2.0)
        else:
            self.number(p, readout, turn['speed_value'].removeprefix('~'))

        self.session_plate(p, y, session, count, ui)
        p.restore()

    def session_plate(self, p, y, session, count, ui):
        # 右侧副仪表板与左侧滚筒窗等高对齐：上置横向温度计，下置小型次级轮数计。
        panel = QRectF(178, y, 154, 55)
        p.drawPixmap(panel.topLeft() - P(2, 2), steel_blank(panel.width(), panel.height(), True))
        cache_thermometer(p, panel.adjusted(5, 3, -5, -18), session, ui)

        # 三位起步的小号次级滚筒，与左侧大号纯黑主速率滚筒形成明确主次对比。
        text = str(count).zfill(3) if count is not None else '—'
        height = 15
        row_y = panel.top() + 38
        p.setPen(QColor(IRON))
        if ui.en:
            unit = 'turn' if count == 1 else 'turns'
            unit_width = 33
            width = min(len(text) * 0.60 * height, panel.width() - unit_width - 52)
            drums = QRectF(panel.right() - 7 - unit_width - 4 - width, row_y, width, height)
            p.setFont(font(10.5))
            labels.draw(p, QRectF(panel.left() + 8, row_y, 38, height),
                        Qt.AlignLeft | Qt.AlignVCenter, 'Done')
            self.counter(p, drums, 'turns', text, count)
            labels.draw(p, QRectF(drums.right() + 4, row_y, unit_width, height),
                        Qt.AlignLeft | Qt.AlignVCenter, unit)
        else:
            unit = ui('轮')
            unit_width = 15
            width = min(len(text) * 0.60 * height, panel.width() - unit_width - 58)
            drums = QRectF(panel.right() - 8 - unit_width - 4 - width, row_y, width, height)
            p.setFont(font(11))
            labels.draw(p, QRectF(panel.left() + 8, row_y, 44, height),
                        Qt.AlignLeft | Qt.AlignVCenter, ui('已完成'))
            self.counter(p, drums, 'turns', text, count)
            labels.draw(p, QRectF(drums.right() + 4, row_y, unit_width, height),
                        Qt.AlignCenter, unit)

    def spin(self, p, box):
        self.drums = DrumRollState()
        if self.roll:
            self.add(box.adjusted(-3, -3, 3, 3), lambda painter, now: waiting(painter, box, now))
        else:
            waiting(p, box, None)

    def number(self, p, box, text):
        if not re.fullmatch(r'\d+\.\d', text):
            self.drums = DrumRollState()
            # 无有效速率读数时保留四只独立凹框纯黑滚筒（暖金短横「– – – · –」+ 铆钉），
            # 防止左侧仪表留白，同时与真实 000.0 读数区分。
            rects, decimal = speed_drum_slots(box, 4)
            bolt(p, decimal, box.bottom() - 6.5, 2.7)
            for rect in rects:
                p.drawPixmap(rect.topLeft() - P(3, 3), drum_tile('–', rect.width(), rect.height()))
                p.fillRect(rect, worn_glass())
            return
        whole, _, frac = text.partition('.')
        display = f'{whole.zfill(3)}.{frac}'
        state = self.drums
        state.sync(display, self.last, self.roll)
        # 整数位默认三位（不足置 0，满千自动扩位）+ 一位小数，每只滚筒独立凹框并带金色凸字与侧面刻度齿。
        chars = display.replace('.', '')
        rects, decimal = speed_drum_slots(box, len(chars))
        bolt(p, decimal, box.bottom() - 6.5, 2.7)
        for i, (ch, rect) in enumerate(zip(chars, rects)):
            key = len(chars) - 2 - i
            slot = state.slots.get(key)
            if slot and self.last < slot.start + ROLL_SECONDS:
                inset(p, rect, 1.5)
                until = slot.start + ROLL_SECONDS

                def paint(painter, now, b=rect, s=slot):
                    draw_drum(painter, b, s.previous, s.target, s.progress(now), s.direction)
                    painter.fillRect(b, worn_glass())

                self.add(rect.adjusted(-1, -1, 1, 1), paint, until)
                self.fast_until = max(self.fast_until, until)
            else:
                p.drawPixmap(rect.topLeft() - P(3, 3), drum_tile(ch, rect.width(), rect.height()))
                p.fillRect(rect, worn_glass())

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
