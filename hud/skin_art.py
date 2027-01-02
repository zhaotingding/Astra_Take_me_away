"""Theme-specific painting inside the HUD's existing logical rectangles."""
from functools import lru_cache
import label_layout as labels
import skin_ocean as ocean
import skin_industrial as steam
import qt_scenes
from skin_scene import remaining_arcs, tint
import math
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainterPath, QPen, QPolygonF


def dialog_edge(theme, default='', *, frameless=False):
    edge = {
        'forest': 'border:2px solid #45945c;border-radius:0px;',
        'cosmos': 'border:1px solid rgba(133,167,220,0.22);border-radius:12px;',
        'ocean': 'border:1px solid rgba(11,111,168,0.35);border-radius:14px;',
        'pop': 'border:2px solid #161822;border-radius:10px;',
        'chamfer': 'border:1px solid #24738a;border-radius:4px;',
        'industrial': 'border:2px solid #474947;border-radius:3px;',
    }.get(theme.get('shell'), default)
    if not frameless and edge:
        # 原生有框 QDialog 为直角非透明窗口，保留直角避免四角内缩弧线与底层露白。
        return re.sub(r'border-radius:\d+px;', 'border-radius:0px;', edge)
    return edge


def cut_box(rect, cut):
    x, y, r, b = rect.getCoords()
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(a, c) for a, c in (
        (x+cut,y), (r-cut,y), (r,y+cut), (r,b-cut),
        (r-cut,b), (x+cut,b), (x,b-cut), (x,y+cut))]))
    path.closeSubpath()
    return path


def shell(p, w, h, radius, t):
    p.save()
    style = t['shell']
    pill = radius == h/2
    r = {'pixel': 6, 'industrial': 4, 'frost': 12,
         'paper': 10, 'pop': 12}.get(style, radius)
    if pill:
        r = 7 if style in ('pixel','industrial') else h/2
    pen = {'pixel': 2, 'industrial': 1.5, 'pop': 2, 'paper': 1.2}.get(style, 1)
    inset = pen/2 + .2
    rect = QRectF(inset, inset, w-2*inset, h-2*inset)
    if style == 'pop':
        rect.adjust(0, 0, -4, -4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t['border']))
        p.drawRoundedRect(rect.translated(4, 4), r, r)
    if style == 'chamfer':
        cut = min(10, h*.32) if pill else 11
        path = cut_box(rect, cut)
    else:
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
    grad = QLinearGradient(0, 0, 0, h)
    alpha = t['surface_alpha']
    grad.setColorAt(0, tint(t['surface'], alpha))
    grad.setColorAt(1, tint(t['bg'], min(255,alpha+14)))
    p.fillPath(path, grad)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(tint(t['border'], t['border_alpha']),pen))
    p.drawPath(path)
    p.setClipPath(path, Qt.IntersectClip)
    if style == 'chamfer':
        bevels = QPainterPath()
        for x, dx in ((inset,1),(w-inset,-1)):
            for y, dy in ((inset,1),(h-inset,-1)):
                bevels.moveTo(x+dx*cut, y)
                bevels.lineTo(x, y+dy*cut)
        p.strokePath(bevels, QPen(tint(t['accent'], 46), 6))
        p.strokePath(bevels, QPen(QColor(t['accent']), 2))
    elif style in ('glass','frost'):
        shine = QLinearGradient(0, 0, 0, 30)
        shine.setColorAt(0, tint('#ffffff', 64 if t['dark'] else 240))
        shine.setColorAt(1, tint('#ffffff', 0))
        p.setPen(QPen(shine, 2.6))
        p.drawPath(path)
    elif style == 'paper' and not pill:
        p.setPen(QPen(tint(t['border'],180), .9))
        p.drawRoundedRect(rect.adjusted(4,4,-4,-4),r-3,r-3)
    elif style in ('pixel','industrial'):
        pixel = style == 'pixel'
        p.setPen(QPen(tint(t['green'] if pixel else '#ffffff', 120), 1.3))
        p.drawRoundedRect(rect.adjusted(2,2,-2,-2),r-1,r-1)
        if not pill:
            for x in (8, w-8):
                for y in (8, h-8):
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(t['muted']))
                    if pixel:
                        p.drawRect(QRectF(x-1.5,y-1.5,3,3))
                    else:
                        p.drawEllipse(QPointF(x,y), 2.2, 2.2)
                        p.setPen(QPen(QColor(t['surface']), .9))
                        p.drawLine(QPointF(x-1,y+1), QPointF(x+1,y-1))
    p.restore()


