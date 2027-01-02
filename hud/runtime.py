"""UI-independent session routing, telemetry, and shared preferences."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from local_io import StatusWriter, observe_desktop
from native_window import create_mutex, windows_dll
from accounts import AccountBoundary, QuotaReadings, auth_signature, recent_limit_events
from astra_watch import visible_watch, watch_turn
from catalog import CatalogRefresh
from composer import ComposerStrip, free_composer_slot
from context_mix import local_encoder
from costs import estimate
from hud_model import (
    HUD_NAME, VIEW_MODES,
    build_hud_snapshot, display_options,
)
from live import visible_reply
from message_match import MessageMatch, VisibleMatch
from meter import Meter, ROOT
from placement import OverlayPlacement
from pricing import PriceCatalog
from rate_filter import StableRate
from release import RUST_CAPTURE
from round_history import RoundBrowser
from routing import AMBIGUOUS_HOST, DURABLE, IPCMonitor, UNIQUE_DOCUMENT, VISIBLE_MATCH, VISIBLE_MESSAGE, WAITING_LOCAL, chat_document_title, current_title_matches, needs_chat_selection, resolve_thread
from sizing import normalize_scale
from skins import (
    DEFAULT_GLOBAL_THEME,
    SKINS,
    read_preferences,
    write_preferences,
)
from telemetry import SessionTelemetry
from turn_stats import turn_metrics
from widget_control import WidgetRequests, instance_name
from transparent import (
    DEFAULT_BG,
    KEY,
    DesktopColors,
    background_color,
    palette,
    sample_points,
)


ENCODER_IDLE_SECONDS = 300


def snapshot_caption(at, now):
    if at is None:
        return '等待快照'
    recorded = time.localtime(at)
    pattern = '%H:%M:%S' if recorded[:3] == time.localtime(now)[:3] else '%m-%d %H:%M:%S'
    return '本地快照 · ' + time.strftime(pattern, recorded)


# 状态文件和界面只能输出固定原因和数字状态码，不保存 stderr 或窗口内容。
CAPTURE_FAILURES = {
    'script_blocked': ('PowerShell 禁止运行采集脚本', '请使用内置采集组件的新版安装包。受管电脑请联系管理员。'),
    'blocked': ('Windows 拒绝启动采集组件', '请联系管理员检查应用运行限制和安全软件记录。'),
    'missing': ('找不到窗口采集组件', '请从项目发布页重新下载安装包进行修复。'),
    'launch': ('采集组件启动失败', '请检查安装是否完整，必要时重新安装。'),
    'exited': ('采集组件意外退出', '请重试。若反复出现，请提供下方诊断码。'),
    'stalled': ('采集组件未响应', '请切回 Codex 桌面版并重试。'),
    'uia': ('无法读取 Codex 窗口', '请将 Codex 恢复到前台，并确认两款应用以相同的普通用户权限运行。'),
}


def capture_command(*, allow_rust=True):
    if getattr(sys, 'frozen', False):
        # 安装版只使用同包的可执行文件，损坏或被限制时不改用脚本。
        native = ROOT / 'AstraCaptureRust.exe'
        if allow_rust and RUST_CAPTURE and native.is_file():
            return 'rust', [str(native), str(os.getpid())]
        return 'bundled', [str(ROOT / 'AstraCapture.exe'), str(os.getpid())]
    return 'powershell', ['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                          str(ROOT / 'capture-visible.ps1'), '-OwnerPid', str(os.getpid()), '-Adaptive']


class RuntimeEngine:
    """Backend-agnostic telemetry, routing, lifecycle, and preference controller."""

    def _init_runtime_state(self, thread=None, home=None, data=None):
        self.meter = Meter(home, data)
        self.status_writer = StatusWriter(self.meter.data / 'widget-status.json')
        self.preferences_path = self.meter.data / 'ui-settings.json'
        prefs = read_preferences(self.preferences_path)
        self.display_options = display_options(prefs.get('display'))
        self.language = prefs.get('language', 'system')
        self.beta_updates = prefs.get('beta_updates', False)
        self.skin = prefs['skin']
        self.global_theme = prefs.get('global_theme', DEFAULT_GLOBAL_THEME)
        self.minimal = prefs['minimal']
        self.compact = prefs['compact']
        self.view_mode = prefs['view_mode']
        self.hover_opens_panel = prefs['hover_opens_panel']
        # panel_open 包括悬停预览，只有用户明确选择的展开状态跨窗口和重启保留。
        self.panel_open = self.composer_clicked = prefs.get('panel_open', False)
        self._hold_pill = False
        self.price_catalog = PriceCatalog(self.meter.data)
        self.fetch_prices = False
        self.cost = None
        self.model_watch = self.watch_key = None
        self.cost_scope = None
        self.round_browser = RoundBrowser()
        self.pin = prefs['pin']
        self.scale = prefs['scale']
        self.render_scale = self.scale
        self.resize_state = None
        self.logical_width = 344
        self.logical_height = 338
        self.width = 344
        self.height = 338
        self.feedback_height = 0
        self.thread = thread
        self.notice = None
        self.loading_since = None
        self.catalog_busy = False
        self.catalog_cache = CatalogRefresh(self.meter.home)
        self.message_match = MessageMatch(self.meter.home)
        self.visible_match = VisibleMatch(self.meter.home)
        self.project_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-project')
        self.ambiguous_ids = set()
        self.attached = False
        self.manual = False
        self.ever_matched = False
        self.placement = OverlayPlacement(prefs['position'], prefs.get('position_size'))
        self.auto_position = None
        self.last_position = None
        self.rate = None
        self.performance = {}
        self.recent = {}
        self.status = '正在准备本地索引…'
        self.route_status = ''
        self.rate_filter = StableRate()
        self.history = []
        self.last_render = None
        self.exact = None
        self.total = None
        self.today = 0
        self.windows = []
        self.official_at = None
        self.last_quota_observation = None
        self.quota_caption = '等待快照'
        self.tail = None
        self.current_turn = None
        self.last_exact = None
        self.last_body = None
        self.q = queue.Queue()
        self.capture = None
        self.capture_heartbeat = 0
        self.missing_slot_since = None
        self.need_headers = False
        self.capture_info = []
        self.misses = 0
        self.capture_diagnostic = {'state': 'starting', 'backend': capture_command()[0]}
        self.capture_stop = threading.Event()
        self.capture_wake = threading.Event()
        self._composer_wake = threading.Event()
        self._returning_to_strip = False
        self.stalled_capture = None
        self.sessions = []
        self.durable_sessions = {}
        self._remote_title = ''
        self.mutex = None
        self.selector = None
        self.closed = False
        self.exit_code = 0
        self.official_busy = False
        self.quota_files = {}
        self.next_quota_scan = 0
        self.count_busy = False
        self._encoder_idle = None
        self.log_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-log')
        self.follow = True
        self.loading = True
        self.epoch = 0
        self.tails = {}
        self.load_target = None
        self.ipc = {'connected': False, 'ids': []}
        self.host = None
        self.composer_strip = None
        self._last_composer_slot = None
        self._last_composer_slot_meta = None
        self.composer_background = '#2e2e2e'
        self.last_composer_reading = None
        self.reconnecting_thread = None
        self.composer_dots_started = None
        self.composer_dots = ''
        self.app_active = self._watch_output = False
        self._reply_sample = None
        self._reply_until = 0.0
        self.route_source = '等待窗口'
        self.error = None
        self.visible = False
        self.read_locks = {}
        self.proposed = None
        self.proposed_at = 0
        self.proposed_samples = 0
        self.confirmed_thread = None
        self.retry_at = 0
        self.views = {}
        self.current_view = None
        self.no_hosts_since = None
        self.desktop_colors = DesktopColors()
        self._tint_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='astra-color')
        self._tint_jobs = {}
        self._tint_keys = {}
        self._tint_due = {}
        self.hover = False
        self.drag_offset = None
        self.themes = {name: palette(DEFAULT_BG) for name in ('header', 'speed', 'usage', 'quota')}
        self.color_sample_at = 0
        self.sample_valid = False
        self.native_handle = None
        self.sample_count = 0
        self.account_boundary = AccountBoundary(self.meter.home)
        self.monitor = None
        self.open_requests = None
        self.ui_backend = 'runtime'

    # --- Backend hooks (overridden by Tk Widget & QtHUDWindow) ---
    def _ui_set_title(self, title):
        pass

    def _ui_show(self):
        self.visible = True

    def _ui_hide(self):
        self.visible = False

    def _ui_pos(self):
        return (0, 0)

    def _ui_move(self, x, y):
        pass

    def _ui_frame(self, frame):
        return frame

    def _ui_close_selector(self):
        if self.selector:
            try:
                self.selector.destroy()
            except Exception:
                pass
            self.selector = None

    def _ui_draw(self):
        self.draw()

    def _ui_schedule(self, ms, callback):
        pass

    def start_background_services(self):
        if not self.lock_instance():
            self._ui_schedule(100, self.close)
            return False
        if os.name == 'nt':
            self.open_requests = WidgetRequests(self.meter.home)
        self.monitor = IPCMonitor(lambda value: self._post_route_event('ipc', value))
        self.monitor.start()
        self.fetch_prices = True
        if os.name == 'nt':
            threading.Thread(target=self.capture_loop, daemon=True).start()
        threading.Thread(target=self.initialize, args=(self.catalog_cache,), daemon=True).start()
        return True

    def start_catalog_refresh(self):
        if self.catalog_busy:
            return
        self.catalog_busy = True
        cache, existing = self.catalog_cache, self.sessions
        max_age = 4 if self.loading and self.app_active else 30

        def work():
            try:
                rows = cache.poll(existing, max_age)
                if rows is not None:
                    self._post_route_event('catalog_event', (cache, 'catalog', rows))
            except Exception as exc:
                self._post_route_event('catalog_event', (cache, 'read_notice', '目录读取失败 · ' + type(exc).__name__))
            finally:
                self._post_route_event('catalog_event', (cache, 'catalog_done', None))

        threading.Thread(target=work, daemon=True).start()

    def initialize(self, cache):
        try:
            # Routing should not wait for a whole-history database scan.
            initial = cache.initial()
            self._post_route_event('catalog_event', (cache, 'catalog', initial))
            sessions = cache.history(initial)
            self._post_route_event('catalog_event', (cache, 'sessions', sessions))
        except Exception as exc:
            self._post_route_event('catalog_event', (cache, 'read_notice', '历史索引读取失败 · ' + type(exc).__name__))

    def lock_instance(self):
        if os.name != 'nt':
            return True
        handle = create_mutex(instance_name(self.meter.home))
        if not handle:
            return False
        if self.mutex:
            windows_dll('kernel32').CloseHandle(self.mutex)
        self.mutex = handle
        return True

    def _post_route_event(self, kind, value):
        self.q.put((kind, value))

    def _needs_context_mix(self):
        return True

    def bind(self, ident, manual=False):
        if manual:
            self.follow = False
            self.route_status = ''
            self.reconnecting_thread = None
        # A manual choice must dismiss the selector even if this thread is already loaded.
        self._ui_close_selector()
        if ident == self.load_target and (self.loading or self.tail) and not self.error:
            if manual and self.tail:
                self.loading = False
            self.draw()
            return
        candidate = next((s for s in self.sessions if s['id'] == ident), None)
        if ident != self.thread:
            self.cost_scope = None
            self.round_browser = RoundBrowser()
            self.last_composer_reading = None
            self.reconnecting_thread = None
            self.composer_dots_started = None
        self.epoch += 1
        if self.thread and self.thread not in self.tails:
            self.read_locks.pop(self.thread, None)
        generation = self.epoch
        self._reply_sample = None
        self._reply_until = 0.0
        self.load_target = ident
        self.thread = ident
        self._ui_set_title(HUD_NAME + ' · ' + ident[:8])
        self.loading = True
        self.error = None
        self.tail = None
        self.total = None
        self.rate = None
        self.performance = {}
        self.recent = {}
        self.exact = None
        self.current_turn = None
        self.last_exact = None
        catalog = self.catalog_cache
        self.status = '读取当前对话数据中'
        self.cost = None
        cached = self.tails.get(ident)
        track_context = self._needs_context_mix()
        price_state = self.price_catalog.state
        lock = self.read_locks.setdefault(ident, threading.Lock())

        def cancelled():
            return self.closed or generation != self.epoch

        def work():
            try:
                if cancelled():
                    return
                known = candidate.get('files', []) if candidate else []
                discovered = catalog.segments(ident, known)
                files = list(dict.fromkeys([*known, *discovered]))
                if not files:
                    raise FileNotFoundError('尚无该对话的本地用量记录')
                with lock:
                    if cancelled():
                        return
                    tail = cached or SessionTelemetry(files, ident, track_context=track_context)
                    tail.paths = list(dict.fromkeys([*tail.paths, *map(Path, files)]))
                    if cached is None:
                        # 仅尚未发布的首次读取可以中途丢弃，已缓存对象必须保持增量游标完整。
                        if tail.poll(defer_context=True, cancelled=cancelled) is None:
                            return
                    else:
                        tail.poll()
                    if cancelled():
                        return
                    self._cost_for(tail, price_state, None)
                self._post_route_event('loaded', (generation, ident, tail))
                if tail.mix_pending and tail.finish_context(cancelled):
                    self._post_route_event('context_ready', (generation, ident, tail))
            except Exception as exc:
                self._post_route_event('load_error', (generation, '日志读取失败 · ' + type(exc).__name__))

        self.log_pool.submit(work)
        self.draw()

    def enable_follow(self):
        self.follow = True
        self.reconnecting_thread = None
        self.route_status = '正在识别当前对话'
        self.loading = True
        self.load_target = None

    def open_requested_thread(self, ident):
        if self.follow and self.load_target == ident and not self.error:
            return
        self.enable_follow()
        self.confirmed_thread = None
        self.proposed = None
        self.bind(ident)

    def redock(self):
        if self.composer_strip and not self.composer_clicked:
            self.set_view_mode('floating')
        self.manual = False
        self.placement.reset(self.host)
        if self.host:
            self.position(self.host)
        self.save_preferences()

    def position(self, frame):
        if self.drag_offset or self.resize_state:
            return
        x, y = self._position_for_size(frame, self.width, self.height)
        self.auto_position = (x, y)
        self.manual = self.placement.is_manual(frame)
        if self._ui_pos() != (x, y):
            self._ui_move(x, y)

    def _position_for_size(self, frame, width, height):
        return self.placement.position(frame, width, height)

    def refresh_composer_strip(self):
        self.composer_strip = (ComposerStrip.fit(self.host)
                               if self.host and self.host.get('composer_slot') and self.view_mode == 'auto' else None)

    def _request_tint(self, role, bands, allowed, host, *, refresh=False):
        """One outstanding sample per surface. Workers never touch UI objects."""
        key = (host.get('hwnd'),host.get('pid'),self.skin,self.view_mode,
               tuple((name,tuple(points)) for name,points in bands.items()))
        now = time.monotonic()
        if self._tint_keys.get(role) == key:
            if role in self._tint_jobs or (not refresh and now < self._tint_due.get(role,0)):
                return
        old = self._tint_jobs.pop(role,None)
        if old:
            old.cancel()
        self._tint_keys[role] = key
        colors = self.desktop_colors
        def read():
            result = {}
            for name,points in bands.items():
                values = colors.sample(points,allowed)
                result[name] = (background_color(values),len(values))
            return result
        job = self._tint_pool.submit(read)
        self._tint_jobs[role] = job
        def ready(future):
            if not self.closed and not future.cancelled():
                self._post_route_event('tint', (role,key,future))
        job.add_done_callback(ready)

    def _accept_tint(self, role, key, job):
        if self._tint_jobs.get(role) is not job:
            return False
        del self._tint_jobs[role]
        host = self.host or {}
        if (self.closed or not self.app_active or
                key[:4] != (host.get('hwnd'),host.get('pid'),self.skin,self.view_mode)):
            return False
        try:
            result = job.result()
        except (OSError,ValueError):
            return False
        valid = all(bg for bg,_ in result.values())
        self._tint_due[role] = time.monotonic() + (8 if valid else 1)
        if role == 'composer':
            bg = result['composer'][0]
            if not self.composer_strip or not bg or bg == self.composer_background:
                return False
            self.composer_background = bg
            return True
        if self.skin != 'transparent' or (self.composer_strip and not self.panel_open):
            return False
        self.sample_valid = valid
        self.sample_count = sum(count for _,count in result.values())
        changed = False
        for name,(bg,_) in result.items():
            if not bg:
                continue
            for area in self.themes if name == 'all' else (name,):
                if self.themes[area]['bg'] != bg:
                    self.themes[area] = palette(bg)
                    changed = True
        if changed and self.ui_backend == 'qt':
            self.update()
        return changed

    def _capture_mode(self):
        mode = 'deep' if getattr(self, 'need_headers', False) else 'basic'
        if getattr(self, 'view_mode', 'auto') == 'auto' and not self.composer_clicked:
            mode += ' composer'
        if getattr(self, '_watch_output', False):
            mode += ' progress'
        return mode

    def _native_modes(self, process, finished):
        # Rust owns the timer. A collapse should wake it even while stdout is idle.
        last = None
        while not finished.is_set() and not self.closed:
            immediate = self._composer_wake.is_set()
            if immediate:
                self._composer_wake.clear()
            mode = self._capture_mode()
            if immediate or mode != last:
                try:
                    process.stdin.write(('now ' if immediate else '') + mode + '\n')
                    process.stdin.flush()
                except (OSError, ValueError):
                    return
                last = mode
            self._composer_wake.wait(.3)

    def capture_loop(self):
        backend, command = capture_command()
        delay = 1
        while not self.closed and not self.capture_stop.is_set():
            process = None
            sender = None
            uia_errors = 0
            state, winerror, denied, security = 'exited', None, False, False
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding='utf-8', errors='replace',
                    text=True,
                    # Rust 只用重定向的管道，避免为它常驻一个隐藏的 conhost。
                    creationflags=(subprocess.DETACHED_PROCESS if backend == 'rust'
                                   else subprocess.CREATE_NO_WINDOW),
                )
                self.capture_heartbeat = time.monotonic()
                self.capture = process
                if backend == 'rust':
                    finished = threading.Event()
                    sender = threading.Thread(target=self._native_modes, args=(process, finished), daemon=True)
                    sender.start()
                for line in process.stdout:
                    if self.closed or self.capture_stop.is_set():
                        break
                    try:
                        value = json.loads(line)
                    except ValueError:
                        if backend == 'rust':
                            break
                        if backend == 'powershell':
                            # 各语言版本的错误正文不同，使用稳定标识，分行也可识别。
                            security |= 'SecurityError' in line or 'PSSecurityException' in line
                            denied |= 'UnauthorizedAccess' in line
                        continue
                    if not isinstance(value, dict) or not isinstance(value.get('frames'), list):
                        if backend == 'rust':
                            break
                        continue
                    self.capture_heartbeat = time.monotonic()
                    value['_backend'] = backend
                    self._post_route_event('frames', value)
                    delay = 1
                    if backend == 'rust':
                        uia_errors = uia_errors + 1 if value.get('failures') and not value['frames'] else 0
                        if uia_errors >= 3:
                            break
                        continue
                    # 原轮询间隔只等待一次。收起时唤醒现有线程，按最新视图请求下一帧。
                    interval = value.get('next_ms')
                    paced = type(interval) is int and 0 < interval <= 1500
                    if paced:
                        if self._composer_wake.wait(interval / 1000):
                            self._composer_wake.clear()
                        if self.closed or self.capture_stop.is_set():
                            break
                    # 采集器只需要模式标记，不传回对话标题、正文或 ID。
                    mode = self._capture_mode()
                    process.stdin.write(('now ' if paced else '') + mode + '\n')
                    process.stdin.flush()
                if not self.closed and process.poll() is None:
                    # 标准输出可能略早于进程退出。先取真实退出码，再处理卡住的子进程。
                    try:
                        process.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        pass
            except (OSError, UnicodeError) as exc:
                if process is None:
                    winerror = getattr(exc, 'winerror', None)
                    if isinstance(exc, PermissionError) or winerror in (5, 577, 1260):
                        state = 'blocked'
                    elif isinstance(exc, FileNotFoundError):
                        state = 'missing'
                    else:
                        state = 'launch'
            finally:
                if sender:
                    finished.set()
                    self._composer_wake.set()
                    sender.join(timeout=.5)
                if process:
                    if process.stdin:
                        try:
                            process.stdin.close()
                        except OSError:
                            pass
                    if process.stdout:
                        try:
                            process.stdout.close()
                        except OSError:
                            pass
                    if process.poll() is None:
                        try:
                            process.terminate()
                            process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            try:
                                process.kill()
                                process.wait(timeout=1)
                            except (OSError, subprocess.TimeoutExpired):
                                pass
                        except OSError:
                            pass
                if self.capture is process:
                    self.capture = None
            if self.closed or self.capture_stop.is_set():
                break
            if backend == 'rust':
                # The old collector is already packaged. Do not loop between backends.
                self.stalled_capture = None
                backend, command = capture_command(allow_rust=False)
                continue
            code = process.returncode if process is not None else None
            if denied and security:
                state = 'script_blocked'
            elif process is not None and process is self.stalled_capture:
                self.stalled_capture = None
                state = 'stalled'
            elif backend == 'bundled' and code == 5:
                state = 'blocked'
            self._post_route_event('capture_lost', dict(backend=backend, state=state, exit_code=code,
                                                       winerror=winerror, at=int(time.time())))
            if self.capture_wake.wait(delay):
                self.capture_wake.clear()
                delay = 1
            else:
                delay = min(10, delay * 2)

    def retry_capture(self):
        # 唤醒原有重连循环，禁止并行启动第二个采集器。
        if self.closed or self.capture_diagnostic.get('state') not in CAPTURE_FAILURES:
            return
        process = self.capture
        self.capture_wake.set()
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                if process.poll() is None:
                    self.notice = '无法重启采集组件，请退出浮窗后重新打开。'

    def recover_stalled_capture(self):
        # UIA 可能在宿主退出时卡在跨进程调用。只结束自己启动且不再输出的采集器。
        process = self.capture
        if (process is not None and not self.closed and time.monotonic() - self.capture_heartbeat >= 15
                and process.poll() is None):
            try:
                self.stalled_capture = process
                process.terminate()
            except OSError:
                if process.poll() is None:
                    self.notice = '采集器未响应，暂时无法重连'

    def on_capture_lost(self, message):
        observe_desktop(None)
        # A dead collector cannot prove that the last observed chat is still
        # foreground. Keep telemetry intact but hide it until a fresh frame arrives.
        self.drag_end()
        self.loading = True
        self.confirmed_thread = None
        self.reconnecting_thread = None
        self.proposed = None
        self.app_active = self._watch_output = False
        self._reply_sample = None
        self._reply_until = 0.0
        self.hover = False
        self.no_hosts_since = None
        if getattr(self, 'resident', False):
            self._detach_desktop()
        failure = message if isinstance(message, dict) else {'state': 'exited'}
        self.capture_info = []
        last = {k: failure[k] for k in ('state', 'backend', 'at', 'winerror', 'exit_code') if k in failure}
        self.capture_diagnostic = dict(failure, last_failure=last)
        self.status = self.route_status = CAPTURE_FAILURES[failure['state']][0] + ' · 正在自动重连'
        self._ui_hide()

    def _small_overlay_covered(self, host):
        if not (host and getattr(self, 'native_handle', None)):
            return False
        if self.view_mode in ('auto', 'floating') and not self.panel_open:
            return bool(self.desktop_colors.foreground_covers(host.get('hwnd'), self.native_handle))
        # 展开面板处于置顶层；当系统托盘菜单或应用弹窗与浮窗区域重叠时主动让位，防止遮挡右键选项。
        return bool(
            hasattr(self.desktop_colors, 'foreground_popup_covers')
            and self.desktop_colors.foreground_popup_covers(host.get('hwnd'), self.native_handle)
        )

    def _detach_desktop(self):
        # 最后一个宿主窗口退出。保留设置和额度任务，清除旧窗口锚点和对话归属。
        self.host = self.composer_strip = None
        self._returning_to_strip = False
        self._last_composer_slot = self._last_composer_slot_meta = None
        self.missing_slot_since = None
        self.current_view = None
        self.views.clear()
        self.ipc = dict(connected=False, ids=[])
        self.need_headers = False
        if self.follow:
            self.confirmed_thread = self.reconnecting_thread = self.proposed = None
            self.loading = True

    def accept_frames(self, data):
        targets, minimized = data.get('targets'), data.get('minimized', 0)
        failures = ['access_denied' if name == 'access_denied' else 'uia' for name in data.get('failures', [])]
        state = 'connected'
        if not data.get('frames') and (data.get('error') or failures):
            state = 'uia'
        elif targets == 0:
            state = 'no_window'
        elif targets and targets == minimized:
            state = 'minimized'
        last = getattr(self, 'capture_diagnostic', {}).get('last_failure')
        self.capture_diagnostic = dict(state=state, backend=data.get('_backend') or capture_command()[0], targets=targets,
                                       minimized=minimized, failures=failures,
                                       error='uia' if data.get('error') else None, last_failure=last)
        self.capture_info = [
            {
                'text_length': len(f.get('text', '')),
                'header_count': len(f.get('headers', [])),
                'is_codex': f.get('is_codex'),
                'pid': f.get('pid'),
            }
            for f in data.get('frames', [])
        ]
        frames = [f for f in data.get('frames', []) if f.get('is_codex')]
        if state == 'uia':
            # 进程仍存活但没有可用窗口帧时，同样不能把上一条会话留在屏幕上。
            self.on_capture_lost(dict(self.capture_diagnostic, at=int(time.time())))
            return
        if data.get('targets') == 0 and not data.get('error') and not data.get('failures'):
            if getattr(self, 'no_hosts_since', None) is None:
                self.no_hosts_since = time.monotonic()
                if getattr(self, 'resident', False):
                    self._detach_desktop()
            elif time.monotonic() - self.no_hosts_since >= 3 and not getattr(self, 'resident', False):
                self.close()
                return
        else:
            self.no_hosts_since = None
        active = (
            [f for f in frames if f.get('hwnd') == data['foreground_hwnd']]
            if data.get('foreground_hwnd')
            else [f for f in frames if f.get('pid') == data.get('foreground_pid')]
        )
        if data.get('foreground_pid') == os.getpid():
            active = (
                [f for f in frames if f.get('hwnd') == self.host.get('hwnd')]
                if self.host
                else frames
                if len(frames) == 1
                else []
            )
        if len(active) != 1 and len(frames) == 1:
            # 多屏或切到其他窗口时，若 Codex 未被遮挡且可见，则继续保持浮窗显示
            candidate = frames[0]
            hwnd = candidate.get('hwnd')
            if hwnd and all(k in candidate for k in ('x', 'y', 'width', 'height')):
                probe_slot = free_composer_slot(candidate.get('composer_controls'))
                if probe_slot:
                    pts = [((probe_slot[0] + probe_slot[2]) // 2, (probe_slot[1] + probe_slot[3]) // 2)]
                else:
                    pts = [(candidate['x'] + candidate['width'] // 2, candidate['y'] + max(20, candidate['height'] - 56))]
                allowed = {int(hwnd)}
                if getattr(self, 'native_handle', None):
                    allowed.add(int(self.native_handle))
                if hasattr(self.desktop_colors, 'is_uncovered') and self.desktop_colors.is_uncovered(pts, allowed):
                    active = [candidate]
        source = active[0] if len(active) == 1 else frames[0] if len(frames) == 1 else {}
        observe_desktop(source.get('desktop_image'))
        # 采集帧可能早于切换窗口。隐藏后也检查，避免旧帧反复唤起置顶条。
        covered = self._small_overlay_covered(active[0] if len(active) == 1 else getattr(self, 'host', None))
        if covered or len(active) != 1 or active[0].get('lightweight'):
            self.drag_end()
            self.app_active = self._watch_output = False
            self._reply_sample = None
            self._reply_until = 0.0
            self._confirm_background_target(frames, data)
            # Routing/loading within Codex never hides the overlay. Only leaving the app does.
            if covered or (not data.get('failures') and not data.get('error')):
                self._ui_hide()
            return
        frame = active[0]
        host_changed = bool(self.host and (self.host.get('hwnd'), self.host.get('pid'))
                            != (frame.get('hwnd'), frame.get('pid')))
        if host_changed:
            self.missing_slot_since = None
            self._returning_to_strip = False
            if self.host.get('pid') != frame.get('pid') and getattr(self, 'resident', False):
                self._detach_desktop()
        fresh_slot = bool(frame.get('composer_slot'))
        if 'composer_controls' in frame:
            slot = free_composer_slot(frame['composer_controls'])
            fresh_slot = bool(slot)
            now = time.monotonic()
            host_key = (frame.get('hwnd'), frame.get('pid'), frame.get('x'), frame.get('y'), frame.get('width'), frame.get('height'))
            if slot:
                self._last_composer_slot = slot
                self._last_composer_slot_meta = (host_key, now)
            elif (self._last_composer_slot is not None and self._last_composer_slot_meta is not None
                  and self._last_composer_slot_meta[0] == host_key
                  and now - self._last_composer_slot_meta[1] <= 5.0):
                # Chromium 流式刷新期间 UIA 偶发短暂读不到锚点，窗口未变时短时沿用上次有效位置防闪烁
                slot = self._last_composer_slot
            frame = dict(frame, composer_slot=slot)
            if frame['composer_slot'] and self.view_mode == 'auto' and not self.composer_clicked:
                left, top, right, bottom = frame['composer_slot']
                points = sample_points(left, top, right-left, 0, bottom-top)
                self._request_tint('composer', {'composer':points}, {frame['hwnd']}, frame)
        frame = self._ui_frame(frame)
        if host_changed:
            self.drag_end()
            self.manual = False
            if self.follow:
                self.confirmed_thread = None
                self.proposed = None
                self.loading = True
                self.reconnecting_thread = None
        self.host = frame
        self.app_active = True
        self.attached = True
        self.refresh_composer_strip()
        self._route_frame(frame)
        self._observe_reply(frame)
        if 'composer_slot' in frame and self.view_mode == 'auto':
            # 已展开的面板有自己的停靠位置；启动时暂缺输入栏，不能把整块面板隐藏。
            resident = getattr(self, 'resident', False)
            # 临时胶囊不改用户的视图偏好。只有本轮确实定位到可用输入栏后才结束过渡。
            if self.composer_strip and fresh_slot:
                self._returning_to_strip = False
            fallback = self._returning_to_strip or (resident and self.composer_clicked)
            if self.composer_strip or fallback:
                self.missing_slot_since = None
            elif resident:
                if self.missing_slot_since is None:
                    self.missing_slot_since = time.monotonic()
                fallback = time.monotonic() - self.missing_slot_since >= 5
            if self.composer_strip or fallback:
                if self.composer_clicked or fallback:
                    self.position(frame)
                else:
                    self.manual = False
                self._ui_draw()
                if not self.visible or host_changed:
                    self._ui_show()
            elif self.visible:
                self._ui_hide()
        else:
            self.position(frame)
            if not self.visible or host_changed:
                self._ui_show()

    def _observe_reply(self, frame):
        # 身份与本轮用量都必须匹配。切换对话、工具和新样本会清除之前的增长信号。
        perf = self.performance
        self._watch_output = bool(
            perf.get('kind') == 'recorded_lower_bound' and perf.get('sample_age_ms', 0) >= 3000
            and self.thread and not self.loading and not self.error and self.tail and self.tail.active
            and self.display_options.get('rate_mode') != 'total' and not perf.get('timing', {}).get('tool_count'))
        if self._watch_output:
            if self.follow:
                self._watch_output = self.confirmed_thread == self.thread
            else:
                # 手动固定时前台可能是另一会话，只认唯一匹配的窗口标题。
                title = chat_document_title(frame)
                self._watch_output = bool(title and {s['id'] for s in current_title_matches(
                    self.sessions, {title})} == {self.thread})
        size = frame.get('reply_size') if self._watch_output else None
        if not size:
            self._reply_sample = None
            self._reply_until = 0.0
            return
        now = time.monotonic()
        key = (frame.get('hwnd'), self.thread, perf.get('turn_id'), perf.get('output_tokens'), size[0])
        previous = self._reply_sample
        if not previous or previous[0] != key or now - previous[2] > 2.5 or size[1] < previous[1]:
            self._reply_until = 0.0
        elif size[1] > previous[1]:
            self._reply_until = now + 1.8
        self._reply_sample = key, size[1], now

    def _confirm_background_target(self, frames, data):
        # A background window may corroborate an existing read, never select another chat.
        if not self.follow or not self.load_target or self.load_target != self.thread:
            return
        from_background = self.route_source == 'background-document'
        if self.confirmed_thread and not from_background:
            return
        title = ''
        if (len(frames) == 1 and data.get('targets') == 1 and not data.get('minimized')
                and not data.get('error') and not data.get('failures')):
            title = chat_document_title(frames[0])
        matches = {s['id'] for s in current_title_matches(self.sessions, {title})} if title else set()
        if matches == {self.load_target}:
            self.confirmed_thread = self.load_target
            self.route_source = 'background-document'
            self.route_status = '后台窗口标题已校验'
            if self.tail and not self.error:
                self.loading = False
        elif self.load_target in matches:
            self.confirmed_thread = None
            self.loading = True
            self.route_source = 'background-document'
            self.route_status = '同名对话待识别 · 右键可手动固定'
        elif from_background:
            self.confirmed_thread = None
            self.loading = True
            self.route_source = '等待窗口'
            self.route_status = '正在识别当前对话'

    def _unavailable_source(self, reason, frame):
        # 未取得本地遥测时丢弃旧会话显示，递增 epoch 使迟到的读取结果失效。账户额度独立保留。
        if self.load_target or self.thread or self.tail:
            self.epoch += 1
        self.thread = self.load_target = self.confirmed_thread = self.proposed = None
        self.reconnecting_thread = self.last_composer_reading = None
        self.tail = self.total = self.rate = self.exact = self.current_turn = self.last_exact = None
        self.performance, self.recent = {}, {}
        self.cost = self.cost_scope = self.model_watch = self.watch_key = None
        self.error = self.notice = None
        self.loading = True
        self.ever_matched = False
        self.status = self.route_status = reason
        self._watch_output = False
        self._reply_sample = None
        self._reply_until = 0.0
        self.route_source = 'durable' if reason == DURABLE else 'ambiguous-host'
        self.need_headers = reason == AMBIGUOUS_HOST
        # 仅有一个前台候选时采纳标题；只为选择器保留，既不落盘，也不参与本地绑定。
        ids = self.ipc.get('durable_ids', ())
        if frame and chat_document_title(frame):
            self._remote_title = chat_document_title(frame)
        if reason == DURABLE and len(ids) == 1 and frame and chat_document_title(frame):
            ident = ids[0]
            self.durable_sessions[ident] = ' '.join(frame['document_title'].split())[:160]
            if len(self.durable_sessions) > 100:
                self.durable_sessions.pop(next(iter(self.durable_sessions)))

    def _route_frame(self, frame):
        if not self.follow:
            # Manual binding has no route-resolution pass, but must recover transient reads.
            if self.error and self.load_target and time.monotonic() >= self.retry_at:
                ident = self.load_target
                self.load_target = None
                self.bind(ident, manual=True)
            elif self.tail and not self.error:
                self.loading = False
            return
        view = (frame.get('hwnd'), tuple(frame['header_keys']), chat_document_title(frame)) if frame.get('header_keys') else None
        previous_view = self.current_view
        self.current_view = view
        if not hasattr(self, 'views'):
            self.views = {}
        frame = {
            **frame,
            'mapped_thread': self.views.get(view),
            'ipc_conflicts': [ident for key, ident in self.views.items() if key[0] == frame.get('hwnd') and key != view],
        }
        # 断线后原窗口仍可能是 Durable，同名本地标题不能单独作为恢复依据。
        if (self.route_status in (DURABLE, AMBIGUOUS_HOST)
                and not (self.ipc.get('ids') or self.ipc.get('durable_ids'))
                and chat_document_title(frame) in ('', self._remote_title)):
            return
        self.ambiguous_ids = set()

        def evidence(candidates, lines):
            self.ambiguous_ids = {row['id'] for row in candidates}
            return self.message_match.match(candidates, lines, self.log_pool)

        ident, reason = resolve_thread(frame, self.sessions, self.ipc, evidence=evidence)
        if not ident and reason == WAITING_LOCAL:
            matcher = getattr(self, 'visible_match', None)
            if matcher and frame.get('text'):
                matched = matcher.match(frame, self.sessions, getattr(self, 'project_pool', None))
                if matcher.waiting:
                    # 后台核对中的帧不增加稳定次数，也不把未核对的命中传给 bind。
                    self.need_headers = True
                    if view != previous_view or self.route_status != VISIBLE_MATCH or not matcher.same_evidence:
                        self.confirmed_thread = self.proposed = None
                        self.loading = True
                    return
                if matched and (not self.ipc.get('ids') or matched in self.ipc['ids']):
                    ident, reason = matched, VISIBLE_MATCH
        if reason in (DURABLE, AMBIGUOUS_HOST):
            self._unavailable_source(reason, frame)
            return
        if self.route_status in (DURABLE, AMBIGUOUS_HOST):
            self.loading_since = time.monotonic()
            self.status = '正在识别当前对话'
        self.route_status = reason
        self.need_headers = reason != UNIQUE_DOCUMENT
        self.route_source = ('visible-project' if reason == VISIBLE_MATCH else
                             'visible-message' if reason == VISIBLE_MESSAGE else
                             'ipc+header' if self.ipc.get('ids') else 'visible-header')
        if (
            not ident
            and not frame.get('headers')
            and not chat_document_title(frame)
            and self.tail
            and visible_reply(frame.get('text', ''), self.tail.prompt) is not None
            and not self.ipc.get('ids')
        ):
            ident = self.thread
            self.route_source = 'explicit-prompt'
        if self.reconnecting_thread:
            if ident == self.reconnecting_thread:
                if self.ipc['connected'] and ident in self.ipc['ids']:
                    self.reconnecting_thread = None
            elif ident or frame.get('headers') or chat_document_title(frame) or view != previous_view:
                self.reconnecting_thread = None
        if ident:
            self.ambiguous_ids.clear()
            if reason in (VISIBLE_MESSAGE, VISIBLE_MATCH) and view:
                self.views.pop(view, None)
            # 同名或仅显示项目路径的对话都可能复用页面节点。
            elif view:
                self.views.pop(view, None)
                self.views[view] = ident
                if len(self.views) > 64:
                    self.views.pop(next(iter(self.views)))
            self.ever_matched = True
            if ident != self.load_target:
                self.loading = True
                self.confirmed_thread = None
                if self.proposed != ident:
                    self.proposed = ident
                    self.proposed_at = time.monotonic()
                    self.proposed_samples = 1
                else:
                    self.proposed_samples += 1
                # 切换时首帧可能仍是上一窗口的标题。唯一文档连续两帧一致就确认，
                # 其余来源仍要求至少 250 ms 的稳定期。
                ids = self.ipc.get('ids', ())
                ipc_ok = ident in ids if self.ipc.get('connected') else not ids
                direct = reason == UNIQUE_DOCUMENT and ipc_ok
                if self.proposed_samples >= 2 and (direct or time.monotonic() - self.proposed_at >= 0.25):
                    self.confirmed_thread = ident
                    self.bind(ident)
                    self.proposed = None
            else:
                self.confirmed_thread = ident
                self.proposed = None
                if self.tail and not self.error:
                    self.loading = False
                elif self.error and time.monotonic() >= self.retry_at:
                    self.load_target = None
                    self.bind(ident)
        else:
            self.loading = True
            self.confirmed_thread = None
            self.proposed = None

    def _check_idle_encoder(self, needed):
        # 复用日志轮询。收起后仍在分词时，缓存命中次数的变化会重置计时。
        usage = local_encoder.cache_info()
        if needed or not usage.currsize:
            self._encoder_idle = None
            return
        now = time.monotonic()
        if self._encoder_idle is None or self._encoder_idle[0] != usage:
            self._encoder_idle = (usage, now)
            return
        if now - self._encoder_idle[1] < ENCODER_IDLE_SECONDS:
            return

        # 排在本轮日志任务之后。排队期间有新文本、切换会话或重新展开时取消释放。
        generation = self.epoch
        self._encoder_idle = pending = (usage, now)

        def release():
            if (not self.closed and generation == self.epoch and self._encoder_idle is pending
                    and local_encoder.cache_info() == usage):
                local_encoder.cache_clear()

        self.log_pool.submit(release)

    def poll_logs_once(self):
        if self.closed:
            return
        needed = self._needs_context_mix()
        if self.tail and not self.tail.mix_pending and not self.count_busy:
            tail = self.tail
            activate = (not tail.track_context and not self.loading
                        and tail.window_usage is not None and needed)
            generation = self.epoch
            lock = self.read_locks[tail.session]
            price_state, request = self.price_catalog.state, self.round_browser.request_turn
            self.count_busy = True

            def cancelled():
                return self.closed or generation != self.epoch

            def work():
                try:
                    with lock:
                        if cancelled():
                            return
                        # 收起期间只保留用量和游标。首次展示时从日志恢复分类，不在缓存中积压原文。
                        if activate:
                            fresh = SessionTelemetry(tail.paths, tail.session)
                            if fresh.poll(defer_context=True, cancelled=cancelled) is None:
                                return
                            if fresh.mix_pending and not fresh.finish_context(cancelled):
                                return
                            self._cost_for(fresh, price_state, request)
                        else:
                            before = tail.file_signatures.copy(), tail.read_warning
                            # 冷启动时先发布用量和测速，不让重建词表挡住整批日志。
                            tail.poll(defer_context=not local_encoder.cache_info().currsize)
                            if before == (tail.file_signatures, tail.read_warning) and not self.error:
                                return
                            self._cost_for(tail, price_state, request)
                    if activate:
                        self._post_route_event('loaded', (generation, fresh.session, fresh))
                    else:
                        self._post_route_event('polled', (generation, tail))
                        # 游标已经前移。切换会话仍须完成缓存对象的分类，旧代次不更新界面。
                        if tail.mix_pending and tail.finish_context(lambda: self.closed, incremental=True):
                            self._post_route_event('context_ready', (generation, tail.session, tail))
                except Exception as exc:
                    self._post_route_event('load_error', (generation, '日志读取失败 · ' + type(exc).__name__))
                finally:
                    self._post_route_event('poll_done', None)

            self.log_pool.submit(work)
        self._check_idle_encoder(needed)

    def accept_tail(self, tail):
        self.tail = tail
        self.current_turn = tail.turn
        self.exact = tail.last_exact
        total = tail.totals['total_tokens'] if tail.totals else None
        # A new local usage record for the independently confirmed chat also restores live readings.
        if self.reconnecting_thread == self.confirmed_thread == tail.session and total is not None and total != self.total:
            self.reconnecting_thread = None
        self.total = total
        self.sync_performance()

    def sync_performance(self):
        if not self.tail:
            return
        lock = self.read_locks.setdefault(self.tail.session, threading.Lock())
        if not lock.acquire(blocking=False):
            return
        try:
            self.performance = self.tail.performance()
            self.recent = self.tail.recent_average()
            if isinstance(self.tail, SessionTelemetry):
                self.performance['timing'] = turn_metrics(self.tail)
                self.performance['context_window'] = self.tail.window_usage
                self.performance['context_mix'] = None if self.tail.mix_pending else self.tail.context_mix.snapshot
                self.performance['compactions'] = len(self.tail.compactions)
                self.sync_costs(self.tail)
                # 与计价共享已经取得的日志锁。仅在记录或轮次变动时重新核对。
                key = (self.tail.price_epoch, self.tail.price_revision, self.tail.turn, self.tail.read_warning)
                if self.watch_key != key:
                    self.model_watch = self.thread, watch_turn(self.tail, self.tail.turn)
                    self.watch_key = key
        finally:
            lock.release()
        self.select_rate()

    def select_rate(self):
        # 保留官方整轮吞吐，测速选择只影响显示，不改变用量或费用。
        perf = self.performance
        kind = perf.get('kind', 'unavailable')
        model = perf.get('model_tokens_per_second')
        use_model = self.display_options.get('rate_mode') != 'total'
        adjusted = use_model and model is not None
        perf['display_basis'] = 'model' if adjusted else 'total'
        raw = model if adjusted else perf.get('tokens_per_second')
        timing = perf.get('timing', {})
        # 只有显式选择综合吞吐时，才在两笔用量之间继续按整轮时间重算。
        sampled = use_model and kind == 'recorded_lower_bound'
        if sampled and not adjusted:
            raw = perf.get('sample_tokens_per_second')
        if sampled and perf.get('rate_method') == 'calibrating':
            raw = None
        if (sampled or timing.get('tool_wait')) and not perf.get('output_tokens'):
            raw = None
        self.rate = self.rate_filter.update(
            (self.thread, perf.get('turn_id'), self.epoch, use_model, adjusted,
             perf.get('rate_method') if use_model else None), raw, kind,
            hold=sampled, output=perf.get('output_tokens'))
        self.status = {
            'recorded_lower_bound': '模型均速估算 · 扣除工具等待' if adjusted else '平滑吞吐估计 · 含工具和等待',
            'completed_turn': '模型均速估算 · 扣除工具等待' if adjusted else '完成轮次吞吐 · 正式耗时已校准',
            'unavailable': '等待有效用量与耗时 · 未知不填零',
        }[kind]

    def sync_costs(self, tail):
        catalog = self.price_catalog
        if self.fetch_prices:
            catalog.refresh(tail.price_models, tail.model)
        state = catalog.state
        browser = self.round_browser
        if self.cost_scope == 'turn' and browser.request_turn != tail.turn:
            browser.close_requests()
        self.cost = self._cost_for(tail, state, browser.request_turn)

    @staticmethod
    def _cost_for(tail, state, request):
        # 日志工作线程预先计算。用户打开明细或费率变化时按当前键重新核价。
        key = (tail.price_epoch, tail.price_revision, tail.turn, state, request,
               (tail.rate_limits or {}).get('plan_type'))
        if tail.cost_cache is None or key != tail.cost_cache[0]:
            tail.cost_cache = key, estimate(tail, state, request_turn=request)
        return tail.cost_cache[1]

    def toggle_cost_detail(self, scope):
        self.cost_scope = None if self.cost_scope == scope else scope
        self.round_browser = RoundBrowser()
        self.draw()

    def navigate_cost_rounds(self, action):
        action = action.removeprefix('cost-round-')
        if self.cost and not self.loading and (self.cost_scope == 'session' or
                                               self.cost_scope == 'turn' and action.startswith('requests-')):
            current = self.cost.get('turn_id') if self.cost_scope == 'turn' else None
            self.round_browser.navigate(action, self.cost.get('rounds', ()), current=current)
            if self.round_browser.request_turn and action.startswith('requests-open-'):
                self.sync_performance()
            self.draw()

    def refresh_official(self, events=(), *, subscription=False):
        now = time.time()
        if self.last_quota_observation is None:
            self.last_quota_observation = QuotaReadings()
        readings = self.last_quota_observation
        for raw, at in events:
            readings.observe(raw, at, self.account_boundary.not_before, now)
            if subscription:
                readings.subscription_at = at
        if self.tail:
            readings.observe(self.tail.rate_limits, self.tail.rate_limits_at, self.account_boundary.not_before, now)
        self.windows, at = readings.display(now)
        self.official_at = datetime.fromtimestamp(at, timezone.utc).isoformat() if at is not None else None
        self.quota_caption = snapshot_caption(at, now)
        if at and at == readings.subscription_at:
            self.quota_caption = self.quota_caption.replace('本地快照', '订阅快照')

    def request_quota_refresh(self, *, manual=True):
        if self.closed:
            return
        if self.official_busy or not self.account_boundary.signature:
            if manual:
                self._quota_notice('正在读取本地快照' if self.official_busy else '等待确认 Codex 登录')
            return
        self.official_busy = True
        self.next_quota_scan = time.monotonic() + 60
        home = self.meter.home
        generation = self.account_boundary.generation
        files = self.quota_files
        if manual:
            self.quota_caption = '读取本地快照…'
            self.draw()

        def work():
            try:
                events = sorted(recent_limit_events(home, cache=files), key=lambda item: item[1])
            except (OSError, RuntimeError):
                events = None
            self._post_route_event('quota_scan', (generation, manual, events))

        threading.Thread(target=work, daemon=True).start()

    def _on_quota_scan(self, generation, manual, events):
        if generation != self.account_boundary.generation:
            return
        self.official_busy = False
        if auth_signature(self.meter.home) != self.account_boundary.signature:
            return
        before = self.windows
        self.refresh_official(events or ())
        if manual:
            if events is None:
                self._quota_notice('本地快照读取失败')
            elif any(row.get('pending') for row in self.windows):
                self._quota_notice('等待 Codex 写入新周期额度')
            elif not self.windows:
                self._quota_notice('暂无有效额度快照')
            elif before == self.windows:
                self._quota_notice('没有更新的本地快照')
            else:
                self._quota_notice('已更新本地额度快照')

    def _quota_notice(self, message):
        self.quota_caption = message

    def reset_account(self):
        self.epoch += 1
        self.views.clear()
        self.tails.clear()
        self.read_locks = {}
        self.sessions = []
        self.durable_sessions = {}
        self._remote_title = ''
        self.follow = True
        self._ui_close_selector()
        self.confirmed_thread = None
        self.load_target = None
        self.proposed = None
        self.thread = None
        self.tail = None
        self.total = None
        self.rate = None
        self.performance = {}
        self.recent = {}
        self.exact = None
        self.windows = []
        self.official_at = None
        self.last_quota_observation = None
        self.official_busy = False
        self.quota_files = {}
        self.next_quota_scan = 0
        self.quota_caption = '等待快照'
        self.error = None
        self.loading = True
        self.last_composer_reading = None
        self.reconnecting_thread = None
        self.route_status = '登录状态变化 · 正在重新识别'
        self.model_watch = self.watch_key = None
        self.cost = None
        self.cost_scope = None
        self.round_browser = RoundBrowser()
        self.ipc = {'connected': False, 'ids': []}
        self.notice = None
        self.catalog_cache = CatalogRefresh(self.meter.home)
        self.message_match = MessageMatch(self.meter.home)
        if hasattr(self, 'visible_match'):
            self.visible_match.clear()
        self.ambiguous_ids = set()
        self.catalog_busy = False
        self.start_catalog_refresh()

    def accept_ipc(self, value):
        previous = self.ipc
        self.ipc = value
        if self.follow and value.get('connected') and value.get('durable_ids') and not value.get('ids'):
            self._unavailable_source(DURABLE, None)
            return
        old_ids = set(previous['ids']) if previous['connected'] else set()
        ids = set(value['ids']) if value['connected'] else set()
        if self.reconnecting_thread and ids and self.reconnecting_thread not in ids:
            self.reconnecting_thread = None
        if not self.follow or not self.confirmed_thread:
            return
        lost_connection = previous['connected'] and not value['connected']
        if lost_connection or (self.confirmed_thread in old_ids and not ids):
            self.reconnecting_thread = self.confirmed_thread
        elif self.reconnecting_thread and value['connected']:
            same_header = (not previous['connected'] and not ids and self.host
                           and resolve_thread(self.host, self.sessions, {})[0] == self.confirmed_thread)
            if ids == {self.confirmed_thread} or same_header:
                self.reconnecting_thread = None
        if old_ids == ids or ids == {self.confirmed_thread}:
            return
        # A verified window title still identifies this chat across an IPC reconnect.
        if (not ids or self.confirmed_thread in ids) and self.host:
            visible, _ = resolve_thread(self.host, self.sessions, {})
            if visible == self.confirmed_thread:
                return
        self.confirmed_thread = None
        self.loading = True

    def pump_queue(self):
        # Bound routing backlog so window matching follows the newest observation.
        frames = None
        changed = False
        for _ in range(100):
            try:
                kind, value = self.q.get_nowait()
            except queue.Empty:
                break
            if kind == 'catalog_event':
                cache, kind, value = value
                if cache is not self.catalog_cache:
                    continue
                if kind == 'catalog' and (self.notice or '').startswith('目录读取失败'):
                    self.notice = None
            if kind == 'tint':
                changed |= self._accept_tint(*value)
                continue
            if kind not in ('catalog_done', 'poll_done'):
                changed = True
            if kind == 'frames':
                frames = value
                continue
            if kind == 'capture_lost':
                frames = None
                self.on_capture_lost(value)
                continue
            if kind == 'sessions':
                self.sessions = value
                if self.thread:
                    self.bind(self.thread)
            elif kind == 'catalog':
                known = {s['id']: s for s in self.sessions}
                for row in value:
                    known[row['id']] = row
                self.sessions = list(known.values())
                if self.tail:
                    row = known.get(self.thread)
                    if row:
                        lock = self.read_locks.setdefault(self.thread, threading.Lock())
                        if lock.acquire(blocking=False):
                            try:
                                self.tail.paths = list(dict.fromkeys([*self.tail.paths, *map(Path, row['files'])]))
                            finally:
                                lock.release()
            elif kind == 'catalog_done':
                self.catalog_busy = False
            elif kind == 'read_notice':
                self.notice = value
            elif kind == 'names':
                known = {s['id']: s for s in self.sessions}
                for ident, name in value.items():
                    if ident in known:
                        known[ident]['name'] = name
                    else:
                        self.sessions.append(dict(id=ident, name=name, files=[]))
            elif kind == 'ipc':
                self.accept_ipc(value)
            elif kind in ('loaded', 'context_ready'):
                generation, ident, tail = value
                if generation == self.epoch:
                    if not getattr(tail, 'mix_pending', False):
                        self.tails.pop(ident, None)
                        self.tails[ident] = tail
                        if len(self.tails) > 8:
                            evicted = next(iter(self.tails))
                            self.tails.pop(evicted)
                            self.read_locks.pop(evicted, None)
                    if kind == 'context_ready':
                        self.performance['context_mix'] = tail.context_mix.snapshot
                        continue
                    self.accept_tail(tail)
                    self.loading = self.follow and self.confirmed_thread != ident
                    self.error = None
            elif kind == 'polled':
                generation, tail = value
                if generation == self.epoch:
                    self.accept_tail(tail)
                    self.error = None
                    self.loading = self.follow and self.confirmed_thread != self.thread
            elif kind == 'load_error':
                generation, error = value
                if generation == self.epoch:
                    self.error = error
                    self.status = error
                    self.loading = True
                    self.retry_at = time.monotonic() + 2
            elif kind == 'poll_done':
                self.count_busy = False
            elif kind == 'counts':
                self.total, self.today = value
            elif kind == 'error':
                self.notice = str(value)
            elif kind == 'quota_scan':
                self._on_quota_scan(*value)
        if frames is not None:
            self.accept_frames(frames)
        if changed:
            self._ui_draw()

    def composer_readout(self, snap):
        verified = self.thread is not None and self.thread == self.load_target and (
            not self.follow or self.confirmed_thread == self.thread)
        reconnecting = self.thread is not None and self.thread == self.reconnecting_thread
        quota = snap.get('lowest_quota')
        pace = quota['pace_label'] if quota else ''
        if self.loading and self.route_status in (DURABLE, AMBIGUOUS_HOST):
            return ('暂无用量' if self.route_status == DURABLE else '待选对话'), pace, False
        if self.loading or reconnecting:
            last = self.last_composer_reading
            if last and last[0] == self.thread and (verified or reconnecting):
                return last[1], pace, True
            if last:
                self.last_composer_reading = None
                self.composer_dots_started = None
            return '读取中', pace, True

        speed = snap['turn']['speed_value']
        label = snap['turn'].get('wait_text') or speed + ' tok/s'
        if verified and (speed != '--' or pace):
            self.last_composer_reading = (self.thread, label)
        return label, pace, False

    def update_composer_dots(self, waiting):
        dots = ''
        if waiting:
            now = time.monotonic()
            if self.composer_dots_started is None:
                self.composer_dots_started = now
            step = int((now - self.composer_dots_started) / 0.32)
            dots = ('...', '.', '..')[step % 3]
        else:
            self.composer_dots_started = None
        if dots != self.composer_dots:
            self.composer_dots = dots
            self._ui_composer_dots()

    def hud_snapshot(self):
        snap = build_hud_snapshot(
            thread=self.thread,
            sessions=self.sessions,
            follow=self.follow,
            loading=self.loading,
            loading_since=getattr(self, 'loading_since', None),
            error=self.error,
            notice=getattr(self, 'notice', None),
            route_status=getattr(self, 'route_status', ''),
            tail=self.tail,
            rate=self.rate,
            performance=self.performance,
            rendering=getattr(self, '_reply_until', 0) > time.monotonic(),
            total=self.total,
            windows=self.windows,
            quota_caption=self.quota_caption,
            pace_phrases=self.display_options['phrases'],
            rate_mode=self.display_options.get('rate_mode','model'),
            cost=self.cost if self.tail else None,
        )
        snap['mix_pending'] = (isinstance(self.tail, SessionTelemetry)
                               and (self.tail.mix_pending or not self.tail.track_context))
        snap['mini_hidden'] = self.display_options['mini']
        snap['composer'] = self.composer_readout(snap)
        snap['watch'] = visible_watch(self)
        return snap

    def build_status_payload(self, geometry_str='', *, watch=None):
        # Questions and per-request data belong in the panel, not the periodic status files.
        cost_status = None
        if self.cost and self.tail and not self.loading:
            cost_status = {k: v for k, v in self.cost.items() if k not in ('turn_id', 'rounds')}
        if watch is None:
            watch = visible_watch(self)
        return {
            'astra_watch': {k: watch[k] for k in ('state', 'title', 'count', 'models', 'effort', 'settings')},
            'pid': os.getpid(),
            'thread_id': self.thread,
            'visible_match': self.ever_matched,
            'status': self.status,
            'ui_backend': getattr(self, 'ui_backend', 'tk'),
            'view_mode': getattr(self, 'view_mode', 'auto'),
            'hover_opens_panel': self.hover_opens_panel,
            'panel_open': self.panel_open or self.view_mode == 'expanded',
            'estimated_cost_usd': cost_status,
            'composer_strip': (
                {'x': self.composer_strip.x, 'y': self.composer_strip.y,
                 'size': self.composer_strip.size, 'show_total': False}
                if self.composer_strip else None
            ),
            'throughput': self.performance,
            'exact_turn_output': self.tail.observed_output if self.tail else None,
            'display_rate': self.rate if not self.loading else None,
            'display_rate_smoothed': (self.performance.get('kind') == 'recorded_lower_bound'
                                      and self.display_options.get('rate_mode') == 'total'),
            'recent_two_turn_average': self.recent,
            'displayed_recent_average': None,
            'session_snapshot': self.tail.totals if self.tail else None,
            'snapshot_source': self.tail.snapshot_source if self.tail else None,
            'skin': self.skin,
            'minimal': self.minimal,
            'speed_animation': 'pulse-hud',
            'animation_visual_only': True,
            'screen_text_used_for_tokens': False,
            'network_listener': False,
            'transparent_body': getattr(self, 'transparent_body', False),
            'background_key': KEY,
            'hover_controls': self.hover,
            'background_sampling': {
                'valid': self.sample_valid,
                'samples': self.sample_count,
                'screenshot_saved': False,
                'sections': self.themes,
            },
            'account_generation': self.account_boundary.generation,
            'limits_source': 'local_snapshot',
            'borderless': True,
            'loading': self.loading,
            'auto_follow': self.follow,
            'app_active': self.app_active,
            'geometry': geometry_str,
            'host_hwnd': self.host.get('hwnd') if self.host else None,
            'manual_position': self.manual,
            'host_bounds': {k: self.host.get(k) for k in ('x', 'y', 'width', 'height', 'work')} if self.host else None,
            'position_locked': self.pin,
            'taskbar_entry': False,
            'native_hwnd': self.native_handle,
            'window_scale': self.scale,
            'effective_window_scale': self.render_scale,
            'resizing': self.resize_state is not None,
            'read_message': self.read_message(),
            'read_error': self.error,
            'read_notice': self.notice,
            'routing_status': self.route_status,
            'route_source': self.route_source,
            'ipc': {k: v for k, v in self.ipc.items() if k != 'durable_ids'},
            'session_count': len(self.sessions),
            'routing_history': self.history[-30:],
            'displayed_snapshot': self.tail.totals if self.tail and not self.loading else None,
            'displayed_output': self.tail.observed_output if self.tail and not self.loading else None,
            'active': self.tail.active if self.tail else False,
            'updated_at': time.time(),
            'capture': self.capture_info,
            'capture_diagnostic': self.capture_diagnostic,
            'prompt_length': len(self.tail.prompt) if self.tail else 0,
        }

    def tick_update(self, geometry_str=''):
        if self.closed:
            return
        if getattr(self, 'resident', False):
            self.recover_stalled_capture()
        if self.open_requests:
            self.open_requests.receive(self.open_requested_thread, getattr(self, 'show_centered_panel', None))
        if self.loading:
            if self.loading_since is None:
                self.loading_since = time.monotonic()
        else:
            self.loading_since = None
        if self.account_boundary.poll(time.time()):
            self.reset_account()
        self.refresh_official()
        # 直接启动在无本地日志的会话时，也能从同一登录的其他会话找回有效快照。
        if (self.app_active and (not self.windows or any(row.get('pending') for row in self.windows))
                and time.monotonic() >= self.next_quota_scan):
            self.request_quota_refresh(manual=False)
        self.sync_performance()
        self._ui_draw()
        watch = visible_watch(self)
        status = self.build_status_payload(geometry_str, watch=watch)
        try:
            self.status_writer.write(status)
        except OSError:
            pass
        return watch

    def read_message(self):
        if self.error:
            if self.error.endswith('FileNotFoundError'):
                return '暂未找到对话日志，正在重试。右键可重读。'
            if self.error.endswith('PermissionError'):
                return '暂时无法打开日志，正在重试。右键可重读。'
            return '日志读取失败，正在重试。右键可重读。'
        if getattr(self, 'notice', None):
            return self.notice
        if self.loading:
            if self.route_status in (DURABLE, AMBIGUOUS_HOST) or needs_chat_selection(self.route_status):
                return self.route_status
            since = getattr(self, 'loading_since', None)
            if since is not None and time.monotonic() - since >= 15:
                if self.route_status == '等待当前对话的本地记录':
                    return '未匹配到本地日志，请检查会话来源'
                return '读取超时 · 右键重读或手动选对话'
            return self.route_status or '正在读取对话日志'
        warning = getattr(self.tail, 'read_warning', None)
        if warning:
            return warning
        if self.rate is None:
            if self.tail and self.tail.active:
                return '等待本轮用量落盘 · 尚无速度数据'
            return '本轮缺少有效用量或耗时'
        return None

    def refresh_chat_and_quota(self):
        self.retry_read()
        self.request_quota_refresh()

    def retry_read(self):
        self.notice = None
        self.error = None
        self.loading_since = time.monotonic()
        ident = self.thread
        if ident:
            self.tails.pop(ident, None)
            self.load_target = None
            self.bind(ident, manual=not self.follow)
        else:
            self.enable_follow()

    def save_preferences(self):
        try:
            write_preferences(
                self.preferences_path,
                self.skin,
                self.minimal,
                self.compact,
                self.pin,
                self.placement.current_offset(self.host),
                self.scale,
                view_mode=getattr(self, 'view_mode', None),
                position_size=self.placement.reference_size(self.host),
                hover_opens_panel=self.hover_opens_panel,
                panel_open=self.composer_clicked,
                display=self.display_options,
                language=self.language,
                beta_updates=self.beta_updates,
                global_theme=self.global_theme,
            )
        except OSError:
            self.status = '外观已应用，偏好文件暂时不可写'
            return False
        return True

    def set_hover_opens_panel(self, enabled):
        self.hover_opens_panel = bool(enabled)
        self.save_preferences()

    # Both renderers persist identical settings; native controls are updated by their hooks.
    def set_skin(self, skin):
        if skin in SKINS:
            self.skin = skin
            self.apply_skin()
            self.save_preferences()
            self.draw()

    def cycle_skin(self):
        keys = list(SKINS)
        self.set_skin(keys[(keys.index(self.skin) + 1) % len(keys)])

    def set_view_mode(self, mode):
        if mode not in VIEW_MODES:
            return
        self.view_mode = mode
        self.composer_clicked = False
        self._returning_to_strip = mode == 'auto'
        if self._returning_to_strip:
            self._composer_wake.set()
        self.minimal = mode in ('auto', 'floating')
        self._hold_pill = False
        self.refresh_composer_strip()
        self._ui_view_changed()
        self.save_preferences()

    def set_scale(self, value):
        self.drag_end()
        self.scale = normalize_scale(value)
        self.refresh_composer_strip()
        self.color_sample_at = 0
        self._ui_scale_changed()
        self.save_preferences()
        self.draw()

    def toggle_pin(self):
        self.drag_end()
        self.pin = not self.pin
        self._ui_pin_changed()
        self.save_preferences()
        self.draw()

    def shutdown_background(self, manual=False):
        self.exit_code = 10 if manual else 0
        self.closed = True
        self._tint_pool.shutdown(wait=False, cancel_futures=True)
        self.log_pool.shutdown(wait=False, cancel_futures=True)
        self.visible_match.clear()
        self.project_pool.shutdown(wait=False, cancel_futures=True)
        self.capture_stop.set()
        self.capture_wake.set()
        self._composer_wake.set()
        if getattr(self, 'monitor', None):
            self.monitor.close()
        process = self.capture
        if process:
            try:
                process.terminate()
            except OSError:
                pass
