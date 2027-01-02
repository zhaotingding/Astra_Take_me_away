"""Sunlit shallows for the click-through Codex ocean preview."""
from math import pi, sin
from random import Random
import time

from PySide6.QtCore import QEasingCurve, QPointF as P, QRect, QRectF, Qt, QTimeLine
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QRadialGradient

from global_view import CachedScene, Decoration, SCENE_TIMING
from skin_scene import motion_allowed, tint
import skin_ocean as ocean
from skins import OCEAN_WATER, hud_theme


SUN_X = .495
WAVE_HEIGHT = 64
HORIZON = 49


def _surface(p, w, horizon, night):
    # 让太阳露出水面，在标题和工具按钮之间留出一条清透的天空。
    sky = QLinearGradient(0, 0, 0, horizon)
    sky.setColorAt(0, QColor('#263e97' if night else '#95d8fc'))
    sky.setColorAt(.55, tint('#276ba8' if night else '#d5f3ff', 192))
    sky.setColorAt(1, QColor('#799fda' if night else '#fff9df'))
    p.fillRect(QRectF(0, 0, w, WAVE_HEIGHT), sky)
    for cx, cy, r in ((.19,.43,14), (.35,.54,10), (.63,.35,12.5), (.81,.49,16)):
        x, y = w*cx, horizon*cy
        for dx,dy,size in ((-1.5,0,.68),(-.6,-.32,1.),(.5,0,.81),(1.42,.12,.55)):
            ocean.disk(p, x+dx*r, y+dy*r, r*size, tint('white', 135))

    x, y = w*SUN_X, horizon-7
    radius = 18
    halo = QRadialGradient(P(x,y), radius*3.6)
    halo.setColorAt(0, tint('#9cdeff' if night else '#fffba8', 204))
    halo.setColorAt(1, Qt.transparent)
    p.fillRect(QRectF(x-radius*4,0,radius*8,WAVE_HEIGHT), halo)
    ocean.disk(p, x, y, radius*1.5, tint('#9cd7f7' if night else '#fff5b7', 125))
    ocean.disk(p, x, y, radius, '#74bdfb' if night else '#ffc65d')
    ocean.disk(p, x, y-2, radius-2, '#e4fcff' if night else '#ffe991')
    p.setBrush(Qt.NoBrush)
    p.setPen(ocean.stroke(tint('#b8d7ff' if night else ocean.NAVY, 174), 1.4))
    for dx,dy,size in ((-2.6,-1.1,11),(-1.88,-1.54,7),(2.15,-.95,9)):
        a, b = x+dx*radius, y+dy*radius
        for side in (-1,1):
            ocean.curve(p, a,b, a+side*size*.32,b-4, a+side*size*.60,b-4, a+side*size,b-2)


def _wave_strip(p, w, night):
    # 将浪线固定在工具栏和标题之间，两侧菜单和窗口按钮下渐隐。
    height = WAVE_HEIGHT
    horizon = HORIZON
    p.save()
    band = QRectF(0,0,w,height)
    p.setClipRect(band)
    _surface(p, w, horizon, night)
    # 波形以太阳为锚点。水面替换下方的天空，让太阳下缘自然隐入浪中。
    period = 168
    shift = (-w*SUN_X) % period
    crest = ocean.wave(w+shift, 4.5, period).translated(-shift,horizon)
    sea = QLinearGradient(0,horizon-5,0,height)
    sea.setColorAt(0,QColor('#28e3db' if night else OCEAN_WATER[0]))
    sea.setColorAt(.55,tint('#1388c3' if night else '#46c4dc',156))
    sea.setColorAt(1,Qt.transparent)
    p.setCompositionMode(QPainter.CompositionMode_Source)
    ocean.below(p,w,height,crest,sea)
    p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    p.strokePath(crest, ocean.stroke('white',2.7))
    p.strokePath(crest.translated(0,1.6), ocean.stroke('#369fc3',1.1))
    ripple = ocean.wave(w+shift,2.2,period/2).translated(-shift,horizon+7.5)
    p.strokePath(ripple, ocean.stroke(tint('white',218),1.65))
    fade = QLinearGradient(0,0,w,0)
    for pos,alpha in ((0,8),(.18,16),(.32,112),(.43,179),(SUN_X,231),
                      (.58,179),(.70,110),(.83,16),(1,6)):
        fade.setColorAt(pos,QColor(0,0,0,alpha))
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.fillRect(band,fade)
    p.restore()


