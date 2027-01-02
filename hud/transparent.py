"""Color-key transparency and sparse background sampling; no images or sockets."""
import ctypes
from native_window import windows_dll
from ctypes import wintypes
import os
from statistics import median

KEY='#010203'
DEFAULT_BG='#211f1f'
TRANSIENT_POPUP_CLASSES = frozenset({
    '#32768',
    'NotifyIconOverflowWindow',
    'TopLevelWindowForOverflowXamlIsland',
    'OwlElectron_NotifyIconHostWindow',
    'Shell_TrayWnd',
    'Shell_SecondaryTrayWnd',
    'Xaml_WindowedPopupClass',
    'Windows.UI.Core.CoreWindow',
})

def rgb(value):
    return tuple(int(value[i:i+2],16) for i in (1,3,5))

def hex_color(value):
    return '#'+''.join(f'{max(0,min(255,round(v))):02x}' for v in value)

def mix(foreground,background,amount):
    return hex_color([a*amount+b*(1-amount) for a,b in zip(rgb(foreground),rgb(background))])

def luminance(value):
    parts=[v/255 for v in rgb(value)]
    linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in parts]
    return sum(a*b for a,b in zip(linear,(.2126,.7152,.0722)))

def contrast(a,b):
    x,y=sorted((luminance(a),luminance(b)))
    return (y+.05)/(x+.05)

def palette(background):
    inverted=hex_color([255-v for v in rgb(background)])
    # Exact inversion approaches the original color around middle gray.
    # Preserve readable text there instead of showing gray on gray.
    primary=inverted
    if contrast(primary,background)<4.5:
        primary=max(('#000000','#ffffff'),key=lambda c:contrast(c,background))
    if primary==KEY:primary='#f7f7f7'
    return dict(bg=background,fg=primary,accent=primary,muted=mix(primary,background,.82),
                faint=mix(primary,background,.70),dim=mix(primary,background,.22))

def background_color(samples):
    colors=[c for c in samples if c is not None and c!=KEY]
    if len(colors)<3:return None
    return hex_color([median([rgb(c)[i] for c in colors]) for i in range(3)])

def sample_points(x,y,width,top,bottom):
    # These margins must remain unpainted in every draw state, including hover.
    ys=[top+int((bottom-top)*p) for p in (.2,.5,.8)]
    return [(x+offset,y+yy) for yy in ys for offset in (3,width-4)]

def content_height(compact,windows):
    if compact:return 114
    return 235 + (21 if len(windows) >= 2 else 0)

class DesktopColors:
    def __init__(self):
        self.available=os.name=='nt'
        if not self.available:return
        self.u=windows_dll('user32')
        self.g=windows_dll('gdi32')
        self.u.GetDC.argtypes=[wintypes.HWND];self.u.GetDC.restype=wintypes.HDC
        self.u.ReleaseDC.argtypes=[wintypes.HWND,wintypes.HDC]
        self.u.GetCursorPos.argtypes=[ctypes.POINTER(wintypes.POINT)]
        self.u.GetForegroundWindow.restype=wintypes.HWND
        self.u.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        self.u.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
        self.u.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT];self.u.GetAncestor.restype=wintypes.HWND
        self.u.WindowFromPoint.argtypes=[wintypes.POINT];self.u.WindowFromPoint.restype=wintypes.HWND
        self.u.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int];self.u.GetClassNameW.restype=ctypes.c_int
        self.u.GetWindowLongPtrW.argtypes=[wintypes.HWND,ctypes.c_int];self.u.GetWindowLongPtrW.restype=ctypes.c_ssize_t
        self.u.GetWindow.argtypes=[wintypes.HWND,wintypes.UINT];self.u.GetWindow.restype=wintypes.HWND
        self.g.GetPixel.argtypes=[wintypes.HDC,ctypes.c_int,ctypes.c_int];self.g.GetPixel.restype=wintypes.DWORD

    def cursor(self):
        if not self.available:return None
        point=wintypes.POINT()
        return (point.x,point.y) if self.u.GetCursorPos(ctypes.byref(point)) else None

    def foreground(self):
        return int(self.u.GetForegroundWindow() or 0) if self.available else None

    def foreground_covers(self, host, overlay):
        # 置顶统计条会命中自己。独立比较两个原生窗口的屏幕矩形，兼容不同 DPI。
        foreground = self.foreground()
        if not foreground or foreground in (host, overlay) or not overlay:
            return False
        pid = wintypes.DWORD()
        self.u.GetWindowThreadProcessId(foreground, ctypes.byref(pid))
        if pid.value == os.getpid():
            return False
        front, strip = wintypes.RECT(), wintypes.RECT()
        if not (self.u.GetWindowRect(foreground, ctypes.byref(front))
                and self.u.GetWindowRect(overlay, ctypes.byref(strip))):
            return False
        return (front.left < strip.right and strip.left < front.right
                and front.top < strip.bottom and strip.top < front.bottom)

    def is_transient_popup(self, hwnd):
        """识别系统托盘菜单、任务栏跳转列表及应用右键/悬浮弹窗，避免置顶浮窗遮挡菜单。"""
        if not self.available or not hwnd:
            return False
        get_cls = getattr(self.u, 'GetClassNameW', None)
        if get_cls is not None:
            buf = ctypes.create_unicode_buffer(128)
            if get_cls(hwnd, buf, 128) and buf.value in TRANSIENT_POPUP_CLASSES:
                return True
        get_long = getattr(self.u, 'GetWindowLongPtrW', None)
        if get_long is None:
            return False
        style = int(get_long(hwnd, -16)) & 0xFFFFFFFF
        ex = int(get_long(hwnd, -20)) & 0xFFFFFFFF
        if ex & 0x00000080:  # WS_EX_TOOLWINDOW
            return True
        if (style & 0x80000000) and not (style & (0x00040000 | 0x00C00000)):  # 无边框纯 WS_POPUP
            return True
        get_win = getattr(self.u, 'GetWindow', None)
        if get_win is not None and bool(get_win(hwnd, 4)) and (ex & 0x00000008):  # 置顶被拥有弹窗
            return True
        return False

    def foreground_popup_covers(self, host, overlay):
        if not self.foreground_covers(host, overlay):
            return False
        return self.is_transient_popup(self.foreground())

    def is_uncovered(self, points, allowed):
        # 检查目标坐标是否未被其他窗口遮挡（用于多屏场景下 Codex 失焦但仍可见时保持显示）
        if not self.available or not points or not allowed:
            return False
        for x, y in points:
            hit = self.u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
            root = int(self.u.GetAncestor(hit, 2) or 0)
            if root in allowed:
                return True
        return False

    def sample(self,points,allowed,*,require_foreground=True,with_positions=False):
        if not self.available or (require_foreground and self.foreground() not in allowed):return []
        dc=self.u.GetDC(None)
        if not dc:return []
        result=[]
        try:
            for x,y in points:
                hit=self.u.WindowFromPoint(wintypes.POINT(x,y))
                root=int(self.u.GetAncestor(hit,2) or 0)
                if root not in allowed:continue
                value=self.g.GetPixel(dc,x,y)
                if value!=0xffffffff:
                    color=hex_color((value&255,(value>>8)&255,(value>>16)&255))
                    result.append((x,y,color) if with_positions else color)
        finally:self.u.ReleaseDC(None,dc)
        return result
