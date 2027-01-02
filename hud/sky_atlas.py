"""Offline J2000 sky atlas. Coordinates and figure credits: installer/THIRD-PARTY.md."""
from functools import lru_cache
import gzip
import json
from math import cos, hypot, radians, sin
from pathlib import Path
import sys

_SOURCE = Path(__file__).with_name('sky_catalog.json.gz')
SKY_BINARY = _SOURCE.with_name('sky_catalog.bin') if getattr(sys, 'frozen', False) else None
SKY_LIBRARY = _SOURCE.with_name('AstraSky.dll') if getattr(sys, 'frozen', False) else None

BEIJING = (39.9042, 116.4074)
J2000 = 946728000  # 2000-01-01 12:00 UTC，秒
NAMES = {
    'And':'仙女', 'Ant':'唧筒', 'Aps':'天燕', 'Aql':'天鹰', 'Aqr':'宝瓶', 'Ara':'天坛',
    'Ari':'白羊', 'Aur':'御夫', 'Boo':'牧夫', 'CMa':'大犬', 'CMi':'小犬', 'CVn':'猎犬',
    'Cae':'雕具', 'Cam':'鹿豹', 'Cap':'摩羯', 'Car':'船底', 'Cas':'仙后', 'Cen':'半人马',
    'Cep':'仙王', 'Cet':'鲸鱼', 'Cha':'蝘蜓', 'Cir':'圆规', 'Cnc':'巨蟹', 'Col':'天鸽',
    'Com':'后发', 'CrA':'南冕', 'CrB':'北冕', 'Crt':'巨爵', 'Cru':'南十字', 'Crv':'乌鸦',
    'Cyg':'天鹅', 'Del':'海豚', 'Dor':'剑鱼', 'Dra':'天龙', 'Equ':'小马', 'Eri':'波江',
    'For':'天炉', 'Gem':'双子', 'Gru':'天鹤', 'Her':'武仙', 'Hor':'时钟', 'Hya':'长蛇',
    'Hyi':'水蛇', 'Ind':'印第安', 'LMi':'小狮', 'Lac':'蝎虎', 'Leo':'狮子', 'Lep':'天兔',
    'Lib':'天秤', 'Lup':'豺狼', 'Lyn':'天猫', 'Lyr':'天琴', 'Men':'山案', 'Mic':'显微镜',
    'Mon':'麒麟', 'Mus':'苍蝇', 'Nor':'矩尺', 'Oct':'南极', 'Oph':'蛇夫', 'Ori':'猎户',
    'Pav':'孔雀', 'Peg':'飞马', 'Per':'英仙', 'Phe':'凤凰', 'Pic':'绘架', 'PsA':'南鱼',
    'Psc':'双鱼', 'Pup':'船尾', 'Pyx':'罗盘', 'Ret':'网罟', 'Scl':'玉夫', 'Sco':'天蝎',
    'Sct':'盾牌', 'Ser':'巨蛇', 'Sex':'六分仪', 'Sge':'天箭', 'Sgr':'人马', 'Tau':'金牛',
    'Tel':'望远镜', 'TrA':'南三角', 'Tri':'三角', 'Tuc':'杜鹃', 'UMa':'大熊', 'UMi':'小熊',
    'Vel':'船帆', 'Vir':'室女', 'Vol':'飞鱼', 'Vul':'狐狸',
}


def direction(ra, dec):
    """Equatorial degrees to a unit vector."""
    ra, dec = radians(ra), radians(dec)
    return cos(dec)*cos(ra), cos(dec)*sin(ra), sin(dec)