def _sunlit_water(p, w, depth, night, full_width):
    # 水面保持原生浅海蓝，越靠近海床和两侧，蓝色越深。
    water = QRectF(0,0,w,depth)
    # 按完整浮窗的水面、浅水、中层、礁石和海床位置归一化。原生浅水底色
    # 已经贡献一部分颜色，按红通道的衰减反推最少需要叠加的青蓝色。
    base = QColor(OCEAN_WATER[1])
    centre = QLinearGradient(0,0,0,depth)
    edges = QLinearGradient(0,0,0,depth)
    for y,ink,limit in zip((0,.16,.47,.83,1),OCEAN_WATER,(.035,0,.11,.167,.194)):
        target = QColor(ink)
        alpha = 1-target.redF()/base.redF()
        color = QColor(0,0,0,0)
        if alpha:
            green = base.greenF()+(target.greenF()-base.greenF())/alpha
            blue = base.blueF()+(target.blueF()-base.blueF())/alpha
            color = QColor('#062955') if night else QColor.fromRgbF(0,green,blue)
        # 文字区像面板上的浅色卡片，浓水色留在两侧，标题行单独限亮。
        color.setAlphaF(limit)
        if y == 0:
            # 浪花消隐后再接回原有浅水渐变，避免标题上沿出现色带。
            centre.setColorAt(0,Qt.transparent)
            centre.setColorAt(.04,tint(color,7))
        else:
            centre.setColorAt(y,color)
        color.setAlphaF((alpha-limit)/(1-limit) if y else .04)
        edges.setColorAt(y,color)
    p.fillRect(water,edges)
    sides = QLinearGradient(0,0,w,0)
    # 左栏通常紧贴窗口边缘。按逻辑像素收窄深色带，避免宽屏时盖住对话标题。
    left = min(.18,92/full_width)
    right = min(.18,162/full_width)
    for x,alpha in ((0,255),(.14*left,255),(.46*left,22),(left,0),
                    (1-right,0),(1-.5*right,43),(1-.16*right,255),(1,255)):
        sides.setColorAt(x,QColor(0,0,0,alpha))
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.fillRect(water,sides)
    p.setCompositionMode(QPainter.CompositionMode_DestinationOver)
    p.fillRect(water,centre)

    # 按浮窗的六个入水点绘制向左下方散开的斜光。主要用透出底色的方式
    # 提亮光路，浅水中的亮边只轻叠一层，避免同时冲淡标题和正文。
    for x,width,slant in ocean.SUNLIGHT_BANDS:
        start = w*x
        span = w*width/365
        length = depth*(.58 + width/210)
        drift = min(length/263,w/460)
        end = start - slant*drift
        path = QPainterPath()
        path.addPolygon(ocean.poly((start,0),(start+span,0),
                                   (end+span,length),(end-40*drift,length)))
        beam = QLinearGradient(0,0,0,length)
        light = QLinearGradient(0,0,0,length)
        for pos,cut,glow in ((0,239,14),(.18,220,18),(.45,181,13),(.75,70,4),(1,0,0)):
            beam.setColorAt(pos,QColor(0,0,0,cut))
            light.setColorAt(pos,tint('#66caff' if night else '#f5ffff',glow))
        p.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        p.fillPath(path,beam)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.fillPath(path,light)


