"""PySide6 frosted-glass floating HUD for Astra Take Me Away.

Ultra-lightweight docked capsule pill by default that smoothly morphs into a
structured frosted-glass telemetry card on hover or click, while strictly
preserving zero taskbar entry, zero focus stealing, and zero network ports.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import queue
import subprocess
import os
import sys
import threading
import time

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFontMetricsF,
    QPainter,
    QPen,
    QRegion,
)
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
)

import release
from accounts import app_server_logs, auth_signature, windows as quota_windows
from astra_watch import visible_watch
from composer import pace_ink
from dubias_local import PROBE_COUNT, TurnRanking, guard_subscription, native_codex
from auto_probe import AutoProbe, INSTALL_REASONS, REVIEW
from hud_model import (
    DETAIL_WIDTH, HUD_NAME, SPEED_HEIGHT, METRICS_HEIGHT, VIEW_MODES, DISPLAY_GROUPS, context_rows, cost_detail_layout,
    detail_layout, hud_dimensions,
)
from native_window import apply_acrylic, configure_hwnd, show_hwnd_noactivate, create_mutex, windows_dll
from placement import OverlayPlacement
from sizing import compute_drag_resize, effective_scale
from skins import GLOBAL_THEMES, SKINS, hud_theme
import skin_ocean
import skin_industrial as steam
import qt_scenes
import skin_art
from skin_scene import motion_allowed
from global_ocean import OceanFrame
from global_view import client_frame, sample_regions, sample_surface, surface_matches, surface_style
from scene_restart import BACKUP, SceneRestart
from hud_model import QUOTA_ROW_HEIGHT
from transparent import DEFAULT_BG, mix, palette, sample_points
from runtime import RuntimeEngine
from qt_actions import DialogActions, _TooltipBubble
from label_layout import ScenePainter
from ui_language import Language
from qt_painters import HUDPainting, WRAPPED_TEXT

WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3

def _qt_host_frame(frame, screens):
    """Map UI Automation's physical pixels into Qt's per-monitor desktop coordinates."""
    if not screens or not all(key in frame for key in ('x', 'y', 'width', 'height')):
        return frame
    native = QRect(frame['x'], frame['y'], frame['width'], frame['height'])
    work = frame.get('work')
    source = QRect(work[0], work[1], work[2]-work[0], work[3]-work[1]) if work else native

    def overlap(screen):
        geometry = screen.geometry()
        size = geometry.size() * screen.devicePixelRatio()
        intersection = QRect(geometry.topLeft(), size).intersected(source)
        return intersection.width() * intersection.height()

    screen = max(screens, key=overlap)
    if not overlap(screen):
        return frame
    origin = screen.geometry().topLeft()
    ratio = screen.devicePixelRatio()

    def to_logical(x, y):
        return (origin.x() + round((x-origin.x())/ratio),
                origin.y() + round((y-origin.y())/ratio))

    x, y = to_logical(native.x(), native.y())
    right, bottom = to_logical(native.x()+native.width(), native.y()+native.height())
    result = dict(frame, x=x, y=y, width=right-x, height=bottom-y, device_pixel_ratio=ratio)
    if work:
        result['work'] = [*to_logical(*work[:2]), *to_logical(*work[2:])]
    slot = frame.get('composer_slot')
    if slot:
        result['composer_slot'] = (*to_logical(*slot[:2]), *to_logical(*slot[2:]))
    return result


class _GuardFailure(OSError):
    """只传递固定的失败类别，避免状态文件包含账号、路径或原始回包。"""


class GuardPoller:
    """仅在启用守护时复用一个 stdio 客户端。只读额度，不创建对话。"""
    TIMEOUT = 15

    def __init__(self):
        self.process = self.launch = self.guard = None
        self.next_read = self.last_read = self.sent = 0
        self.error = ''
        self.request = 0
        self._replies = queue.SimpleQueue()
        self._read_ok = False
        self.last_failure = None
        self._logs = None
        self._default_logs = False

    @staticmethod
    def _executable(home):
        if not guard_subscription(home):
            raise ValueError('无订阅登录')
        return str(native_codex(for_probe=True))

    def close(self):
        if self.launch:
            self.launch.cancel()
            self.launch = None
        if self.process:
            proc, self.process = self.process, None
            self._replies = queue.SimpleQueue()
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=0.5)
        if self._logs is not None:
            self._logs.cleanup()
            self._logs = None
        self.guard = None
        self.next_read = self.sent = self.last_read = 0
        self.error = ''
        self._read_ok = False
        self.last_failure = None

    def _send(self, method, **params):
        line = json.dumps(dict(method=method, **params)).encode() + b'\n'
        if self.process.stdin.write(line) != len(line):
            raise OSError('CLI 管道不可写')
        self.process.stdin.flush()

    @staticmethod
    def _listen(stream, replies):
        # 每次启动独立队列。旧连接的迟到消息不会进入下一账号或下一次重连。
        try:
            with stream:
                for line in stream:
                    if line.endswith(b'\n'):
                        replies.put((time.time(), line))
        except OSError:
            pass
        finally:
            replies.put(None)

    def _start(self, home, exe, now):
        env = {}
        for key in ('SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP',
                    'PATH', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY'):
            if key in os.environ:
                env[key] = os.environ[key]
        env['CODEX_HOME'] = str(home)
        # 仅限额度子进程。单个在途查询与推送共用一个异步工作线程。
        env['TOKIO_WORKER_THREADS'] = '1'
        # 只隔离本次只读服务的诊断日志。另设 sqlite_home 会触发全部会话重新建索引。
        command = [exe, 'app-server', '--listen', 'stdio://']
        if not self._default_logs:
            self._logs = app_server_logs()
            if self._logs is not None:
                command.extend(['--log-dir', self._logs.name])
        # Windows 显式传递管道，避免为无界面的额度服务常驻一个 conhost。
        self.request = 1
        proc = self.process = subprocess.Popen(
            command, cwd=home, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'DETACHED_PROCESS', 0))
        reader = threading.Thread(target=self._listen, args=(proc.stdout, self._replies),
                                  name='astra-quota-reader', daemon=True)
        try:
            reader.start()
        except RuntimeError as exc:
            proc.stdout.close()
            self.close()
            raise OSError('无法启动额度读取线程') from exc
        self.sent = now
        self._send('initialize', id=1, params=dict(clientInfo=dict(
            name='astra_hud', title='Astra', version=release.VERSION)))

    def _receive(self, now):
        latest = None
        while True:
            try:
                reply = self._replies.get_nowait()
            except queue.Empty:
                break
            if reply is None:
                raise _GuardFailure('pipe_closed')
            arrived, line = reply
            if self.sent and arrived - self.sent > self.TIMEOUT:
                raise _GuardFailure('late_reply')
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError
            if obj.get('id') == self.request and self.sent and 'method' not in obj:
                if not isinstance(obj.get('result'), dict):
                    raise _GuardFailure('rpc_error' if 'error' in obj else 'invalid_reply')
                observed, self.sent = self.sent, 0
                if self.request == 1:
                    self._send('initialized')
                    continue
                data = obj['result']
            elif obj.get('method') == 'account/rateLimits/updated':
                data, observed = obj.get('params'), now
            else:
                continue
            if not isinstance(data, dict):
                raise ValueError
            buckets = data.get('rateLimitsByLimitId')
            row = (buckets.get('codex') if isinstance(buckets, dict) else None) or data.get('rateLimits')
            if not isinstance(row, dict) or (row.get('limitId') or 'codex') != 'codex' or not quota_windows(row):
                if 'method' in obj:
                    continue
                raise _GuardFailure('invalid_limits')
            if 'method' not in obj:
                self._read_ok = True
            if observed >= self.last_read:
                self.last_read, self.error = observed, ''
                latest = (row, observed)
        return latest

    def poll(self, auto):
        guard = auto.guard
        if self.guard is not None and (self.guard is not guard or not guard.enabled or auto.demo):
            self.close()
        if not guard.enabled or auto.demo or not auto.login:
            return
        self.guard = guard
        now = time.time()
        if auth_signature(auto.home) != auto.login:
            self.close()
            return
        try:
            if self.launch:
                if self.launch.done():
                    exe = self.launch.result()
                    self.launch = None
                    self._start(auto.home, exe, now)
                return
            if not self.process:
                if now >= self.next_read:
                    self.launch = auto.pool.submit(self._executable, auto.home)
                return
            if self.process.poll() is not None:
                raise _GuardFailure('process_exit')
            latest = self._receive(now)
            if self.sent and now - self.sent > self.TIMEOUT:
                raise _GuardFailure('timeout')
            if not self.sent and now >= self.next_read:
                self.request += 1
                self._send('account/rateLimits/read', id=self.request)
                self.sent, self.next_read = now, now+guard.interval
            return latest
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            if isinstance(exc, _GuardFailure):
                reason = exc.args[0]
            elif self.process is None:
                reason = 'launch'
            else:
                reason = 'invalid_reply' if isinstance(exc, ValueError) else 'pipe_error'
            # 只有本连接此前成功读过额度，才允许一次超时后在下一计划时刻重连。
            # close 清除成功标记。新连接首次失败、服务报错或无效数据仍按原策略退避。
            scheduled = self._read_ok and self.request > 1 and reason in ('late_reply', 'timeout')
            retry = max(now, self.next_read) if scheduled else now + max(60, guard.interval)
            # 旧版 CLI 可能不认识 --log-dir。只在初始化阶段退出时回退一次，
            # 尚未发送额度请求。正常查询的失败退避与回复期限保持不变。
            if (self._logs is not None and self.request == 1
                    and reason in ('process_exit', 'pipe_closed', 'pipe_error')):
                self._default_logs = True
                retry = now
            failure = dict(reason=reason, at=int(now), retry_at=int(retry),
                           elapsed_ms=max(0, round((now - self.sent)*1000)) if self.sent else None)
            self.close()
            self.guard = guard
            self.last_failure = failure
            self.next_read = retry
            self.error = '订阅额度暂不可用，继续按本地记录守护'


class QtHUDWindow(QWidget, RuntimeEngine, DialogActions, HUDPainting):
    """Frosted-glass floating HUD widget driven by PySide6 + RuntimeEngine."""

    _route_ready = Signal()

    def _post_route_event(self, kind, value):
        super()._post_route_event(kind, value)
        if not self.closed:
            try:
                self._route_ready.emit()
            except RuntimeError:
                # 结束后台读取与 Qt 销毁窗口可能同时发生。
                if not self.closed:
                    raise

    @Slot()
    def _drain_routes(self):
        if not self.closed:
            self.pump_queue()

    def __init__(self, thread=None, home=None, data=None, start_services=True, demo=False):
        QWidget.__init__(self)
        self._init_runtime_state(thread=thread, home=home, data=data)
        self.ui = Language(self.language)
        self.ui_backend = 'qt'
        self._demo_mode = bool(demo)
        self._demo_state = 'calibrated'
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self._ui_set_title(HUD_NAME + (' · 体验预览' if demo else (' · ' + thread[:8] if thread else '')))

        self._menu_open = False
        self._press_pos = None
        self._pressed_action = None
        self._passed_drag_threshold = False
        self._display_state = self._target_display_state()
        self._hit_regions: list[tuple[QRectF, str, str]] = []
        self._compaction_rect = None
        self._hover_target: str | None = None
        self._hover_tooltip: str = ''
        self._tooltip = _TooltipBubble()
        self._watch_dialog = None
        self._scene_mutex = None
        self._waiting_view = None
        self._scene_services = start_services and not demo and not release.TEST
        self.global_view = self._create_global_view() if os.name == 'nt' and not demo else None
        self._theme_check_at = 0
        self._scene_config_at = 0
        self._scene_config_stamp = None
        self._surface_task = None
        self._scene_host = self._scene_color = self._scene_style = None
        self._scene_pid = self._pending_style = None
        self._scene_grace = QTimer(self)
        self._scene_grace.setSingleShot(True)
        self._scene_grace.timeout.connect(self._expire_scene)
        self.palette_dialog = None
        self.restart_dialog = None
        self.scene_restart = SceneRestart(self)
        self.settings_dialog = None
        self.display_dialog = None
        self.guard_dialog = None
        self.guard_poller = GuardPoller()
        self.update_available = None
        self.context_open = False
        self._turn_rank = TurnRanking()
        self._install_settings = None
        self.install_reason = ''
        self.auto_probe = AutoProbe(self.meter.home, self.meter.data, demo=self._demo_mode,
                                    verify_account=start_services and not release.TEST and os.name == 'nt')
        self._acrylic_key = None
        self._acrylic_active = False
        self._toast_text = ''
        self._toast_until = 0.0
        self._pulse_phase = 0.0
        self._resize_hover_phase = 0.0
        self._margin_motion = False
        self._strip_paint_key = None
        self._morph_start_geom: QRect | None = None
        self._morph_end_geom: QRect | None = None
        self._morph_anim = QVariantAnimation(self)
        self._morph_anim.setDuration(175)
        self._morph_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.valueChanged.connect(self._on_morph_step)
        self._morph_anim.finished.connect(self._on_morph_finished)

        self._height_start_geom: QRect | None = None
        self._height_end_geom: QRect | None = None
        self._height_anim = QVariantAnimation(self)
        self._height_anim.setDuration(125)
        self._height_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._height_anim.setStartValue(0.0)
        self._height_anim.setEndValue(1.0)
        self._height_anim.valueChanged.connect(self._on_height_step)
        self._height_anim.finished.connect(self._on_height_finished)

        self._resize_anim_timer = QTimer(self)
        self._resize_anim_timer.setInterval(33)
        self._resize_anim_timer.timeout.connect(self._on_resize_hover_tick)

        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.timeout.connect(self._commit_hover_expand)

        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._commit_hover_collapse)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(45)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)
        self._activity_box = None
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(66)
        self._activity_timer.timeout.connect(self._on_activity_tick)

        # 新窗口帧和日志读取结果直接唤醒主线程，空闲时不加快轮询。
        self._route_ready.connect(self._drain_routes, Qt.QueuedConnection)
        self._pump_timer = QTimer(self)
        self._pump_timer.setInterval(1000)
        self._pump_timer.timeout.connect(self.pump_queue)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self.poll_logs_once)

        self._catalog_timer = QTimer(self)
        self._catalog_timer.setInterval(2000)
        self._catalog_timer.timeout.connect(self.start_catalog_refresh)

        self._appear_timer = QTimer(self)
        self._appear_timer.setInterval(140)
        self._appear_timer.timeout.connect(self._update_appearance)

        self._expanded_cache = None
        self._idle_frame = None
        self._ready_sections = (False, False, False)
        self._apply_skin_palette()
        self._sync_size_immediate()
        self.hide()

        if self._demo_mode:
            self._init_demo_data()
            self._demo_tick_timer = QTimer(self)
            self._demo_tick_timer.setInterval(1000)
            self._demo_tick_timer.timeout.connect(self._on_demo_tick)
            self._demo_tick_timer.start()
            self.show_overlay()
            self._show_toast('右键切换视图、主题和演示状态', 3.2)
        elif start_services:
            if not self.start_background_services():
                return
            self._pump_timer.start()
            self._tick_timer.start()
            self._poll_timer.start()
            self._catalog_timer.start()

    def nativeEvent(self, eventType, message):
        if os.name == 'nt' and eventType == b'windows_generic_MSG':
            msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
            if msg.message == WM_MOUSEACTIVATE:
                return True, MA_NOACTIVATE
        return super().nativeEvent(eventType, message)

    def _ensure_native_style(self):
        if os.name != 'nt':
            return
        try:
            self.native_handle = configure_hwnd(int(self.winId()))
        except OSError:
            pass

    def _refresh_acrylic(self, force_disable=False):
        if os.name != 'nt' or not self.isVisible():
            return
        theme = self._active_theme()
        use_acrylic = (bool(theme.get('acrylic')) and not self._transparent_scene()
                       and not (self.composer_strip and self._display_state == 'pill')
                       and not force_disable and self._morph_anim.state() != QVariantAnimation.Running and self.resize_state is None)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        radius_logical = self._corner_radius()
        key = (use_acrylic, theme.get('acrylic_abgr', 0), round(self.width * dpr), round(self.height * dpr), round(radius_logical * self.render_scale * dpr))
        if key == self._acrylic_key:
            return
        self._acrylic_key = key
        applied = apply_acrylic(
            int(self.winId()),
            enabled=use_acrylic,
            tint_abgr=theme.get('acrylic_abgr', 0xB8121620),
            width=key[2],
            height=key[3],
            radius=key[4],
        )
        active = use_acrylic and applied
        if active != self._acrylic_active:
            self._acrylic_active = active
            self.update()

    # --- RuntimeEngine UI hooks ---
    def _ui_set_title(self, title):
        self._source_title = title
        self.setWindowTitle(self.ui(title))

    def _ui_show(self):
        # 回环安装测试只显示自己的设置窗口，不挂到正在使用的 Codex 上。
        if not release.TEST:
            self.show_overlay()

    def show_overlay(self):
        if not self._appear_timer.isActive():
            self._appear_timer.start()
        self._ensure_native_style()
        if not self.isVisible():
            if os.name == 'nt':
                self.setAttribute(Qt.WA_ShowWithoutActivating, True)
                self.show()
                self.native_handle = show_hwnd_noactivate(int(self.winId()))
            else:
                self.show()
        elif os.name == 'nt':
            # 窗口已可见但宿主句柄变化时，重新置顶防止被新开的 Codex 窗口压在后面
            self.native_handle = show_hwnd_noactivate(int(self.winId()))
        self.visible = True
        self._refresh_acrylic()
        self.draw()

    def _ui_hide(self):
        self._appear_timer.stop()
        if self._surface_task is not None:
            self._surface_task.cancel()
            self._surface_task = None
            self._theme_check_at = 0
        if self.global_view:
            self._park_scene()
        if self._watch_dialog and not self._watch_dialog.keep_visible and self._watch_dialog.isVisible():
            self._watch_dialog.hide()
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self._tooltip.hide()
        self.panel_open = self.composer_clicked
        self._hold_pill = False
        self.hover = False
        self._hover_target = None
        self._hover_tooltip = ''
        self._morph_anim.stop()
        self._height_anim.stop()
        self._height_start_geom = self._height_end_geom = None
        self._resize_anim_timer.stop()
        self._resize_hover_phase = 0.0
        if self.isVisible():
            self.hide()
        self.visible = False
        self._strip_paint_key = None
        self.update_composer_dots(False)
        self._sync_pulse_timer(False)
        self._activity_timer.stop()
        if self._scene and self._scene.layer is not None and not self._scene.layer.paintingActive():
            self._scene.layer = None

    def _ui_pos(self):
        p = self.pos()
        return (p.x(), p.y())

    def _expire_scene(self):
        view = self._waiting_view or self.global_view
        if view:
            view.suspend()

    def _park_scene(self):
        # 输入栏短暂消失或切到别的应用时，只保留原窗口上的静态层。
        # 不在后台重绘、采样或唤起隐藏窗口。窗口失效或最小化时立即隐藏。
        view = self._waiting_view or self.global_view
        # 采集器断开会清除会话锚点。仅凭上次的 HWND 和 PID 复核原生窗口，
        # 允许短暂保留静态图，不延长会话信息的显示，也不反复重置宽限时间。
        state = self.capture_diagnostic.get('state')
        transient = state in ('uia','stalled','exited')
        host = self.host
        if transient and not host and self._scene_pid:
            host = dict(hwnd=self._scene_host, pid=self._scene_pid)
        native = (client_frame(host) if view.isVisible() and (self._waiting_view or self._scene_ready())
                  and (transient or state == 'connected')
                  and host and host.get('hwnd') == self._scene_host else None)
        if not native or native['width'] < 460 or native['height'] < 320:
            self._scene_grace.stop()
            view.suspend()
            return
        if not transient:
            self._scene_grace.stop()
        elif not self._scene_grace.isActive():
            self._scene_grace.start(1500)
        frame = _qt_host_frame(native, QApplication.screens())
        view.pause_motion()
        view.follow(QRect(frame['x'],frame['y'],frame['width'],frame['height']),self._scene_host)

    def _ui_frame(self, frame):
        return _qt_host_frame(frame, QApplication.screens()) if os.name == 'nt' else frame

    def _ui_move(self, x, y):
        if self._press_pos is not None or self._morph_anim.state() != QVariantAnimation.Stopped or self._menu_open or self.selector:
            return
        self.move(int(x), int(y))

    def _ui_close_selector(self):
        if self.selector:
            self.selector.close()

    def _ui_schedule(self, ms, callback):
        QTimer.singleShot(ms, callback)

    def _on_tick(self):
        g = self.geometry()
        watch = self.tick_update(f'{g.width()}x{g.height()}+{g.x()}+{g.y()}')
        if watch is None:
            return
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.refresh_capture()
        # A resident process still accepts open requests while no desktop host exists.
        idle = not self.visible and self.no_hosts_since is not None
        for timer, regular in ((self._poll_timer, 1000), (self._catalog_timer, 2000)):
            interval = 10000 if idle else regular
            if timer.interval() != interval:
                timer.setInterval(interval)
        self._turn_rank.poll(self.thread, watch)
        if not self.closed and not self._demo_mode:
            manual = self._watch_dialog and self._watch_dialog.task
            busy = bool(manual and not manual.manual)
            auto = self.auto_probe
            auto.check_identity()
            self._check_install_probe(watch, busy)
            recent = self.guard_poller.poll(auto)
            if recent and auto.login == self.account_boundary.signature:
                self.refresh_official([recent], subscription=True)
            previous = auto.running
            auto.tick(manual_busy=busy, rows=self.windows, thread=self.thread, watch=watch)
            if auto.running is not previous and auto.running and auto.running.reason == REVIEW:
                self._show_toast('ModelBank 复核 · 额外最多 6 次请求，消耗额度或 API 费用', seconds=5)
            if auto.guard_events is not None:
                events, auto.guard_events = auto.guard_events, None
                if auto.login == self.account_boundary.signature:
                    self.refresh_official(events)
                    auto.guard.observe(self.windows, time.time())
                    self.request_quota_refresh(manual=False)
                    self.draw()
            elif (auto.guard.enabled and time.monotonic() >= self.next_quota_scan
                  and (self.guard_poller.error or not self.guard_poller.last_read)):
                self.request_quota_refresh(manual=False)
            if recent:
                self.draw()
            if self.guard_dialog and self.guard_dialog.isVisible():
                self.guard_dialog.refresh()
            if self.skin == 'industrial' and getattr(sys, 'frozen', False):
                self._scene.sync_backdrop(self.log_pool)
            if self._scene and not self._activity_timer.isActive():
                self._scene.release_idle_layer()

    def arm_install_probe(self, settings):
        # 仅独立安装版在获得单实例锁后读取安装器写入的标记。
        settings.setFallbacksEnabled(False)
        reason = INSTALL_REASONS.get(settings.value('PendingProbe'))
        if reason and not self._demo_mode:
            self._install_settings = settings
            self.install_reason = reason
            self._check_install_probe({}, False)

    def _check_install_probe(self, watch, busy):
        settings = self._install_settings
        if settings is None:
            return
        auto = self.auto_probe
        if auto.identity_pending:
            return
        if not auto.login and not auto.path.exists():
            return
        enabled = auto.enabled
        effort = watch.get('probe_effort')
        if enabled and (busy or not self.thread or not watch.get('turn') or not effort or not auto.target(watch)):
            return
        # 先持久化消费标记，再排队。关闭、失败或重启都不会重复发出付费请求。
        reason = self.install_reason
        self._install_settings = None
        self.install_reason = ''
        settings.remove('PendingProbe')
        settings.sync()
        if settings.status() != settings.Status.NoError:
            self._show_toast('安装标记清除失败，未发起抽检。', seconds=5)
        elif enabled:
            auto.queue_install(reason, self.thread, watch['turn'], effort, watch.get('provider', ''), watch.get('probe_model', ''))

    def _quota_notice(self, message):
        self._show_toast(message, seconds=3)

    def _show_toast(self, text, seconds=1.6):
        self._toast_text = self.ui(text)
        self._toast_until = time.monotonic() + seconds
        if self.composer_strip and self._display_state == 'pill':
            return
        self._sync_pulse_timer(True)
        self.update()

    # --- View state & morphing ---
    def _target_display_state(self):
        if self.view_mode == 'expanded':
            return 'expanded'
        return 'expanded' if self.panel_open else 'pill'

    def _needs_context_mix(self):
        if not (self.visible and self.app_active and self._target_display_state() == 'expanded'):
            return False
        if self.display_options['limit']:
            # 模块数量受限时，按实际排版决定上下文是否有位置。
            return bool(self.tail and self._expanded_cache and self._expanded_cache[1].context.height)
        return 'context' not in self.display_options['full']

    def _corner_radius(self):
        if self._display_state == 'pill':
            return self.logical_height / 2.0
        return 16.0

    def _placement_frame(self):
        if self.host:
            return self.host
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry()
        return dict(x=area.x(), y=area.y(), width=area.width(), height=area.height(),
                    work=[area.left(), area.top(), area.right()+1, area.bottom()+1],
                    device_pixel_ratio=screen.devicePixelRatio())

    def _position_for_size(self, frame, width, height):
        if self.composer_strip:
            if self._display_state == 'pill':
                return self.composer_strip.x, self.composer_strip.y
            if not self.composer_clicked:
                return self.composer_strip.panel_position(width, height)
        # 点击展开与常驻使用同一个位置锚点；只有悬停预览贴在输入栏旁边。
        if (self.composer_clicked or self.view_mode not in ('auto', 'floating')) and self.placement.is_manual(frame):
            fallback = (width, height)  # Old fixed-view settings saved the visible top-left.
        else:
            pw, ph = hud_dimensions('pill', 0, False)
            scale = effective_scale(self.scale, pw, ph, frame)
            fallback = (round(pw*scale), round(ph*scale))
        return self.placement.anchored_position(frame, width, height, fallback)

    def hud_snapshot(self):
        snap = super().hud_snapshot()
        if not snap['quotas'] and not self._demo_mode:
            if not self.account_boundary.signature:
                snap['quota_empty_text'] = '等待确认 Codex 登录'
            elif self.auto_probe.identity_pending:
                snap['quota_empty_text'] = self.auto_probe.error or '正在核对账号，自动任务已暂停'
            elif self.auto_probe.guard.enabled:
                snap['quota_empty_text'] = '查询失败 · 等待重试' if self.guard_poller.error else '正在查询订阅额度…'
            elif self.last_quota_observation and self.last_quota_observation.latest:
                snap['quota_empty_text'] = '上次额度已过期，等待新记录'
            else:
                snap['quota_empty_text'] = '当前登录后暂无额度记录'
        if not self.ui.en:
            return snap
        for data, fields in ((snap, ['quota_caption', 'quota_empty_text']),
                             (snap['header'], ['status_label']), (snap['cost'], ['note']),
                             (snap['feedback'], ['action_label', 'message']),
                             (snap['pill_secondary'], ['text'])):
            for field in fields:
                if data.get(field):
                    data[field] = self.ui(data[field])
        for row in snap['quotas']:
            for field in ('label', 'remaining_text', 'reset_text'):
                row[field] = self.ui(row[field])
            if row['alert_level'] not in self.display_options['phrases']:
                row['pace_label'] = self.ui(row['pace_label'])
        speed, _, waiting = snap['composer']
        snap['composer'] = self.ui(speed), (snap['lowest_quota'] or {}).get('pace_label', ''), waiting
        return snap

    def _compute_logical_size(self, state, snap):
        if state == 'expanded':
            return DETAIL_WIDTH, self._expanded_parts(snap)[0].height
        width, height = hud_dimensions(state, len(snap['quotas']), snap['feedback']['visible'])
        if state == 'pill':
            # 精简后的胶囊收回空白，保留最右侧的更新和展开入口。
            hidden = self.display_options['mini']
            width -= sum(size for key, size in (('fingerprint', 58), ('speed', 72), ('pace', 54)) if key in hidden)
        return width, height

    def _expanded_parts(self, snap):
        # Share measurement with paintEvent until this snapshot is replaced.
        cached = self._expanded_cache
        if cached is None or cached[0] is not snap:
            detail = self._cost_detail(snap['cost'], DETAIL_WIDTH)
            layout = self._detail_layout(snap, DETAIL_WIDTH, detail)
            self._expanded_cache = cached = (snap, layout, detail)
        return cached[1], cached[2]

    def _cost_detail(self, cost, width):
        metrics = QFontMetricsF(self._font(10.5))
        def measure(text, space):
            box = QRectF(0, 0, space, 100000)
            anywhere = metrics.boundingRect(box, WRAPPED_TEXT, text)
            words = metrics.boundingRect(box, Qt.TextWordWrap, text)
            return math.ceil(max(anywhere.height(), words.height() if words.width() <= space else 0))
        return cost_detail_layout(cost, self.cost_scope, width-32, measure, self.round_browser, ui=self.ui)

    def _detail_layout(self, snap, width, breakdown=None, *, limit=None):
        def text_height(font, text, space, minimum):
            bounds = QFontMetricsF(font).boundingRect(QRectF(0, 0, max(1, space), 100000), WRAPPED_TEXT, text)
            return max(minimum, math.ceil(bounds.height()))

        cost = snap['cost']
        # 汇总栏固定列宽和行高，只有手动展开才为说明及明细分配空间。
        inline_cost = self.skin == 'ocean'
        if breakdown is None:
            breakdown = self._cost_detail(cost, width)
        timing = bool(snap['turn']['timing'])
        trend = bool(snap['turn']['sparkline'] or (not self.loading and snap['turn']['active'] and timing))
        context = bool(snap.get('context_window') or timing)
        note_height = text_height(self._font(9.5), cost['note'], width-34, 14) if breakdown.height and cost['note'] else 0
        # 切换时仅保留模块占位，绝不沿用旧会话的数值、曲线和交互区域。
        if (snap['header']['status_code'] == 'loading' and not snap['feedback']['visible']
                and not (timing or trend or context)):
            timing, trend, context = self._ready_sections
        elif not self.loading and not self.error:
            self._ready_sections = timing, trend, context
        return detail_layout(
            len(snap['quotas']), snap['feedback']['visible'], trend,
            inline_cost=inline_cost, cost_inset=(qt_scenes.cosmos.COST_INSET if self.skin=='cosmos'
                                                 else skin_ocean.COST_INSET if self.skin=='ocean' else 3 if self.skin in ('forest','industrial') else 0),
            quota_row_height=qt_scenes.cosmos.ROW_HEIGHT if self.skin=='cosmos' else QUOTA_ROW_HEIGHT,
            ant_height=15,
            amount_height=20,
            note_height=note_height,
            breakdown_height=breakdown.height,
            context_open=self.context_open and bool(snap.get('context_window')),
            context_rows=len(context_rows(snap)) if self.context_open else 0,
            has_context=context,
            speed_height=steam.SPEED_HEIGHT if self.skin=='industrial' else SPEED_HEIGHT,
            metrics_height=(steam.RULER_HEIGHT if self.skin=='industrial' else METRICS_HEIGHT) if timing else 0,
            hidden=self.display_options['full'],
            limit=self.display_options['limit'] if limit is None else limit,
        )

    def _target_geometry(self, state, snap):
        if self._display_state != state:
            self._hit_regions.clear()
        self._paint_snapshot = snap
        self._display_state = state
        self._expanded_cache = None
        frame = self._placement_frame()
        strip = self.composer_strip
        if strip and state == 'pill':
            lw, lh = strip.logical_width, strip.height
            self.render_scale = strip.scale
        else:
            lw, lh = self._compute_logical_size(state, snap)
            self.render_scale = effective_scale(self.scale, lw, lh, frame)
            if strip and not self.composer_clicked:
                self.render_scale = strip.panel_scale(self.render_scale, lw, lh)
        self.logical_width, self.logical_height = lw, lh
        if (state == 'expanded' and snap['mix_pending'] and snap['context_window']
                and self._needs_context_mix() and not self.tail.track_context):
            self.poll_logs_once()
        self.width, self.height = round(lw*self.render_scale), round(lh*self.render_scale)
        x, y = self._position_for_size(frame, self.width, self.height)
        return QRect(x, y, self.width, self.height)

    def _sync_size_immediate(self, snap=None):
        self._morph_anim.stop()
        target = self._target_geometry(self._target_display_state(), snap or self.hud_snapshot())
        if target != self.geometry():
            self.setGeometry(target)
            self._refresh_acrylic()

    def _morph_to_state(self, new_state, snap=None):
        cur = self.geometry()
        target = self._target_geometry(new_state, snap or self.hud_snapshot())
        self._morph_anim.stop()
        if target == cur:
            return
        if not self.isVisible() or self.composer_strip:
            self.setGeometry(target)
            if self.composer_strip and new_state == 'expanded' and self.skin == 'transparent':
                # 展开后按实际位置异步取色，首帧先用上次面板颜色。
                self._sample_panel_background(self._sampling_windows())
            self._refresh_acrylic()
            self.update()
            return
        self._refresh_acrylic(force_disable=True)
        self._morph_start_geom = cur
        self._morph_end_geom = target
        self._morph_anim.start()

    def _on_morph_step(self, t):
        if not self._morph_start_geom or not self._morph_end_geom:
            return
        a, b = self._morph_start_geom, self._morph_end_geom
        x = round(a.x() + (b.x() - a.x()) * t)
        y = round(a.y() + (b.y() - a.y()) * t)
        w = max(40, round(a.width() + (b.width() - a.width()) * t))
        h = max(24, round(a.height() + (b.height() - a.height()) * t))
        self.setGeometry(x, y, w, h)
        self.update()

    def _on_morph_finished(self):
        if self._morph_end_geom:
            self.setGeometry(self._morph_end_geom)
        self._refresh_acrylic()
        self.update()

    def set_hover_opens_panel(self, enabled):
        super().set_hover_opens_panel(enabled)
        if not enabled:
            self._expand_timer.stop()
            self._collapse_timer.stop()
            self._tooltip.hide()
            self._hover_tooltip = ''
            # 只收起悬停产生的预览，保留用户点击展开的面板。
            if self.view_mode in ('auto', 'floating') and self.panel_open and not self.composer_clicked:
                self.panel_open = False
                self._morph_to_state('pill')

    def _commit_hover_expand(self):
        if self._hover_target == 'update-notice':
            return
        if not self.hover_opens_panel or self._press_pos is not None or self._hold_pill or self._menu_open or self.selector:
            return
        if self.view_mode in ('auto', 'floating') and self.hover and not self.panel_open:
            self.panel_open = True
            self._morph_to_state('expanded')

    def _commit_hover_collapse(self):
        if not self.hover_opens_panel or self.composer_clicked:
            return
        if self.view_mode in ('auto', 'floating') and not self.hover and not self._menu_open and self.selector is None and self._press_pos is None:
            if self.panel_open:
                self.panel_open = False
                self._tooltip.hide()
                self._morph_to_state('pill')

    # --- Theme & transparent desktop sampling ---
    def _apply_skin_palette(self):
        self._paper_shell = None
        self._scene = (qt_scenes.cosmos.Scene() if self.skin == 'cosmos' else
                       skin_ocean.Scene() if self.skin == 'ocean' else
                       qt_scenes.forest.Scene() if self.skin == 'forest' else
                       steam.Scene() if self.skin == 'industrial' else None)
        self._expanded_cache = None
        self.transparent_body = self.skin == 'transparent'
        if self.skin != 'transparent':
            t = hud_theme(self.skin)
            self.themes = {name: dict(t) for name in ('header', 'speed', 'usage', 'quota')}
            self.sample_valid = False
            self.sample_count = 0
        else:
            self.themes = {name: palette(DEFAULT_BG) for name in ('header', 'speed', 'usage', 'quota')}
            self.color_sample_at = 0
        self._acrylic_key = None
        if self._watch_dialog:
            self._watch_dialog.apply_theme()
        if self.settings_dialog:
            self.settings_dialog.apply_theme()
        if self.display_dialog:
            self.display_dialog.apply_theme()
        if self.guard_dialog:
            self.guard_dialog.apply_theme()

    def _active_theme(self):
        base = hud_theme(self.skin)
        if self.skin == 'transparent':
            inline = self.composer_strip and self._display_state == 'pill'
            sampled = palette(self.composer_background) if inline else self.themes['header']
            dark_bg = sampled['fg'].lower() in ('#ffffff', '#dee0e0') or QColor(sampled['bg']).lightness() < 128
            base.update(
                dark=dark_bg,
                bg=sampled['bg'],
                surface=sampled['bg'],
                surface_alpha=172 if self.hover else 118,
                tile=mix(sampled['fg'], sampled['bg'], 0.12),
                tile_alpha=155,
                fg=sampled['fg'],
                muted=sampled['muted'],
                faint=sampled['faint'],
                dim=sampled['dim'],
                border=sampled['fg'],
                border_alpha=46,
            )
            # 状态色沿用同明暗的固定主题，透明底只改变底色和文字。
            semantic = hud_theme('obsidian' if dark_bg else 'frosted')
            base.update({key: semantic[key] for key in ('accent', 'live', 'ok', 'warn', 'danger', 'green', 'series2', 'series3', 'track')})
        # 反色面板只取周围底色，不叠印底下的文字。Windows 接受亚克力请求
        # 也不保证实际模糊，卡片仍需遮住高对比文本。胶囊保留原有透明度。
        if self._display_state != 'pill':
            base['surface_alpha'] = 252 if base['acrylic'] and self._acrylic_active else 255
        return base

    def _transparent_scene(self):
        # 透明由实际显示的全局背景决定，输入栏始终使用原来的反色逻辑。
        return (self.display_options.get('scene_transparent', True)
                and not (self.composer_strip and self._display_state == 'pill')
                and self.global_view is not None
                and self._scene_ready() and self.global_view.isVisible())

    def _frame_theme(self):
        if not self._transparent_scene():
            return self._active_theme()
        # 只替换画在透明层上的配色。保留皮肤的图标、字体、仪表与动画，
        # 不改变设置窗口、菜单或用户保存的颜色。
        theme = hud_theme(self.skin)
        colors = hud_theme(self.global_theme)
        for key in ('dark','bg','surface','tile','fg','muted','faint','accent','live','ok',
                    'warn','danger','border','hover_bg','green','quota_text','quota_bar'):
            theme[key] = colors[key]
        theme.pop('quota', None)
        theme['scene_transparent'] = True
        return theme

    def _set_hover(self, inside, force=False):
        if self._press_pos is not None or self._menu_open or self.selector or (inside == self.hover and not force):
            return
        self.hover = inside
        self._expand_timer.stop()
        self._collapse_timer.stop()
        if inside:
            if self.hover_opens_panel and self.view_mode in ('auto', 'floating') and not self.panel_open and not self._hold_pill:
                self._expand_timer.start(135)
        else:
            self._hold_pill = False
            self._hover_target = None
            self._tooltip.hide()
            if self.hover_opens_panel and self.view_mode in ('auto', 'floating') and self.panel_open:
                self._collapse_timer.start(360)
        self.update()

    def _pointer_inside(self):
        point = QCursor.pos()
        return self.geometry().contains(point) or bool(
            self.composer_strip and self.panel_open and self.composer_strip.contains_anchor(point.x(), point.y()))

    def _hover_after_input(self):
        self._set_hover(self.visible and self.app_active and self._pointer_inside(), force=True)

    def _update_appearance(self):
        if self.closed:
            return
        if self.visible and self.app_active:
            if not self._demo_mode and self._small_overlay_covered(self.host):
                self.drag_end()
                self.app_active = False
                self._ui_hide()
                return
            if self.global_view:
                transparent = self._transparent_scene()
                self._sync_global_view(periodic=True)
                if transparent != self._transparent_scene():
                    self._refresh_acrylic()
                    self.update()
            if self.composer_strip and self._display_state == 'pill':
                self.update_composer_dots(self._paint_snapshot['composer'][2])
            allowed = self._sampling_windows()
            inside = self._pointer_inside()
            fg_ok = self._demo_mode or (not self.host) or (self.desktop_colors.foreground() in allowed)
            self._set_hover(inside and fg_ok)
            # 圆点消失时不要把静止指针交给临时移到下方的其他模块。
            if self._hover_target == 'context-compaction' and self._compaction_rect is None:
                self._hover_target = None
                self._tooltip.hide()
                self.unsetCursor()
            context_hover = (self._hover_target or '').startswith('context-')
            restore_dot = self._hover_target is None and self._compaction_rect is not None
            if (inside and fg_ok and self._press_pos is None and not self._menu_open
                    and (context_hover or restore_dot)):
                pos = self._logical_pos(self.mapFromGlobal(QCursor.pos()))
                if context_hover or self._compaction_rect.contains(pos):
                    self._update_pointer_target(pos)
            inline = self.composer_strip and self._display_state == 'pill'
            if (self.skin == 'transparent' and not inline and not self._transparent_scene()
                    and time.monotonic() - self.color_sample_at >= 1.0):
                self._sample_panel_background(allowed)
        else:
            if self.global_view:
                self._park_scene()
            self._set_hover(False)

    def _sampling_windows(self):
        allowed = {int(self.host['hwnd'])} if self.host else set()
        if self.native_handle:
            allowed.add(self.native_handle)
        return allowed

    def _sample_panel_background(self, allowed):
        refresh = self.color_sample_at == 0
        self.color_sample_at = time.monotonic()
        g = self.geometry()
        origin = self.screen().geometry().topLeft()
        ratio = self.devicePixelRatioF()
        points = sample_points(g.x()-7, g.y(), g.width()+14, 4, max(12, g.height()-4))
        native_points = [(origin.x() + round((x-origin.x())*ratio),
                          origin.y() + round((y-origin.y())*ratio)) for x, y in points]
        self._request_tint('panel', {'all':native_points}, allowed, self.host or {}, refresh=refresh)

    # --- Preference actions ---
    def _reset_scene_check(self):
        self._scene_grace.stop()
        self._pending_style = None
        self._clear_waiting_view()
        if self.restart_dialog:
            self.restart_dialog.close()
            self.restart_dialog.deleteLater()
            self.restart_dialog = None
        self._theme_check_at = 0
        if self._surface_task is not None:
            self._surface_task.cancel()
            self._surface_task = None
        self._scene_color = self._scene_style = None
        if self.palette_dialog:
            self.palette_dialog.close()
            self.palette_dialog.deleteLater()
            self.palette_dialog = None

    def _check_scene_background(self, native):
        # 仅在宿主可见时后台采样，切窗丢弃旧结果，不在界面线程等待桌面取色。
        hwnd = self.host['hwnd']
        self._scene_pid = self.host.get('pid')
        self.scene_restart.follow(self.host.get('pid'))
        now = time.monotonic()
        size = native.get('width'),native.get('height')
        sky = self.global_view if self.global_theme == 'cosmos' else None
        resized = self.global_view.sample_size not in (None,size)
        self.global_view.sample_size = size
        # 只检查文件时间，不反复读屏。配置改变时等窗口重绘后复核一次。
        changed = False
        if now >= self._scene_config_at:
            self._scene_config_at = now + 8
            try:
                stamp = (self.meter.home/'config.toml').stat().st_mtime_ns
            except OSError:
                stamp = 0
            changed = self._scene_config_stamp not in (None,stamp)
            self._scene_config_stamp = stamp
        if self._scene_host != hwnd or resized or changed:
            self._pending_style = None
            if sky and (self._scene_host != hwnd or resized):
                sky.balance = None
            if self._surface_task is not None:
                self._surface_task.cancel()
            self._surface_task = None
            self._theme_check_at = now + .4 if resized or changed else 0
        if self._scene_host != hwnd:
            self._scene_host = hwnd
            self._scene_color = self._scene_style = None
        if self._surface_task is not None:
            if not self._surface_task.done():
                return
            sample = self._surface_task.result()
            self._surface_task = None
            has_balance = sky and isinstance(sample,tuple)
            if has_balance:
                sample,balance = sample
            color = sample.get('正文') if isinstance(sample,dict) else sample
            if color:
                # 正文偶尔会采到代码块或弹层。已显示的场景换色前复核一次，
                # 首次识别、手动切换及重启验证仍直接使用当前样本。
                style = surface_style(color, self._scene_style)
                if (self._scene_ready() and not self.scene_restart.checking
                        and style != self._scene_style and style != self._pending_style):
                    self._pending_style = style
                    self._theme_check_at = now + .6
                    return
                self._pending_style = None
                if has_balance and all(sample.values()):
                    sky.set_balance(balance)
                self._scene_color = color
                self._scene_style = style
                if self._scene_matched():
                    self.scene_restart.pending_pid = None
                if self.scene_restart.checking:
                    if isinstance(sample,dict):
                        self.scene_restart.observe(sample)
                    return
                if self._scene_ready() and (not isinstance(sample,dict) or all(sample.values())):
                    # 边界需要补偿时低频检查侧栏宽度。已正常显示的两套主题停止定时取色。
                    recheck = (sky and sky.balance) or not self._scene_matched()
                    self._theme_check_at = now + 60 if recheck else float('inf')
                if self.palette_dialog and self.palette_dialog.isVisible():
                    self.palette_dialog.update_background(color)
        if now >= self._theme_check_at:
            self._theme_check_at = now + (1.5 if self.scene_restart.checking else 8 if self._scene_ready() else 2)
            if self._waiting_view and not self.scene_restart.checking:
                # 等客户端加载新底色期间只检测明暗，避免用旧场景做边缘校色。
                self._theme_check_at = now + 8
                self._surface_task = self.log_pool.submit(sample_surface, self.desktop_colors, hwnd, native)
            elif sky and all(size) and min(size) >= 100:
                layer = sky.chart if sky.isVisible() else None
                self._surface_task = sky.sampler.submit(qt_scenes.sky.sample_sky, self.desktop_colors,
                                                        hwnd, native, layer, sky.balance)
            elif not sky:
                layer = self.global_view.water if self.global_view.isVisible() else None
                if self.scene_restart.checking:
                    self._surface_task = self.log_pool.submit(sample_regions, self.desktop_colors, hwnd,
                                                              native, layer, native_body=True)
                else:
                    self._surface_task = self.log_pool.submit(sample_surface, self.desktop_colors, hwnd, native, layer)
            else:
                self._surface_task = self.log_pool.submit(sample_surface, self.desktop_colors, hwnd, native)

    def _scene_ready(self):
        if self.global_theme == 'cosmos':
            return self._scene_style in ('black','gray')
        return self.global_theme == 'ocean' and self._scene_style == 'light'

    def _scene_matched(self):
        return self._scene_ready() and surface_matches(self.global_theme, self._scene_color)

    def _scene_status(self):
        job = self.scene_restart
        if job.process:
            return '正在等待 Codex 退出。'
        if job.problem:
            return '配色需检查'
        if job.checking:
            return '正在验证重启后的配色。'
        if job.pending_pid and job.pending_pid == (self.host or {}).get('pid'):
            return '重启 Codex 后生效'
        if not self.global_view:
            return ''
        if not self._scene_color:
            return '正在检测底色'
        if self._scene_matched():
            return '已匹配'
        if job.managed:
            return '重启 Codex 后生效'
        if self._scene_ready():
            return '已显示，配色有差异'
        return '等待深色背景' if self.global_theme == 'cosmos' else '等待浅色背景'

    def _sync_global_view(self, *, periodic=False):
        self._scene_grace.stop()
        native = client_frame(self.host) if self.visible and self.app_active else None
        if not native or not self._claim_scene():
            self.global_view.suspend()
            self._clear_waiting_view()
            return
        self._check_scene_background(native)
        view = self.global_view
        scene = self.global_theme
        if not self._scene_ready():
            self.global_view.suspend()
            # 原生窗口在重启前仍沿用上一套底色。保留与之匹配的场景，不叠两层。
            if (not self.scene_restart.managed or
                    self._scene_style not in ('black','gray','light')):
                self._clear_waiting_view()
                return
            scene = 'ocean' if self._scene_style == 'light' else 'cosmos'
            if self._waiting_view is None:
                self._waiting_view = OceanFrame() if scene == 'ocean' else qt_scenes.sky.SkyFrame()
            view = self._waiting_view
        elif self._waiting_view:
            self._clear_waiting_view()
            self._theme_check_at = 0
        if periodic and not view.needs_sync(self.host['hwnd'],native):
            return
        frame = _qt_host_frame(native, QApplication.screens())
        area = QRect(frame['x'], frame['y'], frame['width'], frame['height'])
        options = self.display_options
        view.quality = options.get('scene_quality','balanced')
        motion = options.get('global_motion', True)
        if scene == 'ocean':
            view.sync(area, self.host['hwnd'], motion)
            return
        view.sync(area, self.host['hwnd'], motion,
                             options.get('sky_location', qt_scenes.sky.BEIJING),
                             options.get('sky_labels', False), self.ui.en, self._scene_style,
                             lines=options.get('sky_lines', True))

    def _clear_waiting_view(self):
        if self._waiting_view is not None:
            self._waiting_view.dispose()
            self._waiting_view = None

    def _claim_scene(self):
        # 测试安装不参与真实桌面。独立安装和源码运行共用同一把绘制锁。
        if release.TEST:
            return False
        if self._scene_services and self._scene_mutex is None:
            self._scene_mutex = create_mutex('Astra-Codex-Global-Scene')
            return bool(self._scene_mutex)
        return True

    def _release_scene(self):
        if self._scene_mutex:
            windows_dll('kernel32').CloseHandle(self._scene_mutex)
            self._scene_mutex = None

    def resume_scene_palette(self):
        # 只续用主动选过的配色。默认主题和旧版单纯的显示偏好不触发写入。
        if release.TEST or self._demo_mode:
            return
        backup = self.meter.data / BACKUP
        try:
            saved = json.loads(backup.read_bytes()) if backup.is_file() else {}
            pending = '_astra' in saved
            # 星空不是默认值，旧版的海洋则需有用户主动应用过的浅色备份。
            enabled = self.global_view and (self.display_options.get('manage_scene_palette')
                                            or self.global_theme == 'cosmos'
                                            or (not pending and 'appearanceLightChromeTheme' in saved))
            if not (pending or enabled or (self.global_view and saved)) or not self._claim_scene():
                return
            if pending:
                self.scene_restart.apply(None)
            if enabled:
                self.scene_restart.apply(self.global_theme)
                if not self.display_options.get('manage_scene_palette'):
                    self.display_options['manage_scene_palette'] = True
                    self.save_preferences()
            elif saved and not pending:
                # 兼容旧客户端留下的备份。升级不改底色，关闭时仍可自动恢复。
                self.scene_restart.managed = True
            else:
                self._release_scene()
        except (OSError, ValueError, TypeError):
            self.scene_restart.problem = '未能同步 Codex 配色，原备份已保留。'

    def release_scene_palette(self):
        try:
            self.scene_restart.restore()
        except (OSError, ValueError):
            self.scene_restart.problem = '未能同步 Codex 配色，原备份已保留。'
        finally:
            self._release_scene()

    def _create_global_view(self):
        if release.TEST:
            return None
        if self.global_theme == 'ocean':
            return OceanFrame()
        if self.global_theme == 'cosmos':
            return qt_scenes.sky.SkyFrame()
        return None

    def set_global_view(self, scene, *, interactive=False, restore_backup=False):
        if self.closed or self._demo_mode or release.TEST or os.name != 'nt' or scene not in GLOBAL_THEMES:
            return
        if self.scene_restart.process:
            return
        if scene == self.global_theme and not interactive:
            return
        if interactive or (scene == 'off' and self.scene_restart.managed):
            if not self._claim_scene():
                self.scene_restart.problem = '另一实例正在使用全局主题。'
                return
            try:
                if scene == 'off':
                    if restore_backup:
                        self.scene_restart.apply(None)
                    else:
                        self.scene_restart.restore()
                    self.display_options.pop('manage_scene_palette', None)
                else:
                    self.scene_restart.apply(scene)
                    self.display_options['manage_scene_palette'] = True
            except (OSError, ValueError):
                self.scene_restart.problem = '未能同步 Codex 配色，原备份已保留。'
                if self.global_theme == 'off':
                    self._release_scene()
                return
        # 全局场景和浮窗各自保留选择，切换其中一个不重建另一个。
        self.scene_restart.checking = False
        self.scene_restart.problem = ''
        self._reset_scene_check()
        if scene != self.global_theme:
            if self.global_view:
                self.global_view.dispose()
            self.global_theme = scene
            self.global_view = self._create_global_view()
        if not self.save_preferences():
            self.scene_restart.problem = '本次选择已应用，但未能保存。'
        if self.global_view:
            self._sync_global_view()
        else:
            self._release_scene()
        self._refresh_acrylic()
        self.update()
        return True

    def apply_skin(self):
        if self._scene:
            # 动画回调会引用旧场景，先断开引用再释放该主题的贴图。
            self._scene.jobs.clear()
            for texture in self._scene.textures:
                texture.cache_clear()
        self._apply_skin_palette()
        self._refresh_acrylic()
        self._show_toast(f'主题：{SKINS[self.skin]}')

    def _ui_view_changed(self):
        # 切回胶囊时鼠标还在原面板内，须等它移出后才能再次悬停展开。
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self.panel_open = False
        self._hold_pill = self.minimal and self.hover_opens_panel
        if self.minimal:
            # 手动收起直接切到输入栏或胶囊，不让过渡动画阻塞下一帧归位。
            self._sync_size_immediate()
            self.update()
        else:
            self._morph_to_state(self._target_display_state())
        self._show_toast(f'视图：{VIEW_MODES[self.view_mode].split("（")[0]}')

    def _ui_scale_changed(self):
        self._sync_size_immediate()
        self._refresh_acrylic()
        self._show_toast(f'缩放：{self.scale:.0%}')

    def _ui_pin_changed(self):
        if self.display_dialog:
            self.display_dialog.pin_toggle.setChecked(self.pin)
        self._show_toast('位置已锁定' if self.pin else '位置已解锁（可拖动）')

    def _sync_pulse_timer(self, active):
        if active:
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            if self._pulse_timer.isActive():
                self._pulse_timer.stop()

    def _pulse_rect(self):
        scale = self.render_scale
        return QRectF(9*scale, 8*scale, 20*scale, 24*scale).toAlignedRect()

    def _pulse_region(self):
        region = QRegion(self._pulse_rect())
        if self._margin_motion:
            scale = self.render_scale
            height = QWidget.height(self) - 54*scale
            if height > 0:
                for left in (5*scale, QWidget.width(self)-15*scale):
                    region |= QRegion(QRectF(left,36*scale,10*scale,height).toAlignedRect())
        return region

    def _on_pulse_tick(self):
        self._pulse_phase = (self._pulse_phase + 0.14) % (math.tau)
        if self._toast_text and time.monotonic() >= self._toast_until:
            self._toast_text = ''
            snap = self._paint_snapshot
            if self._scene or not (self.visible and self.app_active and (snap['header']['pulse'] or self._margin_motion)):
                self._sync_pulse_timer(False)
            self.update()
        elif not self._scene:
            self.update(self._pulse_region())

    def _on_activity_tick(self):
        scene = self._scene
        if scene and not (self.composer_strip and self._display_state == 'pill'):
            if not (self.visible and self.app_active and scene.running()):
                self._activity_timer.stop()
                return
            scene.advance()
            if self.skin=='industrial' and scene.last>=scene.fast_until and self._activity_timer.interval()==16:
                self._activity_timer.setInterval(66)
            self.update(scene.region)
            return
        turn = self._paint_snapshot['turn']
        if not (self.visible and self.app_active and self._activity_box and (self._spinning_rate(self._paint_snapshot) or turn.get('tool_active') or turn.get('first_wait') or turn.get('output_state'))):
            self._activity_timer.stop()
            return
        b, s = self._activity_box, self.render_scale
        self.update(QRectF(b.x()*s,b.y()*s,b.width()*s,b.height()*s).toAlignedRect())

    def _ui_composer_dots(self):
        strip = self.composer_strip
        if self.visible and strip and self._display_state == 'pill':
            scale = self.render_scale
            self.update(QRectF((strip.dots_x-1)*scale, 0, (strip.dots_width+2)*scale,
                               strip.height*scale).toAlignedRect())

    def _ui_draw(self):
        if self.visible and self.app_active:
            self.draw(passive=True)

    def draw(self, *, passive=False):
        if self.resize_state and 'steps' in self.resize_state:
            return
        snap = self.hud_snapshot()
        target = self._target_display_state()
        # 仅对后台重复到达的相同画面去重。交互、主题和动画保持即时刷新。
        if (target == 'expanded' and not snap['header']['pulse'] and not self._toast_text
                and self._press_pos is None and not self._menu_open and self.selector is None
                and self._morph_anim.state() == QVariantAnimation.Stopped):
            host = self.host or {}
            quota_key = tuple((q['label'], q['remaining_text'], q['reset_text'], q['clock_text'],
                               q['pace_label'], q['alert_level'], q['observed_at'],
                               round(q['time_left_percent'], 1) if q['time_left_percent'] is not None else None)
                              for q in snap['quotas'])
            latest = self._latest_probe(snap['watch'])
            key = (self.thread, snap['header'], snap['turn'], snap['session'], snap['watch'], snap['cost'],
                   snap['context_window'], snap['context_mix'], snap['mix_pending'], snap['compactions'],
                   snap['feedback'], snap['quota_caption'], snap['quota_empty_text'], quota_key, latest, self.auto_probe.running,
                   self.auto_probe.guard.enabled, self.auto_probe.guard.error, self.auto_probe.guard_batch,
                   self.update_available, self.composer_strip, host.get('width'), host.get('height'), host.get('work'))
            # The regular UI heartbeat wakes a due meteor without animating between flights.
            if (passive and key == self._idle_frame and self._display_state == target
                    and not (self._hover_target or '').startswith('clock-')
                    and not (self.skin == 'cosmos' and isinstance(self._scene, qt_scenes.cosmos.Scene) and self._scene.meteor_due(time.monotonic()))):
                return
            self._idle_frame = key
        else:
            self._idle_frame = None
        self._paint_snapshot = snap
        if not self._scene and not (snap['turn'].get('tool_active') or snap['turn'].get('first_wait') or snap['turn'].get('output_state')):
            self._activity_timer.stop()
        if self._morph_anim.state() == QVariantAnimation.Stopped and self._press_pos is None and not self._menu_open and self.selector is None:
            if target != self._display_state:
                self._morph_to_state(target, snap)
            else:
                self._sync_size_immediate(snap)
        state_key = (self.thread, self.loading)
        if state_key != self.last_render:
            self.history.append(dict(at=time.time(), thread_id=self.thread, loading=self.loading, visible=self.visible))
            self.history = self.history[-30:]
            self.last_render = state_key
        self._margin_motion = bool(not self._scene and self.skin != 'transparent'
                                   and target != 'pill' and snap['turn']['active']
                                   and self.display_options.get('margin_motion', True) and motion_allowed())
        inline = self.composer_strip and self._display_state == 'pill'
        if inline:
            self._sync_pulse_timer(False)
            self._activity_timer.stop()
            if self._scene and self._scene.layer is not None and not self._scene.layer.paintingActive():
                self._scene.layer = None
            speed, pace, waiting = snap['composer']
            self.update_composer_dots(waiting)
            badge = self._small_probe_badge()
            key = (self.composer_strip.logical_width, self.render_scale, self.composer_background, self.skin,
                   self.update_available and self.update_available['version'],
                   tuple(self.display_options['mini']), badge, bool((badge or self.update_available) and waiting),
                   speed, pace, snap['turn'].get('output_state'), snap['turn'].get('tool_active'), snap['turn'].get('first_wait'),
                   snap['turn'].get('dragon'), snap['turn'].get('basis'),
                   pace_ink(self.composer_background, snap['lowest_quota'], self._active_theme()) if pace else None)
            if key == self._strip_paint_key:
                return
            self._strip_paint_key = key
            self.update()
            return
        self._strip_paint_key = None
        self.update_composer_dots(False)
        toast_alive = bool(self._toast_text and time.monotonic() < self._toast_until)
        self._sync_pulse_timer(bool(self.visible and self.app_active and ((not self._scene and snap['header']['pulse']) or self._margin_motion or toast_alive)))
        self.update()

    # --- Mouse interaction ---
    def _logical_pos(self, pos: QPointF) -> QPointF:
        s = self.render_scale
        return QPointF(pos.x() / s, pos.y() / s)

    def _hit_test(self, lpos: QPointF):
        for rect, action, tip in reversed(self._hit_regions):
            if rect.contains(lpos):
                return action, tip, rect
        return None, '', None

    def _height_steps(self):
        # 以当前内容实测每一档，多周期额度、费用明细和展开的上下文都算作完整模块。
        snap = self._paint_snapshot
        detail = self._expanded_parts(snap)[1]
        steps = {}
        for limit in range(1, len(DISPLAY_GROUPS['full']) + 1):
            height = self._detail_layout(snap, DETAIL_WIDTH, detail, limit=limit).height
            steps.setdefault(height, limit)
        steps[max(steps)] = 0  # 拉满后自动接纳后续出现的曲线等新数据。
        return steps

    def _on_height_step(self, value):
        if self._height_start_geom is None or self._height_end_geom is None:
            return
        t = float(value)
        s, e = self._height_start_geom, self._height_end_geom
        geom = QRect(
            round(s.x() + (e.x() - s.x()) * t),
            round(s.y() + (e.y() - s.y()) * t),
            round(s.width() + (e.width() - s.width()) * t),
            round(s.height() + (e.height() - s.height()) * t),
        )
        self.setGeometry(geom)
        self.update()

    def _on_height_finished(self):
        if self._height_end_geom is not None:
            self.setGeometry(self._height_end_geom)
            self._height_start_geom = self._height_end_geom = None
            self.update()

    def _finish_height_anim(self):
        if self._height_anim.state() != QVariantAnimation.Stopped:
            self._height_anim.stop()
            self._on_height_finished()

    def _sync_resize_hover_timer(self):
        active = bool(
            self.visible and self.app_active and not self.pin
            and ((self._hover_target or '').startswith('resize-') or self.resize_state is not None)
            and motion_allowed()
        )
        if active:
            if not self._resize_anim_timer.isActive():
                self._resize_anim_timer.start()
        else:
            if self._resize_anim_timer.isActive():
                self._resize_anim_timer.stop()
            self._resize_hover_phase = 0.0

    def _on_resize_hover_tick(self):
        if not (self.visible and self.app_active and not self.pin
                and ((self._hover_target or '').startswith('resize-') or self.resize_state is not None)):
            self._resize_anim_timer.stop()
            self._resize_hover_phase = 0.0
            return
        self._resize_hover_phase = (self._resize_hover_phase + 0.22) % math.tau
        self.update()

    def _cursor_for_action(self, action):
        if action in ('resize-top', 'resize-bottom'):
            return Qt.SizeVerCursor
        if action in ('resize-w', 'resize-e'):
            return Qt.SizeHorCursor
        if action in ('resize-nw', 'resize-se'):
            return Qt.SizeFDiagCursor
        if action in ('resize-ne', 'resize-sw'):
            return Qt.SizeBDiagCursor
        if action and action.startswith('trend-'):
            return Qt.CrossCursor
        if action and action != 'drag-title':
            return Qt.PointingHandCursor
        if not self.pin:
            return Qt.OpenHandCursor
        return Qt.ArrowCursor

    def _resize_height(self, state, gp):
        top = state['corner'] == 'top'
        dy = gp.y() - state['pointer'][1]
        desired = state['size'][1] + (-dy if top else dy)
        steps, scale = state['steps'], state['scale']
        logical = min(steps, key=lambda h: abs(h * scale - desired))
        if logical == self.logical_height:
            return
        limit = steps[logical]
        self.display_options['limit'] = limit
        self._expanded_cache = None
        self.logical_height = logical
        self.height = round(logical * scale)
        x, y = state['origin']
        if top:
            y += state['size'][1] - self.height
        x, y = OverlayPlacement().move(self._placement_frame(), x, y, self.width, self.height)
        target_geom = QRect(x, y, self.width, self.height)
        state['position'] = (x, y)
        total = len(DISPLAY_GROUPS['full'])
        if limit == 0 or limit >= total:
            self._toast_text = self.ui('已显示全部模块')
        else:
            self._toast_text = self.ui(f'显示 {limit}/{total} 模块')
        self._toast_until = time.monotonic() + 1.1
        if not release.TEST and motion_allowed():
            self._height_anim.stop()
            self._height_start_geom = QRect(self.geometry())
            self._height_end_geom = target_geom
            self._height_anim.start()
        else:
            self._height_anim.stop()
            self._height_start_geom = self._height_end_geom = None
            self.setGeometry(target_geom)
        self.update()

    def _move_pointer(self, gp):
        if not self._passed_drag_threshold:
            if (gp - self._press_pos).manhattanLength() < QApplication.startDragDistance():
                return
            self._passed_drag_threshold = True
            draggable = self._pressed_action not in ('theme', 'settings', 'collapse', 'version', 'update-notice')
            if not self.pin and self.composer_strip and draggable:
                if self._display_state == 'pill':
                    self.view_mode = 'floating'
                    self.refresh_composer_strip()
                    self._target_geometry('pill', self.hud_snapshot())
                else:
                    # 移动详情只改变常驻位置，不把收起目标改成独立胶囊。
                    self.composer_clicked = True
            if self.resize_state:
                self._morph_anim.stop()
            elif not self.pin and draggable:
                shown = self.geometry()
                grab = self._press_pos - shown.topLeft()
                self._morph_anim.stop()
                if self.view_mode in ('auto', 'floating') and self.hover_opens_panel and not self.composer_clicked:
                    self.panel_open = False
                    self._hold_pill = True
                    self._target_geometry('pill', self.hud_snapshot())
                # Preserve the point held by the mouse as the card becomes a pill.
                self.drag_offset = (
                    round(grab.x() * (self.width-1) / max(1, shown.width()-1)),
                    round(grab.y() * (self.height-1) / max(1, shown.height()-1)),
                )
                self.setCursor(Qt.ClosedHandCursor)
        if self.resize_state:
            state = self.resize_state
            if 'steps' in state:
                self._resize_height(state, gp)
                return
            bw, bh = state['base']
            self.scale = compute_drag_resize(state, gp.x(), gp.y())
            self.render_scale = effective_scale(self.scale, bw, bh, self.host)
            nw, nh = round(bw * self.render_scale), round(bh * self.render_scale)
            self.width, self.height = nw, nh
            ox, oy = state['origin']
            corner = state['corner']
            if corner in ('nw', 'sw', 'w'):
                ox += state['size'][0] - nw
            if corner in ('nw', 'ne'):
                oy += state['size'][1] - nh
            if self.host:
                ox, oy = OverlayPlacement().move(self.host, ox, oy, nw, nh)
            self.setGeometry(ox, oy, nw, nh)
            state['position'] = (ox, oy)
            self._toast_text = self.ui(f'缩放 {self.scale:.0%}')
            self._toast_until = time.monotonic() + 1.0
            self.update()
            return
        if self.drag_offset is not None:
            self.manual = True
            x, y = gp.x() - self.drag_offset[0], gp.y() - self.drag_offset[1]
            x, y = self.placement.move(self._placement_frame(), x, y, self.width, self.height)
            self.setGeometry(x, y, self.width, self.height)
            self._refresh_acrylic()
            self.update()

    def mouseMoveEvent(self, event):
        if self._press_pos is not None:
            if event.buttons() & Qt.LeftButton:
                self._move_pointer(event.globalPosition().toPoint())
            else:
                self.drag_end()
            return

        self._update_pointer_target(self._logical_pos(event.position()))

    def _update_pointer_target(self, lpos):
        action, tip, rect = self._hit_test(lpos)
        # 在已打开的面板上，分类读数与边角缩放提示独立于悬停展开设置。
        if not self.hover_opens_panel and not (action or '').startswith(('context-bar-', 'context-part-', 'context-share', 'resize-')):
            tip = ''
        cursor = self._cursor_for_action(action)
        if self.cursor().shape() != cursor:
            self.setCursor(cursor)
        if action != self._hover_target or tip != self._hover_tooltip:
            self._hover_target = action
            self._hover_tooltip = tip
            self._sync_resize_hover_timer()
            if tip and rect is not None:
                center = QPoint(
                    round(rect.center().x() * self.render_scale),
                    round(rect.top() * self.render_scale),
                )
                if action.startswith('context-bar-'):
                    # 各段复用卡片上方的固定位置，不遮住色条和窗口总量。
                    center = QPoint(self.geometry().width()//2, round((rect.top()-23)*self.render_scale))
                self._tooltip.show_tip(self.ui(tip), self.mapToGlobal(center), self._active_theme())
            else:
                self._tooltip.hide()
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.drag_end()
            self._show_context_menu(event.globalPosition().toPoint())
            return
        if event.button() != Qt.LeftButton:
            return
        self._tooltip.hide()
        self._expand_timer.stop()
        self._collapse_timer.stop()
        if self._morph_anim.state() == QVariantAnimation.Running:
            self._morph_anim.pause()
        lpos = self._logical_pos(event.position())
        action, _, _ = self._hit_test(lpos)
        self._press_pos = event.globalPosition().toPoint()
        self._pressed_action = action
        self._passed_drag_threshold = False
        if action and action.startswith('resize-'):
            corner = action.removeprefix('resize-')
            gp = self._press_pos
            shown = self.geometry()
            self.resize_state = dict(
                corner=corner,
                pointer=(gp.x(), gp.y()),
                scale=self.render_scale,
                origin=(shown.x(), shown.y()),
                size=(shown.width(), shown.height()),
                base=(self.logical_width, self.logical_height),
            )
            self._finish_height_anim()
            self._refresh_acrylic(force_disable=True)
            if corner in ('top', 'bottom'):
                self.resize_state['steps'] = self._height_steps()
            self.setCursor(self._cursor_for_action(action))
            self._sync_resize_hover_timer()

    def mouseDoubleClickEvent(self, event):
        action, _, _ = self._hit_test(self._logical_pos(event.position()))
        if event.button() == Qt.LeftButton and action in ('resize-top', 'resize-bottom'):
            before_geom = QRect(self.geometry())
            self.display_options['limit'] = 0
            self._expanded_cache = None
            if self.display_dialog:
                self.display_dialog.sync()
            self.save_preferences()
            self._toast_text = self.ui('已显示全部模块')
            self._toast_until = time.monotonic() + 1.1
            self.draw()
            if not release.TEST and motion_allowed():
                target_geom = QRect(self.geometry())
                if target_geom != before_geom:
                    self._height_anim.stop()
                    self._height_start_geom = before_geom
                    self._height_end_geom = target_geom
                    self.setGeometry(before_geom)
                    self._height_anim.start()
            event.accept()
            return
        if event.button() == Qt.LeftButton and action and action.startswith('cost-') and action != 'cost-note':
            self.mousePressEvent(event)
            return
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self._press_pos is None:
            return
        self._move_pointer(event.globalPosition().toPoint())
        action = self._pressed_action
        released, _, _ = self._hit_test(self._logical_pos(event.position()))
        click = not self._passed_drag_threshold and self.resize_state is None and released == action
        on_pill = self._display_state == 'pill'
        self.drag_end()
        if click:
            if action:
                self._trigger_action(action)
            elif on_pill:
                self._trigger_action('expand-pill')
        if not self.closed:
            self._hover_after_input()
            # 缩放或拖动结束后按最新热区和实际坐标同步指针，避免滞后或卡在默认箭头。
            pos = self.mapFromGlobal(event.globalPosition())
            if self.rect().contains(pos.toPoint()):
                self._update_pointer_target(self._logical_pos(pos))

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                step = 0.1 if delta > 0 else -0.1
                self.set_scale(round(self.scale + step, 2))
                event.accept()
                return
        super().wheelEvent(event)

    def enterEvent(self, event):
        if self.visible and self.app_active:
            self._set_hover(True)
            if self._press_pos is None and not self._menu_open and not self.selector:
                self._update_pointer_target(self._logical_pos(event.position()))
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_target = None
        self._hover_tooltip = ''
        self._tooltip.hide()
        self._sync_resize_hover_timer()
        if not self._pointer_inside():
            self._set_hover(False)
        self.update()
        super().leaveEvent(event)

    def drag_end(self, event=None):
        if self._press_pos is None:
            return
        self._press_pos = None
        self._pressed_action = None
        # 缩放或移动后重算指针；原地点击仍保留上下文命中，以便静止时刷新提示。
        moved_or_resized = bool(self.resize_state or self.drag_offset is not None)
        if moved_or_resized:
            self._hover_target = None
            self._hover_tooltip = ''
            self.setCursor(Qt.OpenHandCursor if not self.pin else Qt.ArrowCursor)
        if self.resize_state:
            state = self.resize_state
            self.resize_state = None
            self._finish_height_anim()
            if 'position' in state:
                self.placement.move(self._placement_frame(), *state['position'], self.width, self.height)
                self.manual = True
                self.save_preferences()
                if 'steps' in state:
                    self.draw()
                    if self.display_dialog:
                        self.display_dialog.sync()
            self._refresh_acrylic()
            self.repaint()
        if self.drag_offset is not None:
            self.drag_offset = None
            self.save_preferences()
        self._sync_resize_hover_timer()
        if self._morph_anim.state() == QVariantAnimation.Paused:
            self._morph_anim.resume()

    def set_language(self, choice):
        self.ui.choose(choice)
        self.language = self.ui.preference
        self.save_preferences()
        self.setWindowTitle(self.ui(self._source_title))
        self._tooltip.hide()
        self._hover_target = self._idle_frame = self._expanded_cache = self._strip_paint_key = None
        self._toast_text = ''
        for dialog in (self.settings_dialog, self.guard_dialog, self.display_dialog, self._watch_dialog, self.selector):
            if dialog is not None:
                self.ui.apply(dialog)
        if self.settings_dialog:
            self.settings_dialog.sync_language()
        if self.display_dialog:
            self.display_dialog.sync()
        if self.guard_dialog:
            self.guard_dialog.refresh()
        if self._watch_dialog:
            self._watch_dialog.refresh_language()
        if self.selector:
            self.selector._populate(self.selector._search.text())
        self.draw()

    def _update_settings(self):
        if self.settings_dialog is None:
            from update_panel import Settings
            self.settings_dialog = Settings(self)
        return self.settings_dialog

    def show_settings(self):
        self._update_settings().present()

    def show_updates(self):
        self.show_settings()
        self.settings_dialog.check()

    def _trigger_action(self, action):
        if action == 'update-notice':
            self._tooltip.hide()
            self.show_settings()
        elif action == 'version':
            self.show_updates()
        elif action == 'settings':
            rect = next(r for r, key, _ in self._hit_regions if key == 'settings')
            self._show_context_menu(self.mapToGlobal((rect.bottomLeft()*self.render_scale).toPoint()))
        elif action == 'quota-guard':
            self.show_quota_guard()
        elif action == 'refresh-quota':
            self.request_quota_refresh()
        elif action == 'anttrail':
            self._show_anttrail()
        elif action.startswith('context-'):
            if action == 'context-compaction':
                self._hover_tooltip = ''
            self.context_open = not self.context_open
            self.draw()
        elif action in ('model-watch', 'model-probe'):
            self.show_model_watch(probe=action == 'model-probe')
        elif action == 'theme':
            self.cycle_skin()
        elif action == 'choose':
            self.choose()
        elif action == 'retry':
            if self._demo_mode:
                self._apply_demo_state('calibrated')
                self._show_toast('已模拟恢复正常读取')
            else:
                self.retry_read()
                self._show_toast('正在重新读取日志…')
        elif action in ('cost-turn', 'cost-session'):
            self.toggle_cost_detail(action.removeprefix('cost-'))
        elif action == 'cost-collapse' and self.cost_scope:
            self.toggle_cost_detail(self.cost_scope)
        elif action == 'cost-notice':
            self.toggle_cost_detail(self.cost_scope or 'session')
        elif action.startswith('cost-round-'):
            self.navigate_cost_rounds(action)
        elif action == 'expand-pill':
            self.composer_clicked = True
            self._hold_pill = False
            self._expand_timer.stop()
            self.panel_open = True
            self.save_preferences()
            self._morph_to_state('expanded')
        elif action == 'collapse':
            self.set_view_mode('floating' if self.view_mode == 'floating' else 'auto')

    def reset_account(self):
        if self._scene:
            self._scene = type(self._scene)()
        self._idle_frame = None
        self._ready_sections = (False, False, False)
        self.context_open = False
        if self.guard_dialog:
            self.guard_dialog.reject()
        self.guard_poller.close()
        self.auto_probe.reset_login()
        if self.settings_dialog:
            self.settings_dialog.sync_proxy()
        self._turn_rank.close()
        self._turn_rank.results.clear()
        if self._watch_dialog:
            self._watch_dialog.shutdown()
            self._watch_dialog = None
        super().reset_account()

    def show_centered_panel(self):
        self.show_model_watch(centered=True)

    def show_model_watch(self, probe=False, centered=False):
        from astra_panel import ModelPanel
        self._tooltip.hide()
        if self._watch_dialog is None:
            self._watch_dialog = ModelPanel(self)
        self._watch_dialog.present(probe, centered)

    def build_status_payload(self, geometry_str='', *, watch=None):
        if watch is None:
            watch = visible_watch(self)
        value = super().build_status_payload(geometry_str, watch=watch)
        auto = self.auto_probe
        latest = self._latest_probe(watch)
        value['available_version'] = self.update_available['version'] if self.update_available else None
        value['auto_probe'] = dict(mode=auto.mode, retries=0, rejected_retries_per_sample=1,
                                   samples_per_probe=PROBE_COUNT,
                                   running=bool(auto.running), queued=len(auto.queue),
                                   completed=sum(not p.manual for p in auto.history), error=auto.error or auto.history_error)
        value['quota_guard'] = dict(modes=dict(auto.guard.modes), due=dict(auto.guard.due),
                                    interval=auto.guard.interval, last_poll=self.guard_poller.last_read,
                                    last_failure=self.guard_poller.last_failure,
                                    running=bool(auto.guard_batch), error=auto.guard.error or self.guard_poller.error)
        value['fingerprint'] = latest.snapshot() if latest else dict(
            signal='idle', last_at=None, used=None, grade='', confidence=None, source=None)
        value['global_theme'] = self.global_theme
        value['global_theme_ready'] = self._scene_ready()
        view = self._waiting_view or self.global_view
        value['global_theme_pending'] = self._waiting_view is not None
        if isinstance(view, OceanFrame):
            sea = view
            value['global_ocean'] = dict(visible=sea.isVisible(), bounds=sea.geometry().getRect(),
                                         animating=sea.school.isVisible(), night=sea.night)
        elif view:
            sky = view
            value['global_sky'] = dict(visible=sky.isVisible(), bounds=sky.geometry().getRect(),
                                       balanced_edges=bool(sky.balance),
                                       animating=sky.meteor.isVisible(), stars=sky.counts[0], style=sky.style_key,
                                       figures=sky.counts[1], chart_time=sky.chart_key[2] if sky.chart_key else None)
        # 标记窗口的实际可见性，避免把“已设为展开”误当成“可见”。
        for name, surface in (('hud', self), ('model_panel', self._watch_dialog)):
            if not surface or not surface.isVisible() or surface.isMinimized():
                value[name] = dict(visible=False)
                continue
            g = surface.frameGeometry()
            origin = surface.screen().geometry().topLeft()
            ratio = surface.devicePixelRatioF()
            center = origin + ((g.center()-origin)*ratio)
            handle = surface.windowHandle()
            value[name] = dict(visible=True, exposed=bool(handle and handle.isExposed()),
                               center_uncovered=self.desktop_colors.is_uncovered([(center.x(), center.y())], {int(surface.winId())}),
                               bounds=[g.x(), g.y(), g.width(), g.height()])
        return value

    def _latest_probe(self, watch=None):
        # 已确认会话可回看独立抽检。若仍在切换或有同名歧义，不能沿用上一条对话的灯。
        if self.loading or self.error:
            if not self.thread or self.thread != self.load_target:
                return None
            if self.follow and self.thread != self.confirmed_thread:
                return None
        if watch is None:
            watch = visible_watch(self)
        # 自定义目标与本轮模型不同，只在明细展示，不能给当前对话亮错灯。
        if watch.get('turn'):
            model = watch.get('probe_model')
            if not model or watch.get('state') == 'conflict':
                return None
            latest = self.auto_probe.latest(self.thread, model, watch.get('provider', ''))
            # 旧轮次的超时仅留在历史，不能替当前轮亮灯，也不倒退到更早的成功结果。
            if latest and latest.status == '超时' and latest.source.turn != watch['turn']:
                return None
            return latest
        # 未读到当前轮次时仅在历史表中回看，不让固定型号或旧线路给主灯背书。
        return None

    def _probe_signal(self):
        probe = self._latest_probe()
        return probe.signal if probe else 'idle'

    def paintEvent(self, event):
        with QPainter(self) as p:
            self._paint_frame(p, event)

    def _paint_scene(self, p, event, w, h, snap, theme):
        scene = self._scene
        # Tick repaints only the previous overlay bounds. Never replace hit regions on a tick.
        dirty = event.region()
        if (scene.layer is not None and scene.bounds == self.rect()
                and scene.layer.devicePixelRatio() == p.deviceTransform().m11()
                and scene.widget_scale == self.render_scale and dirty.subtracted(scene.region).isEmpty()):
            scene.paint(p, dirty)
            return
        scene.begin(self.display_options, snap, w, h, p.deviceTransform().m11(), self.render_scale)
        self._hit_regions.clear()
        self._compaction_rect = self._activity_box = None
        if self.skin=='industrial':
            source=(self.thread,self._display_state,self.display_options.get('rate_mode'))
            if source!=scene.source:
                scene.drums=steam.DrumRollState()
                scene.clocks.clear()
                scene.source=source
        painter = steam.StampedPainter(scene.layer, scene) if self.skin=='industrial' else ScenePainter(scene.layer)
        with painter as layer:
            layer.setRenderHints(p.renderHints())
            if self.skin == "forest":
                layer.setRenderHint(QPainter.Antialiasing, False)
            if self._display_state == 'pill' or h < 72:
                self._paint_pill(layer, w, h, snap, theme)
            else:
                self._paint_expanded(layer, w, h, snap, theme)
        scene.paint(p)
        if scene.running() and self.visible and self.app_active:
            interval = 75 if self.skin == 'forest' else 66
            if self.skin=='industrial' and scene.last<scene.fast_until:
                interval=16
            if self._activity_timer.interval() != interval:
                self._activity_timer.setInterval(interval)
            if not self._activity_timer.isActive():
                self._activity_timer.start()
        else:
            self._activity_timer.stop()

    def _paint_frame(self, p, event):
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        scale = self.render_scale
        p.scale(scale, scale)
        w = QWidget.width(self) / scale
        h = QWidget.height(self) / scale
        snap = self._paint_snapshot
        theme = self._frame_theme()

        if self._scene:
            if self.skin=='forest' and not (self.composer_strip and self._display_state=='pill'):
                p.setRenderHint(QPainter.Antialiasing,False)
            if not (self.composer_strip and self._display_state == 'pill'):
                self._paint_scene(p, event, w, h, snap, theme)
                return
            theme = hud_theme('obsidian')

        # A clipped pulse must preserve all existing interaction regions.
        if (self._hit_regions and not self._toast_text and not (self.composer_strip and self._display_state == 'pill')
                and self._morph_anim.state() == QVariantAnimation.Stopped
                and event.region().subtracted(self._pulse_region()).isEmpty()):
            x, y, radius = (19, h/2, h/2) if self._display_state == 'pill' else (20, 19, 16)
            self._draw_card_shell(p, w, h, radius, theme)
            if self._margin_motion:
                skin_art.margin_effect(p, w, h, theme, time.monotonic())
            self._draw_status_dot(p, x, y, self._tone_color(theme, snap['header']['status_tone']),
                                  snap['header']['pulse'])
            return
        b = self._activity_box
        if b and (self._spinning_rate(snap) or snap['turn'].get('tool_active') or snap['turn'].get('first_wait') or snap['turn'].get('output_state')) and self._morph_anim.state() == QVariantAnimation.Stopped:
            dirty = QRectF(b.x()*scale,b.y()*scale,b.width()*scale,b.height()*scale).toAlignedRect()
            if dirty.contains(event.rect()):
                if self.composer_strip and self._display_state == 'pill':
                    bg = QColor(self.composer_background)
                    bg.setAlpha(1)
                    p.fillRect(b,bg)
                else:
                    self._draw_card_shell(p,w,h,14,theme)
                if self._spinning_rate(snap):
                    self._inline_drums(p,b)
                else:
                    self._paint_activity(p,b.left(),b.center().y(),b.width(),theme,snap['turn'])
                return
        self._activity_box = None
        self._hit_regions.clear()
        self._compaction_rect = None
        # During morph animation, smoothly cross-clip/paint the target or pill cleanly
        if self.composer_strip and self._display_state == 'pill':
            self._hit_regions.append((QRectF(0, 0, w, h), 'expand-pill', ''))
            self._paint_composer_strip(p, w, h, snap)
        elif self._display_state == 'pill' or h < 72.0:
            self._paint_pill(p, w, h, snap, theme)
        else:
            self._paint_expanded(p, w, h, snap, theme)

        if self._margin_motion and self._display_state != 'pill':
            skin_art.margin_effect(p, w, h, theme, time.monotonic())
        if self._activity_box and self.visible and self.app_active:
            # 首包小头像每秒约 6 帧。工具扳手和呼吸环保持原来的刷新频率。
            portrait = self.skin!='industrial' and snap['turn'].get('first_wait') and self.display_options.get('wait_style','dragon') == 'dragon'
            interval = 160 if portrait or snap['turn'].get('output_state') else 66
            if self._activity_timer.interval() != interval:
                self._activity_timer.setInterval(interval)
            if not self._activity_timer.isActive():
                self._activity_timer.start()
        else:
            self._activity_timer.stop()

    def bind(self, ident, manual=False):
        if self._demo_mode:
            if manual:
                self.follow = False
            self._ui_close_selector()
            self.thread = ident
            self._show_toast('已切换演示对话')
            self.draw()
            return
        super().bind(ident, manual=manual)

    def enable_follow(self):
        if self._demo_mode:
            self.follow = True
            self._show_toast('已恢复自动跟随')
            self.draw()
            return
        super().enable_follow()

    def close(self, manual=False):
        self._stop_services(manual)
        return QWidget.close(self)

    def closeEvent(self, event):
        # The logon watcher sends WM_CLOSE directly to the native window.
        self._stop_services(False)
        super().closeEvent(event)

    def _stop_services(self, manual):
        if self.closed:
            return
        self.scene_restart.stop()
        if self.restart_dialog:
            self.restart_dialog.close()
        self._clear_waiting_view()
        if self.global_view:
            self.global_view.dispose()
            self.global_view = None
        self.release_scene_palette()
        self.shutdown_background(manual=manual)
        if getattr(self, '_demo_tick_timer', None):
            self._demo_tick_timer.stop()
        for t in (
            self._expand_timer,
            self._collapse_timer,
            self._pulse_timer,
            self._activity_timer,
            self._resize_anim_timer,
            self._height_anim,
            self._pump_timer,
            self._tick_timer,
            self._poll_timer,
            self._catalog_timer,
            self._appear_timer,
            self._scene_grace,
        ):
            t.stop()
        self._tooltip.close()
        if self.palette_dialog:
            self.palette_dialog.close()
        if self.settings_dialog:
            self.settings_dialog.close()
        if self.display_dialog:
            self.display_dialog.close()
        if self.guard_dialog:
            self.guard_dialog.close()
        self.guard_poller.close()
        self.auto_probe.close()
        self._turn_rank.close()
        if self._watch_dialog:
            self._watch_dialog.shutdown()
        self._ui_close_selector()
        app = QApplication.instance()
        if app:
            app.quit()


def run_qt_hud(thread=None, home=None, data=None, demo=False):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    window = QtHUDWindow(thread=thread, home=home, data=data, demo=demo)
    app.exec()
    return getattr(window, 'exit_code', 0)
