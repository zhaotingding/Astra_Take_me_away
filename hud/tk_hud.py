"""Optional Tk UI for the source launcher only."""
import os
import time
import tkinter as tk
import webbrowser
from tkinter import ttk

import release
from composer import composer_inks, pace_ink
from hud_model import (
    HUD_NAME,
    compact_tokens, quota_color,
    VIEW_MODES,
    cost_buttons,
    cost_detail_layout,
    cycle_view_mode,
)
from native_window import (
    configure_overlay,
    foreground_window,
    restore_initial_focus,
    show_overlay as show_native_overlay,
)
from pixel import CARD, FG, LINE, digit_cells, digits
from placement import OverlayPlacement
from routing import needs_chat_selection
from sizing import _finite_number, compute_drag_resize, effective_scale
from skins import (
    SKINS,
    fixed_palette,
    hud_theme,
    motion_cells,
)
from transparent import (
    DEFAULT_BG,
    KEY,
    background_color,
    mix,
    palette,
    sample_points,
)


from runtime import RuntimeEngine


class ScaledCanvas(tk.Canvas):
    """Scale drawing commands only; Tk still reports pointer positions in pixels."""
    def __init__(self,*args,ui_scale=1.0,**kwargs):
        self.ui_scale=ui_scale
        super().__init__(*args,**kwargs)

    def _scale(self):
        value=_finite_number(self.ui_scale)
        return value if value is not None and value>0 else 1.0

    def _coords(self,coords):
        scale=self._scale()
        return tuple(round(value*scale) for value in coords)

    def _width(self,options):
        if 'width' in options:
            value=_finite_number(options['width'])
            if value is not None and value!=0:
                options['width']=max(1,round(value*self._scale()))
        return options

    def create_rectangle(self,*coords,**options):
        return super().create_rectangle(*self._coords(coords),**self._width(options))

    def create_oval(self,*coords,**options):
        return super().create_oval(*self._coords(coords),**self._width(options))

    def create_arc(self,*coords,**options):
        return super().create_arc(*self._coords(coords),**self._width(options))

    def create_line(self,*coords,**options):
        return super().create_line(*self._coords(coords),**self._width(options))

    def create_text(self,*coords,**options):
        font=options.get('font')
        if isinstance(font,tuple) and len(font)>=2:
            size=_finite_number(font[1])
            if size is not None and size<0:
                options['font']=(font[0],-max(1,round(-size*self._scale())),*font[2:])
        return super().create_text(*self._coords(coords),**self._width(options))