def _edge_water(p, w, h, night):
    # 近处的气泡留在两侧，中央只保留水色和阳光。
    edge = min(74.,w*.07)
    rng = Random(702)
    for side in (1,-1):
        p.save()
        p.translate(0 if side==1 else w,0)
        p.scale(side,1)
        p.setClipRect(QRectF(0,WAVE_HEIGHT,edge,h-WAVE_HEIGHT))
        groups = max(3,round(h/148))
        p.setOpacity(.24)
        for i in range(groups):
            x = rng.uniform(.20,.80)*edge
            base = 103+(i+rng.random()*.65)*(h-165)/groups
            size = rng.uniform(4,8)
            for j in range(rng.randint(2,4)):
                ocean.bubble(p,x+sin(j*2)*size,base-j*size*2.4,size/(j+1))
        p.restore()


def _seafloor(p, w, h, theme, night):
    # 沙洲只在两角抬高，中央保留输入栏和底部状态文字。
    scale = min(1.25, h/780, w/1040)
    rng = Random(334)
    for side in (1,-1):
        p.save()
        p.translate(0 if side==1 else w, h-(40 if side==1 else 0))
        p.scale(side*scale, scale)
        for x,y,r in ((24,-25,67),(84,-22,53),(139,-3,40),(212,6,34)):
            p.setPen(Qt.NoPen)
            p.setBrush(tint('#328ba1', 90))
            p.drawEllipse(P(x,y),r,r*.48)
        for x,size,ink in ((6,4,'#258b9c'), (25,2.9,'#26aa98'), (98,1.5,'#278fab'),
                           (116,1.2,'#50bba7'), (167,.95,'#278c9d')):
            ocean.fronds(p,x,-25+x*.08,size*(1 if side==1 else .84),ink,1)
        p.setBrush(Qt.NoBrush)
        p.translate(60 if side<0 else 69,-24)
        p.scale(1,1 if side<0 else .72)
        for ink,width in (('#e76557',6),('#ffac76',2.8)):
            p.setPen(ocean.stroke(ink,width))
            for points in ((0,0,-8,-26,4,-48,-3,-84), (-2,-20,-25,-26,-18,-35,-25,-50),
                           (-18,-32,-33,-36,-31,-41,-34,-44), (-1,-43,21,-51,9,-55,19,-68),
                           (-1,-54,-19,-58,-11,-64,-15,-73),(11,-54,25,-53,25,-61,27,-62)):
                ocean.curve(p,*points)
        p.restore()

    bed = QPainterPath(P(-1,h-41*scale))
    bed.cubicTo(w*.11,h-40*scale,w*.14,h-7,w*.34,h-8)
    bed.cubicTo(w*.54,h-4,w*.60,h-12,w*.75,h-8)
    bed.cubicTo(w*.85,h-8,w*.91,h-44*scale,w+1,h-37*scale)
    sand = QLinearGradient(0,h-38*scale,0,h)
    sand.setColorAt(0, tint('#427891' if night else '#fff9da', 201))
    sand.setColorAt(1, tint('#153559' if night else theme['sand'], 213))
    p.save()
    p.setOpacity(1.)
    p.setCompositionMode(QPainter.CompositionMode_Source)
    ocean.below(p,w,h,bed,sand)
    p.restore()
    p.strokePath(bed,ocean.stroke('#71ddea' if night else '#fffef1',2.4))
    for side in (1,-1):
        p.save()
        p.translate(0 if side==1 else w,h)
        p.scale(side*scale,scale)
        for _ in range(40):
            x=rng.uniform(2,218)
            ocean.disk(p,x,-rng.uniform(1,max(4,31-x*.12)),rng.uniform(.5,1.7),tint('#c48856',139))
        ocean.star(p,111,-12,9,ocean.CORAL)
        ocean.disk(p,111,-12,2,'#ffcf87')
        ocean.icon(p,'coin',P(40,-13),15,'#b3784e')
        p.restore()