def chip(p, box, t, color, *, badge=False, radius=9):
    style = t['chip_style']
    if t['shell']=='industrial':
        return steam.chip(p,box,t,color,badge)
    if t['shell']=='forest':
        return qt_scenes.forest.chip(p,box,t,color,badge)
    if style == 'star_pill':
        return qt_scenes.cosmos.chip(p,box,color,badge=badge)
    if style == 'pebble':
        return ocean.chip(p, box, color, badge)
    fill = QColor(color) if badge else tint(color, 34)
    rect = QRectF(box)
    p.save()
    p.setBrush(fill)
    p.setPen(Qt.NoPen)
    if style == 'cut':
        p.drawPath(cut_box(rect, min(5, rect.height()/4)))
    elif style == 'step':
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        path.addRect(rect.adjusted(2,0,-2,0))
        path.addRect(rect.adjusted(0,2,0,-2))
        p.drawPath(path)
    elif style in ('rect', 'stamp'):
        if style == 'stamp' and not badge:
            p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(t['border'] if style == 'rect' else color), 1))
        p.drawRect(rect.adjusted(.5,.5,-.5,-.5))
    elif style == 'sticker':
        rect.adjust(.6, .6, -.6, -.6)
        p.setBrush(QColor(t['border']))
        p.drawRoundedRect(rect.translated(1,1), 5,5)
        p.setBrush(fill if badge else QColor(t['surface']))
        p.setPen(QPen(QColor(t['border']),1.3))
        p.drawRoundedRect(rect, 5,5)
    else:
        p.drawRoundedRect(rect, radius, radius)
    p.restore()


# Row bitmaps. Cache vector outlines rather than a separate image at every DPI.
PIXELS = {
    'theme': (0x0F0,0x3FC,0x3E4,0x7E2,0xFE1,0xFE1,0xFE1,0xFE1,0x7E2,0x3E4,0x3FC,0x0F0),
    'settings': (0x0F0,0x6F6,0x7FE,0x39C,0xF0F,0xF0F,0xF0F,0xF0F,0x39C,0x7FE,0x6F6,0x0F0),
    'collapse': (0,0x603,0x306,0x18C,0x0D8,0x070,0x070,0x0D8,0x18C,0x306,0x603,0),
    'lamp': (0x0F0,0x108,0x204,0x402,0x492,0x462,0x264,0x168,0x0F0,0,0x0F0,0x060),
    'lit': (0x0F0,0x1F8,0x3FC,0x7FE,0x76E,0x79E,0x39C,0x198,0x0F0,0,0x0F0,0x060),
    'shield': (0x060,0x198,0x606,0x422,0x442,0x4F2,0x42A,0x242,0x244,0x108,0x090,0x060),
    'ant': (0,0x242,0x121,0x114,0x61A,0xFFE,0xFFE,0x61A,0x114,0x121,0x242,0),
    'tilde': (0,0,0,0,0x380,0x7C6,0x63E,0x01C,0,0,0,0),
}


@lru_cache(maxsize=len(PIXELS))
def pixel_path(kind):
    path = QPainterPath()
    for y, row in enumerate(PIXELS[kind]):
        for x in range(12):
            if row & (1 << (11-x)):
                path.addRect(x, y, 1, 1)
    return path


def pixel_icon(p, kind, center, width, ink):
    p.save()
    p.setRenderHint(p.RenderHint.Antialiasing, False)
    p.translate(center)
    p.scale(width/12, width/12)
    p.translate(-6, -6)
    p.fillPath(pixel_path(kind), QColor(ink))
    p.restore()