@lru_cache(maxsize=1)
def catalog():
    # 仅打开星图时读盘一次，保留星座节点的行号，避免每次刷新做数万次三角运算。
    if SKY_BINARY and SKY_BINARY.is_file():
        from sky_projection import read_table
        try:
            return read_table(_SOURCE, SKY_BINARY)
        except (OSError, ValueError):
            pass
    with gzip.open(_SOURCE, 'rt', encoding='utf8') as stream:
        data = json.load(stream)
    lines = data['lines']
    nodes = {i for edges in lines.values() for edge in edges for i in edge}
    stars = [(*direction(ra, dec), mag, ci, i in nodes)
             for i, (ra, dec, mag, ci) in enumerate(data['stars'])]
    return stars, lines


def sidereal_angle(timestamp, longitude):
    # 格林尼治平恒星时近似，UTC 代替 UT1。经度东正西负，和系统时区无关。
    days = (timestamp-J2000)/86400
    t = days/36525
    return (280.46061837 + 360.98564736629*days + .000387933*t*t - t**3/38710000 + longitude) % 360


def sky_axes(timestamp, latitude, longitude):
    # 将当地的西、南、天顶三个轴反向岁差变换到 J2000，整幅天空只变换三次。
    t = (timestamp-J2000)/(36525*86400)
    zeta = radians((2306.2181*t + .30188*t*t + .017998*t**3)/3600)
    z = radians((2306.2181*t + 1.09468*t*t + .018203*t**3)/3600)
    theta = radians((2004.3109*t - .42665*t*t - .041833*t**3)/3600)
    phase = radians(sidereal_angle(timestamp, longitude)) - z
    c, s = cos(phase), sin(phase)
    lat = radians(latitude)
    a, b = cos(lat), sin(lat)

    def reference(x, y, z):
        u = x*cos(theta) + z*sin(theta)
        return (u*cos(zeta)+y*sin(zeta), y*cos(zeta)-u*sin(zeta), z*cos(theta)-x*sin(theta))

    return reference(s, -c, 0), reference(b*c, b*s, -a), reference(a*c, a*s, b)


@lru_cache(maxsize=1)
def _projector():
    if SKY_LIBRARY and SKY_LIBRARY.is_file():
        from sky_projection import load_projector
        try:
            return load_projector(SKY_LIBRARY)
        except (OSError, AttributeError):
            pass
    return None


def project(timestamp, location, width, height):
    """Zenith-centred stereographic chart, north up and east left as seen looking up."""
    west, south, up = sky_axes(timestamp, *location)
    cx, cy = width/2, height/2
    # 地平圈外接窗口，两个轴共用同一比例，边缘按视野裁切而非压扁。
    radius = hypot(cx, cy)
    stars, lines = catalog()
    limit = min(7.5, 4.4 + radius/340)
    frame = (*west, *south, *up, cx, cy, radius, limit)
    native = _projector() if hasattr(stars, 'project') else None
    result = stars.project(native, frame) if native else None
    if result is None:
        result = _project_python(stars, frame, width, height)
    dots, nodes = result
    return dots, _segments(lines, nodes, width, height)


def _project_python(stars, frame, width, height):
    wx,wy,wz,sx,sy,sz,ux,uy,uz,cx,cy,radius,limit = frame
    dots, nodes = [], {}
    for i, (x,y,z,mag,ci,linked) in enumerate(stars):
        if mag > limit and not linked:
            continue
        up = ux*x + uy*y + uz*z
        if up < 0:
            continue
        k = radius/(1+up)
        px = cx + k*(wx*x + wy*y + wz*z)
        py = cy + k*(sx*x + sy*y + sz*z)
        if linked:
            nodes[i] = (px, py)
        if -12 <= px <= width+12 and -12 <= py <= height+12:
            dots.append((px, py, mag, ci))
    return dots, nodes


def _segments(lines, nodes, width, height):
    segments = {}
    for name, edges in lines.items():
        visible = []
        for i, j in edges:
            if i not in nodes or j not in nodes:
                continue
            (x,y), (u,v) = nodes[i], nodes[j]
            if max(x,u) >= 0 and min(x,u) <= width and max(y,v) >= 0 and min(y,v) <= height:
                visible.append((x,y,u,v))
        if visible:
            segments[name] = visible
    return segments
