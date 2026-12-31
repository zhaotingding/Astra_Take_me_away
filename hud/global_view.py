"""Native click-through surfaces shared by Codex global views."""
import ctypes
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
import os
import json
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from native_window import configure_hwnd, windows_dll
from hud_model import GREEN
from skins import COSMOS_BLACK, OCEAN_INK, OCEAN_WATER
from transparent import background_color, hex_color, rgb


# 手动导入与用户确认的本机切换共用同一套色值。
PALETTES = {
    'cosmos': dict(variant='dark', surface=COSMOS_BLACK, ink='#FFFFFF', accent='#339CFF', contrast=60),
    'ocean': dict(variant='light', surface=OCEAN_WATER[1], ink=OCEAN_INK, accent=GREEN.upper(), contrast=45),
}
# Codex 桌面端对 ChromeTheme 做完整结构校验，缺少 semanticColors 或 fonts 时会丢弃整段主题。
SEMANTIC_COLORS = {
    'cosmos': dict(diffAdded='#40C977', diffRemoved='#FA423E', skill='#AD7BF9'),
    'ocean': dict(diffAdded='#008651', diffRemoved='#BA2623', skill='#7240BD'),
}

# 星位间隔（秒）、流星与鱼群帧间隔（毫秒）。所有档位沿用同一份全尺寸绘制代码。
SCENE_TIMING = {'quality': (15,33,33), 'balanced': (30,40,50), 'eco': (60,60,80)}


def theme_code(skin):
    colors = PALETTES[skin].copy()
    variant = colors.pop('variant')
    colors.update(accentSource='custom', opaqueWindows=True,
                  fonts=dict(code=None, ui=None),
                  semanticColors=SEMANTIC_COLORS[skin].copy())
    return 'codex-theme-v1:' + json.dumps(dict(codeThemeId='codex', theme=colors, variant=variant),
                                           separators=(',', ':'))


def _body_points(bounds):
    # 多屏失焦时仍可采样。每个点都检查归属，跳过被其他窗口挡住的像素。
    x,y,w,h = (bounds[k] for k in ('x','y','width','height'))
    return [(x+int(w*u), y+int(h*v)) for u,v in
            ((.27,.31),(.34,.67),(.43,.44),(.53,.58),(.63,.24),(.70,.49),(.76,.64))]


def sample_surface(desktop, hwnd, bounds, layer=None):
    points = _body_points(bounds)
    if layer is not None:
        # 沿用七个样本，扣除缓存中的水深渐变与光束后再校验原生配色。
        return native_color(desktop, hwnd, bounds, layer, points)
    return background_color(desktop.sample(points, {hwnd}, require_foreground=False))


