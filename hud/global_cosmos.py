"""Click-through sky atlas for Codex, with a separate intermittent meteor."""
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from random import Random
import time

from PySide6.QtCore import QEasingCurve, QLineF, QPointF as P, QRectF, QRect, Qt, QTimeLine
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen

from global_view import CachedScene, Decoration, SCENE_TIMING, native_color, sample_regions
from transparent import rgb
from sky_atlas import BEIJING, NAMES, project
from skin_cosmos import disk, glow, star, stroke
from skin_scene import motion_allowed, tint


def _distance(a,b):
    return max(abs(x-y) for x,y in zip(a,b))


def sample_sky(desktop, hwnd, bounds, layer, previous=None):
    """Locate contrasting native panels from sparse samples, never from a saved screenshot."""
    regions = sample_regions(desktop,hwnd,bounds,layer,native_body=True)
    if not all(regions.values()):
        return regions, None
    body,side,bar = (rgb(regions[k]) for k in ('正文','左侧','顶部'))
    if max(body) > 60 or max(body)-min(body) > 12:
        return regions, None
    x,y,w,h = (bounds[k] for k in ('x','y','width','height'))

    def boundary(edge, vertical):
        # 对与正文存在细微色差的深色栏做二分定位。过滤选中行、文字、图片等不可信的采样。
        distance = _distance(edge, body)
        delta = sum(edge) - sum(body)
        if (distance == 0 or distance > 24 or max(edge)-min(edge) > 12
                or delta < -6 or (distance > 4 and delta < 8)):
            return 0
        extent = h if vertical else w
        lo,hi = (int(.014*h),int(.18*h)) if vertical else (int(.055*w),int(.46*w))

        def probe(pos):
            points = ([(x+int(u*w),y+pos) for u in (.32,.45,.58,.68,.82)] if vertical else
                      [(x+pos,y+int(v*h)) for v in (.18,.32,.54,.69,.81)])
            color = native_color(desktop,hwnd,bounds,layer,points)
            return rgb(color) if color else None

        # 在旧边界两边各抽查一次，只有分栏移动时重新定位。
        cached = previous[int(vertical)] if previous else 0
        if cached:
            pos = int(cached*extent)
            margin = 5 if vertical else 10
            near,far = probe(max(0,pos-margin)),probe(min(extent-1,pos+margin))
            # 一两个色阶的差异小于原有取色误差，必须确认两点仍分处边界两侧。
            if (near and far and _distance(near,edge)<=2 and _distance(far,body)<=2
                    and _distance(near,edge)<_distance(near,body)
                    and _distance(far,body)<_distance(far,edge)):
                return cached
        # 两端必须分别属于栏和正文，避免给整张图片或选中块补色。
        near,far = probe(lo),probe(hi)
        if not near or not far:
            return None
        if _distance(near,edge) > 4 or _distance(far,body) > 4:
            return 0
        while hi-lo > 3:
            pos = (lo+hi)//2
            value = probe(pos)
            if not value:
                return None
            if _distance(value,edge) < _distance(value,body):
                lo = pos
            else:
                hi = pos
        return (lo+hi)/(2*extent)

    left,top = boundary(side,False),boundary(bar,True)
    if left is None or top is None:
        return regions,previous
    if not left and not top:
        return regions,None
    if (not left and _distance(side,body) > 6) or (not top and _distance(bar,body) > 6):
        return regions,None
    return regions,(left,top,body,side if left else body,bar if top else body)