def tile(p, box, t, fill, edge=None, *, slot=0):
    p.save()
    # 透明浮窗只在悬停、判定异常时画提示，不再叠各皮肤的模块底板。
    style = 'star_glass' if t.get('scene_transparent') else t['tile_style']
    if style=='steel':
        steam.plate(p,box,t,fill,edge)
        p.restore()
        return
    if style == 'forest':
        qt_scenes.forest.tile(p,box,t,fill,edge)
        p.restore()
        return
    if style == 'star_glass':
        qt_scenes.cosmos.tile(p,box,t,fill,edge)
        p.restore()
        return
    if style == 'bubble_glass':
        ocean.tile(p, box, t, fill, edge, slot)
        p.restore()
        return
    r = {'frost':7, 'keycap':4, 'sticker':7, 'pixel_well':3}.get(style,9)
    rect = QRectF(box)
    p.setBrush(fill)
    p.setPen(Qt.NoPen)
    if style == 'sticker':
        rect.adjust(.6,.6,-3.6,-3.6)
        p.setBrush(QColor(t['border']))
        p.drawRoundedRect(rect.translated(3,3),r,r)
        # Preserve the warning fill on a confirmed fingerprint mismatch.
        p.setBrush(fill if fill.alpha() < 255 else QColor(t['stickers'][slot]))
        p.setPen(QPen(edge or QColor(t['border']),1.5))
    elif style == 'ruled':
        p.fillRect(rect, fill)
        p.setPen(QPen(edge or tint(t['accent'], 94), 1))
        p.drawLine(rect.topLeft(),rect.topRight())
        p.drawLine(rect.bottomLeft(),rect.bottomRight())
        p.restore()
        return
    elif style == 'bracket':
        path = QPainterPath(rect.topLeft())
        path.lineTo(rect.topRight()-QPointF(6,0))
        path.lineTo(rect.topRight()+QPointF(0,6))
        path.lineTo(rect.bottomRight())
        path.lineTo(rect.bottomLeft())
        path.closeSubpath()
        p.setPen(QPen(edge or tint(t['accent'],65),1))
        p.drawPath(path)
        p.fillRect(QRectF(rect.left(),rect.top(),2.4,rect.height()),tint(t['accent'], 255 if slot == 0 else 110))
        p.restore()
        return
    elif style in ('keycap','pixel_well','frost'):
        p.setPen(QPen(edge or tint(t['muted'],65),1))
    elif edge:
        p.setPen(QPen(edge,1))
    p.drawRoundedRect(rect,r,r)
    if style in ('pixel_well','keycap'):
        pixel = style == 'pixel_well'
        p.setPen(QPen(tint('#081912' if pixel else '#ffffff',160),1.5))
        p.drawLine(rect.topLeft()+QPointF(r,1),rect.topRight()+QPointF(-r,1))
        p.setPen(QPen(tint(t['green'] if pixel else t['muted'],110),1.4))
        p.drawLine(rect.bottomLeft()+QPointF(r,-.5),rect.bottomRight()+QPointF(-r,-.5))
    p.restore()


FAMILIES = {
    'serif_lining': ['Cambria','Georgia'], 'serif': ['Georgia','Cambria'], 'heavy': ['Segoe UI Black','Arial Black'],
    'din': ['Bahnschrift','Consolas'],
    'odometer': ['Bahnschrift','Consolas'], 'rounded': ['Segoe UI Variable Display'],
    'pixel': ['Consolas'], 'seven_seg': ['Consolas'],
}


@lru_cache(maxsize=64)
def base_number_font(style, size, bold):
    f = QFont()
    f.setFamilies(FAMILIES.get(style, ['Segoe UI Variable Display']) + ['Segoe UI', 'Microsoft YaHei UI'])
    if bold:
        f.setWeight(QFont.Bold if style in ('serif','heavy') else QFont.DemiBold)
    f.setLetterSpacing(QFont.PercentageSpacing, 97 if style == 'din' else 99)
    f.setPixelSize(size)
    return f


