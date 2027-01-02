"""Forest Pixel: crisp scenery, sprites and measured data in logical Qt coordinates."""

import math
import time
from functools import lru_cache

from PySide6.QtCore import QPointF as P, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QImage, QPainter, QPen, QPixmap

import forest_sprites as art
from skin_scene import LayerScene, remaining_arcs, tint

INK = '#08170e'
LEAF = '#82f795'
GOLD = '#f6d56b'


def px(p, x, y, w, h, c):
    p.fillRect(QRectF(round(x), round(y), round(w), round(h)), QColor(c))


@lru_cache(maxsize=144)
def bitmap(grid, colors):
    """Keep a single texel per sprite cell. Qt nearest-neighbour sampling handles the DPI."""
    colors = dict(colors)
    image = QImage(max(map(len, grid)), len(grid), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    for y, row in enumerate(grid):
        for x, key in enumerate(row):
            if key != '.':
                image.setPixelColor(x, y, QColor(colors[key]))
    return QPixmap.fromImage(image)


def sprite(p, grid, colors, x, y, width, height=None):
    image = bitmap(grid, tuple(colors.items()))
    if height is None:
        height = width * image.height() / image.width()
    p.drawPixmap(
        QRectF(round(x - width / 2), round(y - height / 2), round(width), round(height)),
        image,
        QRectF(image.rect()),
    )


def icon(p, kind, center, size, ink=None, now=0):
    kind = {'collapse': 'close', 'coin': 'cost'}.get(kind, kind)
    colors, grid = art.ICONS[kind]
    if kind == 'cost' and ink:
        colors = dict(colors, Y=ink, W=ink)
    if kind == 'tool' and ink:
        colors = dict(colors, S=ink, s=QColor(ink).darker(142).name())
    if kind == 'status' and ink:
        colors = dict(colors, Y=ink)
    p.save()
    p.translate(center)
    if kind == 'tool' and int(now * 2) % 2:
        p.rotate(-38)
    sprite(p, grid, colors, 0, 0, size)
    p.restore()


def lock_icon():
    image = QPixmap(20, 20)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        icon(p, 'lock', P(10, 10), 19)
    return QIcon(image)


def number_geometry(value, box):
    # The fractional digit never moves, even when the rate reaches three figures.
    pitch = min((box.width() - 1) / 40, box.height() / 12)
    dot = box.right() - 16 * pitch
    n = len(value.partition('.')[0])
    step = min(12 * pitch, (dot - box.left()) / max(1, n))
    return dot - n * step, step, pitch


def draw_number(p, box, value):
    x, step, pitch = number_geometry(value, box)
    for ch in value:
        grid = art.DIGITS[ch]
        if ch == '.':
            step = 12 * pitch
        w, h = len(grid[0]) * step / 12, len(grid) * pitch
        sprite(p, grid, art.DIGIT_COLORS, x + w / 2, box.center().y() + 6 * pitch - h / 2, w, h)
        x += w + step / 12


def stepped(p, box, color, cut=3):
    x, y, w, h = box.getRect()
    px(p, x + cut, y, w - 2 * cut, h, color)
    px(p, x, y + cut, cut, h - 2 * cut, color)
    px(p, x + w - cut, y + cut, cut, h - 2 * cut, color)
    if cut > 2:
        for dx in (x + 1, x + w - cut):
            for dy in (y + 1, y + h - cut):
                px(p, dx, dy, cut - 1, cut - 1, color)


def frame(p, box, t, fill, edge=None):
    stepped(p, box, t['ink'], 5)
    stepped(p, box.adjusted(2, 2, -2, -2), edge or t['border'], 4)
    stepped(p, box.adjusted(3, 3, -3, -3), fill, 3)
    px(p, box.left() + 6, box.top() + 3, box.width() - 12, 1, '#2a5e3f')
    px(p, box.left() + 6, box.bottom() - 4, box.width() - 12, 1, '#0e2618')


def tile(p, box, t, fill, edge):
    frame(p, box, t, t['tile'], edge)
    if fill.alpha() != t['tile_alpha']:
        stepped(p, box.adjusted(2, 2, -2, -2), fill, 3)
    for x, y in ((box.right() - 7, box.top() + 6), (box.left() + 7, box.bottom() - 6)):
        sprite(p, art.LEAF_A, art.PETAL_CMAP, x, y, 6)


def chip(p, box, t, color, badge):
    if badge:
        stepped(p, box, color, 2)
        return
    stepped(p, box, INK, 3)
    stepped(p, box.adjusted(1, 1, -1, -1), tint(color, 135), 2)
    stepped(p, box.adjusted(2, 2, -2, -2), t['surface'], 1)
    px(p, box.left() + 3, box.top() + 2, box.width() - 6, 1, tint(color, 110))


def firefly(p, x, y, bright=True):
    px(p, x - 3, y - 3, 6, 6, tint('#f6eb7a', 85 if bright else 35))
    px(p, x - 1, y - 1, 2, 2, '#fffad0' if bright else '#bcb965')


def canopy(p, w, compact=False, shift=0):
    for i, x in enumerate(range(7, int(w) - 9, 4)):
        depth = 2 + int(2 + 2 * math.sin(i * 0.61)) + (3 * i % 4)
        if compact or x > w - 97:
            depth = min(4, depth)
        for dy, c in ((0, '#1e4d31'), (2, '#317a49'), (5, '#54b86b')):
            if depth > dy:
                px(p, x, 4 + shift, 4, depth - dy, c)
        if i in (13, 28, 51):
            px(p, x, 4 + depth + shift, 3, 3, '#e96657')


def pine(p, x, y, s, color):
    px(p, x - s, y - 10 * s, 2 * s, 10 * s, color)
    for row, width in enumerate((1, 2, 3, 2, 3, 4, 3, 4, 5)):
        px(p, x - width * s, y - (11 - row) * s, 2 * width * s, s, color)


def shell(p, w, h, t, pill, compact, stops):
    p.setRenderHint(QPainter.Antialiasing, False)
    if pill:
        # 两像素为一级，折角与箭头使用相同的像素步长。
        for inset, color in ((0, INK), (2, t['border']), (4, t['surface'])):
            for y, cut in enumerate((12, 8, 6, 4, 2, 2)):
                dx = inset + cut
                px(p, dx, inset + 2*y, w - 2*dx, 2, color)
                px(p, dx, h - inset - 2*y - 2, w - 2*dx, 2, color)
            px(p, inset, inset+12, w - 2*inset, h - 2*inset - 24, color)
        return
    frame(p, QRectF(0, 0, w, h), t, t['surface'])
    floor = stops[0]
    for cx in (0.28 * w, 0.76 * w):
        for i in range(0, int(min(floor - 12, 191)), 4):
            px(p, cx - i * 0.42, 5 + i, 19, 4, tint('#b9faaa', 13))
            px(p, cx - i * 0.42 + 21, 5 + i, 6, 4, tint('#b9faaa', 8))
    canopy(p, w, compact)
    for side in (0, 1):
        x = w - 9 if side else 9
        px(p, x, 7, 1, 27, '#45945c')
        for i in range(3):
            sprite(p, art.LEAF_A, art.PETAL_CMAP, x + (-1) ** i * 2, 11 + 8 * i, 5)
        for y in (7, h - 8):
            px(p, x - 3, y - 3, 6, 6, INK)
            px(p, x - 2, y - 2, 4, 4, t['border_hi'])
    if floor < h:
        px(p, 5, floor, w - 10, h - floor - 5, t['meadow'])
        for x in range(6, int(w) - 8, 4):
            height = 2 + (x // 4 * 7) % 4
            px(p, x, floor - 1, 4, 3, '#27633c')
            px(p, x, floor - height, 3, height, '#46a35f')
            px(p, x, floor - height, 2, 1, LEAF)
        for x in (29, w - 41):
            px(p, x, h - 11, 2, 5, '#e1ddbc')
            px(p, x - 2, h - 12, 6, 3, '#e46048' if x == 29 else GOLD)
        for x,grid in ((80, art.LEAF_A), (103, art.PETAL_A), (w-82, art.YELLOW_PETAL)):
            sprite(p, grid, art.PETAL_CMAP, x, h-9, 6)
        for x in range(11, int(w) - 10, 7):
            px(p, x, h - 6, 5, 2, '#533827')


def mushroom(p, center, signal, color, phase=None, *, sleep_time=None):
    x, y = center.x(), center.y() + 1
    if signal == 'retry':
        signal = 'uncertain'
    lit = signal != 'idle' or phase is not None
    if lit:
        glow = tint(color, 76 if phase is not None and int(phase / 0.6) % 2 else 44)
        stepped(p, QRectF(x - 16, y - 13, 32, 15), glow, 4)
        px(p, x - 9, y - 15, 18, 2, glow)
    cmap = {'K': INK, 'C': color if lit else '#375447', 'W': '#f4f6e2' if lit else '#b9ccb6'}
    sprite(p, art.MUSHROOM_BODY, cmap, x, y, 28)
    if signal == 'match' or phase is not None:
        step = int((phase or 0) * 3) % 2
        px(p, x - 13, y - 15 - step, 2, 2, LEAF)
        px(p, x + 10, y - 15 + step, 2, 2, GOLD)
    for side in (-1, 1):
        if not lit:
            px(p, x + side * 3 - 1, y + 5, 3, 1, INK)
        else:
            px(p, x + side * 3 - 1, y + 4, 2, 2, INK)
            if signal == 'match':
                px(p, x + side * 5 - 1, y + 6, 2, 1, '#ff8e9e')
            if signal in ('mismatch', 'likely_mismatch'):
                px(p, x + side * 4 - 1, y + (2 if signal == 'mismatch' else 3), 2, 1, INK)
    if signal in ('match', 'likely_match'):
        px(p, x - 1, y + 8, 2, 1, INK)
        for dx in (-2, 1):
            px(p, x + dx, y + 7, 1, 1, INK)
    else:
        px(p, x - 1, y + 7, 3, 1, INK)
    if not lit:
        for i, size in enumerate((5, 7)):
            rise = 0 if sleep_time is None else round(1.6 * math.sin(sleep_time * 2.2 - i * 0.8))
            sprite(p, ('#####', '...#.', '..#..', '.#...', '#####'), {'#': color},
                   x + 12 + i * 6, y - 8 - i * 6 - rise, size)
        return
    mark = {
        'uncertain': ('###', '..#', '.#.', '...', '.#.'),
        'mismatch': ('.#.', '.#.', '.#.', '...', '.#.'),
    }.get(signal)
    if mark:
        sprite(p, mark, {'#': color}, x + 14, y - 10, 5)


def bevel(p, rect, ink):
    p.fillRect(rect, QColor(ink))
    p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 2), QColor(ink).lighter(126))
    p.fillRect(QRectF(rect.left(), rect.bottom() - 2, rect.width(), 2), QColor(ink).darker(145))