def native_color(desktop, hwnd, bounds, layer, points):
    # 根据当前贴图反推原生底色，避免把星光、海浪或上次的颜色补偿计入下一轮。
    x,y,w,h = (bounds[k] for k in ('x','y','width','height'))
    colors = []
    for px,py,color in desktop.sample(points,{hwnd},require_foreground=False,with_positions=True):
        if layer is not None and not layer.isNull():
            ink = layer.pixelColor((px-x)*layer.width()//w,(py-y)*layer.height()//h)
            alpha = ink.alphaF()
            if alpha > .5:
                continue
            color = hex_color([(c-a*alpha)/(1-alpha) for c,a in zip(rgb(color),ink.getRgb())])
        colors.append(color)
    return background_color(colors)


def sample_regions(desktop, hwnd, bounds, layer, *, native_body=False):
    """Reuse the same sparse positions for restart checks and sky balancing."""
    x,y,w,h = (bounds[k] for k in ('x','y','width','height'))
    body = (native_color(desktop,hwnd,bounds,layer,_body_points(bounds)) if native_body
            else sample_surface(desktop,hwnd,bounds))
    left = [(x+int(w*u),y+int(h*v)) for u in (.035,.085,.135) for v in (.19,.34,.52,.72,.81)]
    top = [(x+int(w*u),y+min(26,int(h*v))) for u in (.32,.39,.47,.54,.62,.79,.84)
           for v in (.014,.032)]
    return {'正文':body, '左侧':native_color(desktop,hwnd,bounds,layer,left),
            '顶部':native_color(desktop,hwnd,bounds,layer,top)}


def surface_matches(scene, color):
    """Compare the sampled background with the preset, including the scene's own tint."""
    if not color or scene not in PALETTES:
        return False
    r,g,b = (sample-target for sample,target in zip(rgb(color), rgb(PALETTES[scene]['surface'])))
    if scene == 'ocean':
        return max(abs(r),abs(g),abs(b)) <= 12
    return max(abs(r),abs(g),abs(b)) <= 8


def surface_style(color, previous=None):
    # 相邻区间留出回差，滚动到代码块时不因轻微明暗变化来回闪烁。
    r,g,b = rgb(color)
    level = .213*r + .715*g + .072*b
    if previous == 'black' and level < 19:
        return previous
    if previous == 'gray' and 11 <= level < 96:
        return previous
    if previous == 'mid' and 75 <= level < 163:
        return previous
    if previous == 'light' and level >= 138:
        return previous
    if level < 15:
        return 'black'
    if level < 86:
        return 'gray'
    return 'mid' if level < 150 else 'light'


def client_frame(host):
    """Read just the live client bounds, including during a drag between capture frames."""
    if not host or not host.get('hwnd') or os.name != 'nt':
        return None
    user = windows_dll('user32')
    hwnd = wintypes.HWND(host['hwnd'])
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value != host.get('pid') or user.IsIconic(hwnd) or not user.IsWindowVisible(hwnd):
        return None
    rect, origin = wintypes.RECT(), wintypes.POINT()
    if not user.GetClientRect(hwnd, ctypes.byref(rect)) or not user.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    return dict(x=origin.x, y=origin.y, width=rect.right, height=rect.bottom)


def above_host(surface, host):
    # 只放到宿主正上方，不开启全桌面置顶，其他应用和 Astra 的交互窗口仍在前面。
    user = windows_dll('user32')
    user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetWindow.restype = wintypes.HWND
    previous = user.GetWindow(host, 3)  # GW_HWNDPREV
    if previous == surface:
        return
    if previous and user.GetWindowLongPtrW(previous, -20) & 8:  # WS_EX_TOPMOST
        previous = None  # HWND_TOP of the regular window band
    user.SetWindowPos(surface, previous, 0, 0, 0, 0, 0x0213)  # no move/size/activation/owner change


class Decoration(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus |
                         Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

    def follow(self, bounds, host):
        if self.geometry() != bounds:
            self.setGeometry(bounds)
        if not self.isVisible():
            self.show()
            configure_hwnd(int(self.winId()))
        if os.name == 'nt':
            above_host(int(self.winId()), host)


class CachedScene(Decoration):
    """One background job at a time. Keep the old full-resolution image during a drag."""
    def __init__(self, worker_name):
        super().__init__()
        self.renderer = ThreadPoolExecutor(max_workers=1, thread_name_prefix=worker_name)
        self.pending = self.pending_key = None
        self.render_size = self.sample_size = None
        self.resize_until = 0
        self.quality = 'balanced'
        self.last_frame = None
        self.next_sync = 0

    def needs_sync(self, host, native):
        # 原生窗口仍按原节拍跟随。静止时跳过重复的 DPI 换算和图层排序。
        now = time.monotonic()
        if (self.isVisible() and self.pending is None and not self.resize_until
                and self.last_frame == (host,native) and now < self.next_sync):
            return False
        self.last_frame = (host,native)
        self.next_sync = now + .5
        return True

    def render_ready(self):
        size = self.size()
        now = time.monotonic()
        if size != self.render_size:
            if self.render_size is not None:
                self.resize_until = now + .25
            self.render_size = size
        if now < self.resize_until:
            return False
        self.resize_until = 0
        return True

    def request_image(self, key, current, render):
        if not self.render_ready():
            return None
        if self.pending is not None:
            if not self.pending.done():
                return None
            result = self.pending.result()
            self.pending = None
            if self.pending_key == key:
                return result
        if current != key:
            self.pending_key = key
            self.pending = self.renderer.submit(render, *key)
        return None

    def paint_cached(self, image):
        if image is None:
            return
        with QPainter(self) as p:
            if image.size() == self.size():
                p.drawImage(0,0,image)
            else:
                p.drawImage(self.rect(),image)
