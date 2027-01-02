"""Shared cached drawing surface and animation scheduler for Qt themes."""

import ctypes
import math
import os
import time

from PySide6.QtCore import QPointF as P, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion


def tint(ink, alpha):
    color = QColor(ink)
    color.setAlpha(round(alpha))
    return color


def motion_allowed():
    if os.name != 'nt':
        return True
    enabled = ctypes.c_int(1)
    # SPI_GETCLIENTAREAANIMATION
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(enabled.value)


def remaining_arcs(percent, ticks):
    """From twelve towards nine: empty elapsed segments first, then the current fraction."""
    elapsed = ticks * (1 - min(100, max(0, percent or 0)) / 100)
    return [max(0, min(1, i + 1 - elapsed)) for i in range(ticks)]


def trace_surface(path, scale):
    # 对齐物理像素，给抗锯齿描边留出边距，贴回曲线时不移动采样点。
    rect = path.boundingRect().adjusted(-2, -2, 2, 2)
    origin = P(math.floor(rect.left() * scale) / scale, math.floor(rect.top() * scale) / scale)
    image = QPixmap(math.ceil(rect.width() * scale) + 1, math.ceil(rect.height() * scale) + 1)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.transparent)
    return origin, image


def transparent_backdrop(p, w, h, theme, pill):
    # Windows 会把零 alpha 像素的鼠标事件交给下层。用最低非零值保留拖动和右键。
    radius = h / 2 if pill else 14
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(tint(theme['surface'], 1))
    p.drawRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.restore()


class LayerScene:
    """One backing layer for this window, with small animated overlays on the existing timer."""

    def __init__(self):
        self.layer = None
        self.backdrop = None
        self.jobs = []
        self.region = QRegion()
        self.enabled = False
        self.moving = False
        self.generating = self.active_motion = False
        self.last = time.monotonic()
        self.previous = {}
        self.reset_at = {}

    def begin(self, options, snap, w, h, pixel_scale, widget_scale):
        self.jobs.clear()
        self.region = QRegion()
        # QWidget.update 和 QPaintEvent 使用控件坐标，只有离屏贴图需要乘屏幕 DPR。
        self.widget_scale = widget_scale
        self.bounds = QRect(0, 0, round(w * widget_scale), round(h * widget_scale))
        turn = snap['turn']
        self.enabled = options.get(self.motion_key, True) and motion_allowed()
        if not self.enabled:
            self.reset_at.clear()
        self.active_motion = self.enabled and bool(turn['active'])
        self.generating = bool(turn['active'] and not turn['first_wait'] and not turn['tool_active'])
        self.moving = self.enabled and self.generating
        self.speed = max(0, turn.get('speed_numeric') or 0)
        self.advance()
        for row in snap['quotas']:
            period = row['window_minutes']
            value = row['remaining_percent']
            if value is None or row.get('pending'):
                continue
            old = self.previous.get(period)
            # Follow actual snapshots only; elapsed wall time alone is not evidence of a refill.
            remaining = row['time_left_percent']
            if old and self.enabled:
                old_value, old_time = old
                new_period = (
                    remaining is not None
                    and old_time is not None
                    and remaining >= 99
                    and remaining > old_time + 1
                )
                if value > old_value and (value == 100 or new_period):
                    self.reset_at[period] = self.last
            self.previous[period] = (value, remaining)
        size = math.ceil(w * pixel_scale), math.ceil(h * pixel_scale)
        if self.layer is None or (self.layer.width(), self.layer.height()) != size:
            self.layer = QPixmap(*size)
        self.layer.setDevicePixelRatio(pixel_scale)
        self.layer.fill(Qt.transparent)

    def advance(self):
        self.last = time.monotonic()

    def add(self, rect, draw, until=math.inf, *, extra=()):
        # 两侧共享一次绘制，保留中间无需刷新的空白。
        s = self.widget_scale
        area = QRegion()
        for box in (rect, *extra):
            scaled = QRectF(box.x() * s, box.y() * s, box.width() * s, box.height() * s)
            area |= scaled.toAlignedRect().adjusted(-1, -1, 1, 1).intersected(self.bounds)
        self.region |= area
        self.jobs.append((area, draw, until))

    def paint(self, p, dirty=None):
        # QWidget 的系统裁剪已限制底图拷贝。到期的动画仍需画最后一帧，避免滚轮留白。
        p.drawPixmap(P(), self.layer)
        for area, draw, until in self.jobs:
            if dirty is None or dirty.intersects(area):
                draw(p, min(self.last, until))

    def release_idle_layer(self):
        # 已提交的静态画面由窗口保留。没有局部任务时，下次绘制本来就会重建整帧。
        # 等待一秒，避免拖动、悬停或连续重绘时反复分配。保留底板和独立的文字缓存。
        if (self.layer is not None and not self.jobs and not self.active_motion
                and not self.layer.paintingActive() and time.monotonic() - self.last >= 1):
            self.layer = None

    def running(self):
        return self.enabled and any(end > self.last for _, _, end in self.jobs)

    def draw_backdrop(self, p, w, h, t, pill, compact, stops, shell):
        if t.get('scene_transparent'):
            self.backdrop = None
            return transparent_backdrop(p, w, h, t, pill)
        scale = p.deviceTransform().m11()
        key = (w, h, scale, pill, compact, stops)
        if pill or w * h * scale * scale > 1250000:
            self.backdrop = None
            shell(p, w, h, t, pill, compact, stops)
            return
        if self.backdrop is None or self.backdrop[0] != key:
            image = QPixmap(math.ceil(w * scale), math.ceil(h * scale))
            image.setDevicePixelRatio(scale)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                shell(painter, w, h, t, pill, compact, stops)
            self.backdrop = key, image
        p.drawPixmap(P(), self.backdrop[1])