def terrarium(p, track, percent, t):
    # Separators are decoration only. Preserve the exact category widths and hit targets.
    x, y, width, height = track.getRect()
    for i in range(1, 30):
        px(p, x + i * width / 30, y, 1, height, INK)
    filled = width * min(1, percent / 100)
    for dx in range(5, int(filled) - 1, 10):
        px(p, x + dx, y - 2, 2, 2, LEAF)
    p.setPen(QPen(QColor(t['danger'] if percent >= 95 else '#588657'), 1))
    p.setBrush(Qt.NoBrush)
    p.drawRect(track)
    if percent >= 95:
        sprite(p, ('.R.', '.R.', '.R.', '...', '.R.'), {'R': '#ff6b6b'}, track.right() - 5, y + 5, 6)
    elif filled > 5:
        sprite(
            p,
            ('..BB..G', 'BYYBB.G', 'BYBBBGG', '.GGGGG.'),
            art.DIGIT_COLORS,
            x + min(width - 6, filled),
            y,
            10,
        )


def fox_chart(p, runs, box, ink, t, selected, hover, latest, scene):
    p.save()
    p.setClipRect(box.adjusted(-7, -13, 8, 5), Qt.IntersectClip)
    for layer, col in enumerate(('#153623', '#235939')):
        for i in range(13):
            x = box.left() + i * 25 - 8 + layer * 8
            pine(p, x, box.bottom() + 3, 1 + (i * 5 % 7) / 4 - layer * 0.4, col)
    peak = min((pair for run in runs for pair in run), key=lambda pair: pair[1].y(), default=None)
    for run in runs:
        for j, (idx, pt) in enumerate(run):
            x, y = round(pt.x()), round(pt.y())
            left = round((run[j - 1][1].x() + x) / 2) if j else x - 5
            right = round((run[j + 1][1].x() + x) / 2) if j + 1 < len(run) else x + 5
            if j:
                last = round(run[j - 1][1].y())
                px(p, left - 1, min(y, last), 3, abs(y - last) + 3, ink)
            px(p, left, y, right - left, 4, QColor(ink).darker(145))
            px(p, left, y, right - left, 2, ink)
            for dx in range(left + 4, right - 1, 9):
                px(p, dx, y + 4, 2, 1 + dx % 3, QColor(ink).darker(135))
            px(p, x - 3, y - 2, 6, 6, INK)
            px(p, x - 2, y - 1, 4, 4, ink)
            if hover and idx == selected:
                px(p, x, y - 12, 1, 10, GOLD)
                px(p, x, y - 12, 6, 4, GOLD)
            elif idx == latest:
                delta = run[j - 1][1].y() - pt.y() if j else 0
                grid = art.FOX_UP if delta > 1 else art.FOX_DOWN if delta < -1 else art.FOX_RUN
                sprite(p, grid, art.FOX_CMAP, x - 6, y - 7, 18)
                if delta > 1:
                    sprite(p, art.LEAF_A, art.PETAL_CMAP, x - 20, y - 4, 5)
                    if scene.moving:

                        def chase(p, now):
                            for i in (0, 1):
                                firefly(
                                    p,
                                    x - 26 - 8 * i,
                                    y - 8 + round(2 * math.sin(now * 5 + i * 2)),
                                    int(now * 3 + i) % 2,
                                )

                        scene.add(QRectF(x - 38, y - 15, 17, 14), chase)
            elif peak and idx == peak[0]:
                sprite(p, art.BLOSSOM, {'W': GOLD, 'Y': LEAF}, x, y - 6, 6)
    p.restore()


