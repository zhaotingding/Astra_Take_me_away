"""Local appearance preferences, modern HUD glass themes, and speed motion."""
import json
import math
from pathlib import Path

from local_io import write_json_atomic
from hud_model import display_options, normalize_view_mode
from sizing import normalize_scale
from transparent import mix

UNFINISHED = ('obsidian', 'cyber', 'frosted', 'cream', 'pop')
SKIN_GROUPS = (
    ('精选主题', ('ocean', 'cosmos', 'forest', 'industrial')),
    ('其他主题', UNFINISHED),
    ('自动模式', ('transparent',)),
)


DEFAULT_SKIN = 'ocean'
DEFAULT_GLOBAL_THEME = 'ocean'
COSMOS_BLACK = '#000003'
OCEAN_INK = '#0B3E64'
# 浪尖、浅水、中层、珊瑚礁和海床，浮窗与全局背景共用。
OCEAN_WATER = ('#77D9ED', '#D5F7FC', '#8EDDEA', '#53B3D3', '#287DA8')
GLOBAL_THEMES = ('off', 'ocean', 'cosmos')
# Retired names can still appear in an imported theme selection.
LEGACY_SKINS = {'system':'obsidian', 'sumi':'obsidian', 'celadon':'frosted'}
DEFAULT_VIEW_MODE = 'expanded'


