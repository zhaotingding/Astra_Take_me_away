"""PySide6 frosted-glass floating HUD for Codex TokenY1 usage meter.

Ultra-lightweight docked capsule pill by default that smoothly morphs into a
structured frosted-glass telemetry card on hover or click, while strictly
preserving zero taskbar entry, zero focus stealing, and zero network ports.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
import re
import sys
import time

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl, QVariantAnimation
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from composer import composer_inks
from astra_watch import fingerprint_card, visible_watch
from dubias_local import TurnRanking
from auto_probe import AutoProbe, probe_time
from hud_model import QUOTA_ROW_HEIGHT, SPEED_HEIGHT, TREND_HEIGHT, compact_tokens, format_duration_ms, quota_color
from hud_model import CONTEXT_HEIGHT, CONTEXT_EXTRA, METRICS_HEIGHT, short_duration, speed_label
from hud_model import CONTEXT_ROW, TOP_COLORS, context_rows, context_segments, context_tooltip
from hud_model import HUD_NAME, DETAIL_WIDTH, VIEW_MODES, cost_buttons, cost_detail_layout, cycle_view_mode, detail_layout, hud_dimensions
from native_window import apply_acrylic, configure_hwnd, show_hwnd_noactivate
from pixel import GLYPHS, digit_cells
from placement import OverlayPlacement
from sizing import effective_scale, normalize_scale
from skins import SKINS, hud_theme
from transparent import DEFAULT_BG, background_color, mix, palette, sample_points
from widget import RuntimeEngine
import release

WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WRAPPED_TEXT = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWrapAnywhere
ANTTRAIL_URL = 'https://github.com/zhaotingding/anttrail'


def _qcolor(hex_str, alpha=255):
    c = QColor(hex_str)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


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


class _TooltipBubble(QWidget):
    """Frameless, non-activating frosted tooltip bubble for HUD icon buttons."""

    def __init__(self):
        super().__init__(
            None,
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text = ''
        self._bg = '#0f172a'
        self._fg = '#f8fafc'
        self._border = '#334155'

    def show_tip(self, text, anchor_global: QPoint, theme: dict):
        if not text:
            self.hide()
            return
        self._text = text
        self._bg = theme.get('tooltip_bg', '#0f172a')
        self._fg = '#f8fafc'
        self._border = theme.get('border', '#ffffff')
        font = QFont('Microsoft YaHei UI', 9)
        fm = QFontMetricsF(font)
        w = int(math.ceil(fm.horizontalAdvance(text))) + 18
        h = int(math.ceil(fm.height())) + 10
        self.resize(w, h)
        x = anchor_global.x() - w // 2
        y = anchor_global.y() - h - 8
        screen = QApplication.screenAt(anchor_global) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x = max(avail.left() + 6, min(x, avail.right() - w - 6))
            if y < avail.top() + 6:
                y = anchor_global.y() + 26
        self.move(x, y)
        self.update()
        if not self.isVisible():
            self.show()
            if os.name == 'nt':
                try:
                    configure_hwnd(int(self.winId()))
                except OSError:
                    pass

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 7.0, 7.0)
        p.fillPath(path, _qcolor(self._bg, 236))
        p.setPen(QPen(_qcolor(self._border, 46), 1.0))
        p.drawPath(path)
        p.setFont(QFont('Microsoft YaHei UI', 9))
        p.setPen(QColor(self._fg))
        p.drawText(rect, Qt.AlignCenter, self._text)


class _ChatPickerDialog(QWidget):
    """Modern searchable floating conversation picker styled to match the HUD theme."""

    def __init__(self, parent, sessions, current_thread, follow, theme, on_select, on_follow, on_close):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._theme = theme
        self._sessions = list(sessions)
        self._current = current_thread
        self._follow = follow
        self._on_select = on_select
        self._on_follow = on_follow
        self._on_close = on_close
        self._drag_pos = None
        self.setFixedSize(368, 336)

        bg = theme['surface']
        fg = theme['fg']
        muted = theme['muted']
        tile = theme['tile']
        accent = theme['accent']
        border_rgba = f"rgba({QColor(theme['border']).red()},{QColor(theme['border']).green()},{QColor(theme['border']).blue()},0.18)"

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel('选择绑定对话')
        title.setStyleSheet(f"color:{fg}; font-family:'Microsoft YaHei UI'; font-size:13px; font-weight:600; background:transparent;")
        top.addWidget(title)
        top.addStretch(1)
        close_btn = QPushButton('×')
        close_btn.setFixedSize(24, 24)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(
            f"QPushButton{{color:{muted};background:transparent;border:none;border-radius:6px;font-size:15px;}}"
            f"QPushButton:hover{{background:{tile};color:{fg};}}"
        )
        close_btn.clicked.connect(self.close)
        top.addWidget(close_btn)
        root.addLayout(top)

        self._follow_btn = QPushButton('●  自动跟随当前 Codex 对话' if follow else '○  恢复自动跟随当前对话')
        self._follow_btn.setCursor(Qt.PointingHandCursor)
        self._follow_btn.setStyleSheet(
            f"QPushButton{{color:{accent if follow else fg};background:{tile};border:1px solid {accent if follow else border_rgba};"
            f"border-radius:8px;padding:7px 10px;text-align:left;font-family:'Microsoft YaHei UI';font-size:12px;font-weight:600;}}"
            f"QPushButton:hover{{border:1px solid {accent};}}"
        )
        self._follow_btn.clicked.connect(self._pick_follow)
        root.addWidget(self._follow_btn)

        self._search = QLineEdit()
        self._search.setPlaceholderText('搜索对话标题或 ID…')
        self._search.setStyleSheet(
            f"QLineEdit{{color:{fg};background:{tile};border:1px solid {border_rgba};border-radius:8px;"
            f"padding:6px 10px;font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QLineEdit:focus{{border:1px solid {accent};}}"
        )
        self._search.textChanged.connect(self._populate)
        root.addWidget(self._search)

        self._list = QListWidget()
        self._list.setCursor(Qt.PointingHandCursor)
        self._list.setStyleSheet(
            f"QListWidget{{background:transparent;border:none;outline:none;color:{fg};font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QListWidget::item{{padding:7px 9px;border-radius:7px;margin-bottom:2px;}}"
            f"QListWidget::item:hover{{background:{tile};}}"
            f"QListWidget::item:selected{{background:{tile};color:{accent};}}"
        )
        self._list.itemClicked.connect(self._pick_item)
        root.addWidget(self._list, 1)

        hint = QLabel('单击任意对话即固定；按 Esc 关闭')
        hint.setStyleSheet(f"color:{muted}; font-family:'Microsoft YaHei UI'; font-size:10.5px; background:transparent;")
        root.addWidget(hint)
        self._populate('')

    def _populate(self, query):
        self._list.clear()
        q = (query or '').strip().casefold()
        for row in self._sessions:
            ident = str(row.get('id', ''))
            name = str(row.get('name') or ident[:18])
            if q and q not in name.casefold() and q not in ident.casefold():
                continue
            badge = '  · 当前' if ident == self._current else ''
            item = QListWidgetItem(f'{name}   [{ident[:8]}]{badge}')
            item.setData(Qt.UserRole, ident)
            self._list.addItem(item)
        if self._list.count() == 0:
            empty = QListWidgetItem('暂无匹配的本地对话记录')
            empty.setFlags(Qt.NoItemFlags)
            self._list.addItem(empty)

    def _pick_follow(self):
        self._queue_choice(None)

    def _pick_item(self, item):
        ident = item.data(Qt.UserRole)
        if ident:
            self._queue_choice(ident)

    def _queue_choice(self, ident):
        # QListView still uses its viewport after emitting itemClicked from mouseReleaseEvent.
        def finish():
            if self.isVisible():
                self.close()
                if ident is None:
                    self._on_follow()
                else:
                    self._on_select(ident)

        QTimer.singleShot(0, self, finish)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def closeEvent(self, event):
        self._on_close(self)
        super().closeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        p.fillPath(path, _qcolor(self._theme['surface'], 242))
        p.setPen(QPen(_qcolor(self._theme['border'], max(42, self._theme['border_alpha'])), 1.0))
        p.drawPath(path)


class QtHUDWindow(QWidget, RuntimeEngine):
    """Frosted-glass floating HUD widget driven by PySide6 + RuntimeEngine."""

    def __init__(self, thread=None, home=None, data=None, start_services=True, demo=False):
        QWidget.__init__(self)
        self._init_runtime_state(thread=thread, home=home, data=data)
        self.ui_backend = 'qt'
        self._demo_mode = bool(demo)
        self._demo_state = 'calibrated'
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setWindowTitle('Codex 用量浮窗' + (' · 体验预览' if demo else (' · ' + thread[:8] if thread else '')))

        self._menu_open = False
        self._press_pos = None
        self._pressed_action = None
        self._passed_drag_threshold = False
        self._last_body_click = False
        self._display_state = self._target_display_state()
        self._hit_regions: list[tuple[QRectF, str, str]] = []
        self._hover_target: str | None = None
        self._hover_tooltip: str = ''
        self._tooltip = _TooltipBubble()
        self._watch_dialog = None
        self.settings_dialog = None
        self.update_available = None
        self.context_open = False
        self._turn_rank = TurnRanking()
        self.auto_probe = AutoProbe(self.meter.home, self.meter.data)
        self._acrylic_key = None
        self._toast_text = ''
        self._toast_until = 0.0
        self._pulse_phase = 0.0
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

        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.timeout.connect(self._commit_hover_expand)

        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._commit_hover_collapse)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(45)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)

        self._pump_timer = QTimer(self)
        self._pump_timer.setInterval(180)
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

        self._apply_skin_palette()
        self._sync_size_immediate()
        self.hide()

        if self._demo_mode:
            self._init_demo_data()
            self._appear_timer.start()
            self._demo_tick_timer = QTimer(self)
            self._demo_tick_timer.setInterval(1000)
            self._demo_tick_timer.timeout.connect(self._on_demo_tick)
            self._demo_tick_timer.start()
            self.show_overlay()
            self._show_toast('单击展开详情 · 右键切换演示状态', 3.2)
        elif start_services:
            if not self.start_background_services():
                return
            self._pump_timer.start()
            self._tick_timer.start()
            self._poll_timer.start()
            self._catalog_timer.start()
            self._appear_timer.start()

    def _init_demo_data(self):
        from datetime import datetime, timezone
        from pathlib import Path
        from telemetry import SessionTelemetry

        t = SessionTelemetry(Path('demo-session'), 'demo-0001')
        base = int(time.time()) - 400
        iso = lambda off: datetime.fromtimestamp(base + off, timezone.utc).isoformat().replace('+00:00', 'Z')
        t.consume(dict(type='turn_context', timestamp=iso(0), payload=dict(model='gpt-5.4')))
        for ident, sec, dur_ms, out_tok, reas_tok, in_tok in (
            ('t1', 0, 18000, 480, 180, 12000),
            ('t2', 20, 26000, 910, 320, 19000),
            ('t3', 50, 14000, 620, 210, 15000),
            ('t4', 70, 34000, 1080, 500, 24000),
            ('t5', 110, 22000, 690, 290, 21000),
            ('t6', 140, 100000, 4220, 1810, 38500),
        ):
            t.consume(dict(type='event_msg', timestamp=iso(sec), payload=dict(type='task_started', turn_id=ident)))
            t.consume(dict(type='token_usage_record', timestamp=iso(sec + 2), payload=dict(
                thread_id='demo-0001', turn_id=ident, response_id='r-' + ident,
                usage=dict(input_tokens=in_tok, cached_input_tokens=int(in_tok * 0.8),
                           output_tokens=out_tok, reasoning_output_tokens=reas_tok, total_tokens=in_tok + out_tok),
            )))
            t.consume(dict(type='event_msg', timestamp=iso(sec + dur_ms // 1000), payload=dict(
                type='task_complete', turn_id=ident, duration_ms=dur_ms)))
        t.totals = dict(input_tokens=1_256_000, cached_input_tokens=1_000_000, cache_write_input_tokens=0,
                        output_tokens=42_000, reasoning_output_tokens=18_000, total_tokens=1_298_000)
        self.tail = t
        self.thread = 'demo-0001'
        self.sessions = [
            dict(id='demo-0001', name='重构统计浮窗交互与外观', files=[]),
            dict(id='demo-0002', name='排查 Windows 焦点与毛玻璃渲染', files=[]),
            dict(id='demo-0003', name='优化 Token 吞吐平滑滤波算法', files=[]),
            dict(id='demo-0004', name='编写本地插件市场打包脚本', files=[]),
        ]
        self.app_active = True
        self.loading = False
        self.total = 1_298_000
        self._demo_started_at = time.monotonic()
        self._apply_demo_state('calibrated')

    def _apply_demo_state(self, state):
        self._demo_state = state
        now = time.time()
        self.error = None
        self.notice = None
        self.loading = False
        self.tail.active = False
        if state == 'running':
            self.tail.active = True
            self._demo_started_at = time.monotonic() - 12.4
            self.rate = 54.8
            self.performance = {'kind': 'recorded_lower_bound', 'duration_ms': 12400}
            self.windows = [
                dict(window_minutes=300, remaining_percent=68, resets_at=now + 8070),
                dict(window_minutes=10080, remaining_percent=81, resets_at=now + 277200),
            ]
        elif state == 'low_quota':
            self.rate = 42.2
            self.performance = {'kind': 'completed_turn', 'duration_ms': 18400}
            self.windows = [
                dict(window_minutes=300, remaining_percent=12, resets_at=now + 3420),
                dict(window_minutes=10080, remaining_percent=24, resets_at=now + 172800),
            ]
        elif state == 'error':
            self.error = '日志读取失败 · PermissionError'
            self.loading = True
            self.rate = None
            self.performance = {'kind': 'unavailable', 'duration_ms': None}
            self.windows = []
        else:
            self.rate = 42.2
            self.performance = {'kind': 'completed_turn', 'duration_ms': 18400}
            self.windows = [
                dict(window_minutes=300, remaining_percent=68, resets_at=now + 8070),
                dict(window_minutes=10080, remaining_percent=81, resets_at=now + 277200),
            ]
        self.draw()

    def _on_demo_tick(self):
        if self.closed or not self._demo_mode:
            return
        if self._demo_state == 'running':
            elapsed = max(1.0, time.monotonic() - self._demo_started_at)
            self.performance['duration_ms'] = int(elapsed * 1000)
            self.rate = round(52.0 + 4.5 * math.sin(elapsed * 0.7), 1)
        self.update()

    # --- Native Windows focus guard ---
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
        use_acrylic = (bool(theme.get('acrylic')) and not (self.composer_strip and self._display_state == 'pill')
                       and not force_disable and self._morph_anim.state() != QVariantAnimation.Running and self.resize_state is None)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        radius_logical = self._corner_radius()
        key = (use_acrylic, theme.get('acrylic_abgr', 0), round(self.width * dpr), round(self.height * dpr), round(radius_logical * self.render_scale * dpr))
        if key == self._acrylic_key:
            return
        self._acrylic_key = key
        apply_acrylic(
            int(self.winId()),
            enabled=use_acrylic,
            tint_abgr=theme.get('acrylic_abgr', 0xB8121620),
            width=key[2],
            height=key[3],
            radius=key[4],
        )

    # --- RuntimeEngine UI hooks ---
    def _ui_set_title(self, title):
        self.setWindowTitle(title)

    def _ui_show(self):
        self.show_overlay()

    def show_overlay(self):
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
        if self._watch_dialog and not self._watch_dialog.keep_visible and self._watch_dialog.isVisible():
            self._watch_dialog.hide()
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self._tooltip.hide()
        self.panel_open = False
        self._hold_pill = False
        self.hover = False
        self._morph_anim.stop()
        if self.isVisible():
            self.hide()
        self.visible = False
        self._strip_paint_key = None
        self.update_composer_dots(False)
        self._sync_pulse_timer(False)

    def _ui_pos(self):
        p = self.pos()
        return (p.x(), p.y())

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
        self.tick_update(f'{g.width()}x{g.height()}+{g.x()}+{g.y()}')
        self._turn_rank.poll(self.thread, visible_watch(self))
        if not self.closed and not self._demo_mode:
            manual = self._watch_dialog and self._watch_dialog.task
            self.auto_probe.tick(manual_busy=bool(manual and not manual.manual))

    def _show_toast(self, text, seconds=1.6):
        self._toast_text = text
        self._toast_until = time.monotonic() + seconds
        if self.composer_strip and self._display_state == 'pill':
            return
        self._sync_pulse_timer(True)
        self.update()

    # --- View state & morphing ---
    def _target_display_state(self):
        if self.view_mode == 'expanded':
            return 'expanded'
        if self.view_mode == 'compact':
            return 'compact'
        return 'expanded' if self.panel_open else 'pill'

    def _corner_radius(self):
        if self._display_state == 'pill':
            return self.logical_height / 2.0
        if self._display_state == 'compact':
            return 14.0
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
            return self.composer_strip.panel_position(width, height)
        if self.view_mode not in ('auto', 'floating') and self.placement.is_manual(frame):
            fallback = (width, height)  # Old fixed-view settings saved the visible top-left.
        else:
            pw, ph = hud_dimensions('pill', 0, False)
            scale = effective_scale(self.scale, pw, ph, frame)
            fallback = (round(pw*scale), round(ph*scale))
        return self.placement.anchored_position(frame, width, height, fallback)

    def _compute_logical_size(self, state, snap):
        if state == 'expanded':
            return DETAIL_WIDTH, self._detail_layout(snap, DETAIL_WIDTH).height
        return hud_dimensions(state, len(snap['quotas']), snap['feedback']['visible'])

    def _cost_detail(self, cost, width):
        metrics = QFontMetricsF(self._font(10.5))
        def measure(text, space):
            box = QRectF(0, 0, space, 100000)
            anywhere = metrics.boundingRect(box, WRAPPED_TEXT, text)
            words = metrics.boundingRect(box, Qt.TextWordWrap, text)
            return math.ceil(max(anywhere.height(), words.height() if words.width() <= space else 0))
        return cost_detail_layout(cost, self.cost_scope, width-32, measure, self.round_browser)

    def _detail_layout(self, snap, width, breakdown=None):
        def text_height(font, text, space, minimum):
            bounds = QFontMetricsF(font).boundingRect(QRectF(0, 0, max(1, space), 100000), WRAPPED_TEXT, text)
            return max(minimum, math.ceil(bounds.height()))

        cost = snap['cost']
        col_width = (width - 32) / 2 - 3
        amounts = cost_buttons(cost, self.cost_scope)
        if breakdown is None:
            breakdown = self._cost_detail(cost, width)
        return detail_layout(
            len(snap['quotas']), snap['feedback']['visible'], len(snap['turn']['sparkline']) >= 2,
            amount_height=max(text_height(self._font(11, medium=True), value, col_width-8, 22) for _, value in amounts),
            note_height=text_height(self._font(9.5), cost['note'], width-34, 14) if cost['note'] else 0,
            breakdown_height=breakdown.height,
            context_open=self.context_open and bool(snap.get('context_window')),
            context_rows=len(context_rows(snap)) if self.context_open else 0,
            has_context=bool(snap.get('context_window') or snap['turn']['timing']),
            metrics_height=METRICS_HEIGHT if snap['turn']['timing'] else 0,
        )

    def _target_geometry(self, state, snap):
        self._paint_snapshot = snap
        self._display_state = state
        frame = self._placement_frame()
        strip = self.composer_strip
        if strip and state == 'pill':
            lw, lh = strip.logical_width, strip.height
            self.render_scale = strip.scale
        else:
            lw, lh = self._compute_logical_size(state, snap)
            self.render_scale = effective_scale(self.scale, lw, lh, frame)
            if strip:
                self.render_scale = strip.panel_scale(self.render_scale, lw, lh)
        self.logical_width, self.logical_height = lw, lh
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

    def _commit_hover_expand(self):
        if not self.hover_opens_panel or self._press_pos is not None or self._hold_pill or self._menu_open or self.selector:
            return
        if self.view_mode in ('auto', 'floating') and self.hover and not self.panel_open:
            self.panel_open = True
            self._morph_to_state('expanded')

    def _commit_hover_collapse(self):
        if not self.hover_opens_panel:
            return
        if self.view_mode in ('auto', 'floating') and not self.hover and not self._menu_open and self.selector is None and self._press_pos is None:
            if self.panel_open:
                self.panel_open = False
                self._tooltip.hide()
                self._morph_to_state('pill')

    # --- Theme & transparent desktop sampling ---
    def _apply_skin_palette(self):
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

    def _active_theme(self):
        base = hud_theme(self.skin)
        if self.skin == 'transparent':
            sampled = palette(self.composer_background) if self.composer_strip else self.themes['header']
            dark_bg = sampled['fg'].lower() in ('#ffffff', '#dee0e0') or QColor(sampled['bg']).lightness() < 128
            base.update(
                dark=dark_bg,
                bg=sampled['bg'],
                surface=sampled['bg'],
                surface_alpha=249 if self._display_state == 'expanded' else (172 if self.hover or self._display_state != 'pill' else 118),
                tile=mix(sampled['fg'], sampled['bg'], 0.12),
                tile_alpha=155,
                fg=sampled['fg'],
                muted=sampled['muted'],
                faint=sampled['faint'],
                dim=sampled['dim'],
                border=sampled['fg'],
                border_alpha=46,
                accent='#38bdf8' if dark_bg else '#0284c7',
                live='#34d399' if dark_bg else '#059669',
                ok='#34d399' if dark_bg else '#059669',
                warn='#fbbf24' if dark_bg else '#d97706',
                danger='#f87171' if dark_bg else '#dc2626',
            )
        return base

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
            if self.composer_strip and self._display_state == 'pill':
                self.update_composer_dots(self._paint_snapshot['composer'][2])
            g = self.geometry()
            allowed = {int(self.host['hwnd'])} if self.host else set()
            if self.native_handle:
                allowed.add(self.native_handle)
            inside = self._pointer_inside()
            fg_ok = self._demo_mode or (not self.host) or (self.desktop_colors.foreground() in allowed)
            self._set_hover(inside and fg_ok)
            # Token 数与色段边界会在指针静止时发生变化。
            if (inside and fg_ok and self._press_pos is None and not self._menu_open
                    and self._hover_target and self._hover_target.startswith('context-')):
                self._update_pointer_target(self._logical_pos(self.mapFromGlobal(QCursor.pos())))
            if self.skin == 'transparent' and not self.composer_strip and time.monotonic() - self.color_sample_at >= 1.0:
                self.color_sample_at = time.monotonic()
                origin = self.screen().geometry().topLeft()
                ratio = self.devicePixelRatioF()
                # Sample alongside the card, outside its composited surface.
                points = sample_points(g.x()-7, g.y(), g.width()+14, 4, max(12, g.height()-4))
                native_points = [(origin.x() + round((x-origin.x())*ratio),
                                  origin.y() + round((y-origin.y())*ratio)) for x, y in points]
                colors = self.desktop_colors.sample(native_points, allowed)
                self.sample_count = len(colors)
                bg = background_color(colors)
                if bg:
                    p = palette(bg)
                    changed = any(self.themes[k] != p for k in self.themes)
                    for k in self.themes:
                        self.themes[k] = p
                    self.sample_valid = True
                    if changed:
                        self.update()
                else:
                    self.sample_valid = False
        else:
            self._set_hover(False)

    # --- Preference actions ---
    def set_skin(self, skin):
        if skin not in SKINS:
            return
        self.skin = skin
        self._apply_skin_palette()
        self.save_preferences()
        self._refresh_acrylic()
        self._show_toast(f'主题：{SKINS[skin]}')
        self.draw()

    def cycle_skin(self):
        keys = list(SKINS)
        self.set_skin(keys[(keys.index(self.skin) + 1) % len(keys)])

    def set_view_mode(self, mode):
        if mode not in VIEW_MODES:
            return
        self.view_mode = mode
        self.minimal = mode in ('auto', 'floating')
        self.compact = mode == 'compact'
        self._hold_pill = False
        self.refresh_composer_strip()
        self.panel_open = self.minimal and self.hover and self.hover_opens_panel
        self.save_preferences()
        self._morph_to_state(self._target_display_state())
        self._show_toast(f'视图：{VIEW_MODES[mode].split("（")[0]}')

    def cycle_view_mode(self):
        self.set_view_mode(cycle_view_mode(self.view_mode))

    def toggle_pin_view(self):
        if self.view_mode == 'expanded':
            self.set_view_mode('auto')
        else:
            self.set_view_mode('expanded')

    def set_scale(self, value):
        self.drag_end()
        self.scale = normalize_scale(value)
        self.refresh_composer_strip()
        self.color_sample_at = 0
        self.save_preferences()
        self._sync_size_immediate()
        self._refresh_acrylic()
        self._show_toast(f'缩放：{self.scale:.0%}')
        self.draw()

    def toggle_pin(self):
        self.drag_end()
        self.pin = not self.pin
        self.save_preferences()
        self._show_toast('位置已锁定' if self.pin else '位置已解锁（可拖动）')
        self.draw()

    def choose(self):
        if self.selector:
            self.selector.raise_()
            return
        self._tooltip.hide()
        picker = _ChatPickerDialog(
            parent=self,
            sessions=self.sessions,
            current_thread=self.thread,
            follow=self.follow,
            theme=self._active_theme(),
            on_select=lambda ident: self.bind(ident, manual=True),
            on_follow=self.enable_follow,
            on_close=self._on_picker_closed,
        )
        self.selector = picker
        g = self.geometry()
        px = g.left() - picker.width() - 10
        py = g.bottom() - picker.height()
        screen = QApplication.screenAt(g.center()) or QApplication.primaryScreen()
        if screen:
            ag = screen.availableGeometry()
            if px < ag.left() + 8:
                px = min(ag.right() - picker.width() - 8, g.right() + 10)
            py = max(ag.top() + 8, min(py, ag.bottom() - picker.height() - 8))
        picker.move(px, py)
        picker.show()
        picker.activateWindow()

    def _on_picker_closed(self, picker):
        if self.selector is picker:
            self.selector = None
            if not self.closed:
                self._hover_after_input()

    def _sync_pulse_timer(self, active):
        if active:
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            if self._pulse_timer.isActive():
                self._pulse_timer.stop()

    def _on_pulse_tick(self):
        self._pulse_phase = (self._pulse_phase + 0.14) % (math.tau)
        if self._toast_text and time.monotonic() >= self._toast_until:
            self._toast_text = ''
            snap = self._paint_snapshot
            if not (self.visible and self.app_active and snap['header']['pulse']):
                self._sync_pulse_timer(False)
            self.update()
        else:
            # Only the status dot animates. Keep the rest of the toolbar and card still.
            self.update(QRectF(8*self.render_scale, 10*self.render_scale,
                               24*self.render_scale, 25*self.render_scale).toAlignedRect())

    def _ui_composer_dots(self):
        strip = self.composer_strip
        if self.visible and strip and self._display_state == 'pill':
            scale = self.render_scale
            self.update(QRectF((strip.dots_x-1)*scale, 0, (strip.dots_width+2)*scale,
                               strip.height*scale).toAlignedRect())

    def draw(self):
        snap = self.hud_snapshot()
        self._paint_snapshot = snap
        target = self._target_display_state()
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
        inline = self.composer_strip and self._display_state == 'pill'
        if inline:
            self._sync_pulse_timer(False)
            speed, total, waiting = snap['composer']
            self.update_composer_dots(waiting)
            key = (self.composer_strip.logical_width, self.render_scale, self.composer_background, self._probe_signal(),
                   speed, total if self.composer_strip.logical_width == self.composer_strip.wide else '')
            if key == self._strip_paint_key:
                return
            self._strip_paint_key = key
            self.update()
            return
        self._strip_paint_key = None
        self.update_composer_dots(False)
        toast_alive = bool(self._toast_text and time.monotonic() < self._toast_until)
        self._sync_pulse_timer(bool(self.visible and self.app_active and (snap['header']['pulse'] or toast_alive)))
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

    def _move_pointer(self, gp):
        if not self._passed_drag_threshold:
            if (gp - self._press_pos).manhattanLength() < QApplication.startDragDistance():
                return
            self._passed_drag_threshold = True
            if self.resize_state:
                self._morph_anim.stop()
            elif not self.pin and not self.composer_strip and self._pressed_action in (None, 'chat-title', 'expand-pill'):
                shown = self.geometry()
                grab = self._press_pos - shown.topLeft()
                self._morph_anim.stop()
                if self.view_mode in ('auto', 'floating'):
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
            bw, bh = state['base']
            px, py = state['pointer']
            sign = -1 if state['corner'] == 'nw' else 1
            delta = sign * ((gp.x() - px) * bw + (gp.y() - py) * bh) / (bw * bw + bh * bh)
            self.scale = normalize_scale(state['scale'] + delta)
            self.render_scale = effective_scale(self.scale, bw, bh, self.host)
            nw, nh = round(bw * self.render_scale), round(bh * self.render_scale)
            self.width, self.height = nw, nh
            ox, oy = state['origin']
            if state['corner'] == 'nw':
                ox += state['size'][0] - nw
                oy += state['size'][1] - nh
            if self.host:
                ox, oy = OverlayPlacement().move(self.host, ox, oy, nw, nh)
            self.setGeometry(ox, oy, nw, nh)
            state['position'] = (ox, oy)
            self._toast_text = f'缩放 {self.scale:.0%}'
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
        if action != self._hover_target or tip != self._hover_tooltip:
            self._hover_target = action
            self._hover_tooltip = tip
            if action and action.startswith('resize-'):
                self.setCursor(Qt.SizeFDiagCursor)
            elif action and action.startswith('trend-'):
                self.setCursor(Qt.CrossCursor)
            elif action:
                self.setCursor(Qt.PointingHandCursor)
            elif not self.pin and not self.composer_strip:
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            if tip and rect is not None:
                center = QPoint(
                    round(rect.center().x() * self.render_scale),
                    round(rect.top() * self.render_scale),
                )
                if action.startswith('context-bar-'):
                    # 各段复用卡片上方的固定位置，不遮住色条和窗口总量。
                    center = QPoint(self.geometry().width()//2, round((rect.top()-23)*self.render_scale))
                self._tooltip.show_tip(tip, self.mapToGlobal(center), self._active_theme())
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
        self._last_body_click = False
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
                base=(shown.width()/self.render_scale, shown.height()/self.render_scale),
            )
            self._refresh_acrylic(force_disable=True)
            self.setCursor(Qt.SizeFDiagCursor)

    def mouseDoubleClickEvent(self, event):
        action, _, _ = self._hit_test(self._logical_pos(event.position()))
        if event.button() == Qt.LeftButton and action and action.startswith('cost-') and action != 'cost-note':
            self.mousePressEvent(event)
            return
        if event.button() == Qt.LeftButton and self._last_body_click:
            self._last_body_click = False
            self.cycle_view_mode()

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
            self._last_body_click = action in (None, 'expand-pill')
            if action:
                self._trigger_action(action)
            elif on_pill:
                self._trigger_action('expand-pill')
        if not self.closed:
            self._hover_after_input()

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
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_target = None
        self._tooltip.hide()
        if not self._pointer_inside():
            self._set_hover(False)
        self.update()
        super().leaveEvent(event)

    def drag_end(self, event=None):
        if self._press_pos is None:
            return
        self._press_pos = None
        self._pressed_action = None
        if self.resize_state:
            state = self.resize_state
            self.resize_state = None
            if 'position' in state:
                self.placement.move(self._placement_frame(), *state['position'], self.width, self.height)
                self.manual = True
                self.save_preferences()
            self._refresh_acrylic()
        if self.drag_offset is not None:
            self.drag_offset = None
            self.save_preferences()
        if self._morph_anim.state() == QVariantAnimation.Paused:
            self._morph_anim.resume()
        self.setCursor(Qt.ArrowCursor)

    def show_settings(self):
        if self.settings_dialog is None:
            from update_panel import Settings
            self.settings_dialog = Settings(self)
        self.settings_dialog.present()

    def _trigger_action(self, action):
        if action == 'version':
            self.show_settings()
        elif action == 'anttrail':
            self._show_anttrail()
        elif action.startswith('context-'):
            self.context_open = not self.context_open
            self.draw()
        elif action in ('model-watch', 'model-probe'):
            self.show_model_watch(probe=action == 'model-probe')
        elif action == 'theme':
            self.cycle_skin()
        elif action == 'view':
            self.toggle_pin_view()
        elif action == 'pin':
            self.toggle_pin()
        elif action in ('chat', 'chat-title', 'choose'):
            self.choose()
        elif action == 'retry':
            if self._demo_mode:
                self._apply_demo_state('calibrated')
                self._show_toast('已模拟恢复正常读取')
            else:
                self.retry_read()
                self._show_toast('正在重新读取日志…')
        elif action == 'close':
            self.close(manual=True)
        elif action in ('cost-turn', 'cost-session'):
            self.toggle_cost_detail(action.removeprefix('cost-'))
        elif action.startswith('cost-round-'):
            self.navigate_cost_rounds(action)
        elif action == 'expand-pill':
            self._hold_pill = False
            self._expand_timer.stop()
            self.panel_open = True
            self._morph_to_state('expanded')
        elif action == 'collapse':
            self._hold_pill = True
            self._expand_timer.stop()
            self.panel_open = False
            self._morph_to_state('pill')

    def reset_account(self):
        self.context_open = False
        self.auto_probe.reset_login()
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

    def build_status_payload(self, geometry_str=''):
        value = super().build_status_payload(geometry_str)
        auto = self.auto_probe
        latest = self._latest_probe()
        value['auto_probe'] = dict(mode=auto.mode, retries=auto.retries, running=bool(auto.running), queued=len(auto.queue),
                                   completed=sum(not p.manual for p in auto.history), error=auto.error or auto.history_error)
        value['fingerprint'] = dict(signal=latest.signal if latest else 'idle',
                                    last_at=latest.finished_at if latest else None)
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

    def _show_anttrail(self):
        # 介绍在本机显示，只有点击项目链接才交给默认浏览器。
        rect = next((r for r, action, _ in self._hit_regions if action == 'anttrail'), None)
        if rect is None:
            return
        theme = self._active_theme()
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setStyleSheet(
            f"QMenu{{background:{theme['surface']};border:1px solid {theme['dim']};padding:5px;}}"
            f"QMenu::item{{color:{theme['accent']};font:12px 'Segoe UI';padding:7px 10px;}}"
            f"QMenu::item:selected{{background:{theme['tile']};}}")
        intro = QLabel(
            f"<b>AntTrail · 蚁径</b>　<span style='color:{theme['accent']}'>一蚁探路，群蚁成径。</span>"
            "<p>第一次跑通测试，Agent 把步骤写成 Skill。<br>"
            "换个对话或客户端，再说一句「跑测试」，<br>"
            "下一位 Agent 就能按需自动加载这份经验。</p>"
            f"<span style='color:{theme['muted']}'>点开引用可查看原文，流程变了就更新原 Skill。</span>")
        intro.setFixedWidth(300)
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color:{theme['fg']};font:12px 'Microsoft YaHei UI';padding:8px 10px;")
        description = QWidgetAction(menu)
        description.setDefaultWidget(intro)
        menu.addAction(description)
        link = menu.addAction(ANTTRAIL_URL + '  ↗')
        self._tooltip.hide()
        self._collapse_timer.stop()
        self._menu_open = True

        def done():
            self._menu_open = False
            if not self.closed:
                self._hover_after_input()

        def open_project():
            if not QDesktopServices.openUrl(QUrl(ANTTRAIL_URL)):
                self._show_toast('无法打开浏览器，请从使用说明访问 AntTrail')

        menu.aboutToHide.connect(done)
        link.triggered.connect(open_project)
        anchor = self.mapToGlobal((rect.topRight() * self.render_scale).toPoint())
        size = menu.sizeHint()
        menu.popup(anchor - QPoint(size.width(), size.height()+4))

    def _show_context_menu(self, global_pos: QPoint):
        self._tooltip.hide()
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self._menu_open = True
        theme = self._active_theme()
        border_c = QColor(theme['border'])
        b_rgba = f'rgba({border_c.red()},{border_c.green()},{border_c.blue()},0.18)'
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu{{background-color:{theme['surface']};color:{theme['fg']};border:1px solid {b_rgba};"
            f"border-radius:10px;padding:5px;font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QMenu::item{{padding:6px 18px 6px 12px;border-radius:6px;}}"
            f"QMenu::item:selected{{background-color:{theme['tile']};color:{theme['accent']};}}"
            f"QMenu::item:disabled{{color:{theme['faint']};}}"
            f"QMenu::separator{{height:1px;background:{theme['dim']};margin:4px 8px;}}"
        )

        if self._demo_mode:
            demo_sub = menu.addMenu('体验演示状态')
            dg = QActionGroup(demo_sub)
            for key, label in (
                ('calibrated', '已校准 · 正常统计'),
                ('running', '实时生成中（脉冲动画 + 动态耗时）'),
                ('low_quota', '低额度红黄预警'),
                ('error', '读取异常（可点击重读横幅）'),
            ):
                act = QAction(label, demo_sub, checkable=True, checked=(self._demo_state == key))
                act.triggered.connect(lambda checked=False, st=key: self._apply_demo_state(st))
                dg.addAction(act)
                demo_sub.addAction(act)
            menu.addSeparator()

        act_retry = menu.addAction('重新读取当前对话数据')
        act_retry.triggered.connect(self.retry_read)
        menu.addAction('模型指纹与档位 · Dubias').triggered.connect(lambda: self.show_model_watch())
        menu.addSeparator()

        panel_sub = menu.addMenu('面板设置')
        hover = panel_sub.addAction('悬停打开详情面板')
        hover.setCheckable(True)
        hover.setChecked(self.hover_opens_panel)
        hover.toggled.connect(self.set_hover_opens_panel)

        view_sub = menu.addMenu('视图模式')
        vg = QActionGroup(view_sub)
        for ident, label in VIEW_MODES.items():
            act = QAction(label, view_sub, checkable=True, checked=(self.view_mode == ident))
            act.triggered.connect(lambda checked=False, m=ident: self.set_view_mode(m))
            vg.addAction(act)
            view_sub.addAction(act)

        menu.addAction(f'版本与更新 · v{release.VERSION}', self.show_settings)
        skin_sub = menu.addMenu('外观主题')
        sg = QActionGroup(skin_sub)
        for ident, label in SKINS.items():
            act = QAction(label, skin_sub, checkable=True, checked=(self.skin == ident))
            act.triggered.connect(lambda checked=False, k=ident: self.set_skin(k))
            sg.addAction(act)
            skin_sub.addAction(act)

        size_sub = menu.addMenu('窗口缩放')
        zg = QActionGroup(size_sub)
        for val in (0.75, 1.0, 1.25, 1.5, 2.0):
            label = f'{val:.0%}' + (' · 默认' if val == 1.0 else '')
            act = QAction(label, size_sub, checkable=True, checked=(abs(self.scale - val) < 0.03))
            act.triggered.connect(lambda checked=False, s=val: self.set_scale(s))
            zg.addAction(act)
            size_sub.addAction(act)

        menu.addSeparator()
        act_pin = QAction('锁定位置', menu, checkable=True, checked=self.pin)
        act_pin.triggered.connect(self.toggle_pin)
        menu.addAction(act_pin)
        act_dock = menu.addAction('恢复独立浮窗右下角位置')
        act_dock.triggered.connect(self.redock)

        chat_sub = menu.addMenu('对话与额度')
        chat_sub.addAction('自动跟随当前对话').triggered.connect(self.enable_follow)
        chat_sub.addAction('手动选择对话…').triggered.connect(self.choose)
        chat_sub.addAction('刷新额度快照').triggered.connect(lambda: (self.refresh_official(), self.draw()))
        chat_sub.addSeparator()
        info = chat_sub.addAction('速度按整轮耗时计算，含工具与等待')
        info.setEnabled(False)

        menu.addSeparator()
        menu.addAction('暂停此对话浮窗').triggered.connect(lambda: self.close(manual=True))
        try:
            menu.exec(global_pos)
        finally:
            self._menu_open = False
            menu.deleteLater()
            if not self.closed:
                self._hover_after_input()

    # --- Rendering helpers ---
    def _tone_color(self, theme, tone):
        return theme.get(
            {
                'live': 'live',
                'ok': 'ok',
                'info': 'accent',
                'warn': 'warn',
                'danger': 'danger',
                'muted': 'muted',
            }.get(tone, 'muted'),
            theme['muted'],
        )

    def _font(self, size, bold=False, mono=False, medium=False):
        family = 'Consolas' if mono else 'Microsoft YaHei UI'
        f = QFont(family)
        f.setPixelSize(max(7, int(round(size))))
        if bold:
            f.setWeight(QFont.Bold)
        elif medium:
            f.setWeight(QFont.DemiBold)
        return f

    def _draw_status_dot(self, p: QPainter, cx: float, cy: float, color_hex: str, pulse: bool):
        base = QColor(color_hex)
        if pulse:
            wave = 0.5 + 0.5 * math.sin(self._pulse_phase)
            halo_r = 5.5 + 3.2 * wave
            halo_a = int(115 * (1.0 - 0.55 * wave))
            grad = QRadialGradient(QPointF(cx, cy), halo_r)
            c0 = QColor(base)
            c0.setAlpha(halo_a)
            c1 = QColor(base)
            c1.setAlpha(0)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(1.0, c1)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(grad))
            p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        p.drawEllipse(QPointF(cx, cy), 3.6, 3.6)

    def _draw_rounded_box(self, p: QPainter, rect: QRectF, radius: float, fill: QColor | None, border: QColor | None = None, border_width: float = 1.0):
        """Draw a rounded rectangle safely without leaking painter pen/brush state."""
        p.save()
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        if fill is not None:
            p.fillPath(path, fill)
        if border is not None:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(border, border_width))
            p.drawPath(path)
        p.restore()

    def _draw_pixel_number(self, p: QPainter, x: float, y: float, text: str, step: float, color_hex: str):
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color_hex))
        cur_x = x
        for ch in str(text).upper():
            glyph = GLYPHS.get(ch, GLYPHS['-'])
            for r, bits in enumerate(glyph):
                for c, bit in enumerate(bits):
                    if bit == '1':
                        p.drawRoundedRect(
                            QRectF(cur_x + c * step, y + r * step, step - 0.4, step - 0.4), 0.7, 0.7
                        )
            cur_x += (len(glyph[0]) + 1) * step
        p.restore()
        return cur_x

    def _draw_icon(self, p: QPainter, kind: str, rect: QRectF, color: QColor, active=False):
        cx, cy = rect.center().x(), rect.center().y()
        p.save()
        pen = QPen(color, 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if kind == 'theme':
            r = 5.0
            p.drawEllipse(QPointF(cx, cy), r, r)
            half = QPainterPath()
            half.moveTo(cx, cy - r)
            half.arcTo(QRectF(cx - r, cy - r, r * 2, r * 2), 90, 180)
            half.closeSubpath()
            p.fillPath(half, color)
        elif kind == 'view':
            # Pin / card-dock icon
            box = QRectF(cx - 5.2, cy - 4.4, 10.4, 8.8)
            p.drawRoundedRect(box, 2.0, 2.0)
            if active:
                p.fillRect(QRectF(cx - 3.2, cy - 2.4, 6.4, 4.8), color)
            else:
                p.drawLine(QPointF(cx - 2.6, cy + 1.2), QPointF(cx + 2.6, cy + 1.2))
        elif kind == 'pin':
            # Padlock: closed when locked (active), open when unlocked
            body = QRectF(cx - 4.4, cy - 0.6, 8.8, 6.0)
            p.drawRoundedRect(body, 1.6, 1.6)
            shackle = QPainterPath()
            if active:
                shackle.moveTo(cx - 2.7, cy - 0.6)
                shackle.lineTo(cx - 2.7, cy - 3.0)
                shackle.arcTo(QRectF(cx - 2.7, cy - 5.6, 5.4, 5.2), 180, -180)
                shackle.lineTo(cx + 2.7, cy - 0.6)
            else:
                shackle.moveTo(cx - 2.7, cy - 0.6)
                shackle.lineTo(cx - 2.7, cy - 3.2)
                shackle.arcTo(QRectF(cx - 2.7, cy - 5.8, 5.4, 5.2), 180, -145)
            p.drawPath(shackle)
        elif kind == 'chat':
            # Clean conversation lines icon
            p.drawLine(QPointF(cx - 4.8, cy - 3.2), QPointF(cx + 4.8, cy - 3.2))
            p.drawLine(QPointF(cx - 4.8, cy), QPointF(cx + 3.2, cy))
            p.drawLine(QPointF(cx - 4.8, cy + 3.2), QPointF(cx + 1.6, cy + 3.2))
        elif kind == 'collapse':
            p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2))
            p.drawLine(QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2))
        elif kind == 'close':
            d = 3.6
            p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
            p.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))
        p.restore()

    def _draw_card_shell(self, p: QPainter, w: float, h: float, radius: float, theme: dict):
        rect = QRectF(0.6, 0.6, w - 1.2, h - 1.2)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        # Translucent frosted glass base with subtle top-to-bottom depth gradient
        top_c = _qcolor(theme['surface'], theme['surface_alpha'])
        bot_c = _qcolor(theme['bg'], min(252, theme['surface_alpha'] + 14))
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, top_c)
        grad.setColorAt(1.0, bot_c)
        p.fillPath(path, QBrush(grad))

        # Subtle upper specular sheen (gives authentic glass depth)
        sheen = QLinearGradient(0, 0, 0, min(56.0, h * 0.45))
        sheen.setColorAt(0.0, _qcolor(theme['inner_glow'], theme['inner_glow_alpha']))
        sheen.setColorAt(1.0, _qcolor(theme['inner_glow'], 0))
        p.fillPath(path, QBrush(sheen))

        # Crisp 1px glass edge border
        p.setPen(QPen(_qcolor(theme['border'], theme['border_alpha']), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _draw_toolbar(self, p: QPainter, w: float, y: float, theme: dict, show_all=True):
        pinned_open = self.view_mode == 'expanded'
        items = [
            ('theme', f'切换主题（当前：{SKINS.get(self.skin, self.skin)}）', False),
            ('view', '取消固定，回到自动胶囊' if pinned_open else '固定完整面板常驻', pinned_open),
            ('pin', '位置已锁定（点击解锁拖拽）' if self.pin else '位置已解锁（拖动空白处移动）', self.pin),
            ('chat', '切换或跟随对话', not self.follow),
            ('collapse', '收起详情面板', False) if self.view_mode in ('auto', 'floating')
            else ('close', '暂停显示浮窗', False),
        ]
        if not show_all:
            items = items[-2:]
        btn_size = 22.0
        gap = 3.0
        right = w - 12.0
        start_x = right - len(items) * btn_size - (len(items) - 1) * gap
        for idx, (action, tip, is_active) in enumerate(items):
            bx = start_x + idx * (btn_size + gap)
            rect = QRectF(bx, y, btn_size, btn_size)
            self._hit_regions.append((rect, action, tip))
            hovered = self._hover_target == action
            if hovered:
                bg = _qcolor(theme['danger'], 55) if action == 'close' else _qcolor(theme['hover_bg'], theme['hover_alpha'] + 16)
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(rect, 6.0, 6.0)
            elif is_active and action in ('view', 'chat'):
                p.setPen(Qt.NoPen)
                p.setBrush(_qcolor(theme['accent'], 34))
                p.drawRoundedRect(rect, 6.0, 6.0)
            if hovered and action == 'close':
                icon_col = QColor(theme['danger'])
            elif is_active and action in ('view', 'chat'):
                icon_col = QColor(theme['accent'])
            elif hovered:
                icon_col = QColor(theme['fg'])
            else:
                icon_col = _qcolor(theme['muted'], 225 if self.hover else 155)
            self._draw_icon(p, action, rect, icon_col, active=is_active)
        return start_x

    def _draw_resize_grips(self, p: QPainter, w: float, h: float, theme: dict):
        if self.composer_strip:
            return
        size = 15.0
        inset = 7.0
        corners = [('se', QRectF(w - inset - size, h - inset - size, size, size))]
        if self.hover:
            corners.append(('nw', QRectF(inset, inset, size, size)))
        for corner, rect in corners:
            tag = 'resize-' + corner
            self._hit_regions.append((rect, tag, '拖动等比缩放（也可 Ctrl+滚轮）'))
            hovered = self._hover_target == tag
            alpha = 215 if hovered else (120 if self.hover else 58)
            p.save()
            pen = QPen(_qcolor(theme['accent'] if hovered else theme['muted'], alpha), 1.35, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            if corner == 'se':
                p.drawLine(QPointF(rect.right() - 7.5, rect.bottom() - 2.0), QPointF(rect.right() - 2.0, rect.bottom() - 7.5))
                p.drawLine(QPointF(rect.right() - 3.5, rect.bottom() - 2.0), QPointF(rect.right() - 2.0, rect.bottom() - 3.5))
            else:
                p.drawLine(QPointF(rect.left() + 7.5, rect.top() + 2.0), QPointF(rect.left() + 2.0, rect.top() + 7.5))
                p.drawLine(QPointF(rect.left() + 3.5, rect.top() + 2.0), QPointF(rect.left() + 2.0, rect.top() + 3.5))
            p.restore()

    def _draw_feedback_banner(self, p: QPainter, w: float, y: float, snap: dict, theme: dict):
        fb = snap['feedback']
        if not fb['visible']:
            return
        tone = {'error': 'danger', 'timeout': 'warn', 'warning': 'warn'}.get(fb['level'], 'accent')
        accent = theme[tone]
        rect = QRectF(16.0, y, w - 32.0, 28.0)
        action = fb['action'] or 'retry'
        self._hit_regions.append((rect, action, f"点击立即{fb['action_label'] or '重试'}"))
        hovered = self._hover_target == action

        self._draw_rounded_box(
            p, rect, 8.0, _qcolor(accent, 44 if hovered else 28), _qcolor(accent, 135 if hovered else 90), 1.0
        )

        # Action button pill on right
        btn_label = fb['action_label'] or '重读'
        p.setFont(self._font(10.5, bold=True))
        bw = QFontMetricsF(p.font()).horizontalAdvance(btn_label) + 14.0
        brect = QRectF(rect.right() - bw - 5.0, rect.top() + 4.5, bw, 19.0)
        self._draw_rounded_box(p, brect, 5.5, _qcolor(accent, 230 if hovered else 195))
        p.setPen(QColor('#0b1120' if tone != 'danger' else '#ffffff'))
        p.drawText(brect, Qt.AlignCenter, btn_label)

        # Message text on left
        p.setFont(self._font(10.5))
        p.setPen(QColor(theme['fg']))
        msg_rect = QRectF(rect.left() + 10.0, rect.top(), brect.left() - rect.left() - 16.0, rect.height())
        elided = QFontMetricsF(p.font()).elidedText(fb['message'], Qt.ElideRight, msg_rect.width())
        p.drawText(msg_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)

    def _paint_composer_strip(self, p, w, h, snap):
        strip = self.composer_strip
        speed, total, waiting = snap['composer']
        if strip.logical_width != strip.wide:
            total = ''
        font = QFont('Segoe UI')
        font.setPixelSize(13)
        p.setFont(font)
        metrics = QFontMetricsF(font)
        speed_x, total_x = strip.text_positions(metrics.horizontalAdvance(speed), metrics.horizontalAdvance(total))
        primary, secondary = composer_inks(self.composer_background)
        # The almost transparent fill makes the entire text row clickable.
        p.fillRect(QRectF(0, 0, w, h), _qcolor(self.composer_background, 1))
        baseline = h/2 + metrics.capHeight()/2
        p.setPen(QColor(primary))
        p.drawText(QPointF(speed_x, baseline), speed)
        if total:
            p.setPen(QColor(secondary))
            p.drawText(QPointF(total_x, baseline), total)
        if waiting:
            p.setPen(QColor(secondary))
            p.drawText(QPointF(strip.dots_x, baseline), self.composer_dots)

    # --- State 1: Pill HUD ---
    def _paint_pill(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, h / 2.0, theme)
        cy = h / 2.0

        # Live pulsing dot
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        self._draw_status_dot(p, 19.0, cy, dot_color, snap['header']['pulse'])

        # Hero speed readout
        speed = snap['turn']['speed_value']
        if theme.get('pixel_digits'):
            step = 2.4 if len(speed) <= 5 else 2.0
            end_x = self._draw_pixel_number(p, 31.0, cy - 7 * step / 2.0, speed, step, theme['fg'])
            sx = end_x + 3.0
        else:
            p.setFont(self._font(16, bold=True, mono=True))
            fm = QFontMetricsF(p.font())
            if speed.startswith('~'):
                p.setPen(QColor(theme['muted']))
                p.drawText(QRectF(30.0, 0, 14, h), Qt.AlignVCenter | Qt.AlignLeft, '~')
                tilde_w = fm.horizontalAdvance('~')
                p.setPen(QColor(theme['fg']))
                num = speed[1:]
                p.drawText(QRectF(30.0 + tilde_w, 0, 82, h), Qt.AlignVCenter | Qt.AlignLeft, num)
                sx = 30.0 + tilde_w + fm.horizontalAdvance(num) + 3.5
            else:
                p.setPen(QColor(theme['fg']))
                p.drawText(QRectF(30.0, 0, 88, h), Qt.AlignVCenter | Qt.AlignLeft, speed)
                sx = 30.0 + fm.horizontalAdvance(speed) + 3.5

        p.setFont(self._font(10, mono=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(sx, 1.5, 36, h), Qt.AlignVCenter | Qt.AlignLeft, 'tok/s')
        sep_x = max(130.0, sx + 38.0)

        # Hairline vertical separator
        p.setPen(QPen(_qcolor(theme['border'], max(34, theme['border_alpha'])), 1.0))
        p.drawLine(QPointF(sep_x, 11.0), QPointF(sep_x, h - 11.0))

        # Smart secondary pill chip
        sec = snap['pill_secondary']
        sec_color = (quota_color(sec['pace_gap'], theme['dark']) if 'pace_gap' in sec
                     else self._tone_color(theme, sec['tone']))
        chip_rect = QRectF(sep_x + 8.0, 8.0, w - sep_x - 35.0, h - 16.0)
        if sec.get('action'):
            self._hit_regions.append((chip_rect, sec['action'], '点击处理异常'))
            self._draw_rounded_box(p, chip_rect, 7.0, _qcolor(sec_color, 36), _qcolor(sec_color, 110), 1.0)
        p.setFont(self._font(11, medium=sec['tone'] in ('live', 'warn', 'danger'), mono=False))
        p.setPen(QColor(sec_color if sec['tone'] != 'muted' else theme['muted']))
        elided = QFontMetricsF(p.font()).elidedText(sec['text'], Qt.ElideRight, chip_rect.width() - 4.0)
        p.drawText(chip_rect, Qt.AlignCenter, elided)

        # Subtle expand chevron on right
        chev_rect = QRectF(w - 26.0, 8.0, 18.0, h - 16.0)
        self._hit_regions.append((chev_rect, 'expand-pill', '单击展开详情面板'))
        p.setPen(QPen(_qcolor(theme['muted'], 185), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx, cy2 = chev_rect.center().x(), chev_rect.center().y()
        p.drawLine(QPointF(cx - 3.2, cy2 + 1.5), QPointF(cx, cy2 - 1.8))
        p.drawLine(QPointF(cx, cy2 - 1.8), QPointF(cx + 3.2, cy2 + 1.5))

    def _paint_brand(self, p, rect, theme):
        self._hit_regions.append((rect, 'chat-title', '单击切换对话，解锁后可拖动'))
        p.setFont(self._font(11, bold=True))
        p.setPen(QColor(theme['accent'] if self._hover_target == 'chat-title' else theme['fg']))
        p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, HUD_NAME)

    # --- State 2: Compact Card ---
    def _paint_compact(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, 14.0, theme)
        # Header
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        self._draw_status_dot(p, 18.0, 22.0, dot_color, snap['header']['pulse'])
        tb_left = self._draw_toolbar(p, w, 11.0, theme, show_all=True)

        self._paint_brand(p, QRectF(29, 11, tb_left-35, 22), theme)

        # Hero Speed + Status/Duration badge
        speed = snap['turn']['speed_value']
        if theme.get('pixel_digits'):
            step = min(4.2, (w - 130.0) / max(1, digit_cells(speed)))
            end_x = self._draw_pixel_number(p, 16.0, 42.0, speed, step, theme['fg'])
            sx = end_x + 4.0
        else:
            p.setFont(self._font(28, bold=True, mono=True))
            fm = QFontMetricsF(p.font())
            p.setPen(QColor(theme['fg']))
            p.drawText(QRectF(16.0, 38.0, 150.0, 34.0), Qt.AlignVCenter | Qt.AlignLeft, speed)
            sx = 16.0 + fm.horizontalAdvance(speed) + 4.0
        p.setFont(self._font(11.5, mono=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(sx, 50.0, 46.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, 'tok/s')

        # Status + duration pill on right
        dur = snap['turn']['duration_text']
        badge_txt = f"{snap['header']['status_label']}" + (f' · {dur}' if dur != '—' else '')
        p.setFont(self._font(10.5, medium=True))
        bw = QFontMetricsF(p.font()).horizontalAdvance(badge_txt) + 14.0
        brect = QRectF(w - 16.0 - bw, 46.0, bw, 20.0)
        self._draw_rounded_box(p, brect, 10.0, _qcolor(dot_color, 34))
        p.setPen(QColor(dot_color))
        p.drawText(brect, Qt.AlignCenter, badge_txt)

        # Bottom summary line: completed turns and quota.
        p.setFont(self._font(11))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(16.0, 84.0, 48.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, '已完成')
        p.setFont(self._font(11.5, medium=True))
        p.setPen(QColor(theme['fg']))
        done = '—' if self.loading else f"{snap['turn']['completed_turns']} 轮"
        p.drawText(QRectF(62.0, 84.0, 118.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, done)

        lq = snap['lowest_quota']
        if lq:
            qcol = quota_color(lq['pace_gap'], theme['dark'])
            qtxt = f"{lq['short_label']} {lq['remaining_text']}"
            urgent = lq['alert_level'] == 'critical'
            p.setFont(self._font(10.5, medium=urgent, mono=True))
            qw = QFontMetricsF(p.font()).horizontalAdvance(qtxt) + (12.0 if urgent else 2.0)
            qrect = QRectF(w - 16.0 - qw, 84.0, qw, 20.0)
            if urgent:
                self._draw_rounded_box(p, qrect, 6.0, _qcolor(qcol, 34))
            p.setPen(QColor(qcol))
            p.drawText(qrect, Qt.AlignCenter if urgent else (Qt.AlignVCenter | Qt.AlignRight), qtxt)

        if snap['feedback']['visible']:
            self._draw_feedback_banner(p, w, 112.0, snap, theme)
        self._draw_resize_grips(p, w, h, theme)

    def _paint_context(self, p, box, snap, theme, fill, border):
        ctx = snap['context_window']
        expanded = self.context_open and bool(ctx)
        rows = context_rows(snap, theme['dark'])
        mix = snap.get('context_mix')
        extra = CONTEXT_EXTRA + len(rows)*CONTEXT_ROW if expanded else 0
        card = box.adjusted(0, 0, 0, extra)
        self._draw_rounded_box(p, card, 9, fill, border, .8)
        p.save()
        x, y, width = box.x()+10, box.y(), box.width()-20
        p.setFont(self._font(11, medium=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(x, y+5, 94, 17), Qt.AlignVCenter, '上下文窗口')
        if ctx:
            self._hit_regions.append((card, 'context-window', '点击查看最近一次上下文的构成，按日志的实际窗口上限计算'))
            pct = ctx['percent']
            color = theme['danger'] if pct >= 95 else theme['warn'] if pct >= 80 else theme['accent']
            p.setPen(QColor(color))
            p.setFont(self._font(12, bold=True, mono=True))
            p.drawText(QRectF(x+68, y+5, 62, 17), Qt.AlignVCenter, f'{pct:.1f}%')
            p.setFont(self._font(11, medium=True, mono=True))
            p.setPen(QColor(theme['fg']))
            amount = f"{compact_tokens(ctx['used'])} / {compact_tokens(ctx['limit'])}"
            p.drawText(QRectF(x+123, y+5, width-123, 17), Qt.AlignRight | Qt.AlignVCenter, amount)
            # 同一组累计边界同时用于绘制、鼠标命中和明细高亮，不放大小项。
            segments = context_segments(rows, ctx, bool(mix and mix['overflow']), color, theme['dim'])
            p.save()
            mask = QPainterPath()
            mask.addRoundedRect(QRectF(x, y+26, width, 10), 5, 5)
            p.setClipPath(mask, Qt.IntersectClip)
            cursor = x
            total = 0
            for key, name, tint, count in segments:
                total += count
                stop = x + width*min(total, ctx['limit']) / ctx['limit']
                if stop <= cursor:
                    continue
                action = 'context-bar-'+key
                area = QRectF(cursor, y+23, stop-cursor, 16)
                tip = context_tooltip(key, name, count, ctx['limit'])
                self._hit_regions.append((area, action, tip))
                active = self._hover_target in (action, 'context-part-'+key)
                if key == 'rest':
                    active |= any(self._hover_target == 'context-part-'+r[0] for r in rows[len(TOP_COLORS):-1])
                bar = QRectF(cursor, y+26, stop-cursor, 10)
                p.fillRect(bar, QColor(tint))
                if active:
                    p.fillRect(bar, _qcolor('#ffffff', 43))
                    p.setPen(QPen(QColor(theme['fg']), 1.2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(bar.adjusted(.6, .6, -.6, -.6))
                cursor = stop
            p.restore()
            p.setFont(self._font(10))
            p.setPen(QColor(theme['muted']))
            text = f"剩余 {compact_tokens(ctx['free'])}  ·  压缩记录 {snap['compactions']} 次"
            p.drawText(QRectF(x, y+40, width-76, 18), Qt.AlignVCenter, text)
            p.setPen(QColor(theme['accent']))
            p.drawText(QRectF(x+width-72, y+40, 72, 18), Qt.AlignRight | Qt.AlignVCenter,
                       '收起  ▴' if expanded else '查看构成  ▾')
            if expanded:
                p.setPen(QPen(border, 1))
                p.drawLine(QPointF(x, y+62), QPointF(x+width, y+62))
                p.setFont(self._font(10, medium=True))
                p.setPen(QColor(theme['muted']))
                if rows:
                    note = '分项估算超出快照 · 未叠加' if mix['overflow'] else '本地估算 · 前 3 项分色'
                    p.drawText(QRectF(x,y+65,width-120,17), Qt.AlignVCenter, note)
                    p.drawText(QRectF(x+width-130,y+65,66,17), Qt.AlignVCenter | Qt.AlignRight, 'Token')
                    p.drawText(QRectF(x+width-62,y+65,62,17), Qt.AlignVCenter | Qt.AlignRight, '占窗口')
                else:
                    p.drawText(QRectF(x,y+65,width,17), Qt.AlignVCenter, '分项不可用 · 缺少可识别内容或本地词表')
                pos = y+84
                for idx, (key, title, tint, tip, value) in enumerate(rows):
                    region = QRectF(x-4, pos, width+8, CONTEXT_ROW)
                    action = 'context-part-'+key
                    self._hit_regions.append((region, action, context_tooltip(key, title, value, ctx['limit']) + ' · ' + tip))
                    group = 'rest' if idx >= len(TOP_COLORS) and key != 'free' else key
                    if self._hover_target in (action, 'context-bar-'+group):
                        self._draw_rounded_box(p, region, 4, _qcolor(tint, 46))
                    self._draw_rounded_box(p, QRectF(x, pos+5, 8, 8), 2, QColor(tint))
                    p.setFont(self._font(11))
                    p.setPen(QColor(theme['fg']))
                    p.drawText(QRectF(x+15, pos, 120, CONTEXT_ROW), Qt.AlignVCenter, title)
                    p.setFont(self._font(11.5, mono=True))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(QRectF(x+width-160, pos, 96, CONTEXT_ROW),
                               Qt.AlignVCenter | Qt.AlignRight, compact_tokens(value))
                    share = 100*value/ctx['limit']
                    label = '<0.01%' if 0 < share < .01 else f'{share:.2f}%' if 0 < share < 1 else f'{share:.1f}%'
                    p.setPen(QColor(theme['fg']))
                    p.drawText(QRectF(x+width-62, pos, 62, CONTEXT_ROW), Qt.AlignVCenter | Qt.AlignRight, label)
                    pos += CONTEXT_ROW
                p.setPen(QPen(border, 1))
                p.drawLine(QPointF(x, pos+3), QPointF(x+width, pos+3))
                for i, (title, key) in enumerate((('缓存输入', 'cached'), ('新增输入', 'fresh'), ('本次输出', 'output'))):
                    cell = QRectF(x+i*width/3, pos+8, width/3, 16)
                    p.setFont(self._font(10))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(cell, Qt.AlignCenter, title)
                    p.setFont(self._font(12, medium=True, mono=True))
                    p.setPen(QColor(theme['fg']))
                    p.drawText(cell.translated(0, 17), Qt.AlignCenter, compact_tokens(ctx.get(key)))
        else:
            p.setFont(self._font(10.5))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(x, y+30, width, 19), Qt.AlignVCenter, '等待最新上下文用量及窗口上限')
        p.restore()

    def _latest_probe(self):
        return None if self.loading or self.error else self.auto_probe.latest(self.thread)

    def _probe_signal(self):
        probe = self._latest_probe()
        return probe.signal if probe else 'idle'

    @staticmethod
    def _lamp_color(state, theme):
        colors = {'match': ('#37ff9e', '#00875b'), 'mismatch': ('#ff3148', '#d21432'),
                  'retry': ('#ffda37', '#966900')}
        return colors[state][0 if theme['dark'] else 1] if state in colors else theme['muted']

    def _paint_match_lamp(self, p, center, state, theme):
        lit = state in ('match', 'mismatch', 'retry')
        color = self._lamp_color(state, theme)
        p.save()
        p.translate(center)
        p.setPen(Qt.NoPen)
        if lit:
            halo = QRadialGradient(0, -2, 20)
            halo.setColorAt(0, _qcolor(color, 244))
            halo.setColorAt(.48, _qcolor(color, 108))
            halo.setColorAt(1, _qcolor(color, 0))
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(0, -2), 20, 20)
            p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap))
            for angle in (-100, -50, 0, 50, 100):
                a = math.radians(angle)
                direction = QPointF(math.sin(a), -math.cos(a))
                start = QPointF(0, -3)
                p.drawLine(start+direction*10.3, start+direction*13.3)
        p.setPen(QPen(QColor(color), 1.7, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(QColor(color) if lit else Qt.NoBrush)
        bulb = QPainterPath(QPointF(-3.7, 6))
        bulb.cubicTo(-3.7, 3.5, -7, 2.3, -7, -3)
        bulb.cubicTo(-7, -12.5, 7, -12.5, 7, -3)
        bulb.cubicTo(7, 2.3, 3.7, 3.5, 3.7, 6)
        bulb.closeSubpath()
        p.drawPath(bulb)
        p.drawLine(QPointF(-3, 9), QPointF(3, 9))
        p.drawLine(QPointF(-1.7, 12), QPointF(1.7, 12))
        if lit:
            p.setPen(QPen(QColor('#121a24' if theme['dark'] else 'white'),
                          1.4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(-2.8, -2), QPointF(0, 1))
            p.drawLine(QPointF(2.8, -2), QPointF(0, 1))
            p.drawLine(QPointF(0, 1), QPointF(0, 5))
            p.setPen(QPen(_qcolor('#ffffff', 210), 1.9, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(-3.8, -4.8), QPointF(-2.3, -6.4))
        p.restore()

    def _paint_reset_clock(self, p, box, percent, text, theme, ticks):
        """从十二点顺时针显示至重置的剩余时间。"""
        p.save()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_qcolor(theme['muted'], 68), 2.7))
        p.drawEllipse(box)
        p.setPen(QPen(QColor(theme['accent']), 2.7, Qt.SolidLine, Qt.RoundCap))
        if percent is not None and percent > 0:
            p.drawArc(box, 90 * 16, -round(percent * 3.6 * 16))
        # 5 小时周期每格一小时，7 天周期每格一天。
        center = box.center()
        radius = box.width()/2
        for i in range(ticks):
            angle = math.tau*i/ticks
            direction = QPointF(math.sin(angle), -math.cos(angle))
            p.setPen(QPen(QColor(theme['surface']), 1.7, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(center+direction*(radius-2.3), center+direction*(radius+2.3))
            p.setPen(QPen(QColor(theme['fg']), 1.25, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(center+direction*(radius+1.6), center+direction*(radius+3.2))
        p.setPen(QPen(QColor(theme['muted']), 2.3, Qt.SolidLine, Qt.RoundCap))
        for direction in (-1, 1):
            x, y = box.center().x(), box.top()
            p.drawLine(QPointF(x+direction*10, y-1), QPointF(x+direction*14, y+2))
        colors = (dict(d='#55d2ff', h='#ffbf64', m='#72deb0', s='#e6acff') if theme['dark']
                  else dict(d='#00679c', h='#ac5100', m='#077753', s='#873c9b'))
        pieces = re.findall(r'\d+[dhms]', text) or [text]
        p.setFont(self._font(11 if len(text) <= 5 else 9, mono=True, bold=True))
        fm = QFontMetricsF(p.font())
        x = center.x() - (sum(fm.horizontalAdvance(v) for v in pieces)+len(pieces)-1)/2
        for part in pieces:
            p.setPen(QColor(colors.get(part[-1], theme['muted'])))
            p.drawText(QPointF(x, center.y() + (fm.ascent()-fm.descent())/2), part)
            x += fm.horizontalAdvance(part)+1
        p.restore()

    def _paint_trend(self, p, box, samples, theme):
        """展示已结束轮次的端到端速度，默认选中最新一轮。"""
        p.save()
        self._draw_rounded_box(p, box, 9, _qcolor(theme['tile'], theme['tile_alpha']),
                               _qcolor(theme['border'], 30), 0.8)
        peak = max((item['rate'] for item in samples if item['valid']), default=None)
        mid_label = f'{peak/2:.1f}' if peak else '—'
        p.setFont(self._font(10, mono=True))
        left = box.left() + 19 + QFontMetricsF(p.font()).horizontalAdvance(mid_label)
        right = box.right() - 11
        top, bottom = box.top() + 29, box.bottom() - 29
        step = (right - left) / (len(samples) - 1)
        selected = len(samples) - 1
        for i in range(len(samples)):
            x = left + step*i
            hit = QRectF(x-step/2, box.top(), step, box.height()).intersected(box)
            action = f'trend-{i}'
            self._hit_regions.append((hit, action, ''))
            if self._hover_target == action:
                selected = i
        row = samples[selected]
        count = len(samples)
        stamp = time.strftime('%H:%M:%S', time.localtime(row['end'])) if row.get('end') else ''
        heading = f"近 {count} 轮    #{row.get('number', selected+1)}   {stamp}"
        p.setFont(self._font(10.5, medium=True))
        p.setPen(QColor(theme['muted']))
        header = box.adjusted(10, 4, -10, -box.height()+22)
        p.drawText(header, Qt.AlignLeft | Qt.AlignVCenter, heading)
        detail = (f"输出 {compact_tokens(row.get('output_tokens'))} · {format_duration_ms(row.get('duration_ms'))}"
                  if row['valid'] else '记录不完整')
        space = header.width() - QFontMetricsF(p.font()).horizontalAdvance(heading) - 8
        p.drawText(header, Qt.AlignRight | Qt.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(detail, Qt.ElideRight, max(1, space)))
        cursor = left + selected*step
        p.setFont(self._font(10, mono=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(box.left()+6, (top+bottom)/2-9, left-box.left()-14, 18),
                   Qt.AlignRight | Qt.AlignVCenter, mid_label)
        p.setFont(self._font(8.5, mono=True))
        p.drawText(QRectF(box.left()+4, (top+bottom)/2+2, left-box.left()-11, 14),
                   Qt.AlignRight | Qt.AlignVCenter, 'tok/s')
        p.setPen(QPen(_qcolor(theme['muted'], 74), .9, Qt.DashLine))
        p.drawLine(QPointF(left, (top+bottom)/2), QPointF(right, (top+bottom)/2))
        p.drawLine(QPointF(cursor, top-3), QPointF(cursor, bottom+3))
        pink = '#ff4b8c' if theme['dark'] else '#c72062'
        # 按缺失点断开，每段内的平滑连接不超过相邻两个测量值。
        runs = []
        for idx, item in enumerate(samples):
            if not item['valid']:
                continue
            if not idx or not samples[idx-1]['valid']:
                runs.append([])
            dot = QPointF(left + idx*step, bottom - (bottom-top)*item['rate']/(peak or 1))
            runs[-1].append((idx, dot))
        fade = QLinearGradient(0, top, 0, bottom)
        fade.setColorAt(0, _qcolor(pink, 62))
        fade.setColorAt(1, _qcolor(pink, 2))
        for run in runs:
            line = QPainterPath(run[0][1])
            for (_, a), (_, b) in zip(run, run[1:]):
                mid = (a.x()+b.x())/2
                line.cubicTo(mid, a.y(), mid, b.y(), b.x(), b.y())
            area = QPainterPath(line)
            area.lineTo(run[-1][1].x(), bottom)
            area.lineTo(run[0][1].x(), bottom)
            area.closeSubpath()
            p.fillPath(area, QBrush(fade))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(pink), 2))
            p.drawPath(line)
            for idx, dot in run:
                if idx == selected:
                    p.setPen(QPen(QColor(pink), 2))
                    p.setBrush(QColor(theme['surface']))
                    radius = 3.8
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(pink))
                    radius = 1.8
                p.drawEllipse(dot, radius, radius)
        cy = box.bottom()-13
        p.setPen(QPen(QColor(pink), 2.5, Qt.SolidLine, Qt.RoundCap))
        key_x = box.left()+11
        p.drawLine(QPointF(key_x, cy), QPointF(key_x+10, cy))
        p.setFont(self._font(11))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(key_x+16, cy-9, 35, 18), Qt.AlignVCenter, '速度')
        peak_text = f'峰值  {peak:.1f} tok/s' if peak is not None else '峰值  —'
        p.drawText(QRectF(right-140, cy-9, 140, 18), Qt.AlignRight | Qt.AlignVCenter, peak_text)
        p.setFont(self._font(13, medium=True, mono=True))
        p.setPen(QColor(pink))
        rate = row.get('rate')
        p.drawText(QRectF(key_x+44, cy-9, 122, 18), Qt.AlignVCenter, f'{rate:.1f} tok/s' if rate is not None else '—')
        p.restore()

    # --- State 3: Expanded Frosted-Glass Detail HUD ---
    def _paint_expanded(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, 16.0, theme)
        pad = 16.0
        tile_fill = _qcolor(theme['tile'], theme['tile_alpha'])
        tile_border = _qcolor(theme['border'], max(16, theme['border_alpha'] - 8))

        # 1) Header bar: status, app name, version and controls.
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        self._draw_status_dot(p, pad + 4.0, 23.0, dot_color, snap['header']['pulse'])
        self._draw_toolbar(p, w, 12.0, theme, show_all=True)
        breakdown = self._cost_detail(snap['cost'], DETAIL_WIDTH)
        layout = self._detail_layout(snap, DETAIL_WIDTH, breakdown)
        version_box = QRectF(w-191, 12, 52, 22)
        self._paint_brand(p, QRectF(30, 12, version_box.left()-35, 22), theme)
        ink = theme['accent']
        self._draw_rounded_box(p, version_box, 6, _qcolor(ink, 40 if self._hover_target == 'version' else 22),
                               _qcolor(ink, 68), .8)
        p.setFont(self._font(9.5, medium=True, mono=True))
        p.setPen(QColor(ink))
        p.drawText(version_box, Qt.AlignCenter, 'v' + release.VERSION)
        if self.update_available:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#269aff'))
            p.drawEllipse(version_box.topRight(), 4, 4)
        tip = f"可更新至 v{self.update_available['version']}" if self.update_available else '基础设置与检查更新'
        self._hit_regions.append((version_box, 'version', tip))

        # 点开本轮证据和独立抽测。
        monitor = snap['watch']
        latest = self._latest_probe()
        signal = latest.signal if latest else 'idle'
        ink = self._lamp_color(signal, theme)
        title = {'match': '指纹一致', 'mismatch': '指纹不一致', 'retry': '可重试'}.get(signal, '暂无结果')
        bar = QRectF(pad, layout.header_bottom-53, w-2*pad, 45)
        hovered = self._hover_target == 'model-watch'
        model, strength, _, tip = fingerprint_card(monitor)
        if model == '模型指纹':
            model = '等待模型记录' if not strength else '模型待核对'
        self._hit_regions.append((bar, 'model-watch', tip))
        p.setFont(self._font(12, bold=True))
        label_w = max(76, math.ceil(QFontMetricsF(p.font()).horizontalAdvance(title)) + 14)
        lamp_x = bar.right() - label_w - 27
        probe_box = QRectF(bar.right()-label_w-6, bar.top()+23, label_w, 21)
        self._hit_regions.append((probe_box, 'model-probe', '打开数字指纹面板，不会自动发起请求'))
        lit = signal != 'idle'
        self._draw_rounded_box(p, bar, 8, _qcolor(ink, 50 if signal == 'mismatch' else 36 if hovered else 20),
                               _qcolor(ink, 230 if signal == 'mismatch' else 135 if lit else 55))
        # 先留出档位空间，长模型名从中间省略，悬停可核对完整 ID。
        left = bar.left() + 10
        available = lamp_x - left - 19
        p.setFont(self._font(10.5, medium=True))
        strength_w = min(available * .46, QFontMetricsF(p.font()).horizontalAdvance(strength) + 12) if strength else 0
        p.setFont(self._font(13, bold=True))
        fm = QFontMetricsF(p.font())
        name = fm.elidedText(model, Qt.ElideMiddle, available-strength_w-7)
        name_box = QRectF(left, bar.top()+3, fm.horizontalAdvance(name)+1, 19)
        p.setPen(QColor(theme['fg']))
        p.drawText(name_box, Qt.AlignLeft | Qt.AlignVCenter, name)
        if strength:
            tag = QRectF(name_box.right()+6, bar.top()+4, strength_w, 17)
            accent = theme['accent']
            self._draw_rounded_box(p, tag, 5, _qcolor(accent, 35))
            p.setFont(self._font(10.5, medium=True))
            p.setPen(QColor(accent))
            p.drawText(tag, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(strength, Qt.ElideRight, strength_w-4))
        p.setFont(self._font(12, bold=True))
        badge = QRectF(probe_box.left(), bar.top()+4, label_w, 19)
        if lit:
            self._draw_rounded_box(p, badge, 5, QColor(ink))
            p.setPen(QColor('#091b19') if theme['dark'] else QColor('white'))
        else:
            p.setPen(QColor(ink))
        p.drawText(badge, Qt.AlignCenter, title)
        self._paint_match_lamp(p, QPointF(lamp_x, bar.center().y()+1), signal, theme)
        signal_tip = '本对话暂无独立抽检结果'
        if latest:
            signal_tip = (f'{latest.reason} · 目标 {latest.target} · {latest.display_status}'
                          ' · 仅比较独立样本的首选候选')
        self._hit_regions.append((QRectF(lamp_x-15, bar.y()+2, bar.right()-lamp_x+13, 21),
                                  'model-probe', signal_tip))
        p.setFont(self._font(12, bold=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(left, bar.top()+23, 54, 19), Qt.AlignLeft | Qt.AlignVCenter, '模型指纹')
        p.setFont(self._font(10.5, medium=True))
        p.setPen(QColor(theme['muted']))
        info = '最近抽检 ' + probe_time(latest.finished_at) if latest else '本对话暂无抽检'
        caption_rect = QRectF(left+56, bar.top()+23, available-56, 19)
        p.drawText(caption_rect, Qt.AlignLeft | Qt.AlignVCenter, info)
        p.setPen(QColor(theme['accent']))
        p.drawText(probe_box, Qt.AlignCenter, 'Dubias 抽测  ›')

        # Divider 1
        y = layout.header_bottom
        p.setPen(QPen(_qcolor(theme['border'], max(22, theme['border_alpha'])), 1.0))
        p.drawLine(QPointF(pad, y), QPointF(w - pad, y))

        # 2) Section 1: 本轮实时 (Current Turn)
        y += 10.0
        p.setFont(self._font(10.5, medium=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(pad, y, 80.0, 18.0), Qt.AlignVCenter | Qt.AlignLeft, '本轮实时')

        # 首 Token 延迟与速度档分别来自时序、计价记录。
        timing = snap['turn']['timing']
        latency = short_duration(timing.get('ttft_ms'))
        prefix = '≈' if timing.get('approximate') and latency != '—' else ''
        first = QRectF(pad+54, y, 105, 18)
        p.setFont(self._font(10))
        p.setPen(QColor(theme['fg']))
        p.drawText(first, Qt.AlignVCenter, f'首 Token 延迟 {prefix}{latency}')
        self._hit_regions.append((first, 'latency', '≈ 为首个可观测模型事件估算，完成后优先用官方记录'))
        status_pill = snap['header']['status_label']
        p.setFont(self._font(10, medium=True))
        sw = QFontMetricsF(p.font()).horizontalAdvance(status_pill) + 13
        srect = QRectF(w-pad-sw, y, sw, 18)
        self._draw_rounded_box(p, srect, 9, _qcolor(dot_color, 34))
        p.setPen(QColor(dot_color))
        p.drawText(srect, Qt.AlignCenter, status_pill)
        mode = snap['cost'].get('speed_mode')
        text, tip = speed_label(mode)
        speed_ink = theme['accent'] if mode and mode['tier'] in ('fast','ultrafast') else theme['muted']
        width = min(srect.left()-pad-150, QFontMetricsF(p.font()).horizontalAdvance(text)+14)
        badge = QRectF(srect.left()-5-width, y, width, 18)
        self._draw_rounded_box(p, badge, 6, _qcolor(speed_ink, 28))
        p.setPen(QColor(speed_ink))
        p.drawText(badge, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(text, Qt.ElideRight, width-6))
        self._hit_regions.append((badge, 'speed-mode', tip))

        # 实时速度右侧平分给缓存命中率和已完成轮数。
        y += 23.0
        turn, session = snap['turn'], snap['session']
        speed = turn['speed_value']
        max_width = 129
        if theme.get('pixel_digits'):
            step = min(5.4, max_width / max(1, digit_cells(speed)))
            number_width = self._draw_pixel_number(p, pad, y + 19 - 3.5*step, speed, step, theme['fg']) - pad
        else:
            font = self._font(46, bold=True, mono=True)
            width = QFontMetricsF(font).horizontalAdvance(speed)
            if width > max_width:
                font.setPixelSize(max(16, math.floor(46 * max_width / width)))
            p.setFont(font)
            p.setPen(QColor(theme['fg']))
            number_width = QFontMetricsF(font).horizontalAdvance(speed)
            p.drawText(QRectF(pad, y-6, max_width+3, 49), Qt.AlignVCenter | Qt.AlignLeft, speed)
        p.setFont(self._font(11, mono=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(pad, y+36, max(42, number_width), 16), Qt.AlignCenter, 'tok/s')

        x = pad + max_width + 4
        cw = (w - pad - x) / 2
        stats = [('缓存命中', session['cache_hit_text'], theme['ok']),
                 ('已完成', str(turn['completed_turns'])+' 轮' if not self.loading else '—', theme['fg'])]
        for name, value, ink in stats:
            p.setFont(self._font(11))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(x, y+5, cw, 16), Qt.AlignCenter, name)
            font = self._font(15, medium=True, mono='轮' not in value)
            while font.pixelSize()>9 and QFontMetricsF(font).horizontalAdvance(value)>cw-4:
                font.setPixelSize(font.pixelSize()-1)
            p.setFont(font)
            p.setPen(QColor(ink))
            p.drawText(QRectF(x, y+23, cw, 20), Qt.AlignCenter, value)
            x += cw

        y += SPEED_HEIGHT
        if timing:
            box = QRectF(pad, y, w-2*pad, METRICS_HEIGHT)
            self._draw_rounded_box(p, box, 9, tile_fill, tile_border, .8)
            average = f"近 {timing.get('average_count') or 10} 轮均时"
            entries = [('本轮用时', timing.get('elapsed_ms', turn['duration_ms'])),
                       (average, timing.get('average_ms')),
                       ('模型用时 ≈', timing.get('model_ms')),
                       ('工具用时', timing.get('tool_ms'))]
            cell_w = box.width()/4
            for i, (name, duration) in enumerate(entries):
                x = box.left() + cell_w*i
                p.setFont(self._font(10))
                p.setPen(QColor(theme['muted']))
                p.drawText(QRectF(x, y+5, cell_w, 14), Qt.AlignCenter, name)
                p.setFont(self._font(13, medium=True, mono=True))
                p.setPen(QColor(theme['fg']))
                p.drawText(QRectF(x, y+20, cell_w, 20), Qt.AlignCenter, short_duration(duration))
            self._hit_regions.append((box, 'time-stats', '均时取近 10 轮有效样本 · 模型用时≈本轮减工具（含网络等待）· 并行工具按重叠时间去重'))
            y += box.height()

        spark = snap['turn']['sparkline']
        if len(spark) >= 2:
            self._paint_trend(p, QRectF(pad, y+9, w-2*pad, TREND_HEIGHT-9), spark, theme)

        if snap['context_window'] or timing:
            self._paint_context(p, QRectF(pad, layout.session_divider, w-2*pad, CONTEXT_HEIGHT),
                                snap, theme, tile_fill, tile_border)

        # Divider 3
        y = layout.quota_heading - 10
        p.setPen(QPen(_qcolor(theme['border'], max(22, theme['border_alpha'])), 1.0))
        p.drawLine(QPointF(pad, y), QPointF(w - pad, y))

        # 4) Section 3: 账户额度 (Account Quota with Reset Countdown + Alert Colors)
        y += 10.0
        p.setFont(self._font(10.5, medium=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(pad, y, 80.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, '账户额度')
        p.setFont(self._font(9.5))
        p.setPen(QColor(theme['faint']))
        p.drawText(QRectF(pad+80, y, w-2*pad-80, 16), Qt.AlignVCenter | Qt.AlignRight, snap['quota_caption'])
        y += 22.0

        quotas = snap['quotas']
        if not quotas:
            p.setFont(self._font(11))
            p.setPen(QColor(theme['faint']))
            p.drawText(QRectF(pad, y, w - pad * 2, 18.0), Qt.AlignVCenter | Qt.AlignLeft, snap['quota_empty_text'])
            y += 22.0
        else:
            for i, q in enumerate(quotas):
                box = QRectF(pad+3, y+3, 38, 38)
                segments = 5 if q.get('window_minutes') == 300 else 7
                self._paint_reset_clock(p, box, q.get('time_left_percent'), q.get('clock_text', '—'), theme, segments)
                unit = {300: '1 小时', 10080: '1 天'}.get(q.get('window_minutes'), '周期的 1/7')
                self._hit_regions.append((box, f'clock-{i}', f"距{q['label']}重置的剩余时间 · 圆环每格为{unit}"))
                left = pad + 51
                gap = q['pace_gap']
                qcolor = quota_color(gap, theme['dark'])
                tip = f"额度{q['remaining_text']} · 每格为总额度的 1/{segments}"
                if gap is not None:
                    difference = f'{gap:+.1f}'
                    if 10 < abs(gap) < 10.05:
                        difference = '>+10' if gap > 0 else '<−10'
                    tip += f" · 时间余 {q['time_left_percent']:.1f}% · 差值 {difference} 个百分点"
                p.setFont(self._font(11))
                p.setPen(QColor(theme['fg']))
                p.drawText(QRectF(left, y+2, 76, 16), Qt.AlignVCenter | Qt.AlignLeft, q['label'])
                start = left + QFontMetricsF(p.font()).horizontalAdvance(q['label']) + 7
                if q['pace_label']:
                    p.setFont(self._font(10, medium=True))
                    badge = QRectF(start, y+2, QFontMetricsF(p.font()).horizontalAdvance(q['pace_label']) + 10, 16)
                    self._draw_rounded_box(p, badge, 5, _qcolor(qcolor, 30))
                    p.setPen(QColor(qcolor))
                    p.drawText(badge, Qt.AlignCenter, q['pace_label'])
                    start = badge.right() + 4
                if q['reset_text']:
                    p.setFont(self._font(9.5))
                    p.setPen(QColor(theme['faint']))
                    p.drawText(QRectF(start, y+2, w-pad-start-60, 16), Qt.AlignVCenter | Qt.AlignRight, q['reset_text'])

                p.setFont(self._font(11, medium=True, mono=True))
                p.setPen(QColor(qcolor))
                p.drawText(QRectF(w-pad-56, y+2, 56, 16), Qt.AlignVCenter | Qt.AlignRight, q['remaining_text'])

                track_y = y + 24
                track_w = w - pad - left
                p.save()
                p.setPen(Qt.NoPen)
                p.setBrush(_qcolor(theme['dim'], 195))
                p.drawRoundedRect(QRectF(left, track_y, track_w, 5.5), 2.75, 2.75)
                rem = q['remaining_percent']
                if rem is not None and rem > 0:
                    fw = max(1.0, track_w * min(100.0, rem) / 100.0)
                    fade = QLinearGradient(left, 0, left+fw, 0)
                    fade.setColorAt(0, _qcolor(qcolor, 190))
                    fade.setColorAt(1, QColor(qcolor))
                    p.setBrush(QBrush(fade))
                    p.drawRoundedRect(QRectF(left, track_y, fw, 5.5), 2.75, 2.75)
                # 横条两端就是边界，N 等分只需要 N−1 道内线。
                for tick in range(1, segments):
                    fraction = tick / segments
                    x = left + track_w * fraction
                    color = '#101820' if rem and fraction * 100 <= rem else theme['fg']
                    p.setPen(QPen(_qcolor(color, 155), 1.1))
                    p.drawLine(QPointF(x, track_y+.4), QPointF(x, track_y+5.1))
                self._hit_regions.append((QRectF(left, y+1, track_w, 33), f'quota-{i}', tip))
                p.restore()
                y += QUOTA_ROW_HEIGHT

        cost = snap['cost']
        y = layout.cost_heading
        p.setFont(self._font(11, medium=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(pad, y, 150, 17), Qt.AlignVCenter, '费用估算 · 美元')
        entry = QRectF(w-pad-94, y-1, 94, 19)
        self._hit_regions.append((entry, 'anttrail', 'AntTrail · 蚁径  —  查看 Skill 自加载介绍'))
        accent = theme['accent']
        self._draw_rounded_box(p, entry, 6, _qcolor(accent, 45 if self._hover_target == 'anttrail' else 21))
        p.setFont(self._font(10.5, medium=True))
        p.setPen(QColor(accent))
        p.drawText(entry, Qt.AlignCenter, 'AntTrail · 蚁径  ›')
        for i, (scope, label) in enumerate(cost_buttons(cost, self.cost_scope)):
            col = (w-2*pad)/2
            action = 'cost-' + scope
            rect = QRectF(pad+i*col, y+19, col-2, layout.detail_top-y-21)
            selected = self.cost_scope == scope
            if selected or self._hover_target == action:
                self._draw_rounded_box(p, rect, 4, _qcolor(theme['accent'], 24))
            p.setFont(self._font(11, medium=True))
            p.setPen(QColor(theme['accent'] if selected or self._hover_target == action else theme['fg']))
            p.drawText(rect.adjusted(4, 0, -4, 0), WRAPPED_TEXT, label)
            self._hit_regions.append((rect, action, '收起费用明细' if selected else '展开费用明细'))
        if breakdown.height:
            line_y = layout.detail_top + 3
            p.setFont(self._font(10.5))
            for cell in breakdown.round_cells:
                rect = QRectF(pad+cell.x, line_y+cell.y, cell.width, cell.height)
                if cell.action:
                    self._hit_regions.append((rect, cell.action, ''))
                    if cell.action == self._hover_target:
                        p.fillRect(rect, _qcolor(theme['accent'], 22))
                align = Qt.AlignRight if cell.right else Qt.AlignLeft
                p.setPen(QColor(theme[cell.tone]))
                text_rect = rect.adjusted(4, 0, -4, 0)
                words = QFontMetricsF(p.font()).boundingRect(text_rect, Qt.TextWordWrap, cell.text)
                wrap = Qt.TextWordWrap if words.width() <= text_rect.width() else Qt.TextWrapAnywhere
                p.drawText(text_rect, align | Qt.AlignVCenter | wrap, cell.text)
            line_y += breakdown.round_height
            for i, (row, height) in enumerate(breakdown.rows):
                x = pad
                p.setPen(QColor(theme['muted'] if i == 0 else theme['fg']))
                for j, (text, col) in enumerate(zip(row, breakdown.widths)):
                    align = Qt.AlignLeft if j == 0 else Qt.AlignRight
                    p.drawText(QRectF(x, line_y, col-4, height), align | Qt.AlignVCenter | Qt.TextWrapAnywhere, text)
                    x += col
                line_y += height
            p.setPen(QColor(theme['muted']))
            for text, height in breakdown.notes:
                p.drawText(QRectF(pad, line_y, w-2*pad-4, height), WRAPPED_TEXT, text)
                line_y += height
        p.setFont(self._font(9.5))
        p.setPen(QColor(theme['muted']))
        if breakdown.height:
            basis = '按 Codex 企业公开价估算 · 非实际账单'
            p.drawText(QRectF(pad, layout.basis_top, w-2*pad, 14), Qt.AlignVCenter, basis)
        if cost['note']:
            note_rect = QRectF(pad, layout.note_top, w-2*pad, layout.feedback_top-6-layout.note_top)
            p.drawText(note_rect, WRAPPED_TEXT, cost['note'])
            self._hit_regions.append((note_rect, 'cost-note', cost['note']))

        # 5) Actionable Feedback Banner (only when needed)
        if snap['feedback']['visible']:
            self._draw_feedback_banner(p, w, layout.feedback_top, snap, theme)

        # Transient toast chip (e.g. "缩放 125%" / "主题：凝霜浅雾")
        if self._toast_text and time.monotonic() < self._toast_until:
            p.setFont(self._font(10, medium=True))
            tw = QFontMetricsF(p.font()).horizontalAdvance(self._toast_text) + 18.0
            trect = QRectF((w - tw) / 2.0, h - 26.0, tw, 20.0)
            self._draw_rounded_box(p, trect, 10.0, _qcolor(theme['tooltip_bg'], 228))
            p.setPen(QColor('#f8fafc'))
            p.drawText(trect, Qt.AlignCenter, self._toast_text)

        self._draw_resize_grips(p, w, h, theme)

    def paintEvent(self, event):
        self._hit_regions.clear()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        scale = self.render_scale
        p.scale(scale, scale)
        w = QWidget.width(self) / scale
        h = QWidget.height(self) / scale
        snap = self._paint_snapshot
        theme = self._active_theme()

        # During morph animation, smoothly cross-clip/paint the target or pill cleanly
        if self.composer_strip and self._display_state == 'pill':
            self._paint_composer_strip(p, w, h, snap)
            self._hit_regions.append((QRectF(0, 0, w, h), 'expand-pill', ''))
        elif self._display_state == 'pill' or h < 72.0:
            self._paint_pill(p, w, h, snap, theme)
        elif self._display_state == 'compact':
            self._paint_compact(p, w, h, snap, theme)
        else:
            self._paint_expanded(p, w, h, snap, theme)

        signal = self._probe_signal()
        if self._display_state != 'expanded' and signal in ('mismatch', 'retry'):
            p.setPen(QPen(QColor(self._lamp_color(signal, theme)), 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(w/2-13, h-3), QPointF(w/2+13, h-3))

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
        self.shutdown_background(manual=manual)
        if getattr(self, '_demo_tick_timer', None):
            self._demo_tick_timer.stop()
        for t in (
            self._expand_timer,
            self._collapse_timer,
            self._pulse_timer,
            self._pump_timer,
            self._tick_timer,
            self._poll_timer,
            self._catalog_timer,
            self._appear_timer,
        ):
            t.stop()
        self._tooltip.close()
        if self.settings_dialog:
            self.settings_dialog.close()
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