class Widget(RuntimeEngine):
    """Tkinter HUD fallback (zero external dependencies; preserves full test compatibility)."""

    def __init__(self, thread=None, home=None, data=None):
        self._init_runtime_state(thread=thread, home=home, data=data)
        self.ui_backend = 'tk'
        if os.name == 'nt':
            import ctypes
            try:
                ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            except (AttributeError, OSError):
                pass
        previous_focus = foreground_window()
        self.root = tk.Tk()
        self.root.report_callback_exception = self.callback_error
        self.root.withdraw()
        self.root.title('Codex 用量浮窗' + (' · ' + thread[:8] if thread else ''))
        self.root.overrideredirect(True)
        if os.name == 'nt':
            self.root.attributes('-toolwindow', True)
        self.root.attributes('-topmost', True)
        self.root.configure(bg=KEY)
        self.transparent_body = False
        if os.name == 'nt':
            self.root.attributes('-transparentcolor', KEY)
            self.transparent_body = True
        self.root.resizable(False, False)
        self.root.geometry(
            f'{self.width}x{self.height}+{max(20, self.root.winfo_screenwidth()-self.width-35)}+100'
        )
        self.canvas = ScaledCanvas(self.root, bg=KEY, highlightthickness=0, borderwidth=0)
        self.canvas.pack(fill='both', expand=True)
        # An unmapped canvas measures wrapped text with the same Tk renderer.
        self._measure_canvas = tk.Canvas(self.root)
        self._measure_text = self._measure_canvas.create_text(0, 0, anchor='nw')
        self._press_origin = None
        self._pressed_button = None
        self._drag_moved = False
        self.canvas.bind('<ButtonPress-1>', self.drag_start)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.drag_end)
        self.canvas.bind('<Double-Button-1>', self.double_click)
        self.canvas.bind('<Motion>', self.pointer_motion)
        self.canvas.bind('<Button-3>', self.context)
        self.root.bind('<Escape>', lambda e: self.toggle())
        self.root.bind('<Configure>', self.moved)
        self.root.bind(
            '<Map>',
            lambda e: self.root.after_idle(self.configure_borderless) if e.widget == self.root else None,
            add='+',
        )
        self.root.protocol('WM_DELETE_WINDOW', lambda: self.close(manual=True))
        self.root.withdraw()

        self.menu = tk.Menu(self.root, tearoff=False, bg=CARD, fg=FG, activebackground=LINE, activeforeground=FG)
        self.menu.add_command(label='重新读取当前对话数据', command=self.retry_read)
        self.menu.add_separator()
        self.panel_menu = tk.Menu(self.menu, tearoff=False)
        self.hover_open_var = tk.BooleanVar(value=self.hover_opens_panel)
        self.panel_menu.add_checkbutton(label='悬停打开详情面板', variable=self.hover_open_var,
                                        command=lambda: self.set_hover_opens_panel(self.hover_open_var.get()))
        self.menu.add_cascade(label='面板设置', menu=self.panel_menu)
        self.view_menu = tk.Menu(self.menu, tearoff=False)
        self.view_var = tk.StringVar(value=self.view_mode)
        for ident, label in VIEW_MODES.items():
            self.view_menu.add_radiobutton(
                label=label, variable=self.view_var, value=ident, command=lambda m=ident: self.set_view_mode(m)
            )
        self.menu.add_cascade(label='视图模式', menu=self.view_menu)
        self.menu.add_command(label='关于本插件', command=lambda: webbrowser.open(release.HOMEPAGE))
        self.skin_menu = tk.Menu(self.menu, tearoff=False)
        self.skin_var = tk.StringVar(value=self.skin)
        for ident, label in SKINS.items():
            self.skin_menu.add_radiobutton(
                label=label, variable=self.skin_var, value=ident, command=lambda key=ident: self.set_skin(key)
            )
        self.menu.add_cascade(label='皮肤主题', menu=self.skin_menu)
        self.size_menu = tk.Menu(self.menu, tearoff=False)
        self.scale_var = tk.DoubleVar(value=self.scale)
        for value in (0.75, 1.0, 1.25, 1.5, 2.0):
            self.size_menu.add_radiobutton(
                label=f'{value:.0%}' + (' · 默认' if value == 1 else ''),
                variable=self.scale_var,
                value=value,
                command=lambda size=value: self.set_scale(size),
            )
        self.menu.add_cascade(label='窗口大小', menu=self.size_menu)
        self.minimal_var = tk.BooleanVar(value=self.minimal)
        self.menu.add_checkbutton(
            label='极简模式', variable=self.minimal_var, command=lambda: self.set_minimal(self.minimal_var.get())
        )
        self.menu.add_command(label='展开 / 折叠', command=self.toggle)
        self.menu.add_separator()
        self.pin_var = tk.BooleanVar(value=self.pin)
        self.menu.add_checkbutton(label='锁定位置', variable=self.pin_var, command=self.toggle_pin)
        self.menu.add_command(label='恢复独立浮窗右下角位置', command=self.redock)
        self.session_menu = tk.Menu(self.menu, tearoff=False)
        self.session_menu.add_command(label='自动跟随当前对话', command=self.enable_follow)
        self.session_menu.add_command(label='手动选择对话…', command=self.choose)
        self.session_menu.add_command(label='刷新额度快照', command=self.request_quota_refresh)
        self.session_menu.add_separator()
        self.session_menu.add_command(label='速度按整轮耗时计算，含工具与等待', state='disabled')
        self.menu.add_cascade(label='对话与额度', menu=self.session_menu)
        self.menu.add_separator()
        self.menu.add_command(label='彻底退出插件', command=lambda: self.close(manual=True))

        self.button_actions = {
            'cost-turn': lambda: self.toggle_cost_detail('turn'),
            'cost-session': lambda: self.toggle_cost_detail('session'),
            'expand': lambda: self.set_panel_open(True),
            'collapse': lambda: self.set_panel_open(False),
            'theme': self.cycle_skin,
            'mode': lambda: self.set_minimal(not self.minimal),
            'pin': self.toggle_pin,
            'fold': self.toggle,
            'chat': self.choose,
            'retry': self.retry_read,
        }
        self.motion_items = []
        self.motion_colors = ()
        self.motion_job = None
        self.hover_button = None
        self.apply_skin()
        self.draw()
        # Finish Tk's first wrapper while hidden, before any native show call.
        self.root.update_idletasks()
        self.configure_borderless()
        restore_initial_focus(previous_focus, self.native_handle)
        if not self.start_background_services():
            return
        self.root.after(100, self.pump)
        self.root.after(1000, self.tick)
        self.root.after(1000, self.poll_logs)
        self.root.after(10, self.configure_borderless)
        self.root.after(1000, self.refresh_names)
        self.root.after(120, self.update_appearance)

    # --- Backend hooks ---
    def _ui_set_title(self, title):
        self.root.title(title)

    def _ui_show(self):
        self.show_overlay()

    def _ui_hide(self):
        self.root.withdraw()
        self.hover = False
        self.panel_open = self.composer_clicked
        self._hold_pill = False
        self.visible = False

    def _ui_pos(self):
        return (self.root.winfo_x(), self.root.winfo_y())

    def _ui_move(self, x, y):
        self.root.geometry(f'+{x}+{y}')

    def _ui_schedule(self, ms, callback):
        self.root.after(ms, callback)

    def refresh_names(self):
        if self.closed:
            return
        self.start_catalog_refresh()
        self.root.after(2000, self.refresh_names)

    def configure_borderless(self):
        if self.closed:
            return
        try:
            self.native_handle = configure_overlay(self.root)
        except OSError as exc:
            self.status = '浮窗样式暂时不可用：' + str(exc)

    def show_overlay(self):
        self.root.update_idletasks()
        self.configure_borderless()
        self.native_handle = show_native_overlay(self.root)
        self.configure_borderless()
        self.visible = True

    def choose(self):
        if self.selector:
            return
        self.show_overlay()
        panel = tk.Toplevel(self.root)
        self.selector = panel
        panel.title('选择要绑定的 Codex 对话')
        panel.transient(self.root)
        panel.attributes('-topmost', True)
        panel.geometry('540x160')
        tk.Label(panel, text='手动固定；右键菜单可以恢复自动跟随。', anchor='w').pack(padx=16, pady=(18, 9), fill='x')
        # Catalog refreshes continue while the picker is open. Bind against what it displays.
        choices = [(s['id'], s['name']) for s in self.sessions]
        choice = ttk.Combobox(panel, state='readonly', values=[name + ' · ' + ident[:8] for ident, name in choices])
        choice.pack(padx=16, fill='x')
        if choices:
            choice.current(0)

        def select():
            index = choice.current()
            if 0 <= index < len(choices):
                self.bind(choices[index][0], manual=True)

        ttk.Button(panel, text='固定到该对话', command=select).pack(pady=15)
        panel.protocol('WM_DELETE_WINDOW', lambda: (panel.destroy(), setattr(self, 'selector', None)))

    def poll_logs(self):
        if self.closed:
            return
        self.poll_logs_once()
        self.root.after(1000, self.poll_logs)

    def pump(self):
        try:
            self.pump_queue()
        except tk.TclError:
            if self.closed:
                return
            raise
        self.root.after(200, self.pump)

    def tick(self):
        if self.closed:
            return
        if self.skin == 'system' and hud_theme(self.skin)['bg'] != self.themes['header']['bg']:
            self.apply_skin()
        self.tick_update(self.root.geometry())
        self.root.after(1000, self.tick)

    def update_appearance(self):
        if self.closed:
            return
        changed = False
        if self.visible and self.app_active:
            if self.composer_strip and not self.panel_open and self.composer_dots_started is not None:
                self.update_composer_dots(True)
            point = self.desktop_colors.cursor()
            x, y = self.root.winfo_x(), self.root.winfo_y()
            allowed = {int(self.host['hwnd'])} if self.host else set()
            if self.native_handle:
                allowed.add(self.native_handle)
            hover = bool(
                point
                and ((x <= point[0] < x + self.width and y <= point[1] < y + self.height)
                     or (self.composer_strip and self.composer_strip.contains_anchor(*point)))
                and self.desktop_colors.foreground() in allowed
            )
            if hover != self.hover:
                self.hover = hover
                changed = True
            if not hover:
                self._hold_pill = False
            if self.hover_opens_panel and self.view_mode in ('auto', 'floating') and not self._hold_pill and not self.composer_clicked:
                if self.panel_open != hover:
                    self.panel_open = hover
                    changed = True
            inline = self.composer_strip and not self.panel_open
            if self.skin == 'transparent' and not inline and time.monotonic() - self.color_sample_at >= 1:
                self.color_sample_at = time.monotonic()
                valid = 0
                self.sample_count = 0
                minimal = self.minimal and not self.panel_open
                hero_end = (96 if minimal else 114) + self.feedback_height
                bands = {'header': (0, 25), 'speed': (26, hero_end - 3)}
                if not self.compact and not minimal:
                    bands.update(
                        usage=(hero_end + 2, 199 + self.feedback_height),
                        quota=(202 + self.feedback_height, self.logical_height - 4),
                    )
                for name, (top, bottom) in bands.items():
                    top, bottom = round(top * self.render_scale), round(bottom * self.render_scale)
                    colors = self.desktop_colors.sample(sample_points(x-7, y, self.width+14, top, bottom), allowed)
                    self.sample_count += len(colors)
                    bg = background_color(colors)
                    if bg:
                        theme = palette(bg)
                        valid += 1
                        if theme != self.themes[name]:
                            self.themes[name] = theme
                            changed = True
                self.sample_valid = valid == len(bands)
        elif self.hover:
            self.hover = False
            changed = True
        if changed:
            self.draw()
        self.root.after(120, self.update_appearance)

    def text(self, x, y, value, size, color, *, anchor='nw', bold=False, mono=False, **options):
        family = 'Consolas' if mono else 'Microsoft YaHei UI'
        return self.canvas.create_text(
            x, y, text=value, fill=color, anchor=anchor, font=(family, -size, 'bold' if bold else 'normal'), **options
        )

    def button(self, x, action, label):
        theme = self.themes['header']
        tag = 'button-' + action
        fill = theme['dim'] if self.hover_button == action else theme['bg']
        self.canvas.create_rectangle(x, 6, x + 20, 25, fill=fill, outline=theme['dim'], tags=(tag,))
        self.text(x + 10, 15, label, 11, theme['fg'], anchor='center', mono=True, tags=(tag,))

    def speed_readout(self):
        if self.loading or self.rate is None:
            return '--'
        number = compact_tokens(self.rate) if self.rate >= 10000 else f'{self.rate:.1f}'
        return ('~' if self.performance.get('kind') == 'recorded_lower_bound' else '') + number

    def speed_status(self, feedback):
        if self.error or self.notice:
            return '读取异常'
        if self.loading:
            if needs_chat_selection(feedback):
                return '待选对话'
            return '读取超时' if feedback and '超时' in feedback else '读取中'
        if self.tail and self.tail.read_warning:
            return '记录不全'
        if self.rate is None:
            return '等待用量' if self.tail and self.tail.active else '速度未知'
        return '生成中' if self.performance.get('kind') == 'recorded_lower_bound' else '已校准'

    def feedback_line(self):
        if self.error or self.notice or (self.tail and self.tail.read_warning and not self.loading):
            return self.read_message()
        if self.loading:
            message = self.read_message()
            if '超时' in message or '同名' in message or '冲突' in message:
                return message
        elif self.rate is None and not (self.tail and self.tail.active):
            return self.read_message()
        return None

    def _place_composer(self, position, width, height):
        x, y = position
        if (width, height) != (self.width, self.height) or self._ui_pos() != position:
            self.root.geometry(f'{width}x{height}+{x}+{y}')
        self.width, self.height = width, height

    def _ui_composer_dots(self):
        self.canvas.itemconfigure('composer-dots', text=self.composer_dots)

    def _draw_composer_strip(self, strip, snap):
        self.logical_width, self.logical_height = strip.logical_width, strip.height
        self.render_scale = self.canvas.ui_scale = strip.scale
        self._place_composer((strip.x, strip.y), *strip.size)
        speed, pace, waiting = snap['composer']
        if strip.logical_width != strip.wide:
            pace = ''
        self.update_composer_dots(waiting)
        bg = self.composer_background
        tint = pace_ink(bg, snap['lowest_quota'])
        paint = ('composer', strip.logical_width, strip.scale, bg, speed, pace, tint)
        previous = getattr(self, 'last_paint', None)
        if paint == previous:
            return
        w, h = strip.logical_width, strip.height
        def measure(font, text):
            physical = (font[0], round(font[1]*strip.scale), *font[2:])
            return self.root.tk.call('font', 'measure', physical, text) / strip.scale
        pace_font = ('Microsoft YaHei UI', -13, 'bold')
        pace_width = measure(pace_font, pace)
        for size in range(15, 9, -1):
            font = ('Segoe UI', -size, 'normal')
            speed_width = measure(font, speed)
            if speed_width + (pace_width + 4 if pace else 0) <= strip.dots_x-1:
                break
        speed_x, pace_x = strip.text_positions(speed_width, pace_width)
        if previous and previous[:4] == paint[:4]:
            self.canvas.itemconfigure('composer-speed', text=speed, font=(font[0], -round(size*strip.scale), 'normal'))
            self.canvas.itemconfigure('composer-pace', text=pace, fill=tint)
            for tag, pos in (('composer-speed', speed_x), ('composer-pace', pace_x)):
                self.canvas.coords(tag, round(pos*strip.scale), round(h/2*strip.scale))
            self.last_paint = paint
            return
        self.canvas.delete('all')
        self.motion_items = []
        self.update_motion()
        primary, secondary = composer_inks(bg)
        hit = ('button-expand',)
        self.canvas.create_rectangle(0, 0, w, h, fill=bg, outline='', tags=hit)
        self.canvas.create_text(speed_x, h/2, text=speed, font=font, fill=primary, anchor='w', tags=hit+('composer-speed',))
        if strip.logical_width == strip.wide:
            self.canvas.create_text(pace_x, h/2, text=pace, font=pace_font, fill=tint, anchor='w', tags=hit+('composer-pace',))
        self.canvas.create_text(strip.dots_x, h/2, text=self.composer_dots, font=('Segoe UI', -12), fill=secondary, anchor='w',
                                tags=hit+('composer-dots',))
        self.last_paint = paint

    def _text_height(self, value, size, width, bold=False):
        self._measure_canvas.itemconfigure(self._measure_text, text=value, width=width-4,
                                           font=('Microsoft YaHei UI', -size, 'bold' if bold else 'normal'))
        box = self._measure_canvas.bbox(self._measure_text)
        return box[3]-box[1]+2 if box else 0

    def draw(self):
        snap = self.hud_snapshot()
        state = (self.thread, self.loading)
        if state != self.last_render:
            self.history.append(dict(at=time.time(), thread_id=self.thread, loading=self.loading, visible=self.visible))
            self.history = self.history[-30:]
            self.last_render = state
        strip = None if self.composer_clicked else self.composer_strip
        if strip and not self.panel_open:
            self._draw_composer_strip(strip, snap)
            return
        self.update_composer_dots(False)
        minimal = self.minimal and not strip and not self.panel_open
        compact_view = self.compact and not strip
        full = not minimal and not compact_view
        feedback = self.feedback_line()
        status = self.speed_status(feedback)
        speed = self.speed_readout()
        completed = '—' if self.loading else f"{snap['turn']['completed_turns']} 轮"
        windows = self.windows[:2] if full and not self.loading else []
        usage = None
        if full:
            totals = self.tail.totals if self.tail and not self.loading else {}
            totals = totals or {}
            output = self.tail.observed_output if self.tail and not self.loading else None
            usage = tuple(
                compact_tokens(n)
                for n in (
                    output,
                    self.total if not self.loading else None,
                    totals.get('input_tokens'),
                    totals.get('cached_input_tokens'),
                )
            )
        self.logical_width = 236 if minimal else 326
        self.feedback_height = 38 if feedback else 0
        self.detail_heading_height = 0
        base_height = 100 if minimal else 120
        if full:
            available = self.logical_width - 32
            self.detail_heading = HUD_NAME
            self.detail_heading_height = self._text_height(self.detail_heading, 11, available, bold=True) + 4
            cost = snap['cost']
            self.amount_height = max(18, *(self._text_height(text, 12, available//2-6)
                                          for _, text in cost_buttons(cost, self.cost_scope)))
            self.cost_detail = cost_detail_layout(cost, self.cost_scope, available,
                                                 lambda text, space: self._text_height(text, 11, space), self.round_browser)
            note_height = max(14, self._text_height(cost['note'], 10, available)) if cost['note'] else 0
            footer_height = 14 if self.cost_detail.height else 0
            base_height = 236 + 24*len(windows) + self.detail_heading_height + 17 + self.amount_height + 2 + self.cost_detail.height + footer_height + note_height + 14
        self.logical_height = base_height + self.feedback_height
        self.render_scale = effective_scale(self.scale, self.logical_width, self.logical_height, self.host)
        if strip:
            self.render_scale = strip.panel_scale(self.render_scale, self.logical_width, self.logical_height)
            width, height = round(self.logical_width*self.render_scale), round(self.logical_height*self.render_scale)
            self._place_composer(strip.panel_position(width, height), width, height)
        active = bool(self.tail and self.tail.active)
        quota = tuple((row['window_minutes'], row['remaining_percent'], row['alert_level'], row['reset_text'])
                      for row in snap['quotas']) if full else ()
        paint = (
            self.render_scale,
            self.skin,
            minimal,
            compact_view,
            bool(strip),
            self.hover,
            self.hover_button,
            self.pin,
            self.follow,
            self.thread,
            self.visible,
            self.app_active,
            active,
            self.loading,
            status,
            speed,
            completed,
            feedback,
            usage,
            quota,
            snap['quota_caption'],
            tuple(snap['cost'].get(k) for k in ('turn', 'session', 'currency', 'note')),
            (self.cost_scope, self.cost_detail) if full else None,
            snap['header']['model'],
            snap['header']['chat_title'],
            snap['header']['full_title'],
            snap['turn']['duration_text'],
            snap['turn']['reasoning_badge'],
            snap['session']['cache_hit_text'],
            tuple(tuple(theme.items()) for theme in self.themes.values()),
        )
        if paint == getattr(self, 'last_paint', None):
            return
        width = round(self.logical_width * self.render_scale)
        height = round(self.logical_height * self.render_scale)
        if (width, height) != (self.width, self.height):
            self.width, self.height = width, height
            self.root.geometry(f'{width}x{height}')
            if self.host:
                self.position(self.host)
        self.canvas.ui_scale = self.render_scale
        self.canvas.delete('all')
        self.motion_items = []
        self.motion_colors = ()
        if not self.transparent_body or full:
            border = self.themes['header'].get('border', self.themes['header']['dim'])
            self.canvas.create_rectangle(0, 0, self.logical_width-1, self.logical_height-1, outline=border,
                                         fill=self.themes['header']['bg'] if self.transparent_body else '', width=1)
        if not strip:
            self.draw_drag_handle()
        self.draw_heading(status, snap, minimal)
        self.draw_readout(speed, completed, minimal)
        if feedback:
            y = (96 if minimal else 116) + self.detail_heading_height
            ink = self.themes['speed']
            action_tag = 'button-retry' if snap['feedback']['action'] != 'choose' else 'button-chat'
            self.canvas.create_rectangle(
                14, y, self.logical_width - 28, y + 28, fill=ink.get('tile', ink['bg']), outline=ink['accent'], tags=(action_tag,)
            )
            self.text(
                22,
                y + 14,
                feedback,
                10,
                ink['fg'],
                anchor='w',
                width=self.logical_width - 56,
                justify='left',
                tags=('feedback', action_tag),
            )
        if full:
            self.draw_usage(usage, quota, snap)
        if not strip:
            self.draw_resize_handles()
        self.update_motion()
        self.last_paint = paint

    def draw_heading(self, status, snap, minimal):
        w = self.logical_width
        ink = self.themes['header']
        if self.hover:
            buttons = [('theme', '◐'), ('mode', '▫' if minimal else '▪'), ('pin', '锁' if self.pin else '移')]
            if not minimal:
                buttons.append(('fold', '+' if self.compact else '−'))
            buttons.append(('collapse', '×'))
            for i, (action, label) in enumerate(buttons):
                self.button(w - 12 - (len(buttons) - i) * 23, action, label)
        else:
            dur = snap['turn']['duration_text']
            suffix = f' · {dur}' if dur != '—' and not minimal else ''
            label = (status if self.follow else '固定 · ' + status) + suffix
            self.text(w - 16, 8, label, 10, ink['muted'], anchor='ne')
        left = 28 if self.hover else 16
        heights = (3, 5, 9, 6, 4, 7, 10, 6, 4, 3, 5, 3) if minimal and not self.hover else (4, 7, 10)
        self.motion_palette = [mix(ink['accent'], ink['bg'], n / 12) for n in range(13)]
        for i, h in enumerate(heights):
            x = left + i * 5
            item = self.canvas.create_rectangle(x, 21 - h, x + 3, 21, outline='', tags=('speed-motion',))
            self.motion_items.append(item)
        if minimal and self.hover:
            self.text(48, 8, status, 10, ink['muted'])
        elif self.detail_heading_height:
            self.text(16, 28, self.detail_heading, 11, ink['fg'], bold=True, width=w-32)
        elif not minimal:
            self.text(left + 20, 7, HUD_NAME, 11, ink['fg'], bold=True)

    def draw_readout(self, value, completed, minimal):
        ink = self.themes['speed']
        w = self.logical_width
        top, step = (30, 5) if minimal else (36, 6)
        top += self.detail_heading_height
        step = max(1, min(step, (w - 82) // digit_cells(value)))
        end = digits(self.canvas, 16, top, value, step, ink['fg'])
        self.text(end + 4, top + 7 * step + 1, 'tok/s', 12, ink['muted'], anchor='sw', mono=True)
        y = (74 if minimal else 90) + self.detail_heading_height
        self.text(16, y, '已完成', 11, ink['muted'])
        self.text(w - 28, y, completed, 12, ink['fg'], anchor='ne')

    def draw_usage(self, values, quota, snap):
        usage, ink = self.themes['usage'], self.themes['quota']
        w, dy = self.logical_width, self.feedback_height + self.detail_heading_height
        self.canvas.create_line(16, 114 + dy, w - 16, 114 + dy, fill=usage['dim'])
        # Section 1: Current Turn vs Session Cumulative cleanly separated
        self.text(16, 122 + dy, '本轮输出', 11, usage['muted'])
        self.text(16, 138 + dy, values[0], 19, usage['fg'], bold=True, mono=True)
        self.text(16, 164 + dy, f"推理 {snap['turn']['reasoning_badge']}", 10, usage['muted'])

        col2 = w // 2 + 4
        self.text(col2, 122 + dy, '对话累计', 11, usage['muted'])
        self.text(col2, 138 + dy, values[1], 19, usage['fg'], bold=True, mono=True)
        self.text(col2, 164 + dy, f"缓存命中 {snap['session']['cache_hit_text']}", 10, usage['muted'])

        self.text(16, 184 + dy, f'总输入 {values[2]}  ·  缓存 {values[3]}', 10, usage['faint'])
        self.canvas.create_line(16, 204 + dy, w - 16, 204 + dy, fill=ink['dim'])
        self.text(16, 214 + dy, '账户额度', 11, ink['muted'])
        self.text(w - 28, 214 + dy, snap['quota_caption'] if quota else snap['quota_empty_text'], 11, ink['muted'], anchor='ne')
        # 按最长的提示预留空间，两个周期仍共用相同长度的额度条。
        bar_x, bar_right = 88, 192
        for i, q in enumerate(snap['quotas']):
            y = 235 + dy + 24 * i
            text_color = quota_color(q['pace_gap'], hud_theme(self.skin)['dark'])
            self.text(16, y, q['label'], 11, ink['muted'])
            label = (q['pace_label'] + ' ' + q['remaining_text']).strip()
            item = self.text(w - 28, y, label, 11, text_color, anchor='ne')
            bar_right = min(bar_right, self.canvas.bbox(item)[0] / self.render_scale - 6)
        for i, q in enumerate(snap['quotas']):
            y = 235 + dy + 24 * i
            self.canvas.create_rectangle(bar_x, y + 7, bar_right, y + 11, fill=ink['dim'], outline='')
            rem = q['remaining_percent']
            if rem is not None and rem > 0:
                end = bar_x + min(100, rem) * (bar_right - bar_x) / 100
                self.canvas.create_rectangle(bar_x, y + 7, end, y + 11, fill=quota_color(q['pace_gap']), outline='')

        cost = snap['cost']
        y = 236 + dy + 24 * len(quota)
        self.text(16, y, '费用估算 · 美元', 11, ink['muted'])
        for i, (key, text) in enumerate(cost_buttons(cost, self.cost_scope)):
            x, col = 16+i*((w-32)//2), (w-32)//2
            action = 'cost-' + key
            tags = ('button-' + action,)
            self.canvas.create_rectangle(x, y+17, x+col-2, y+17+self.amount_height,
                                         fill=ink['bg'], outline='', tags=tags)
            color = ink['accent'] if self.cost_scope == key or self.hover_button == action else ink['fg']
            self.text(x, y+17, text, 12, color, width=col-6, tags=tags)
        basis = '按 Codex 企业公开价估算 · 非实际账单'
        basis_y = y+17+self.amount_height+2
        if self.cost_detail.height:
            line_y = basis_y + 3
            for cell in self.cost_detail.round_cells:
                x, top = 16+cell.x, line_y+cell.y
                tags = ('button-' + cell.action,) if cell.action else ()
                if cell.action:
                    fill = ink['dim'] if self.hover_button == cell.action else ink['bg']
                    self.canvas.create_rectangle(x, top, x+cell.width, top+cell.height, fill=fill, outline='', tags=tags)
                self.text(x+cell.width-4 if cell.right else x+4, top+2, cell.text, 11, ink[cell.tone],
                          anchor='ne' if cell.right else 'nw', justify='right' if cell.right else 'left',
                          width=cell.width-8, tags=tags)
            line_y += self.cost_detail.round_height
            for i, (row, height) in enumerate(self.cost_detail.rows):
                x = 16
                for j, (text, col) in enumerate(zip(row, self.cost_detail.widths)):
                    self.text(x if j == 0 else x+col-4, line_y, text, 11, ink['muted'] if i == 0 else ink['fg'],
                              anchor='nw' if j == 0 else 'ne', justify='left' if j == 0 else 'right', width=col-4)
                    x += col
                line_y += height
            for text, height in self.cost_detail.notes:
                self.text(16, line_y, text, 11, ink['muted'], width=w-36)
                line_y += height
            basis_y += self.cost_detail.height
            self.text(16, basis_y, basis, 10, ink['muted'])
            basis_y += 14
        if cost['note']:
            self.text(16, basis_y, cost['note'], 10, ink['muted'], width=w-32)

    def drag_start(self, event):
        tags = self.canvas.gettags('current')
        self._press_origin = event.x_root, event.y_root
        self._last_drag_point = self._press_origin
        self._pressed_button = None
        self._drag_moved = False
        corner = next((tag.removeprefix('resize-') for tag in tags if tag.startswith('resize-')), None)
        if corner:
            self.drag_offset = None
            self.resize_state = dict(
                corner=corner,
                pointer=(event.x_root, event.y_root),
                scale=self.render_scale,
                origin=(self.root.winfo_x(), self.root.winfo_y()),
                size=(self.width, self.height),
                base=(self.logical_width, self.logical_height),
            )
            self.canvas.configure(cursor='size_nw_se')
            self.canvas.grab_set()
            return
        button = next((tag[7:] for tag in tags if tag.startswith('button-')), None)
        if button is not None:
            self.drag_offset = None
            self._pressed_button = button
            return 'break'
        if self.pin or (getattr(self, 'composer_strip', None) and not self.composer_clicked):
            self.drag_offset = None
            return
        self.drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())
        self.canvas.configure(cursor='fleur')

    def moved(self, event):
        if event.widget != self.root:
            return
        position = (self.root.winfo_x(), self.root.winfo_y())
        self.last_position = position

    def drag(self, event):
        if self._press_origin is None:
            return
        if not self._drag_moved:
            px, py = self._press_origin
            if abs(event.x_root-px) + abs(event.y_root-py) < max(4, round(5*self.render_scale)):
                return
            self._drag_moved = True
        self._last_drag_point = event.x_root, event.y_root
        if self.resize_state:
            state = self.resize_state
            self.scale = compute_drag_resize(state, event.x_root, event.y_root)
            self.scale_var.set(self.scale)
            self.draw()
            x, y = state['origin']
            if state['corner'] == 'nw':
                x += state['size'][0] - self.width
                y += state['size'][1] - self.height
            if self.host:
                anchor = OverlayPlacement([x - self.host['x'], y - self.host['y']])
                x, y = anchor.position(self.host, self.width, self.height)
            self.root.geometry(f'{self.width}x{self.height}+{x}+{y}')
            state['position'] = (x, y)
            return
        if self.drag_offset and not self.pin:
            self.manual = True
            x, y = event.x_root - self.drag_offset[0], event.y_root - self.drag_offset[1]
            if self.host:
                x, y = self.placement.move(self.host, x, y, self.width, self.height)
            self.root.geometry(f'+{x}+{y}')

    def drag_end(self, event=None):
        click = None
        if event is not None and self._press_origin is not None:
            if (self.drag_offset or self.resize_state) and self._last_drag_point != (event.x_root, event.y_root):
                self.drag(event)
            px, py = self._press_origin
            distance = abs(event.x_root-px) + abs(event.y_root-py)
            if self._pressed_button and not self._drag_moved and distance < max(4, round(5*self.render_scale)):
                hits = self.canvas.find_overlapping(event.x, event.y, event.x, event.y)
                if hits and 'button-' + self._pressed_button in self.canvas.gettags(hits[-1]):
                    action = self._pressed_button
                    if action.startswith('cost-round-'):
                        click = lambda: self.navigate_cost_rounds(action)
                    else:
                        click = self.button_actions.get(action)
            elif (not self._pressed_button and not self.resize_state and not self._drag_moved
                  and distance < max(4, round(5*self.render_scale)) and self.view_mode == 'floating' and not self.panel_open):
                click = self.button_actions.get('expand')
        self._press_origin = None
        self._pressed_button = None
        if self.resize_state:
            state = self.resize_state
            self.resize_state = None
            self.canvas.grab_release()
            if self.host and 'position' in state:
                self.placement.move(self.host, *state['position'], self.width, self.height)
                self.manual = True
            if 'position' in state:
                self.save_preferences()
            self.draw()
        if self.drag_offset:
            self.drag_offset = None
            if self._drag_moved:
                self.save_preferences()
        self.canvas.configure(cursor='')
        if click:
            click()

    def double_click(self, event):
        tags = self.canvas.gettags('current')
        if any(tag.startswith('button-cost-') for tag in tags):
            return self.drag_start(event)
        if not any(tag.startswith(('button-', 'resize-')) for tag in tags):
            self.cycle_view()
        return 'break'

    def pointer_motion(self, event):
        if self.resize_state or self.drag_offset:
            return
        tags = self.canvas.gettags('current')
        hovered = next((t[7:] for t in tags if t.startswith('button-')), None)
        if hovered != self.hover_button:
            self.hover_button = hovered
            self.draw()
        if any(t.startswith('resize-') for t in tags):
            self.canvas.configure(cursor='size_nw_se')
        elif hovered:
            self.canvas.configure(cursor='hand2')
        else:
            self.canvas.configure(cursor='')

    def draw_resize_handles(self):
        theme = self.themes['header']
        w = self.logical_width
        h = self.logical_height
        inset = max(6, 6 / self.render_scale)
        size = max(14, 16 / self.render_scale)
        corners = [('se', w - inset - size, h - inset - size)]
        if self.hover:
            corners.append(('nw', inset, inset))
        for corner, x, y in corners:
            tag = 'resize-' + corner
            self.canvas.create_rectangle(x, y, x + size, y + size, fill=theme['bg'], outline='', tags=(tag,))
            if corner == 'se':
                points = (x + 4, y + size - 4, x + size - 4, y + size - 4, x + size - 4, y + 4)
            else:
                points = (x + size - 4, y + 4, x + 4, y + 4, x + 4, y + size - 4)
            self.canvas.create_line(*points, fill=theme['muted'], width=1, tags=(tag,))

    def _ui_scale_changed(self):
        self.scale_var.set(self.scale)

    def draw_drag_handle(self):
        if self.hover and not self.pin:
            theme = self.themes['header']
            self.canvas.create_rectangle(
                28,
                3,
                self.logical_width - (124 if self.minimal else 148),
                29,
                fill=theme['bg'],
                outline=theme['muted'],
                tags=('drag-grip',),
            )

    def toggle(self):
        if self.minimal:
            self.set_minimal(False)
            return
        self.compact = not self.compact
        self.view_mode = 'compact' if self.compact else 'expanded'
        self.save_preferences()
        self.draw()

    def set_panel_open(self, opened):
        if not opened and self.view_mode in ('expanded', 'compact'):
            self.set_view_mode('auto')
            return
        self.composer_clicked = opened
        if self.composer_clicked:
            self.color_sample_at = 0
        self.panel_open = opened
        self._hold_pill = not opened
        self.save_preferences()
        self.draw()

    def _ui_view_changed(self):
        self.panel_open = False
        if hasattr(self, 'view_var'):
            self.view_var.set(self.view_mode)
        if hasattr(self, 'minimal_var'):
            self.minimal_var.set(self.minimal)
        self.draw()

    def cycle_view(self):
        self.set_view_mode(cycle_view_mode(self.view_mode))

    def apply_skin(self):
        self.transparent_body = self.skin == 'transparent' and os.name == 'nt'
        colors = fixed_palette(self.skin)
        bg = KEY if self.transparent_body else colors['bg']
        if os.name == 'nt':
            self.root.attributes('-transparentcolor', KEY if self.transparent_body else '')
        self.root.configure(bg=bg)
        self.canvas.configure(bg=bg)
        if self.skin != 'transparent':
            self.themes = {name: dict(colors) for name in self.themes}
            self.sample_valid = False
            self.sample_count = 0
        else:
            self.themes = {name: palette(DEFAULT_BG) for name in self.themes}
            self.color_sample_at = 0
        self.skin_var.set(self.skin)
        ink = self.themes['header']
        for menu in (self.menu, self.view_menu, self.skin_menu, self.size_menu, self.session_menu):
            menu.configure(
                bg=ink['bg'],
                fg=ink['fg'],
                activebackground=ink['dim'],
                activeforeground=ink['fg'],
                font=('Microsoft YaHei UI', 9),
            )

    def set_minimal(self, enabled):
        self.minimal = bool(enabled)
        self.panel_open = self.composer_clicked = False
        self.minimal_var.set(self.minimal)
        if hasattr(self, 'view_mode'):
            self.view_mode = 'auto' if self.minimal else ('compact' if getattr(self, 'compact', False) else 'expanded')
            self.refresh_composer_strip()
        self.save_preferences()
        self.color_sample_at = 0
        self.draw()

    def callback_error(self, kind, value, tb):
        self.notice = '界面更新失败 · ' + kind.__name__ + ' · 右键重读'
        if self.closed:
            return
        callbacks = {
            'pump': 200,
            'tick': 1000,
            'poll_logs': 1000,
            'refresh_names': 2000,
            'update_appearance': 120,
            'animate_speed': 65,
        }
        while tb:
            name = tb.tb_frame.f_code.co_name
            if name in callbacks:
                if name == 'animate_speed':
                    if self.motion_job is None:
                        self.motion_job = self.root.after(callbacks[name], self.animate_speed)
                else:
                    self.root.after(callbacks[name], getattr(self, name))
                break
            tb = tb.tb_next
        try:
            self.draw()
        except Exception:
            pass

    def update_motion(self):
        """Tint existing bars only when a frame changes. Idle windows have no animation timer."""
        running = self.loading or bool(self.tail and self.tail.active)
        if self.motion_items:
            count = len(self.motion_items)
            if running:
                cells = motion_cells(self.rate, True, self.loading, time.monotonic(), count)
                colors = tuple(round(cell * 12) for cell in cells)
            else:
                colors = tuple(3 + i * 8 // max(1, count - 1) for i in range(count))
            for i, (item, level) in enumerate(zip(self.motion_items, colors)):
                if not self.motion_colors or self.motion_colors[i] != level:
                    self.canvas.itemconfigure(item, fill=self.motion_palette[level])
            self.motion_colors = colors
        animate = self.visible and self.app_active and self.motion_items and running
        if animate and self.motion_job is None:
            self.motion_job = self.root.after(65, self.animate_speed)
        elif not animate and self.motion_job is not None:
            self.root.after_cancel(self.motion_job)
            self.motion_job = None

    def animate_speed(self):
        self.motion_job = None
        if not self.closed:
            self.update_motion()

    def _ui_pin_changed(self):
        self.pin_var.set(self.pin)

    def context(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def close(self, manual=False):
        self.shutdown_background(manual=manual)
        if self.motion_job is not None:
            self.root.after_cancel(self.motion_job)
            self.motion_job = None
        self.root.destroy()

    def run(self):
        self.root.mainloop()