def _clear_account_row(p,w,h):
    # 左下角是 Codex 账户行。柔和地移除头像和文字前的沙滩、贝壳及水色。
    p.setOpacity(1.)
    p.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    p.setClipRect(QRectF(0,h-100,w,95))
    p.translate(0,h-27)
    p.scale(min(410,w*.82),67)
    clear = QRadialGradient(P(),1)
    clear.setColorAt(0,Qt.black)
    clear.setColorAt(.685,Qt.black)
    clear.setColorAt(1,Qt.transparent)
    p.fillRect(QRectF(0,-1,1,2),clear)


def render_ocean(w,h,night=False):
    image = QImage(w,h,QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        _wave_strip(p,w,night)
        # 只有柔光和渐变使用小画布，合成到静态缓存后不随鱼群动画重算。
        depth = h-WAVE_HEIGHT
        scale = min(1., 720/w, 540/depth)
        light = QImage(round(w*scale),round(depth*scale),image.format())
        light.fill(Qt.transparent)
        with QPainter(light) as q:
            q.setRenderHint(QPainter.Antialiasing)
            _sunlit_water(q,light.width(),light.height(),night,w)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(QRectF(0,WAVE_HEIGHT,w,depth),light)
        _edge_water(p,w,h,night)
        # 独立合成礁石，保留珊瑚的暖色，不加深输入框下方的水色。
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(.68)
        _seafloor(p,w,h,hud_theme('ocean'),night)
        _clear_account_row(p,w,h)
    return image


def _fish(p, x, y, size, ink, beat):
    # 尾鳍与胸鳍分别摆动，鱼身沿游动方向轻微倾斜。
    p.save()
    p.translate(x,y)
    p.scale(size,size)
    p.rotate(4*sin(beat))
    p.setPen(ocean.stroke(ocean.NAVY, 1.15))
    p.setBrush(QColor(ink))
    tail = -18 - 2*sin(beat)
    p.drawPolygon(ocean.poly((-9,0),(tail,-7),(tail+1.6,0),(tail,7)))
    p.drawPolygon(ocean.poly((-6,-4),(-3,-10),(5,-5)))
    body = QPainterPath(P(-11,0))
    body.cubicTo(-4,-10,10,-10,13,0)
    body.cubicTo(10,10,-4,10,-11,0)
    p.drawPath(body)
    p.setBrush(Qt.NoBrush)
    p.setPen(ocean.stroke('#fff4d9',3.1))
    ocean.curve(p,2,-6,0,-2,1,3,3,6)
    p.setPen(ocean.stroke(ocean.NAVY,1))
    p.setBrush(QColor('#ffcf60'))
    p.drawPolygon(ocean.poly((1,1),(-5,2+2*sin(beat+.6)),(-2,4)))
    ocean.disk(p,7,-1.2,2.3,'#ffffff')
    ocean.disk(p,7.5,-1.2,1.5,ocean.NAVY)
    p.restore()


SCHOOL_WIDTH, SCHOOL_HEIGHT = 176, 92
_FORMATION = ((141,45,1.25),(98,26,.95),(91,68,.88),(42,52,1.02),(51,16,.70))
_FISH_COLORS = ('#ff833c','#059a97','#ffb12b','#4389d6','#f56467')


def paint_school(p, phase, rightward, fish):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if not rightward:
        p.translate(SCHOOL_WIDTH,0)
        p.scale(-1,1)
    for x,y,size,ink,offset in fish:
        beat = phase*26*pi + offset
        _fish(p,x+3*sin(beat*.22),y+4*sin(beat*.3+offset),size,ink,beat)
    for i in range(3):
        u = (phase*3+i/3)%1
        ocean.bubble(p,164+4*sin(u*8)-30*u,43-u*36,1.7+u*1.5,sin(pi*u))
    p.restore()


class _School(Decoration):
    def __init__(self):
        super().__init__()
        self.rng = Random()
        self.timeline = QTimeLine(9000,self)
        self.timeline.setUpdateInterval(50)
        self.timeline.setEasingCurve(QEasingCurve.Linear)
        self.timeline.valueChanged.connect(self._advance)
        self.timeline.finished.connect(self.hide)
        self.next_at = time.monotonic()+2

    def _start_pass(self, now):
        # 每次入场生成一次编队。游动期间每条鱼的大小、颜色和摆尾相位保持稳定。
        rng = self.rng
        colors = rng.sample(_FISH_COLORS,rng.randint(2,5))
        self.fish = [(x,y,size*rng.uniform(.90,1.10),ink,rng.uniform(0,2*pi))
                     for (x,y,size),ink in zip(_FORMATION,colors)]
        self.rightward = rng.choice((True,False))
        self.depth = rng.uniform(.34,.70)
        self.swell = rng.uniform(0,2*pi)
        travel = self.host_area.width()-SCHOOL_WIDTH
        duration = round(1000*travel/rng.uniform(112,155))
        self.timeline.setDuration(min(20000,max(5700,duration)))
        self.next_at = now+self.timeline.duration()/1000+rng.uniform(16,32)
        self.setWindowOpacity(0)
        self.timeline.start()

    def stop(self):
        # 游到一半被切窗打断时，避免继续等待整段游程和休息时间。
        if self.isVisible():
            self.next_at = min(self.next_at, time.monotonic() + 2)
        self.timeline.stop()
        self.hide()

    def _area(self, phase):
        # 在宿主内横穿，允许负屏幕坐标和途中调整窗口大小。
        w, h = self.host_area.width(), self.host_area.height()
        x = (phase if self.rightward else 1-phase)*(w-SCHOOL_WIDTH)
        y = h*self.depth + min(42,h*.055)*sin(phase*2*pi+self.swell)
        return QRect(self.host_area.x()+round(x),self.host_area.y()+round(y)-SCHOOL_HEIGHT//2,
                     SCHOOL_WIDTH,SCHOOL_HEIGHT)

    def _advance(self, phase):
        self.move(self._area(phase).topLeft())
        # 两端清晰，进入阅读区时平滑降低不透明度，离开后恢复。
        edge = min(phase,1-phase)
        t = min(1.,max(0.,(edge-.12)/.16))
        self.setWindowOpacity(min(1.,edge/.07)*(.66-.42*t*t*(3-2*t)))
        self.update()

    def sync(self, frame):
        now = time.monotonic()
        self.host_area = frame.geometry()
        if not self.isVisible():
            if now < self.next_at:
                return
            self._start_pass(now)
        self.follow(self._area(self.timeline.currentValue()),int(frame.winId()))

    def paintEvent(self,event):
        with QPainter(self) as p:
            paint_school(p,self.timeline.currentValue(),self.rightward,self.fish)


class OceanFrame(CachedScene):
    def __init__(self):
        super().__init__('astra-sea')
        self.school = _School()
        self.water = self.water_key = None
        self.night = False

    def pause_motion(self):
        self.school.stop()

    def suspend(self):
        self.pause_motion()
        self.hide()

    def dispose(self):
        self.suspend()
        self.renderer.shutdown(wait=True, cancel_futures=True)
        self.school.deleteLater()
        self.deleteLater()

    def sync(self, bounds, host, motion, night=False):
        if bounds is None or bounds.width()<460 or bounds.height()<320:
            self.suspend()
            return
        self.night = night
        self.follow(bounds,host)
        self._sync_water()
        if self.water is not None and motion and motion_allowed():
            interval = SCENE_TIMING[self.quality][2]
            if self.school.timeline.updateInterval() != interval:
                self.school.timeline.setUpdateInterval(interval)
            self.school.sync(self)
        else:
            self.school.stop()

    def _sync_water(self):
        key = (self.width(),self.height(),self.night)
        result = self.request_image(key,self.water_key,render_ocean)
        if result is not None:
            self.water,self.water_key = result,key
            self.refresh_background()

    def background_image(self):
        return self.water