def _balance_sky(p,w,h,balance):
    if not balance:
        # 原生底色一致时只画星图，不再给阅读列叠色。
        return
    left,top,body,side,bar = balance
    # 选择在不透明度上限内能达到的最暗公共底色。尽量保留正文和按钮的原始亮度。
    limit = .14
    target = tuple(max(a,round(max(a,b,c)*(1-limit))) for a,b,c in zip(body,side,bar))

    def correction(source):
        weight = max((s-t)/s if s>t else (t-s)/(255-s) for s,t in zip(source,target))
        if not weight:
            return QColor(0,0,0,0)
        alpha = min(ceil(weight*255),round(limit*255))
        channels = [max(0,min(255,round(s+(t-s)*255/alpha))) for s,t in zip(source,target)]
        return QColor(*channels,alpha)

    # 三个矩形不重叠，左上角只处理一次。星图最后绘制，亮星不被压暗。
    col,row = round(left*w),round(top*h)
    p.fillRect(QRect(col,row,w-col,h-row),correction(body))
    if col:
        p.fillRect(QRect(0,row,col,h-row),correction(side))
    if row:
        p.fillRect(QRect(0,0,w,row),correction(bar))


def _labels(p, w, h, figures, english, light):
    # 用可见节点的重心作锚点。文字只在星座附近避让，避免跑到相邻星座。
    font = QFont('Microsoft YaHei UI')
    font.setPixelSize(12)
    p.setFont(font)
    metrics = p.fontMetrics()
    placed = []
    for name, edges in sorted(figures.items(), key=lambda item: -len(item[1])):
        points = {(x, y) for x1,y1,x2,y2 in edges for x,y in ((x1,y1), (x2,y2))
                  if 0 < x < w and 0 < y < h}
        if len(points) < 2:
            continue
        x = sum(a for a,b in points)/len(points)
        y = sum(b for a,b in points)/len(points)
        text = name if english else NAMES[name]+'座'
        width = metrics.horizontalAdvance(text)+6
        for dx,dy in ((0,17), (0,-17), (width*.6,0), (-width*.6,0)):
            rect = QRectF(x+dx-width/2, y+dy-9, width, 18)
            if not QRectF(8,42,w-16,h-72).contains(rect):
                continue
            if any(rect.intersects(other) for other in placed):
                continue
            if any(rect.contains(P(a,b)) for a,b in points):
                continue
            p.setPen(tint('#173464' if light else '#bddcff', 150 if light else 132))
            p.drawText(rect, Qt.AlignCenter, text)
            placed.append(rect.adjusted(-6,-4,6,4))
            break


