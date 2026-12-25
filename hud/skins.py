"""Local appearance preferences, modern HUD glass themes, and speed motion."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from local_io import write_json_atomic
from hud_model import display_options
from sizing import normalize_scale
from transparent import mix

SKINS = {
    'system': '跟随系统',
    'obsidian': '磨砂暗夜',
    'frosted': '凝霜浅雾',
    'transparent': '透明反色',
    'cream': '奶油暖纸',
    'forest': '森林像素',
}

DEFAULT_SKIN = 'system'
DEFAULT_VIEW_MODE = 'expanded'

VIEW_MODE_KEYS = ('auto', 'floating', 'compact', 'expanded')

# Rich theme definitions consumed by both PySide6 Acrylic HUD and Tk fallback.
HUD_THEMES = {
    'obsidian': dict(
        name='磨砂暗夜',
        dark=True,
        acrylic=True,
        acrylic_abgr=0xB8121620,
        bg='#141923',
        surface='#1b2230',
        surface_alpha=216,
        tile='#21293a',
        tile_alpha=155,
        border='#ffffff',
        border_alpha=30,
        inner_glow='#ffffff',
        inner_glow_alpha=18,
        fg='#f3f6fb',
        muted='#94a3b8',
        faint='#64748b',
        dim='#2a3345',
        accent='#38bdf8',
        live='#34d399',
        ok='#34d399',
        warn='#f59e0b',
        danger='#f87171',
        hover_bg='#ffffff',
        hover_alpha=26,
        tooltip_bg='#0b0f17',
        pixel_digits=False,
    ),
    'frosted': dict(
        name='凝霜浅雾',
        dark=False,
        acrylic=True,
        acrylic_abgr=0xC8F4F7FB,
        bg='#f4f7fb',
        surface='#f8fafd',
        surface_alpha=224,
        tile='#e7edf5',
        tile_alpha=175,
        border='#0f172a',
        border_alpha=24,
        inner_glow='#ffffff',
        inner_glow_alpha=160,
        fg='#0f172a',
        muted='#475569',
        faint='#64748b',
        dim='#d6dfeb',
        accent='#0284c7',
        live='#059669',
        ok='#059669',
        warn='#d97706',
        danger='#dc2626',
        hover_bg='#0f172a',
        hover_alpha=18,
        tooltip_bg='#1e293b',
        pixel_digits=False,
    ),
    'transparent': dict(
        name='透明反色',
        dark=True,
        acrylic=False,
        acrylic_abgr=0x00000000,
        bg='#211f1f',
        surface='#18191e',
        surface_alpha=150,
        tile='#24262e',
        tile_alpha=135,
        border='#ffffff',
        border_alpha=36,
        inner_glow='#ffffff',
        inner_glow_alpha=16,
        fg='#dee0e0',
        muted='#b2b6b8',
        faint='#8c9196',
        dim='#44474d',
        accent='#60a5fa',
        live='#34d399',
        ok='#34d399',
        warn='#fbbf24',
        danger='#f87171',
        hover_bg='#ffffff',
        hover_alpha=28,
        tooltip_bg='#111318',
        pixel_digits=False,
    ),
    'cream': dict(
        name='奶油暖纸',
        dark=False,
        acrylic=False,
        acrylic_abgr=0x00000000,
        bg='#f7f2e8',
        surface='#f7f2e8',
        surface_alpha=246,
        tile='#ece4d6',
        tile_alpha=235,
        border='#cbbba8',
        border_alpha=155,
        inner_glow='#fffdf8',
        inner_glow_alpha=190,
        fg='#453c38',
        muted='#72645d',
        faint='#918178',
        dim='#dcd2c5',
        accent='#9a5b3e',
        live='#3f8256',
        ok='#3f8256',
        warn='#c47a22',
        danger='#bd443c',
        hover_bg='#453c38',
        hover_alpha=20,
        tooltip_bg='#3b332f',
        pixel_digits=False,
    ),
    'forest': dict(
        name='森林像素',
        dark=True,
        acrylic=False,
        acrylic_abgr=0x00000000,
        bg='#1b3128',
        surface='#1b3128',
        surface_alpha=245,
        tile='#233f34',
        tile_alpha=235,
        border='#44715f',
        border_alpha=150,
        inner_glow='#a8cf9b',
        inner_glow_alpha=24,
        fg='#d7e9b2',
        muted='#9ebe98',
        faint='#789b79',
        dim='#315244',
        accent='#8fd68a',
        live='#6ee7b7',
        ok='#8fd68a',
        warn='#f5be4f',
        danger='#f27770',
        hover_bg='#d7e9b2',
        hover_alpha=24,
        tooltip_bg='#102019',
        pixel_digits=True,
    ),
}


def system_dark_mode():
    """Tk 和无法识别配色的 Qt 使用系统应用主题。"""
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
        except OSError:
            pass
    elif sys.platform == 'darwin':
        try:
            info = subprocess.run(['defaults', 'read', '-g', 'AppleInterfaceStyle'],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=1.5)
            return info.returncode == 0 and b'dark' in info.stdout.lower()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return True


def hud_theme(skin, *, dark=None):
    """Return full theme token dictionary for the requested skin."""
    if skin in HUD_THEMES:
        return dict(HUD_THEMES[skin])
    if dark is None:
        dark = system_dark_mode()
    bg, fg = ('#000000', '#ffffff') if dark else ('#ffffff', '#000000')
    theme = dict(HUD_THEMES['obsidian' if dark else 'frosted'])
    theme.update(name=SKINS['system'], bg=bg, surface=bg, fg=fg,
                 surface_alpha=255, tile_alpha=255, acrylic=False, inner_glow_alpha=0,
                 tile='#191919' if dark else '#f3f4f5', dim='#393939' if dark else '#d8dadd',
                 muted='#b6b6b6' if dark else '#474b50', faint='#999999' if dark else '#60656b')
    return theme


def fixed_palette(skin):
    """Legacy Tk-compatible flat color dict for all non-transparent skins."""
    theme = hud_theme(skin)
    return {key: theme[key] for key in ('bg', 'fg', 'muted', 'faint', 'dim', 'accent', 'tile',
                                         'live', 'ok', 'warn', 'danger')} | {
        'border': mix(theme['fg'], theme['bg'], 0.22),
    }


def read_preferences(path):
    result = dict(
        skin=DEFAULT_SKIN,
        minimal=False,
        compact=False,
        pin=False,
        position=None,
        scale=1.0,
        view_mode=DEFAULT_VIEW_MODE,
        hover_opens_panel=False,
    )
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        if not isinstance(value, dict):
            return result
        if value.get('language') in ('en', 'zh'):
            result['language'] = value['language']
        if isinstance(value.get('display'), dict):
            result['display'] = display_options(value['display'])
        if value.get('skin') in SKINS:
            result['skin'] = value['skin']
        result['scale'] = normalize_scale(value.get('scale', 1.0))
        # 旧版 pin 无法区分固定面板与主动锁定，首次迁移解锁但保留位置与缩放。
        result['pin'] = value.get('position_locked') is True
        for key in ('minimal', 'compact', 'hover_opens_panel'):
            if type(value.get(key)) is bool:
                result[key] = value[key]
        mode = value.get('view_mode')
        if mode in VIEW_MODE_KEYS:
            result['view_mode'] = mode
        elif result['minimal']:
            result['view_mode'] = 'auto'
        elif result['compact']:
            result['view_mode'] = 'compact'
        if result['view_mode'] in ('auto', 'floating'):
            # 旧版只存视图类型，未区分手动展开与收起。首次迁移默认展开。
            result['panel_open'] = value.get('panel_open') is not False
        pos = value.get('position')
        if isinstance(pos, list) and len(pos) == 2 and all(type(n) is int and abs(n) <= 100000 for n in pos):
            result['position'] = pos
            size = value.get('position_size')
            if isinstance(size, list) and len(size) == 2 and all(type(n) is int and 0 < n <= 100000 for n in size):
                result['position_size'] = size
    except (OSError, ValueError, TypeError):
        pass
    return result


def write_preferences(path, skin, minimal, compact, pin=False, position=None, scale=1.0, view_mode=None, position_size=None, hover_opens_panel=False, panel_open=False, display=None, language=None):
    if skin not in SKINS:
        raise ValueError('Unknown skin')
    if view_mode not in VIEW_MODE_KEYS:
        view_mode = 'auto' if minimal else 'compact' if compact else DEFAULT_VIEW_MODE
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(
        skin=skin,
        minimal=bool(minimal),
        compact=bool(compact),
        pin=bool(pin),
        position_locked=bool(pin),
        position=position,
        scale=normalize_scale(scale),
        view_mode=view_mode,
        hover_opens_panel=bool(hover_opens_panel),
    )
    if view_mode in ('auto', 'floating'):
        payload['panel_open'] = bool(panel_open)
    if position is not None and position_size:
        payload['position_size'] = list(position_size)
    if (display is None or language is None) and path.exists():
        previous = read_preferences(path)
        if display is None:
            display = previous.get('display')
        if language is None:
            language = previous.get('language')
    if language in ('zh', 'en'):
        payload['language'] = language
    if display is not None:
        payload['display'] = display_options(display)
    write_json_atomic(path, payload)


def motion_cells(rate, active, loading, seconds, count=32):
    """Decorative intensity, never inferred token counts. Completed turns are still."""
    if loading:
        head = int(seconds * 8) % count
        return [max(0, 1 - ((head - i) % count) / 5) for i in range(count)]
    if not active:
        return [0.16] * count
    if rate is None or not math.isfinite(rate) or rate < 0:
        # A slow scanning highlight indicates waiting; no invented speed.
        head = int(seconds * 4) % count
    else:
        head = int(seconds * min(28, 3 + math.sqrt(rate) * 1.5)) % count
    return [max(0.08, 1 - ((head - i) % count) / 8) for i in range(count)]