# Rich theme definitions consumed by both PySide6 Acrylic HUD and Tk fallback.
HUD_THEMES = {
    'obsidian': dict(
        chip_style='pill', icon_style='line', numeric='sans',
        shell='glass', tile_style='glass', digit_style='sans', chart_style='spline', gauge_style='capsule',
        green='#26bd76', series2='#efae55', series3='#cc91ef', track='#424852',
        name='曜石琉璃',
        dark=True,
        acrylic=True,
        acrylic_abgr=0xB8141619,
        bg='#15171b',
        surface='#1b1e23',
        surface_alpha=216,
        tile='#2a2e35',
        tile_alpha=190,
        border='#ffffff',
        border_alpha=26,
        fg='#eceef1',
        muted='#9ba1a9',
        faint='#969da5',
        dim='#30353d',
        accent='#82acdf',
        live='#4cc38a',
        ok='#4cc38a',
        warn='#e3a64c',
        danger='#ef8179',
        hover_bg='#ffffff',
        hover_alpha=22,
        tooltip_bg='#0f1114',
        pixel_digits=False,
    ),
    'frosted': dict(
        chip_style='pill', icon_style='line', numeric='sans',
        shell='frost', tile_style='frost', digit_style='sans', chart_style='line', gauge_style='capsule',
        green='#087d50', series2='#a55e08', series3='#8a42ab', track='#d6dce6',
        name='凝霜浅雾',
        dark=False,
        acrylic=True,
        acrylic_abgr=0xC8F6F5F4,
        bg='#f4f5f6',
        surface='#fafafa',
        surface_alpha=224,
        tile='#e6eaee',
        tile_alpha=200,
        border='#1c1f24',
        border_alpha=22,
        fg='#1c1f24',
        muted='#575e67',
        faint='#626a73',
        dim='#dcdfe3',
        accent='#2963a7',
        live='#146f42',
        ok='#146f42',
        warn='#895611',
        danger='#b23029',
        hover_bg='#1c1f24',
        hover_alpha=16,
        tooltip_bg='#24272c',
        pixel_digits=False,
    ),
    'transparent': dict(
        chip_style='pill', icon_style='line', numeric='sans',
        shell='glass', tile_style='glass', digit_style='sans', chart_style='spline', gauge_style='capsule',
        green='#26bd76', series2='#efae55', series3='#cc91ef', track='#424852',
        name='自适应反色',
        dark=True,
        acrylic=False,
        acrylic_abgr=0x00000000,
        bg='#211f1f',
        surface='#18191e',
        surface_alpha=150,
        tile='#292b33',
        tile_alpha=200,
        border='#ffffff',
        border_alpha=36,
        fg='#dee0e0',
        muted='#b2b6b8',
        faint='#959ba1',
        dim='#44474d',
        accent='#8db4e6',
        live='#4cc38a',
        ok='#4cc38a',
        warn='#e8b04e',
        danger='#ef8179',
        hover_bg='#ffffff',
        hover_alpha=28,
        tooltip_bg='#111318',
        pixel_digits=False,
    ),
    'cream': dict(
        chip_style='stamp', icon_style='line', numeric='serif_lining',
        shell='paper', tile_style='ruled', digit_style='serif', chart_style='ink', gauge_style='double_rule',
        quota=dict(abundant=('#17582e','#0f4627'), surplus=('#536f23','#587328'),
                   critical=('#a44142','#a23a39'), severe=('#b21916','#a01311')),
        green='#4a7f3f', series2='#995b22', series3='#855281', track='#ddd3c2',
        name='奶油暖纸',
        dark=False,
        acrylic=False,
        acrylic_abgr=0x00000000,
        bg='#f7f2e8',
        surface='#f7f2e8',
        surface_alpha=246,
        tile='#ebe2d2',
        tile_alpha=235,
        border='#cbbba8',
        border_alpha=155,
        fg='#3f3632',
        muted='#665850',
        faint='#706258',
        dim='#dcd2c5',
        accent='#884b30',
        live='#34673e',
        ok='#34673e',
        warn='#884f0a',
        danger='#a7312f',
        hover_bg='#3f3632',
        hover_alpha=20,
        tooltip_bg='#3b332f',
        pixel_digits=False,
    ),
    'forest': dict(
        name='森林像素', dark=True, acrylic=False, acrylic_abgr=0, pixel_digits=True,
        chip_style='step', icon_style='forest', numeric='pixel',
        shell='forest', tile_style='forest', digit_style='pixel', chart_style='forest', gauge_style='forest',
        quota=dict(abundant=('#63fc9e','#78ffac'), surplus=('#b5e77e','#c0ef8a'),
                   normal=('#9dc4a4','#aecfb4'), critical=('#f8afa2','#ffbeb3'), severe=('#ff8880','#ff9189')),
        green='#6ef087', series2='#f4c462', series3='#e894ba', track='#234d34',
        bg='#0f2618', surface='#153321', surface_alpha=255, tile='#1d442d', tile_alpha=242,
        ink='#08170e', meadow='#122e1d', border='#45945c', border_hi='#78e88d', border_alpha=175,
        fg='#eef9dc', muted='#a8d4ab', faint='#90be95', dim='#2c5c3e', accent='#f6d56b',
        live='#82f795', ok='#82f795', warn='#f5b856', danger='#ff8e84',
        hover_bg='#e3eec7', hover_alpha=24, tooltip_bg='#0b1f13',
    ),
    'cyber': dict(
        chip_style='cut', icon_style='line', numeric='seven_seg',
        name='霓虹战术', dark=True, acrylic=False, acrylic_abgr=0,
        shell='chamfer', tile_style='bracket', digit_style='seven_seg', chart_style='radar', gauge_style='skew',
        bg='#090e17', surface='#0c121e', surface_alpha=246,
        tile='#172234', tile_alpha=235, border='#00e5ff', border_alpha=120,
        fg='#e6f7ff', muted='#8cb4cc', faint='#7fa8c2', dim='#20314a',
        accent='#2ce6ff', live='#2df0a0', ok='#2df0a0', warn='#ffc145', danger='#ff6b8b',
        green='#22e698', series2='#ffb838', series3='#e27aff', track='#233349',
        hover_bg='#2ce6ff', hover_alpha=26, tooltip_bg='#070b12', pixel_digits=False,
        quota=dict(abundant=('#2df0a0', '#5cffbc'), surplus=('#7adbb4', '#96ebca'),
                   critical=('#ff94ad', '#ffa8bd'), severe=('#ff5c7c', '#ff738f')),
    ),
    'industrial': dict(
        name='蒸汽时代', dark=False, acrylic=False, acrylic_abgr=0, pixel_digits=False,
        shell='industrial', tile_style='steel', digit_style='odometer', chart_style='recorder',
        gauge_style='fuel', chip_style='rect', icon_style='steel', numeric='din',
        bg='#bcbcb8', surface='#d2d1cb', surface_alpha=255, tile='#adada9', tile_alpha=255,
        border='#474947', border_alpha=166, fg='#121416', muted='#292d30', faint='#33383a',
        dim='#8a8982', accent='#642307', live='#064329', ok='#064329', warn='#573308', danger='#790e0d',
        green='#115e3c', series2='#894009', series3='#664385', track='#c2c1b9',
        hover_bg='#522813', hover_alpha=31, tooltip_bg='#151719',
        quota=dict(abundant=('#00532c','#004524'), surplus=('#195c32','#075529'),
                   normal=('#383b3d','#2e3233'), critical=('#862925','#7e231a'), severe=('#7b0907','#610803')),
    ),
    'cosmos': dict(
        name='星空典藏', dark=True, acrylic=False, acrylic_abgr=0,
        shell='cosmos', tile_style='star_glass', digit_style='constellation', chart_style='comet',
        gauge_style='cosmos', chip_style='star_pill', icon_style='cosmos', numeric='sans',
        bg=COSMOS_BLACK, surface=COSMOS_BLACK, surface_alpha=255, tile='#0b1326', tile_alpha=255,
        border='#85a7dc', border_alpha=60, fg='#d1e1f9', muted='#a2bce1', faint='#729ad4',
        dim='#0b1326', accent='#85a7dc', live='#59af9c', ok='#59af9c', warn='#cca76d',
        danger='#d87a89', hover_bg='#729ad4', hover_alpha=28, tooltip_bg='#030610',
        green='#3cb393', quota_ring='#89b6eb', series1='#347f79', series2='#597ba5', series3='#846fa4', track='#151f32',
        pixel_digits=False,
        quota_bar=dict(abundant='#319f7f', surplus='#6bb3a3', normal='#8499b7',
                       critical='#b97282', severe='#d0556a', unknown='#71859e'),
        quota_text=dict(abundant='#51b89b', surplus='#86c0b5', normal='#9dacc4',
                        critical='#d695a1', severe='#e27886', unknown='#899bb5'),
    ),
    'ocean': dict(
        name='海洋世界', dark=False, acrylic=False, acrylic_abgr=0,
        shell='ocean', tile_style='bubble_glass', digit_style='sealife', chart_style='wave',
        gauge_style='ocean', chip_style='pebble', icon_style='ocean', numeric='rounded',
        bg='#e3f2f9', surface='#f2fafd', surface_alpha=255, tile='#d4ebf5', tile_alpha=235,
        border='#0d2a3f', border_alpha=45, fg=OCEAN_INK, muted='#285571', faint='#365771', dim='#b5d7e7',
        accent='#006d32', live='#08633f', ok='#08633f', warn='#754500', danger='#a02627',
        green='#14825b', series2='#ce5023', series3='#7d4fc0', track='#cfe6f0',
        hover_bg='#0b6fa8', hover_alpha=18, tooltip_bg='#0d2a3f', pixel_digits=False,
        tide_ring='#10774f', tide_water='#b1e3f5', bubble='#57b7de', sand='#fae6bd',
        water_cards=(('#f9ffff','#c4f1fb'),('#e8faff','#c3ebf6'),
                     ('#d8f4fd','#b8e4f1'),('#d7f4fa','#b6deef')),
        quota_bar=dict(abundant='#08764a', surplus='#328763', normal='#617c90',
                       critical='#c45160', severe='#c91723', unknown='#647889'),
        quota_text=dict(abundant='#095d3c', surplus='#116246', normal='#3c5768',
                        critical='#a1323e', severe='#ac0e1e', unknown='#395b6c'),
    ),
    'pop': dict(
        chip_style='sticker', icon_style='bold', numeric='sans',
        name='波普贴纸', dark=False, acrylic=False, acrylic_abgr=0,
        stickers=('#c9f5dc', '#ffe0cc', '#ffeda3', '#e3dcff'),
        shell='pop', tile_style='sticker', digit_style='heavy', chart_style='pop', gauge_style='candy',
        bg='#fffaf0', surface='#fffaf0', surface_alpha=255,
        tile='#e3dcff', tile_alpha=255, border='#161822', border_alpha=240,
        fg='#141622', muted='#41434f', faint='#525462', dim='#cbd3f0',
        accent='#ad104e', live='#0e6440', ok='#0e6440', warn='#814609', danger='#ac1634',
        green='#0f7a4c', series2='#cb4a07', series3='#b0158c', track='#e0d9d2',
        hover_bg='#ad104e', hover_alpha=18, tooltip_bg='#141622', pixel_digits=False,
        quota=dict(abundant=('#0d5e3c', '#094d30'), surplus=('#1f6e4c', '#196343'),
                   critical=('#a82c48', '#9c243f'), severe=('#b81432', '#a10d28')),
    ),
}