def number_font(style, size, text, width, *, bold=True, scene=False):
    f = QFont(base_number_font(style, size, bold))
    while f.pixelSize()>9 and labels.advance(f, text, scene=scene)>width:
        f.setPixelSize(f.pixelSize()-1)
    return QFont(labels.direct(f, text, scene=scene))


# Segments run clockwise from the top. The last stroke is the centre bar.
MASKS = dict(zip('0123456789-', (63,6,91,79,102,109,125,7,127,111,64)))
STROKES = ((1,0,9,0),(10,1,10,9),(10,11,10,19),(1,20,9,20),
           (0,11,0,19),(0,1,0,9),(1,10,9,10))


@lru_cache(maxsize=len(MASKS))
def segment_paths(ch):
    on, off = QPainterPath(), QPainterPath()
    for i, (x, y, u, v) in enumerate(STROKES):
        path = on if MASKS[ch] & (1 << i) else off
        path.moveTo(x, y)
        path.lineTo(u, v)
    return on, off


def use_segments(theme, speed):
    return theme['digit_style'] == 'seven_seg' and speed and all(ch == '.' or ch in MASKS for ch in speed)


def seven_segment(p, rect, text, ink, *, right=False):
    p.save()
    width = sum(5 if ch=='.' else 15 for ch in text)
    scale = min(rect.height()/23, rect.width()/width)
    p.translate(rect.right()-width*scale if right else rect.left(), rect.center().y()-10*scale)
    p.scale(scale,scale)
    p.translate(3,0)
    p.shear(-.09,0)
    for ch in text:
        if ch == '.':
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ink))
            p.drawRect(QRectF(-1.3,18.4,2.6,2.6))
            p.translate(5,0)
            continue
        on, off = segment_paths(ch)
        p.strokePath(off, QPen(tint(ink, 24), 2, Qt.SolidLine, Qt.FlatCap))
        p.strokePath(on, QPen(tint(ink, 36), 4, Qt.SolidLine, Qt.FlatCap))
        p.strokePath(on, QPen(QColor(ink), 2, Qt.SolidLine, Qt.FlatCap))
        p.translate(15,0)
    p.restore()

def plot(p, runs, selected, top, bottom, color, t):
    style = t['chart_style']
    ink = QColor(color)
    paper = QColor(t['surface'])
    if runs and style in ('radar','ink','impulse'):
        p.setPen(QPen(tint(t['muted'],82), 1, Qt.DashLine if style=='radar' else Qt.DotLine))
        for frac in ((.33,.67) if style=='radar' else (1,)):
            y = top+(bottom-top)*frac
            p.drawLine(QPointF(runs[0][0][1].x(), y),QPointF(runs[-1][-1][1].x(), y))
    fade = QLinearGradient(0,top,0,bottom)
    fade.setColorAt(0,tint(ink,34))
    fade.setColorAt(1,tint(ink,4))
    for run in runs:
        line = QPainterPath(run[0][1])
        for (_,a),(_,b) in zip(run,run[1:]):
            if style == 'step':
                line.lineTo(b.x(),a.y())
                line.lineTo(b)
            elif style in ('radar','line','impulse'):
                line.lineTo(b)
            else:
                mid = (a.x()+b.x())/2
                line.cubicTo(mid,a.y(),mid,b.y(),b.x(),b.y())
        if style=='impulse':
            p.setPen(QPen(tint(t['muted'],120),1.35))
            for _,dot in run:
                p.drawLine(QPointF(dot.x(),bottom+2),dot)
        elif style not in ('ink','line'):
            area = QPainterPath(line)
            area.lineTo(run[-1][1].x(),bottom)
            area.lineTo(run[0][1].x(),bottom)
            area.closeSubpath()
            p.fillPath(area,fade)
        p.setBrush(Qt.NoBrush)
        if style == 'radar':
            p.strokePath(line, QPen(tint(ink, 42), 5))
        if style=='pop':
            p.setPen(QPen(QColor(t['border']),4))
            p.drawPath(line)
        p.setPen(QPen(ink,1.6 if style in ('ink','line','impulse') else 2.1))
        p.drawPath(line)
        for idx,dot in run:
            focus = idx==selected
            radius = 3.8 if focus else 2
            hollow = focus or style in ('ink','line')
            p.setPen(QPen(ink,1.8) if hollow else Qt.NoPen)
            p.setBrush(paper if hollow else ink)
            if style=='radar':
                p.drawPolygon(QPolygonF([dot+QPointF(x,y)*radius for x,y in ((0,-1),(1,0),(0,1),(-1,0))]))
            elif style=='step':
                p.drawRect(QRectF(dot.x()-radius,dot.y()-radius,radius*2,radius*2))
            else:
                if style=='pop':
                    p.setPen(QPen(QColor(t['border']),1.6))
                    p.setBrush(ink if focus else QColor('#ffffff'))
                    radius = 4.1 if focus else 2.9
                p.drawEllipse(dot,radius,radius)