@lru_cache(maxsize=2)
def perimeter(count):
    """Map uniform distances on the octagon to integer cells, from noon towards nine."""
    vertices = (
        (0, -17),
        (-10, -17),
        (-17, -10),
        (-17, 10),
        (-10, 17),
        (10, 17),
        (17, 10),
        (17, -10),
        (10, -17),
        (0, -17),
    )
    edges = [(a, b, math.hypot(a[0] - b[0], a[1] - b[1])) for a, b in zip(vertices, vertices[1:])]
    length = sum(d for _, _, d in edges)
    result = []
    for i in range(count):
        points = []
        for j in range(64):
            d = i * length / count + 2.65 + j * (length / count - 5.3) / 63
            for a, b, span in edges:
                if d <= span:
                    cell = tuple(round(v + (u - v) * d / span) for v, u in zip(a, b))
                    if not points or cell != points[-1][1]:
                        points.append((j / 63, cell))
                    break
                d -= span
        result.append(points)
    return result


@lru_cache(maxsize=48)
def dial_base(ticks, limits, green, track):
    img = QPixmap(40, 40)
    img.fill(Qt.transparent)
    with QPainter(img) as p:
        stepped(p, QRectF(2, 2, 36, 36), '#0d2216', 6)
        p.setPen(QPen(QColor('#20432b'), 1))
        p.drawRect(8, 8, 24, 24)
        for cells in perimeter(ticks):
            for _, (x, y) in cells:
                px(p, 19 + x, 19 + y, 3, 3, track)
        for cells, start in zip(perimeter(ticks), limits):
            for _, (x, y) in cells[start:]:
                px(p, 19 + x, 19 + y, 3, 3, green)
    return img