SKINS = {key: HUD_THEMES[key]['name'] + (' · 打磨中' if key in UNFINISHED else '')
         for _, keys in SKIN_GROUPS for key in keys}


def hud_theme(skin):
    return dict(HUD_THEMES.get(LEGACY_SKINS.get(skin, skin), HUD_THEMES[DEFAULT_SKIN]))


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
        if value.get('beta_updates') is True:
            result['beta_updates'] = True
        if value.get('language') in ('en', 'zh'):
            result['language'] = value['language']
        if value.get('global_theme') in GLOBAL_THEMES:
            result['global_theme'] = value['global_theme']
        if isinstance(value.get('display'), dict):
            result['display'] = display_options(value['display'])
        # Pre-Ocean preferences have no marker. Read them as Ocean without touching the file
        # during installation/rollback. Every normal save persists the choice across releases.
        skin = value.get('skin') if value.get('ocean_default_applied') is True else 'ocean'
        if isinstance(skin, str):
            skin = LEGACY_SKINS.get(skin, skin)
            if skin in SKINS:
                result['skin'] = skin
        result['scale'] = normalize_scale(value.get('scale', 1.0))
        # 旧版 pin 无法区分固定面板与主动锁定，首次迁移解锁但保留位置与缩放。
        result['pin'] = value.get('position_locked') is True
        for key in ('minimal', 'compact', 'hover_opens_panel'):
            if type(value.get(key)) is bool:
                result[key] = value[key]
        mode = normalize_view_mode(value.get('view_mode'), result['minimal'], result['compact'])
        result.update(view_mode=mode, minimal=mode in ('auto', 'floating'), compact=False)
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


def write_preferences(path, skin, minimal, compact, pin=False, position=None, scale=1.0, view_mode=None, position_size=None, hover_opens_panel=False, panel_open=False, display=None, language=None, beta_updates=None, global_theme=None):
    if skin not in SKINS:
        raise ValueError('Unknown skin')
    view_mode = normalize_view_mode(view_mode, minimal, compact)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(
        skin=skin,
        ocean_default_applied=True,
        minimal=view_mode in ('auto', 'floating'),
        compact=False,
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
    if (display is None or language is None or beta_updates is None or global_theme is None) and path.exists():
        previous = read_preferences(path)
        if global_theme is None:
            global_theme = previous.get('global_theme')
        if beta_updates is None:
            beta_updates = previous.get('beta_updates')
        if display is None:
            display = previous.get('display')
        if language is None:
            language = previous.get('language')
    if language in ('zh', 'en'):
        payload['language'] = language
    if global_theme in GLOBAL_THEMES:
        payload['global_theme'] = global_theme
    if display is not None:
        payload['display'] = display_options(display)
    if beta_updates is True:
        payload['beta_updates'] = True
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