def quota_bar(p, x, y, width, remaining, color, segments, t):
    # Keep five or seven time divisions. Clip the last cell to the actual percentage.
    style = t['gauge_style']
    fraction = max(0, min(1, (remaining or 0)/100))
    track = tint(t['muted'], 70) if style == 'vu' else QColor(t['track'])
    ink = QColor(color)
    cells = {'skew':3, 'bricks':2, 'vu':4}.get(style)
    p.setPen(Qt.NoPen)
    if cells:
        n = cells*segments
        stride = width/n
        for i in range(n):
            left = x+i*stride
            rect = QRectF(left,y,stride-(3 if (i+1)%cells==0 else 1.3),5.5)
            shape = QPainterPath()
            if style=='skew':
                shape.moveTo(rect.topLeft()+QPointF(2,0))
                shape.lineTo(rect.topRight())
                shape.lineTo(rect.bottomRight()-QPointF(2,0))
                shape.lineTo(rect.bottomLeft())
                shape.closeSubpath()
            elif style=='vu':
                rect.setWidth(3)
                if i%cells==0:
                    rect.setWidth(1.6)
                    rect.adjust(0,-2,0,1)
                shape.addRect(rect)
            else:
                shape.addRect(rect)
            p.fillPath(shape,track)
            fill = n*fraction-i
            if fill >= 1:
                p.fillPath(shape,ink)
            elif fill>0:
                p.save()
                p.setClipRect(QRectF(left,y-2,rect.width()*fill,10),Qt.IntersectClip)
                p.fillPath(shape,ink)
                p.restore()
        if style == 'vu' and fraction:
            p.fillRect(QRectF(x,y+6.5,width*fraction,1),ink)
        return
    rect = QRectF(x,y,width,5.5)
    if style in ('double_rule','candy'):
        p.setPen(QPen(QColor(t['border']) if style=='candy' else tint(t['accent'],125),
                      1.5 if style=='candy' else .9))
        p.setBrush(Qt.NoBrush)
        radius = 1 if style=='double_rule' else 4
        p.drawRoundedRect(rect.adjusted(-1,-1,1,1),radius,radius)
        p.setPen(Qt.NoPen)
    radius = .6 if style == 'double_rule' else 2.75
    p.setBrush(track)
    p.drawRoundedRect(rect,radius,radius)
    if fraction:
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(x,y,max(1,width*fraction),5.5),radius,radius)
    for tick in range(1,segments):
        pos = x+width*tick/segments
        cut = t['fg'] if tick/segments>fraction else t['surface']
        p.setPen(QPen(tint(cut,185),1.2))
        p.drawLine(QPointF(pos,y+.4),QPointF(pos,y+5.1))