def _draw_atlas(p, w, h, timestamp, location, labels, english, style, lines):
    dots, figures = project(timestamp, location, w, h)
    # 先在独立透明层按星等和 B-V 色指数分批画点，星座连线共用同一组投影坐标。
    image = QImage(w,h,QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    highlights = []
    density = min(1., max(.54, w/1400))
    # 浅底改用靛蓝星图；深灰底只增强星光，不给整块正文加暗色蒙版。
    light = style == 'light'
    colors = ('#154da8', '#322576', '#9a4718') if light else ('#b9dcff', '#eff6ff', '#ffe2bd')
    # 每帧固定 8 档星等 × 3 种色温，避免为每颗星构造临时列表。
    groups = {(level,color): [] for level in range(8) for color in colors}
    boost = {'black': 0, 'gray': 9, 'mid': 15, 'light': 10}[style]
    with QPainter(image) as q:
        q.setRenderHint(QPainter.Antialiasing)
        if lines:
            q.setPen(stroke(tint('#385aaa' if light else '#b6d5ff', 198), .98*density))
            q.drawLines([QLineF(*edge) for edges in figures.values() for edge in edges])
        for x,y,mag,ci in dots:
            color = colors[0 if ci < .25 else 1 if ci < .9 else 2]
            level = 0 if mag < 1 else 7 if mag >= 7 else int(mag)
            point = P(x,y)
            groups[level,color].append(point)
            if mag < 3.4:
                strength = min(1., (4-mag)/4)
                glow(q, point, (5+12*strength)*density**2, color, 187*strength)
                if mag < 2.3:
                    star(q, point, (3.1+5*strength)*density, tint(color,255))
                if 40 < y < .74*h and (y < .17*h or x > .76*w or .19*w < x < .28*w):
                    highlights.append((point, strength, color))
        for (level,color), points in sorted(groups.items(), reverse=True):
            if not points:
                continue
            diameter = (4.6,4.1,3.5,3.,2.5,2.1,1.76,1.44)[level]
            alpha = (255,255,255,255,255,251,234,206)[level]
            q.setPen(stroke(tint(color, alpha), (diameter+.012*boost)*density))
            q.drawPoints(points)
            if len(points) > 600:
                # 大批次之间放开 Python 执行权，让界面线程有机会处理输入。
                time.sleep(0)
        # 上方保留亮星，正文随背景微光减弱逐步提亮，输入区单独限亮。
        fade = QLinearGradient(0,0,0,h)
        for pos, alpha in ((0,64), (.20,49), (.42,54), (.69,54), (.78,26)):
            fade.setColorAt(pos, QColor(0,0,0,alpha+(boost if pos < .78 else 0)))
        q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        q.fillRect(image.rect(), fade)
    p.drawImage(0,0,image)
    for point, strength, color in highlights:
        glow(p, point, 3+10*strength, color, 77*strength)
        disk(p, point, .8+strength, tint(color, 244*strength))
        if strength > .58:
            star(p, point, 4, tint('#203669' if light else '#ffffff', 96*strength))
    if labels:
        _labels(p,w,h,figures,english,light)
    return len(dots), len(figures)


def paint_sky(p, w, h, *, timestamp=None, location=BEIJING, labels=False, english=False, style='black', lines=True, balance=None):
    """Paint the current sky, or a specific UTC instant for a reproducible preview."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(QRectF(0,0,w,h), Qt.IntersectClip)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    _balance_sky(p,w,h,balance)
    counts = _draw_atlas(p,w,h,time.time() if timestamp is None else timestamp,location,labels,english,style,lines)

    rim = QLinearGradient(0,0,0,h)
    for pos,a in ((0,190),(.16,81),(.64,42),(.94,0)):
        rim.setColorAt(pos,tint('#5176ae' if style=='light' else '#c8e0ff',a))
    p.setPen(QPen(rim,1.1))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(.8,.8,w-1.6,h-1.6),10,10)
    p.restore()
    return counts


def _render_chart(w, h, timestamp, location, labels, english, style, lines=True, balance=None):
    # 工作线程只画 QImage，不访问 QWidget 或窗口句柄。
    image = QImage(w,h,QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        counts = paint_sky(p, w, h, timestamp=timestamp, location=location,
                           labels=labels, english=english, style=style, lines=lines, balance=balance)
    return image, counts


def paint_meteor(p, w, h, phase, size, brightness, rightward, light=False):
    # 流星逐渐拉长，末段收尾淡出。亮度集中在细芯，避免留下整条白线。
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setOpacity(brightness * min(1., phase*6, (1-phase)*3.5))
    if rightward:
        p.translate(w, 0)
        p.scale(-1, 1)
    start, end = P(w-16,16), P(16,h-16)
    head = start + (end-start)*phase
    tail = start + (end-start)*max(0., phase-.55)
    beam = QLinearGradient(tail,head)
    beam.setColorAt(0,tint('#476df4',0))
    beam.setColorAt(.65,tint('#3751b1' if light else '#88bfff',60))
    beam.setColorAt(1,tint('#234392' if light else '#e3f8ff',162))
    p.setPen(QPen(beam,1.1*size))
    p.drawLine(tail,head)
    glow(p, head, 11*size, '#719fff', 56)
    star(p, head, 3.6*size, tint('#234392' if light else '#d9f4ff',168))
    disk(p, head, 1.2*size, tint('#ffffff',190))
    p.restore()


class _Meteor(Decoration):
    """Short diagonal pass, scheduled by the existing host sync while idle."""
    def __init__(self):
        super().__init__()
        self.timeline = QTimeLine(1050, self)
        self.timeline.setEasingCurve(QEasingCurve.Linear)
        self.timeline.valueChanged.connect(lambda _: self.update())
        self.timeline.finished.connect(self.hide)
        self.rng = Random()
        self.next_at = time.monotonic() + self.rng.uniform(4, 10)

    def stop(self):
        # 被切窗打断的流星按首次出场的节奏补一次，正常结束仍保持低频。
        if self.isVisible():
            self.next_at = min(self.next_at, time.monotonic() + self.rng.uniform(4, 10))
        self.timeline.stop()
        self.hide()

    def _start_pass(self, now):
        # 只在生成时取样。窗口移动、缩放及生成状态变化均不重抽轨迹。
        rng = self.rng
        self.x, self.y = rng.random(), rng.random()
        self.rightward = rng.choice((True, False))
        self.span = rng.randint(174, 358)
        self.slope = rng.uniform(.22, .69)
        self.scale_factor = rng.uniform(.72, 1.35)
        self.brightness = rng.uniform(.52, 1.)
        if self.y > .75:
            self.brightness *= .65
        self.next_at = now + rng.uniform(22, 48)
        self.timeline.setDuration(rng.randint(650, 1450))
        self.timeline.start()

    def sync(self, frame):
        self.light = frame.style_key == 'light'
        now = time.monotonic()
        if not self.isVisible():
            if now < self.next_at:
                return
            self._start_pass(now)
        # 只更新轨迹覆盖的小矩形；在窗口内按比例定位，给标题和底边留白。
        rect = frame.geometry()
        w = min(self.span, rect.width()//2)
        h = min(32 + round((w-32)*self.slope), rect.height()//3)
        x = round((rect.width()-w)*self.x)
        y = 36 + round((rect.height()-h-56)*self.y)
        self.follow(QRect(rect.x()+x, rect.y()+y, w, h), int(frame.winId()))

    def paintEvent(self, event):
        with QPainter(self) as p:
            paint_meteor(p, self.width(), self.height(), self.timeline.currentValue(),
                         self.scale_factor, self.brightness, self.rightward, self.light)


class SkyFrame(CachedScene):
    def __init__(self):
        super().__init__('astra-sky')
        self.meteor = _Meteor()
        self.sampler = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-sky-color')
        self.chart = self.chart_key = None
        self.counts = (0, 0)
        self.style_key = 'black'
        self.balance = None

    def set_balance(self, value):
        # 取色和反合成有一两个色阶的舍入误差。边界没移动时沿用原贴图。
        old = self.balance
        if (old and value and abs(old[0]-value[0])*self.width() <= 3
                and abs(old[1]-value[1])*self.height() <= 3
                and all(_distance(a,b)<=1 for a,b in zip(old[2:],value[2:]))):
            return
        self.balance = value

    def pause_motion(self):
        self.meteor.stop()

    def suspend(self):
        self.pause_motion()
        self.hide()

    def dispose(self):
        self.suspend()
        self.sampler.shutdown(wait=False, cancel_futures=True)
        self.renderer.shutdown(wait=True, cancel_futures=True)
        self.meteor.deleteLater()
        self.deleteLater()

    def _sync_chart(self, location, labels, english, moving, lines=True):
        # 按真实时间定位，不补算后台错过的帧。
        interval = SCENE_TIMING[self.quality][0]
        instant = int(time.time()//interval)*interval
        if not moving and self.chart_key:
            instant = self.chart_key[2]
        key = (self.width(), self.height(), instant, tuple(location), labels, english, self.style_key, lines, self.balance)
        result = self.request_image(key,self.chart_key,_render_chart)
        if result is not None:
            self.chart,self.counts = result
            self.chart_key = key
            self.update()

    def sync(self, bounds, host, motion, location=BEIJING, labels=False, english=False, style='black', lines=True):
        if bounds is None or bounds.width()<460 or bounds.height()<320:
            self.suspend()
            return
        self.style_key = style
        self.follow(bounds, host)
        moving = motion and motion_allowed()
        self._sync_chart(location, labels, english, moving, lines)
        if moving:
            interval = SCENE_TIMING[self.quality][1]
            if self.meteor.timeline.updateInterval() != interval:
                self.meteor.timeline.setUpdateInterval(interval)
            self.meteor.sync(self)
        else:
            self.meteor.stop()

    def paintEvent(self, event):
        self.paint_cached(self.chart)