def tree_ring(p, box, percent, text, t, ticks, rise=1):
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    x, y = round(box.center().x()), round(box.center().y())
    fractions = remaining_arcs(percent, ticks)
    limits = []
    tip = None
    for i, (cells, fraction) in enumerate(zip(perimeter(ticks), fractions)):
        visible = fraction * max(0, min(1, rise * ticks - i))
        start = next((j for j, (u, _) in enumerate(cells) if visible > 0 and u >= 1 - visible), len(cells))
        limits.append(start)
        if tip is None and start < len(cells):
            tip = cells[start][1]
    p.drawPixmap(x - 20, y - 20, dial_base(ticks, tuple(limits), t['green'], t['track']))
    sprite(p, ('LG.GL', '.GGG.', '..g..'), art.DIGIT_COLORS, x, y - 20, 8)
    if rise < 1:
        sprite(p, art.BLOSSOM, {'W': GOLD, 'Y': '#ff8955'}, x, y - 21, 6)
    elif tip and percent < 100:
        # Put the ladybug outside the edge so it never fills the elapsed gap.
        u, v = tip
        sprite(p, ('.K.', 'RKR', 'RKR'), art.DIGIT_COLORS, x + u * 1.16, y + v * 1.16, 5)
    f = QFont('Consolas')
    f.setPixelSize(10)
    f.setBold(True)
    p.translate(x, y)
    p.scale(min(1, 26 / max(1, QFontMetricsF(f).horizontalAdvance(text))), 1)
    p.setFont(f)
    # 像素表盘本身始终是深色。
    p.setPen(QColor(t['fg'] if t['dark'] else '#eef9dc'))
    p.drawText(QRectF(-24, -8, 48, 16), Qt.AlignCenter, text)
    p.restore()