def dial(p, box, percent, ticks, t):
    if t['shell']=='industrial':
        return steam.countdown_gauge(p,box,percent,ticks)
    if t['shell']=='forest':
        return qt_scenes.forest.tree_ring(p,box,percent,'',t,ticks)
    p.save()
    style = t['gauge_style']
    polygon = style in ('bricks','skew')
    center = box.center()
    radius = box.width()/2
    path = QPainterPath()
    if polygon:
        path = cut_box(box, radius*(.59 if style=='skew' else .32))
    else:
        path.addEllipse(box)
    p.setBrush(Qt.NoBrush)
    if style == 'candy':
        p.setPen(QPen(tint(t['border'],220),1.3))
        p.drawEllipse(box.adjusted(-2,-2,2,2))
    weight = 1.7 if style == 'double_rule' else 2.7
    p.setPen(QPen(QColor(t['track']),weight))
    p.drawPath(path)
    # The polygon path runs clockwise. Count its segments backwards from twelve.
    if polygon:
        length = path.length()
        offset = (radius - radius*(.59 if style=='skew' else .32))/length
    for i, fill in enumerate(remaining_arcs(percent, ticks)):
        if fill <= 0:
            continue
        p.setPen(QPen(QColor(t['green']),weight,Qt.SolidLine,Qt.FlatCap))
        if polygon:
            gap = .85/length
            start = (ticks-1-i)/ticks + gap
            p.drawPath(path.trimmed(start,start+(1/ticks-2*gap)*fill,offset))
        else:
            gap = math.degrees(1.7/radius)
            sweep = 360/ticks-gap
            start = 90 + i*360/ticks + gap/2 + sweep*(1-fill)
            p.drawArc(box,round(start*16),round(sweep*fill*16))
    if not polygon:
        for i in range(ticks):
            angle = math.tau*i/ticks
            direction = QPointF(math.sin(angle), -math.cos(angle))
            p.setPen(QPen(QColor(t['surface']),1.7,Qt.SolidLine,Qt.FlatCap))
            p.drawLine(center+direction*(radius-2.3),center+direction*(radius+2.3))
            p.setPen(QPen(QColor(t['fg']),1.25))
            p.drawLine(center+direction*(radius+1.6),center+direction*(radius+3.2))
        p.translate(center)
        p.setPen(QPen(QColor(t['muted']),2.3,Qt.SolidLine,Qt.RoundCap))
        if style=='capsule':
            for sign in (-1,1):
                p.drawLine(QPointF(sign*10,-radius-1),QPointF(sign*14,-radius+2))
        elif style=='double_rule':
            p.drawLine(QPointF(-2.5,-radius-3),QPointF(2.5,-radius-3))
        elif style=='vu':
            for sign in (-1, 1):
                p.drawLine(QPointF(0,sign*(radius+1)),QPointF(0,sign*(radius+3)))
    p.restore()


def margin_effect(p, w, h, theme, now):
    """Quiet, deterministic accents in the empty margins of the non-layered skins."""
    style = theme['shell']
    height = h - 64
    if height < 22:
        return
    p.save()
    p.setPen(Qt.NoPen)
    count = max(1, min(4, int(height / 110)))
    for side in (0, 1):
        for i in range(count):
            d = (now * (19 + 4*i) + (i + side * .42)*height/count) % height
            opacity = min(1, d/10, (height-d)/10)
            wave = math.sin(d*.055 + side*2 + i)
            x = 10 + 1.8*wave
            p.save()
            p.translate(round(w-x if side else x), round(42+d))
            p.setOpacity(.86*opacity)
            if style == 'chamfer':
                p.fillRect(QRectF(-1,-6,2,9),QColor(theme['accent']))
                p.fillRect(QRectF(-1,5,2,2),QColor(theme['live']))
            elif style == 'paper':
                p.rotate(35*wave)
                p.setBrush(QColor(theme['green']))
                p.drawEllipse(QRectF(-1.7,-3.4,3.4,6.8))
                p.setPen(QPen(QColor(theme['surface']),.7))
                p.drawLine(QPointF(0,-2),QPointF(0,3))
            elif style == 'industrial':
                p.setPen(QPen(QColor(theme['accent']),1.2))
                for y in (-3,0,3):
                    p.drawLine(QPointF(-2,y),QPointF(2 if not y else 0,y))
            elif style == 'pop':
                p.rotate(120*wave)
                p.setBrush(QColor(theme['series2' if i%2 else 'series3']))
                p.drawRect(QRectF(-1.8,-3,3.6,6))
            else:
                p.setOpacity(.58*opacity)
                qt_scenes.cosmos.star(p,QPointF(),3.6+wave,theme['accent'])
            p.restore()
    p.restore()