def squirrel(p, x, y, level, width=18, flip=0):
    if level == 'unknown':
        return
    p.save()
    p.translate(round(x), round(y))
    if flip:
        p.translate(0, -3 * math.sin(math.pi * flip))
        p.rotate(45 * round(8 * flip))
    if level == 'abundant':
        for dy, length in ((-2, 5), (1, 8), (4, 5)):
            px(p, -width / 2 - length, dy, length, 1, LEAF)
    grid = {'abundant': art.SQ_RUN, 'surplus': art.SQ_RUN, 'severe': art.SQ_KO}.get(level, art.SQ_SIT)
    sprite(p, grid, art.SQ_CMAP, 0, -2 if level == 'surplus' else 0, width)
    if width >= 16:
        if level == 'critical':
            sprite(p, ('.C.', 'CCC', '.C.'), art.SQ_CMAP, 8, -6, 4)
        elif level == 'normal':
            sprite(p, ('.WW', '.W.', 'WW.', 'WW.'), art.SQ_CMAP, 8, -7, 4)
        elif level == 'severe':
            for offset, c in ((-5, 'R'), (4, 'Y')):
                sprite(p, ('.' + c + '.', c * 3, '.' + c + '.'), art.SQ_CMAP, offset, -7, 4)
    p.restore()


def moss_bar(p, x, y, w, percent, count, color, track):
    p.save()
    end = w * max(0, min(100, percent or 0)) / 100
    for i in range(count * 2):
        a, b = round(w * i / (count * 2)), round(w * (i + 1) / (count * 2))
        px(p, x + a, y, b - a - 1, 8, track)
        if end > a:
            bevel(p, QRectF(x + a, y, min(end - a, b - a - 1), 8), color)
        if i and not i % 2:
            px(p, x + a - 2, y - 1, 3, 10, '#65492b')
            px(p, x + a - 2, y - 2, 3, 2, LEAF)
    p.restore()


def particles(p, w, height, distance, wind, tool, now, rain):
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    if rain:
        canopy(p, w, shift=round(1.5 * math.sin(rain * math.tau * 2)))
    for i in range(6):
        x = 10 if i % 2 == 0 else w - 10
        firefly(p, x, 41 + (height - 47) * ((i + 0.3) / 6), int(now / 0.7 + i) % 2)
    dormant = not wind and not tool
    n = 0 if dormant else 3 + round(6 * wind)
    for i in range(n + (12 if rain else 0)):
        burst = i >= n
        if burst:
            y = 15 + rain * (height - 20) * (0.45 + 0.05 * (i % 11))
            p.setOpacity(1 - rain**3)
        else:
            y = 19 + (distance * (1 + 0.09 * (i % 4)) + i * 73) % (height - 25)
            p.setOpacity(min(1, (height - y) / 8))
        sway = math.sin(y * 0.07 + i) * 2.3
        if tool:
            sway += math.sin(now * 3)
        x = min(13, 10 + sway)
        if i % 2:
            x = w - x
        back = int(distance / 12 + i) % 2
        grid = (
            art.PETAL_A if not back else art.PETAL_B,
            art.LEAF_A if not back else art.LEAF_B,
            art.BLOSSOM,
            art.LEAF_A,
            art.YELLOW_PETAL,
        )[i % 5]
        sprite(p, grid, art.PETAL_CMAP, x, y, 6 if len(grid[0]) > 2 else 4)
    p.restore()


def waiting(p, center, size, now):
    for i in range(3):
        firefly(
            p, center.x() + (i - 1) * size * 0.24, center.y() - (i % 2) * size * 0.12, int(now * 3) % 3 == i
        )


class Scene(LayerScene):
    motion_key = 'forest_motion'
    textures = (bitmap, dial_base)

    def __init__(self):
        super().__init__()
        self.distance = 0
        self.wind = 0
        self.tool = False

    def begin(self, options, snap, w, h, pixel_scale, widget_scale):
        if self.motion_key not in options:
            options = dict(options, forest_motion=options.get('margin_motion', True))
        self.tool = bool(snap['turn']['tool_active'])
        super().begin(options, snap, w, h, pixel_scale, widget_scale)

    def advance(self):
        now = time.monotonic()
        if self.moving:
            self.wind = max(0.08, min(1, (self.speed - 10) / 70))
            self.distance += min(0.15, now - self.last) * (13 + 53 * self.wind)
        self.last = now

    def scenery(self, p, w, h, t, pill, compact, layout):
        floor = layout.cost_title.top - 1 if (layout and layout.cost_title.height) else h
        self.draw_backdrop(p, w, h, t, pill, compact, (floor,), shell)
        if pill or h < 84:
            return
        top = max(self.reset_at.values(), default=-math.inf)
        height = max(56, min(floor, h - 8))

        def paint(painter, now):
            phase = (now - top) / 0.6 if now < top + 0.6 else 0
            particles(
                painter,
                w,
                height,
                self.distance,
                self.wind if self.moving or self.tool and self.enabled else 0,
                self.tool and self.enabled,
                now,
                phase if 0 < phase < 1 else 0,
            )

        if self.active_motion or self.enabled and self.last < top + 0.6:
            extra = [QRectF(w - 16, 10, 16, height - 8)]
            if self.last < top + 0.6:
                extra.append(QRectF(0, 0, w, 18))
            self.add(QRectF(0, 10, 16, height - 8), paint, math.inf if self.active_motion else top + 0.6,
                     extra=extra)
        else:
            paint(p, 0)

    def meter(self, p, box, row, count, t, x, y, w, color):
        start = self.reset_at.get(row['window_minutes'], -math.inf)
        remaining = row['remaining_percent']

        def draw(painter, now):
            elapsed = now - start
            tree_ring(
                painter, box, row['time_left_percent'], row['clock_text'], t, count, min(1, elapsed / 0.4)
            )
            moss_bar(painter, x, y, w, remaining, count, color, t['track'])
            if remaining is not None:
                pos = x + min(w - 10, max(16, w * remaining / 100))
                squirrel(
                    painter, pos, y + 3, row['alert_level'], flip=elapsed / 0.45 if elapsed < 0.45 else 0
                )

        if self.enabled and self.last < start + 0.45:
            self.add(
                box.adjusted(-4, -6, 4, 5).united(QRectF(x - 10, y - 13, w + 11, 28)), draw, start + 0.45
            )
        else:
            draw(p, self.last)
