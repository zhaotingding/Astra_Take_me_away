"""Qt drawing routines. Geometry and text measurements come from the view model."""
from __future__ import annotations

from functools import lru_cache
import math
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QFontDatabase,
    QPixmap,
    QPen,
    QRadialGradient,
)

from composer import composer_inks, pace_ink, probe_ink
from astra_watch import fingerprint_card
from auto_probe import REVIEW, INSTALL_REASONS, PROBE_COUNT, probe_time
from hud_model import COMPACTION_LIMITS, QUOTA_ROW_HEIGHT, compact_tokens, compaction_status, quota_color
from hud_model import short_duration, speed_label, trend_bounds
from hud_model import CONTEXT_ROW, TOP_COLORS, context_rows, context_segments, context_tooltip, trend_color
from hud_model import COST_DETAIL_HEADER, HUD_NAME, cost_buttons
from pixel import GLYPHS, digit_cells
from skins import SKINS, hud_theme
import skin_art
import label_layout as labels
import skin_ocean as ocean
import qt_scenes
import skin_industrial as steam
import skin_scene
import release

WRAPPED_TEXT = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWrapAnywhere


@lru_cache(maxsize=128)
def _optical_baseline(font, sample):
    # 收起视图以可见字形的中心对齐。数字用固定样本，避免读数更新时上下跳动。
    return -QFontMetricsF(font).tightBoundingRect(sample).center().y()


def _qcolor(hex_str, alpha=255):
    c = QColor(hex_str)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _inline_speed_font():
    # 桌面端模型选择器为 Segoe UI Regular，字号随输入栏的实际行高缩放。
    font = QFont('Segoe UI')
    font.setWeight(QFont.Normal)
    font.setPixelSize(15)
    font.setHintingPreference(QFont.PreferNoHinting)
    return font


_ANIMATED_NUMBERS = ('forest', 'ocean', 'cosmos')
_FEATURED_SHELLS = ('ocean', 'cosmos', 'forest', 'industrial')


class HUDPainting:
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

    @staticmethod
    @lru_cache(maxsize=64)
    def _font(size, bold=False, mono=False, medium=False, family=''):
        if family and family != 'sans':
            return skin_art.base_number_font(family, round(size), bold or medium)
        # 非主题数字与常规标签共用缓存；调用方更改字距前先复制。
        f = QFont()
        f.setFamilies(['Segoe UI', 'Microsoft YaHei UI'] if mono else ['Microsoft YaHei UI'])
        f.setPixelSize(max(7, int(round(size))))
        if bold or (medium and mono):
            f.setWeight(QFont.DemiBold)
        return f

    def _fit_font(self, text, width, size, **style):
        """常用内容用大字，长数值只在本列内缩小，不改变布局高度。"""
        if self.skin=='industrial':
            style['bold'] = True
        return self._fitted_font(text, width, size, scene=self.skin in _ANIMATED_NUMBERS, **style)

    @staticmethod
    @lru_cache(maxsize=256)
    def _fitted_font(text, width, size, scene=False, **style):
        font = HUDPainting._font(size, **style)
        while size > 9 and labels.advance(font, text, scene=scene) > width:
            size -= 1
            font = HUDPainting._font(size, **style)
        return font

    @staticmethod
    @lru_cache(maxsize=2)
    def _section_font(paper):
        f = QFont(HUDPainting._font(13, bold=True))
        if paper:
            available = set(QFontDatabase.families())
            f.setFamilies([family for family in ('Noto Serif SC', 'Source Han Serif SC')
                           if family in available] + ['Microsoft YaHei UI'])
        return f

    @staticmethod
    def _link(p, theme, font):
        industrial = theme['shell'] == 'industrial'
        f = QFont(font)
        f.setUnderline(industrial)
        p.setFont(f)
        p.setPen(QColor(theme['fg'] if industrial else theme['accent']))

    def _draw_status_dot(self, p: QPainter, cx: float, cy: float, color_hex: str, pulse: bool):
        if self.skin=='industrial':
            return steam.icon(p,'status',QPointF(cx,cy),13,color_hex)
        if self.skin=='forest':
            qt_scenes.forest.icon(p,'status',QPointF(cx,cy),13,color_hex)
            return
        if self.skin == 'cosmos':
            def pulse_star(painter, now):
                r = 4.7 + .65*math.sin(now*3) if now else 4.7
                qt_scenes.cosmos.star(painter,QPointF(cx,cy),r,color_hex)
            if pulse and self._scene.moving:
                self._scene.add(QRectF(cx-6,cy-6,12,12),pulse_star)
            else:
                pulse_star(p,0)
            return
        if self.skin == 'ocean':
            def dot(painter, now):
                painter.save()
                y = cy + (1.5*math.sin(now*3) if pulse and self._scene.enabled else 0)
                ocean.disk(painter, cx, y, 4.1, color_hex)
                ocean.disk(painter, cx-1.2, y-1.3, 1.45, 'white')
                painter.restore()
            if pulse and self._scene.moving:
                self._scene.add(QRectF(cx-6,cy-7,12,14), dot)
            else:
                dot(p, 0)
            return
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
        cur_x = x
        ghost = _qcolor(color_hex, 18)
        solid = QColor(color_hex)
        for ch in str(text).upper():
            glyph = GLYPHS.get(ch, GLYPHS['-'])
            for r, bits in enumerate(glyph):
                if self.skin == 'forest':
                    for run in re.finditer('1+', bits):
                        p.fillRect(QRectF(cur_x+run.start()*step, y+r*step, len(run[0])*step, step), solid)
                    continue
                for c, bit in enumerate(bits):
                    if bit == '1' or (step >= 3 and ch.isdigit()):
                        p.setBrush(solid if bit == '1' else ghost)
                        p.drawRoundedRect(
                            QRectF(cur_x + c * step, y + r * step, step - 0.4, step - 0.4), 0.7, 0.7
                        )
            cur_x += (len(glyph[0]) + 1) * step
        p.restore()
        return cur_x

    def _draw_icon(self, p: QPainter, kind: str, rect: QRectF, color: QColor, theme):
        if theme['shell']=='industrial':
            return steam.icon(p,kind,rect.center(),17,theme['fg'] if theme['dark'] and kind=='collapse' else None)
        if theme['icon_style']=='forest':
            return qt_scenes.forest.icon(p,kind,rect.center(),18)
        if theme['icon_style']=='cosmos':
            return qt_scenes.cosmos.icon(p,kind,rect.center(),17,color)
        if theme['icon_style'] == 'ocean':
            return ocean.icon(p, kind, rect.center(), 17, theme['accent'])
        cx, cy = rect.center().x(), rect.center().y()
        p.save()
        if theme['icon_style'] == 'pixel':
            skin_art.pixel_icon(p, kind, rect.center(), 12, color)
            p.restore()
            return
        pen = QPen(color, 2 if theme['icon_style']=='bold' else 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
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
        elif kind == 'settings':
            p.translate(cx, cy)
            p.drawEllipse(QPointF(0, 0), 4.7, 4.7)
            p.drawEllipse(QPointF(0, 0), 1.6, 1.6)
            for _ in range(8):
                p.drawLine(QPointF(0, -4.8), QPointF(0, -6.2))
                p.rotate(45)
        elif kind == 'collapse':
            d = 3.6
            p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
            p.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))
        p.restore()

    def _draw_card_shell(self, p: QPainter, w: float, h: float, radius: float, theme: dict, layout=None):
        if theme['shell'] in ('cosmos','forest','industrial'):
            self._scene.scenery(p,w,h,theme,radius==h/2,False,layout)
            return
        if theme['shell'] == 'ocean':
            pill = radius == h/2
            self._scene.scenery(p, w, h, theme, pill, False,layout)
            if not pill and not theme.get('scene_transparent'):
                depth = (layout.cost_title.top - ocean.COST_INSET) if (layout and layout.cost_title.height) else h
                self._scene.margins(p, w, depth, self._paint_snapshot['turn']['tool_active'])
            return
        if theme.get('scene_transparent'):
            return skin_scene.transparent_backdrop(p, w, h, theme, radius == h/2)
        if theme['shell'] != 'paper' or radius != 16:
            skin_art.shell(p, w, h, radius, theme)
            return
        # 只保留当前纸张底板，文字、命中区和动态数据始终重画。大缩放时避免缓存过大的位图。
        scale = p.deviceTransform().m11()
        key = (w, h, scale, theme['surface_alpha'])
        if w*h*scale*scale > 1200000 or scale <= 0:
            skin_art.shell(p, w, h, radius, theme)
            return
        cached = getattr(self, '_paper_shell', None)
        if cached is None or cached[0] != key:
            image = QPixmap(math.ceil(w*scale), math.ceil(h*scale))
            image.setDevicePixelRatio(scale)
            image.fill(Qt.transparent)
            with QPainter(image) as layer:
                layer.setRenderHint(QPainter.Antialiasing)
                skin_art.shell(layer, w, h, radius, theme)
            self._paper_shell = key, image
        p.drawPixmap(QPointF(0, 0), self._paper_shell[1])

    def _draw_toolbar(self, p: QPainter, w: float, y: float, theme: dict):
        items = [
            ('theme', f'切换主题（当前：{SKINS.get(self.skin, self.skin)}）'),
            ('settings', '设置（也可右键打开）'),
            ('collapse', '收起到小浮窗'),
        ]
        btn_size, gap = 22.0, 3.0
        start_x = w - 12.0 - len(items) * (btn_size + gap) + gap
        for idx, (action, tip) in enumerate(items):
            rect = QRectF(start_x + idx * (btn_size + gap), y, btn_size, btn_size)
            self._hit_regions.append((rect, action, tip))
            hovered = self._hover_target == action
            if hovered:
                self._draw_rounded_box(p, rect, 6, _qcolor(theme['hover_bg'], theme['hover_alpha'] + 16))
            color = QColor(theme['fg']) if hovered else _qcolor(theme['muted'], 225 if self.hover else 155)
            self._draw_icon(p, action, rect, color, theme)
        if self.update_available:
            start_x -= btn_size + gap
            self._paint_update_notice(p, QRectF(start_x, y, btn_size, btn_size))
        return start_x

    def _draw_resize_grips(self, p: QPainter, w: float, h: float, theme: dict):
        sea = theme['shell']=='ocean'
        if self.pin:
            if theme['shell']=='industrial':
                steam.icon(p,'lock',QPointF(w-10,h-11),14)
            if theme['shell']=='forest':
                qt_scenes.forest.icon(p,'lock',QPointF(w-12,h-11),14)
            if theme['shell']=='cosmos':
                qt_scenes.cosmos.icon(p,'lock',QPointF(w-10,h-11),13,theme['accent'])
            if sea:
                ocean.icon(p,'anchor',QPointF(w-10,h-11),14)
            return

        dragging = self.resize_state['corner'] if self.resize_state else None
        phase = getattr(self, '_resize_hover_phase', 0.0)
        pulse = 0.5 + 0.5 * math.sin(phase)

        def is_active(tag, key):
            return self._hover_target == tag or dragging == key

        # 透明圆角最外缘像素 alpha=0 会被 Windows 穿透，用最低非零 alpha 托住四角热区。
        if self._display_state == 'expanded':
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 1))
            for catch in (
                QRectF(0, 0, 20, 20),
                QRectF(w - 20, 0, 20, 8),
                QRectF(w - 10, 0, 10, 20),
                QRectF(0, h - 20, 20, 20),
                QRectF(w - 20, h - 20, 20, 20),
            ):
                p.drawRect(catch)
            p.restore()

            # 上下边：保留模块折叠/展开，全主题（含海洋）均补齐悬停高亮与动态反馈。
            for edge, y in (('top', 0.0), ('bottom', h - 10.0)):
                tag = 'resize-' + edge
                rect = QRectF(24, y, w - 48, 10)
                self._hit_regions.append((rect, tag, '上下拖动调整显示模块 · 双击显示全部已选模块'))
                active = is_active(tag, edge)
                span = 46.0 + 4.0 * pulse if active else 34.0
                ink = _qcolor(theme['accent'] if active else theme['muted'], round(225 + 30 * pulse) if active else 95)
                if active:
                    glow_rect = QRectF(w / 2 - span / 2 - 14, y + 0.5, span + 28, 9.0)
                    self._draw_rounded_box(p, glow_rect, 4.5, _qcolor(theme['accent'], round(34 + 26 * pulse)))
                if theme['shell'] == 'forest':
                    bw = round(48 if active else 40)
                    qt_scenes.forest.px(p, w / 2 - bw / 2, y + 3, bw, 4, '#2c6b41')
                    qt_scenes.forest.px(p, w / 2 - bw / 2, y + 3, bw, 2, theme['accent'] if active else theme['border_hi'])
                elif theme['shell'] == 'cosmos':
                    p.setPen(qt_scenes.cosmos.stroke(ink, 2.1 if active else 1.35))
                    qt_scenes.cosmos.line(p, w / 2 - span / 2, y + 5, w / 2 + span / 2, y + 5)
                elif sea:
                    amp = 2.0 + 0.5 * pulse if active else 1.4
                    wave_shift = math.sin(phase) * 3.0 if active else 0.0
                    wave_col = _qcolor(theme['accent'], 255 if active else 175)
                    p.strokePath(
                        ocean.wave(span, amp, 17).translated(w / 2 - span / 2 + wave_shift, y + 5),
                        ocean.stroke(wave_col, 2.25 if active else 1.45),
                    )
                else:
                    bh = 3.2 if active else 2.5
                    self._draw_rounded_box(p, QRectF(w / 2 - span / 2, y + 5 - bh / 2, span, bh), bh / 2, ink)
                if active:
                    # 悬停或拖动上下边时在波浪/横条两侧显示方向微箭头，明确可上下折叠。
                    p.save()
                    p.setPen(QPen(ink, 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    for side in (-1, 1):
                        ax = w / 2 + side * (span / 2 + 7.5)
                        ay = y + 5.0
                        dy = (-1.6 if edge == 'top' else 1.6) * (0.85 + 0.35 * pulse)
                        p.drawLine(QPointF(ax - 2.6, ay - dy * 0.4), QPointF(ax, ay + dy))
                        p.drawLine(QPointF(ax, ay + dy), QPointF(ax + 2.6, ay - dy * 0.4))
                    p.restore()

            # 左右边：支持直接水平拖拉等比缩放，热区完全避开内部卡片（pad=16）。
            for edge, rect, bx in (
                ('w', QRectF(0, 22, 10, max(12.0, h - 44)), 3.0),
                ('e', QRectF(w - 10, 22, 10, max(12.0, h - 44)), w - 5.5),
            ):
                tag = 'resize-' + edge
                self._hit_regions.append((rect, tag, '拖动等比缩放（也可 Ctrl+滚轮）'))
                active = is_active(tag, edge)
                if not (active or self.hover):
                    continue
                bar_h = (44.0 + 6.0 * pulse) if active else 24.0
                bar_w = 3.2 if active else 2.0
                bar_x = (2.5 if edge == 'w' else w - 2.5 - bar_w)
                bar_y = h / 2 - bar_h / 2
                if active:
                    glow_x = 0.5 if edge == 'w' else w - 8.5
                    self._draw_rounded_box(p, QRectF(glow_x, bar_y - 6, 8.0, bar_h + 12), 4.0,
                                           _qcolor(theme['accent'], round(34 + 26 * pulse)))
                bar_ink = _qcolor(theme['accent'] if active else theme['muted'], round(225 + 30 * pulse) if active else 90)
                self._draw_rounded_box(p, QRectF(bar_x, bar_y, bar_w, bar_h), bar_w / 2, bar_ink)

        # 四角等比缩放热区：保留 nw/se 原尺寸（不压占 anttrail），新增 sw 与外缘 L 形 ne（避让 × 按钮）。
        corners = [('nw', [QRectF(0, 0, 24, 22)]), ('se', [QRectF(w - 24, h - 22, 24, 22)])]
        if self._display_state == 'expanded':
            corners.extend([
                ('sw', [QRectF(0, h - 22, 24, 22)]),
                ('ne', [QRectF(w - 22, 0, 22, 8), QRectF(w - 11, 0, 11, 22)]),
            ])
        for corner, rects in corners:
            tag = 'resize-' + corner
            for rect in rects:
                self._hit_regions.append((rect, tag, '拖动等比缩放（也可 Ctrl+滚轮）'))
            active = is_active(tag, corner)
            if not (active or self.hover):
                continue
            alpha = round(225 + 30 * pulse) if active else 115
            p.save()
            # 将四角统一映射到左上角坐标系绘制，确保圆弧与折角方向在全部主题完全准确。
            tx = w if 'e' in corner else 0.0
            ty = h if 's' in corner else 0.0
            sx = -1.0 if 'e' in corner else 1.0
            sy = -1.0 if 's' in corner else 1.0
            p.translate(tx, ty)
            p.scale(sx, sy)
            if active:
                p.setPen(Qt.NoPen)
                p.setBrush(_qcolor(theme['accent'], round(36 + 28 * pulse)))
                p.drawEllipse(QPointF(8.5, 8.5), 8.5 + 1.2 * pulse, 8.5 + 1.2 * pulse)
            pen = QPen(
                _qcolor(theme['accent'] if active else theme['muted'], alpha),
                2.1 if active else 1.35,
                Qt.SolidLine,
                Qt.RoundCap,
                Qt.RoundJoin,
            )
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            reach = (13.5 + 1.5 * pulse) if active else 11.0
            inset = 4.5
            if sea or theme['shell'] == 'cosmos':
                # 贴合圆角内轮廓的 90° 弧线（左上角为 90°→180°），方向准确且清晰可见。
                arc_r = reach - inset
                p.drawArc(QRectF(inset, inset, arc_r * 2, arc_r * 2), 95 * 16, 80 * 16)
                if active:
                    inner_r = max(3.5, arc_r - 3.5)
                    p.drawArc(QRectF(inset + 3.5, inset + 3.5, inner_r * 2, inner_r * 2), 100 * 16, 70 * 16)
            else:
                path = QPainterPath(QPointF(inset, reach))
                path.lineTo(inset, inset + 3.0)
                path.quadTo(inset, inset, inset + 3.0, inset)
                path.lineTo(reach, inset)
                p.drawPath(path)
                if active:
                    p.drawLine(QPointF(inset + 4.2, inset + 8.8), QPointF(inset + 8.8, inset + 4.2))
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

        # 顶部状态已标明错误，底部只强调可以采取的操作。
        self._draw_rounded_box(p, rect, 7, _qcolor(theme['tile'], theme['tile_alpha']))
        btn_label = fb['action_label'] or '重读'
        p.setFont(self._font(12, bold=True))
        bw = QFontMetricsF(p.font()).horizontalAdvance(btn_label) + 14.0
        brect = QRectF(rect.right() - bw - 5.0, rect.top() + 4.5, bw, 19.0)
        if hovered:
            self._draw_rounded_box(p, brect, 5, _qcolor(accent, 32))
        p.setPen(QColor(accent))
        p.drawText(brect, Qt.AlignCenter, btn_label)

        # Message text on left
        p.setFont(self._font(12))
        p.setPen(QColor(theme['fg']))
        msg_rect = QRectF(rect.left() + 10.0, rect.top(), brect.left() - rect.left() - 16.0, rect.height())
        elided = QFontMetricsF(p.font()).elidedText(fb['message'], Qt.ElideRight, msg_rect.width())
        p.drawText(msg_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)

    def _small_probe_badge(self):
        probe = self._latest_probe()
        state = probe.lamp if probe else 'idle'
        if state == 'idle':
            if self._demo_mode:
                return self.ui('示例判定'), 'likely_match'
            return None
        label = {'match': '模型一致', 'likely_match': '模型一致', 'mismatch': '模型不一致',
                 'likely_mismatch': '疑似不一致', 'retry': '可重试', 'uncertain': '模型存疑'}[state]
        return self.ui(label), state

    @staticmethod
    def _badge_width(narrow):
        return 22 if narrow else 28

    def _paint_small_probe(self, p, badge, left, cy, narrow=False, *, inline=False):
        text, state = badge
        width = self._badge_width(narrow)
        height = 20 if narrow else 22 if inline else 28
        rect = QRectF(left, cy-height/2, width, height)
        theme = self._frame_theme()
        color = probe_ink(self.composer_background, state) if inline else self._lamp_color(state, theme)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, theme['shell'] != 'forest')
        p.translate(rect.center())
        extent = {'industrial': 38, 'forest': 32, 'ocean': 30, 'cosmos': 26}.get(theme['shell'], 25)
        scale = min(height / extent, width / 32 if theme['shell'] == 'cosmos' else 1)
        p.scale(scale, scale)
        self._paint_probe_lamp(p, QPointF(), state, theme, color)
        p.restore()
        self._hit_regions.append((rect, 'expand-pill', text))

    def _paint_update_notice(self, p, rect):
        if self.skin=='industrial' and not (self.composer_strip and self._display_state=='pill'):
            steam.icon(p,'update',rect.center(),18)
            self._hit_regions.append((rect,'update-notice',f"发现新版本 v{self.update_available['version']} · 点击查看"))
            return
        if self.skin == 'forest' and not (self.composer_strip and self._display_state=='pill'):
            qt_scenes.forest.icon(p,'update',rect.center(),18)
            self._hit_regions.append((rect,'update-notice',f"发现新版本 v{self.update_available['version']} · 点击查看"))
            return
        if self.skin == 'cosmos' and not (self.composer_strip and self._display_state=='pill'):
            qt_scenes.cosmos.icon(p,'satellite',rect.center(),18,qt_scenes.cosmos.ICE)
            self._hit_regions.append((rect,'update-notice',f"发现新版本 v{self.update_available['version']} · 点击查看"))
            return
        if self.skin == 'ocean' and not (self.composer_strip and self._display_state=='pill'):
            def bottle(painter,now):
                ocean.icon(painter,'bottle',rect.center(),19,phase=now)
            if self._scene.moving:
                self._scene.add(rect.adjusted(-2,-2,2,2),bottle)
            else:
                bottle(p,0)
            self._hit_regions.append((rect,'update-notice',f"发现新版本 v{self.update_available['version']} · 点击查看"))
            return
        # 图标与点击区域分开，保留易点的热区，不增加浮窗尺寸。
        p.save()
        p.translate(rect.center())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#0758c4' if self._hover_target == 'update-notice' else '#1670e8'))
        p.drawEllipse(QPointF(0, 0), 8, 8)
        p.setPen(QPen(QColor('#ffffff'), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(0, -4), QPointF(0, 1.5))
        p.drawLine(QPointF(-2.8, -1), QPointF(0, 1.8))
        p.drawLine(QPointF(2.8, -1), QPointF(0, 1.8))
        p.drawLine(QPointF(-3.5, 4), QPointF(3.5, 4))
        p.restore()
        tip = f"发现新版本 v{self.update_available['version']} · 点击查看"
        self._hit_regions.append((rect, 'update-notice', tip))

    def _rate_tip(self, turn):
        if turn.get('first_wait'):
            return '等待首包 · ' + turn['wait_text'] + '\n收到本轮首笔有效用量后显示速率。'
        timing = turn.get('timing', {})
        def speed(value):
            return f'{value:.2f} tok/s' if value is not None else '—'
        lines = [f"模型均速 ≈  {speed(turn.get('model_rate'))}", f"综合吞吐  {speed(turn.get('total_rate'))}"]
        if turn.get('output_state'):
            lines.insert(0, '回答文字正在增加，显示最近一次测速。' if turn['output_state'] == 'render'
                         else '等待用量更新，保留最近一次测速。')
        if turn.get('sample_age_ms') is not None:
            lines.append(f"距上次输出记录  {short_duration(turn['sample_age_ms'])}")
        if turn.get('output_tokens') is not None:
            lines.append(f"输出 Token  {turn['output_tokens']:,}")
        if timing.get('elapsed_ms'):
            lines.append(f"本轮用时  {short_duration(timing['elapsed_ms'])}  ·  模型用时 ≈ {short_duration(timing.get('model_ms'))}")
        if turn.get('tool_active'):
            names = ', '.join(timing['tool_names'])
            lines.insert(0, f"正在执行 ×{timing['tool_count']}  {names}  {short_duration(timing['tool_elapsed_ms'])}")
            if timing.get('tool_wait') and turn.get('basis') == 'model' and turn.get('speed_numeric') is not None:
                lines.append('等待工具，保留最近读数')
        if turn.get('fallback'):
            lines.append('工具计时不完整，显示综合吞吐')
        elif timing.get('elapsed_ms') and timing.get('tool_ms') is not None:
            lines.append(f"工具等待  {short_duration(timing.get('tool_ms'))}  ·  "
                         f"{100*(timing.get('tool_ms') or 0)/timing['elapsed_ms']:.1f}%")
        if turn.get('generation_ms'):
            lines.append(f"已配对输出  {turn['timed_output']:,} Token  /  {short_duration(turn['generation_ms'])}")
            lines.append('按可观测生成区间估算，排除各次首包等待')
        else:
            if turn.get('estimate_tokens') and turn.get('basis') == 'model':
                lines.append(f"首批后增量  {turn['estimate_tokens']:,} Token  /  {short_duration(turn['estimate_ms'])}")
            elif turn.get('estimate_ms') and turn.get('basis') == 'model':
                lines.append('生成记录不足，按非工具耗时估算' + '  ·  ' + short_duration(turn['estimate_ms']))
            lines.append('仍含网络及调度时间')
        return '\n'.join(lines)

    def _paint_speed_marker(self, p, x, y, size, theme, turn, ink):
        # 字号和数字坐标只取决于数值。波浪号、扳手共用左侧的固定方格。
        if theme['shell'] in ('ocean','cosmos','forest','industrial') and (turn.get('tool_active') or turn.get('output_state')):
            self._paint_activity(p,x,y,size,theme,turn)
        elif turn.get('tool_active'):
            self._paint_wrench(p, x, y, size, theme)
        elif turn.get('output_state'):
            self._paint_output(p, x, y, size, theme, turn['output_state'])
        elif turn.get('dragon') and self.display_options.get('wait_style','dragon') == 'dragon':
            self._paint_dragon(p, QRectF(x,y-size/2,size,size),theme,turn['dragon'])
        elif turn['speed_value'].startswith('~'):
            if self.skin=='industrial':
                # 完整面板的估算标记已移到表盘内。胶囊仍需标明近似值。
                if self._display_state != 'pill':
                    return
                p.save()
                p.setPen(QColor(ink))
                p.setFont(self._font(13,bold=True))
                p.drawText(QRectF(x,y-size/2,size,size),Qt.AlignCenter,'≈')
                p.restore()
                return
            if theme['shell']=='cosmos' and self.display_options.get('constellation_digits',True):
                return qt_scenes.cosmos.icon(p,'pulse',QPointF(x+size/2,y),size,ink)
            if theme['shell']=='ocean':
                return ocean.icon(p,'crest',QPointF(x+size/2,y),size,ink)
            if theme['shell']=='forest':
                return qt_scenes.forest.sprite(p,qt_scenes.forest.art.DIGITS['~'],qt_scenes.forest.art.DIGIT_COLORS,x+size/2,y,size)
            elif theme['icon_style'] == 'pixel':
                skin_art.pixel_icon(p, 'tilde', QPointF(x+size/2, y), size, ink)
                return
            p.save()
            p.translate(x, y)
            p.scale(size/20, size/20)
            path = QPainterPath(QPointF(2, 1.4))
            path.cubicTo(7, -7, 13, 7, 18, -1.4)
            p.setPen(QPen(QColor(ink), 2.8, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.restore()

    def _paint_dragon(self, p, box, theme, mood):
        """绘制同一张圆脸，只切换眼口、手势和头顶符号。小图保留轮廓和眼神。"""
        tiny = box.width() < 30
        animate = (self.display_options.get('dragon_motion', True) and mood not in ('cheer', 'surprise')
                   and (theme['shell'] not in ('ocean','cosmos','forest','industrial') or self._scene.enabled))
        t = time.monotonic() if animate else 0
        ink = QColor(self.display_options.get('dragon_ink', '#28243d'))
        mark = QColor(trend_color(self.display_options, theme, 'ring_color'))
        lilac, skin = QColor('#ccc2ff'), QColor('#fff3e6')
        weight = 2.35 if tiny else 1.45

        def pen(color, width):
            return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

        def shape(fill, start, *segments):
            path = QPainterPath(QPointF(*start))
            for segment in segments:
                if len(segment) == 2:
                    path.lineTo(*segment)
                else:
                    path.quadTo(*segment)
            p.setBrush(fill)
            p.drawPath(path)

        def oval(color, x, y, rx, ry):
            p.setBrush(color)
            p.drawEllipse(QPointF(x, y), rx, ry)

        p.save()
        p.setClipRect(box, Qt.IntersectClip)
        p.translate(box.left(), box.top())
        p.scale(box.width()/48, box.height()/48)
        p.save()
        p.translate(23, 26)
        tilt = {'listen': 3, 'think': -4, 'puzzle': -10, 'sleepy': 5}.get(mood, 0)
        p.rotate(tilt + 2.5*math.sin(2*t))
        p.translate(-23, -26 + (1 if mood == 'sleepy' else 0))

        # 银白蓬发、向内卷的小角、两侧耳尖。用同一套坐标画各档尺寸。
        hair = QLinearGradient(0, 12, 0, 45)
        hair.setColorAt(0, QColor('#fffefe'))
        hair.setColorAt(1, QColor('#d4cbff'))
        outline = pen(ink, weight)
        p.setPen(outline)
        shape(hair, (23, 8), (4, 8, 4, 26), (4, 36, 1, 39), (4, 41, 9, 40),
              (7, 44), (15, 45, 23, 43), (31, 45, 39, 44), (37, 40),
              (42, 41, 45, 39), (42, 35, 42, 26), (42, 8, 23, 8))
        for flip in (False, True):
            p.save()
            if flip:
                p.translate(46, 0)
                p.scale(-1, 1)
            shape(lilac, (9, 20), (1, 14, 8, 5), (8, 11, 16, 13), (9, 20))
            if not tiny:
                p.drawLine(QPointF(6, 13), QPointF(10, 11))
                shape(skin, (9, 29), (1, 25), (2, 33, 10, 34))
            p.restore()
        oval(skin, 23, 28, 16.5, 14)
        shape(hair, (6, 30), (1, 11, 20, 9), (40, 6, 40, 29), (35, 25, 31, 18),
              (32, 21, 31, 23), (25, 22, 22, 16), (22, 21, 17, 23),
              (18, 19), (12, 24, 10, 23), (9, 28, 6, 30))
        if not tiny:
            p.setPen(pen(lilac, 1.7))
            p.drawLine(QPointF(11, 17), QPointF(15, 14))
            p.drawLine(QPointF(28, 13), QPointF(32, 15))

        # 分开绘制瞳孔和高光。闭眼时只画弧线，保留小尺寸表情的可读性。
        blink = animate and t % 3.35 < .23
        look = 1.1*math.sin(t*1.5) if mood in ('think', 'puzzle') else 0
        for x in (15.5, 30.5):
            p.setPen(Qt.NoPen)
            oval(QColor('#ffa5aa'), x-3 if x<23 else x+3, 34.5, 3, 1.6)
            if mood in ('cheer', 'sleepy') or blink:
                p.setPen(pen(ink, weight+.7))
                shape(Qt.NoBrush, (x-3.5,29), (x,22 if mood=='cheer' else 34,x+3.5,29))
            else:
                cx = x+look
                oval(ink,cx,28.5,4.5,5.4)
                oval(QColor('#926be6'),cx,29.7,3.3,3.65)
                if not tiny:
                    oval(QColor('#decaff'),cx,31.5,2.3,1.25)
                oval(Qt.white,cx-1,26.6,1.55,1.55)
        p.setPen(pen(ink, weight))
        if mood in ('surprise','cheer'):
            oval(QColor('#ff899a'),23,35,2.6,2 if mood=='cheer' else 2.8)
        elif mood == 'listen':
            shape(Qt.NoBrush,(20,34),(21,36,23,34),(25,36,26,34))
        else:
            shape(Qt.NoBrush,(21,35),(23,33,25,35))
        if not tiny:
            if mood in ('think','puzzle'):
                shape(skin,(17,43),(17,38,21,38),(25,36),(28,36,26,39),(22,43))
                p.setBrush(lilac)
                p.drawRoundedRect(QRectF(15,41,10,4),2,2)
            elif mood in ('cheer','listen'):
                for x in (12,34):
                    oval(skin,x,36 if mood=='cheer' else 41,3.8,3.8)
        p.restore()

        p.setPen(pen(mark,3.2))
        if mood == 'puzzle':
            shape(Qt.NoBrush,(36,5),(38,1,42,3),(47,6,41,9),(40,10,40,12))
            p.drawPoint(QPointF(40,16))
        elif mood == 'surprise':
            p.drawLine(QPointF(23,2),QPointF(23,7))
            p.drawPoint(QPointF(23,11))
        elif mood == 'sleepy':
            shape(Qt.NoBrush,(33,3),(41,3),(33,11),(41,11))
        elif mood == 'cheer':
            p.setPen(Qt.NoPen)
            shape(QColor('#ffc547'),(23,0),(25,4),(30,5),(25,7),(23,11),(21,7),(16,5),(21,4))
        else:
            p.setPen(Qt.NoPen)
            for i in range(3):
                a = .5+.5*math.sin(t*4.5-i*1.6) if animate else 1
                oval(_qcolor(mark,90+165*a),16+7*i,5-2*a,2.3,2.3)
        p.restore()

    def _spinning_rate(self, snap):
        if self.skin != 'industrial' or self.display_options.get('wait_style','dragon') != 'dragon':
            return False
        turn = snap.get('turn', {})
        return bool(turn.get('first_wait') or (turn.get('active') and turn.get('speed_numeric') is None
                    and snap.get('header', {}).get('status_code') in ('waiting','tool')))

    def _inline_drums(self, p, box):
        options = self.display_options
        moving = options.get('steam_motion',options.get('margin_motion',True)) and options.get('drum_motion',True)
        if moving and skin_scene.motion_allowed():
            self._activity_box = box
            steam.waiting(p,box.adjusted(3,3,-3,-3),time.monotonic())
        else:
            steam.waiting(p,box.adjusted(3,3,-3,-3),None)

    def _paint_activity(self, p, x, y, size, theme, turn):
        if theme['shell'] in ('ocean','cosmos','forest','industrial'):
            sky = theme['shell']=='cosmos'
            scene = self._scene
            box = QRectF(x,y-size/2,size,size)
            style = self.display_options.get('wait_style','dragon')
            if turn.get('first_wait') and style == 'timer':
                return
            def paint(painter,now):
                if turn.get('tool_active') and theme['shell']=='industrial':
                    steam.icon(painter,'tool',box.center(),size,trend_color(self.display_options,theme,'wrench_color'),now)
                elif turn.get('tool_active') and theme['shell']=='forest':
                    ink=trend_color(self.display_options,theme,'wrench_color')
                    qt_scenes.forest.icon(painter,'tool',box.center(),size,ink,now)
                elif turn.get('tool_active'):
                    draw_icon = qt_scenes.cosmos.icon if sky else ocean.icon
                    draw_icon(painter,'dish' if sky else 'crab',box.center(),size,trend_color(self.display_options,theme,'wrench_color'),now)
                elif turn.get('output_state'):
                    self._paint_output(painter,x,y,size,theme,turn['output_state'])
                elif style=='ring':
                    ink = trend_color(self.display_options,theme,'ring_color')
                    if theme['shell']=='industrial':
                        steam.icon(painter,'status',box.center(),size*.8,ink,now)
                    elif theme['shell']=='forest':
                        qt_scenes.forest.waiting(painter,box.center(),size,now)
                    elif sky:
                        qt_scenes.cosmos.icon(painter,'waiting',box.center(),size,ink,now)
                    else:
                        ocean.waiting(painter,box,ink,now)
                else:
                    self._paint_dragon(painter,box,theme,turn.get('dragon') or 'think')
            if scene.enabled and not (turn.get('first_wait') and style=='dragon' and not self.display_options.get('dragon_motion',True)):
                scene.add(box.adjusted(-2,-2,2,2),paint)
            else:
                paint(p,0)
            return
        if turn.get('output_state'):
            self._paint_output(p, x, y, size, theme, turn['output_state'])
            return
        if not turn.get('first_wait'):
            self._paint_wrench(p, x, y, size, theme)
            return
        # 等待图标与扳手共用局部刷新计时器，纯计时模式不产生动画帧。
        style = self.display_options.get('wait_style','dragon')
        if style == 'timer':
            return
        box = QRectF(x, y-size/2, size, size)
        if style == 'dragon':
            if self.display_options.get('dragon_motion', True):
                self._activity_box = box
            self._paint_dragon(p,box,theme,turn.get('dragon') or 'think')
            return
        self._activity_box = box
        ink = trend_color(self.display_options, theme, 'ring_color')
        pulse = (1-math.cos(time.monotonic()*math.tau/1.8)) / 2
        p.save()
        p.translate(x+size/2, y)
        p.setPen(Qt.NoPen)
        p.setBrush(_qcolor(ink, 20+32*pulse))
        radius = size*(.36+.12*pulse)
        p.drawEllipse(QPointF(), radius, radius)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_qcolor(ink, 147+108*pulse), max(1.5, size*.085)))
        radius = size*(.24+.10*pulse)
        p.drawEllipse(QPointF(), radius, radius)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ink))
        p.drawEllipse(QPointF(), size*.085, size*.085)
        p.restore()

    def _paint_output(self, p, x, y, size, theme, state):
        # 固定区域局部重绘，不从动画反推速度。
        self._activity_box = QRectF(x, y-size/2, size, size)
        p.save()
        p.translate(x, y-size/2)
        p.scale(size/18, size/18)
        color = trend_color(self.display_options, theme, 'render_color')
        phase = 0 if theme['shell'] in ('ocean','cosmos','forest','industrial') and not self._scene.enabled else time.monotonic() % 1.2 / 1.2
        if state == 'render':
            p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(2, 4), QPointF(15, 4))
            p.drawLine(QPointF(2, 9), QPointF(12, 9))
            end = 3 + int(phase*6)*2
            p.drawLine(QPointF(2, 14), QPointF(end, 14))
            p.drawLine(QPointF(end+2, 12), QPointF(end+2, 16))
        else:
            p.setPen(Qt.NoPen)
            for i in range(3):
                p.setBrush(_qcolor(color, 80 if i != int(phase*3) else 245))
                p.drawEllipse(QPointF(3+6*i, 9), 1.7, 1.7)
        p.restore()

    def _paint_wrench(self, p, x, y, size, theme):
        # 绕手柄轻摆，一秒一个周期。图标完全留在单独的重绘区域内。
        self._activity_box = QRectF(x, y-size/2, size, size)
        p.save()
        p.translate(x + size/2, y)
        p.scale(size/18, size/18)
        p.rotate(12 * math.sin(time.monotonic()*math.tau))
        color = QColor(trend_color(self.display_options, theme, 'wrench_color'))
        p.setPen(QPen(color, 3.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(-4.5,4.5), QPointF(2,-2))
        p.setPen(QPen(color, 1.7))
        p.drawEllipse(QPointF(-4.5,4.5), 1.9, 1.9)
        head = QPainterPath(QPointF(3.8,-7))
        head.cubicTo(-2.3,-7.7,-2.1,1.4,3.9,.5)
        head.quadTo(7.9,0,7,-3.9)
        head.lineTo(4.2,-1.9)
        head.lineTo(2,-4.1)
        head.closeSubpath()
        p.fillPath(head,color)
        p.restore()

    def _paint_composer_strip(self, p, w, h, snap):
        strip = self.composer_strip
        speed, pace, waiting = snap['composer']
        narrow = strip.logical_width != strip.wide
        hidden = snap.get('mini_hidden', ())
        if 'speed' in hidden:
            speed, waiting = '', False
        if 'pace' in hidden or (narrow and speed):
            pace = ''
        primary, secondary = composer_inks(self.composer_background)
        p.fillRect(QRectF(0, 0, w, h), _qcolor(self.composer_background, 1))
        badge = None if 'fingerprint' in hidden else self._small_probe_badge()
        if not (speed or pace or badge):
            speed = self.ui('待抽检' if 'fingerprint' not in hidden else '暂无额度')
        right = strip.dots_x if waiting or (not badge and not hidden) else w-2
        if self.update_available:
            right = strip.dots_x if waiting else w
            self._paint_update_notice(p, QRectF(right-20, (h-20)/2, 20, 20))
            right -= 22
            if narrow and waiting:
                badge = None
        gap = 3 if narrow else 4
        left = 1 + self._badge_width(narrow) + gap if badge else 1
        turn = snap.get('turn', {})
        if speed and not waiting and turn.get('fallback'):
            speed = speed.replace(' tok/s', ' ' + self.ui('综合'))
        activity = (turn.get('tool_active') or turn.get('first_wait') or turn.get('provisional')
                    or turn.get('dragon') or turn.get('speed_numeric') is not None)
        icon = 0
        spinning = speed and not waiting and self._spinning_rate(snap)
        if speed and activity and not spinning and (not waiting or turn.get('dragon') == 'surprise'):
            if turn.get('first_wait'):
                icon = 0 if self.display_options.get('wait_style')=='timer' else (20 if narrow else 24)
            else:
                icon = 13 if narrow else 16
            speed = speed.removeprefix('~')
        # 有读数时预留符号位；提示词在固定起点绘制，位数变化只影响速度列。
        if speed and activity:
            left += max(icon, 13 if narrow else 16)
        font = _inline_speed_font()
        speed_slot = QFontMetricsF(font).horizontalAdvance('88.8 tok/s') if speed else 0
        pace_width = 0
        if pace or (speed and not narrow and 'pace' not in hidden):
            space = max(0, right - left - speed_slot - gap)
            if not badge:
                space = min(75 if not speed else 64, space)
            for size in (13, 12, 11, 10):
                pace_font = self._font(size)
                pace_width = QFontMetricsF(pace_font).horizontalAdvance(pace)
                if pace_width <= space:
                    break
            if pace_width > space:
                pace = QFontMetricsF(pace_font).elidedText(pace, Qt.ElideRight, int(space))
                pace_width = QFontMetricsF(pace_font).horizontalAdvance(pace)
            right -= space + gap
        if not badge:
            left = max(left, right - speed_slot)
        available = right-left
        while font.pixelSize() > 10 and QFontMetricsF(font).horizontalAdvance(speed) > available:
            font.setPixelSize(font.pixelSize()-1)
        metrics = QFontMetricsF(font)
        if metrics.horizontalAdvance(speed) > available:
            speed = speed.replace(' tok/s', ' t/s')
            if metrics.horizontalAdvance(speed) > available:
                speed = speed.removesuffix(' t/s')
        p.setFont(font)
        p.setPen(QColor(secondary if icon and turn.get('tool_active') else primary))
        speed_width = metrics.horizontalAdvance(speed)
        x = left
        if badge:
            self._paint_small_probe(p, badge, 1, h/2, narrow, inline=True)
        if spinning:
            box = QRectF(x-8,0,min(72,available+8),h)
            self._inline_drums(p,box)
            self._hit_regions.append((box,'expand-pill',self._rate_tip(turn)))
        elif speed:
            if icon:
                inline_theme = hud_theme('obsidian') if self.skin in ('ocean','cosmos','forest','industrial') else self._active_theme()
                if turn.get('first_wait'):
                    self._paint_activity(p, x-icon, h/2, icon, inline_theme, turn)
                else:
                    self._paint_speed_marker(p,x-icon,h/2,icon-1,inline_theme,turn,primary)
            if turn:
                self._hit_regions.append((QRectF(x-icon,0,speed_width+icon,h),'expand-pill',self._rate_tip(turn)))
            baseline = h/2 + _optical_baseline(font, '88.8 tok/s')
            p.drawText(QPointF(x, baseline), speed)
        if pace:
            p.setFont(pace_font)
            p.setPen(QColor(pace_ink(self.composer_background, snap['lowest_quota'], self._active_theme())))
            p.drawText(QPointF(right+gap, h/2 + _optical_baseline(pace_font, pace)), pace)
        if waiting:
            p.setFont(self._font(12))
            p.setPen(QColor(secondary))
            p.drawText(QPointF(strip.dots_x, h/2+4), self.composer_dots)

    # --- State 1: Pill HUD ---
    def _paint_pill(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, h / 2.0, theme)
        cy = h / 2.0
        self._draw_status_dot(p, 19.0, cy, self._tone_color(theme, snap['header']['status_tone']),
                              snap['header']['pulse'])
        hidden = self.display_options['mini']
        badge = None if 'fingerprint' in hidden else self._small_probe_badge()
        left = 30
        if 'fingerprint' not in hidden:
            if badge:
                self._paint_small_probe(p, badge, left, cy)
            left += self._badge_width(False) + 5
        speed = snap['turn']['speed_value'].removeprefix('~')
        active = snap['turn'].get('tool_active') and 'speed' not in hidden
        featured = theme['shell'] in _FEATURED_SHELLS
        # 精选主题浮窗不再附带 tok/s 单位字符，仅在回退综合吞吐时保留语义标签。
        unit = self.ui('综合') if snap['turn'].get('fallback') else ('' if featured else 'tok/s')
        ink = theme['muted'] if active else theme['fg']
        start = left
        # 分隔线与右侧提示固定，左侧的计时、速度和工具共用一格。
        sep_x = left if 'speed' in hidden else w - (32 if 'pace' in hidden else 86)
        spinning = self._spinning_rate(snap)
        if (spinning or snap['turn'].get('first_wait')) and 'speed' not in hidden:
            if not spinning and self.display_options.get('wait_style')!='timer':
                self._paint_activity(p,left,cy,27,theme,snap['turn'])
                left += 30
        elif 'speed' not in hidden:
            self._paint_speed_marker(p, left, cy, 17, theme, snap['turn'], ink)
            left += 18
        if 'speed' not in hidden:
            space = sep_x - left - 3
            if spinning:
                self._scene.spin(p,QRectF(left+3,cy-9,min(67,space-6),18))
            elif snap['turn'].get('first_wait'):
                text = snap['turn']['wait_text']
                p.setFont(self._fit_font(text, space, 14, medium=True, mono=True, family=theme['numeric']))
                p.setPen(QColor(theme['fg']))
                p.drawText(QRectF(left,0,space,h), Qt.AlignVCenter | Qt.AlignLeft, text)
            elif skin_art.use_segments(theme, speed):
                skin_art.seven_segment(p, QRectF(left, cy-8, space-(30 if unit else 2), 16), speed, ink)
                if unit:
                    p.setFont(self._fit_font(unit,28,10,mono=True, family=theme['numeric']))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(QRectF(sep_x-31, 0, 28, h), Qt.AlignVCenter | Qt.AlignLeft, unit)
            elif theme.get('pixel_digits') and space >= digit_cells(speed)+(17 if unit else 1):
                # Keep the 5×7 bitmap readable at the narrowest width, including three-digit rates.
                label = 'tok/S' if theme['shell']=='forest' and unit=='tok/s' else unit
                unit_w = 29 if label else 0
                cells = max(1,digit_cells(speed))
                step = min(2, (space-unit_w-1)/cells)
                p.save()
                p.translate(left,cy-7)
                p.scale(step/2,1)
                self._draw_pixel_number(p,0,0,speed,2,theme['green'])
                p.restore()
                if label:
                    p.setFont(self._fit_font(label,unit_w,10,mono=True,family=theme['numeric']))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(QRectF(left+cells*step+1,0,unit_w,h), Qt.AlignVCenter | Qt.AlignLeft,label)
            else:
                text = f'{speed} {unit}' if unit else speed
                style = theme['digit_style']
                font = _inline_speed_font() if style == 'sans' else skin_art.number_font(style, 15, text, space)
                while font.pixelSize() > 9 and QFontMetricsF(font).horizontalAdvance(text) > space:
                    font.setPixelSize(font.pixelSize()-1)
                p.setFont(font)
                p.setPen(QColor(ink))
                top = cy + _optical_baseline(font, '88.8 tok/s' if unit else '88.8') - QFontMetricsF(font).ascent()
                p.drawText(QRectF(left, top, space+1, h), Qt.AlignTop | Qt.AlignLeft, text)
            self._hit_regions.append((QRectF(start,0,sep_x-start,h),'expand-pill',self._rate_tip(snap['turn'])))
        sec = snap['pill_secondary']
        quota = snap['lowest_quota']
        if 'pace' in hidden and sec.get('action'):
            self._hit_regions.append((QRectF(10, 8, 18, h-16), sec['action'], sec['text']))
            sec = None
        elif 'pace' in hidden:
            sec = None
        elif quota and quota['pace_label'] and not sec.get('action'):
            sec = dict(text=quota['pace_label'], pace_gap=quota['pace_gap'], tone='quota')
        if sec is None and 'speed' in hidden and not badge:
            sep_x = 30
            sec = dict(text=self.ui('待抽检'), tone='muted')
        if sec:
            if sep_x > 30:
                p.setPen(QPen(_qcolor(theme['border'], max(34, theme['border_alpha'])), 1.0))
                p.drawLine(QPointF(sep_x, 11.0), QPointF(sep_x, h - 11.0))
            chip_rect = QRectF(sep_x + 5, 8.0, w - 32 - sep_x, h - 16.0)
            ink = (quota_color(sec['pace_gap'], theme['dark'], theme.get('quota')) if 'pace_gap' in sec
                   else self._tone_color(theme, sec['tone']))
            if sec.get('action'):
                self._hit_regions.append((chip_rect, sec['action'], '点击处理异常'))
                self._draw_rounded_box(p, chip_rect, 7.0, _qcolor(ink, 36), _qcolor(ink, 110), 1.0)
            p.setFont(self._fit_font(sec['text'], chip_rect.width()-2, 12, medium=bool(sec.get('action'))))
            p.setPen(QColor(ink if sec['tone'] != 'muted' else theme['muted']))
            elided = QFontMetricsF(p.font()).elidedText(sec['text'], Qt.ElideRight, int(chip_rect.width()-2))
            top = cy + _optical_baseline(p.font(), elided) - QFontMetricsF(p.font()).ascent()
            p.drawText(chip_rect.translated(0, top - chip_rect.top()), Qt.AlignTop | Qt.AlignHCenter, elided)

        # Subtle expand chevron on right
        chev_rect = QRectF(w - 26.0, 8.0, 18.0, h - 16.0)
        if self.update_available:
            self._paint_update_notice(p, chev_rect)
            return
        self._hit_regions.append((chev_rect, 'expand-pill', '单击展开详情面板'))
        if theme['shell'] == 'forest':
            qt_scenes.forest.sprite(p, ('..##..', '.####.', '##..##'), {'#':theme['muted']},
                          chev_rect.center().x(), cy, 12)
            return
        p.setPen(QPen(_qcolor(theme['muted'], 185), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx, cy2 = chev_rect.center().x(), chev_rect.center().y()
        p.drawLine(QPointF(cx - 3.2, cy2 + 1.5), QPointF(cx, cy2 - 1.8))
        p.drawLine(QPointF(cx, cy2 - 1.8), QPointF(cx + 3.2, cy2 + 1.5))

    def _paint_brand(self, p, rect, theme):
        notice = self._toast_text if time.monotonic() < self._toast_until else ''
        tip = '位置已锁定，右键可解锁' if self.pin else '拖动移动面板'
        self._hit_regions.append((rect, 'drag-title', notice or tip))
        if notice:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['muted']))
            message = QFontMetricsF(p.font()).elidedText(notice, Qt.ElideRight, rect.width())
            p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, message)
            return
        size = 12
        style = 'serif' if theme['shell']=='cosmos' else theme['digit_style']
        font = skin_art.number_font(style, size, HUD_NAME, rect.width(), scene=theme['shell'] in _ANIMATED_NUMBERS)
        if theme['shell'] == 'industrial':
            font.setStretch(87)
            font.setLetterSpacing(QFont.PercentageSpacing, 104)
        elif theme['shell'] == 'chamfer':
            font.setLetterSpacing(QFont.PercentageSpacing, 112)
            while font.pixelSize()>9 and QFontMetricsF(font).horizontalAdvance(HUD_NAME)>rect.width():
                font.setPixelSize(font.pixelSize()-1)
        p.setFont(font)
        p.setPen(_qcolor(theme['accent'], 200) if theme['shell']=='chamfer' else QColor(theme['muted']))
        if theme['shell']=='forest' and theme['dark']:
            p.setPen(QColor(theme['ink']))
            p.drawText(rect.translated(1,1), Qt.AlignVCenter | Qt.AlignLeft, HUD_NAME)
            p.setPen(QColor(theme['fg']))
        p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, HUD_NAME)

    @staticmethod
    def _draw_compaction_dot(p, center, color):
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(center, 3.5, 3.5)
        p.restore()

    def _stat_text(self, p, rect, flags, text):
        if self.skin == 'cosmos' and self.display_options.get('constellation_digits', True):
            qt_scenes.cosmos.draw_stat(p, rect, flags, text)
        else:
            p.drawText(rect, flags, text)

    def _paint_context(self, p, box, snap, theme, fill, border):
        ctx = snap['context_window']
        expanded = self.context_open and bool(ctx)
        rows = context_rows(snap, theme['dark'], theme)
        mix = snap.get('context_mix')
        skin_art.tile(p, box, theme, fill or _qcolor(theme["tile"], theme["tile_alpha"]), slot=3)
        p.save()
        x, y, width = box.x()+10, box.y(), box.width()-20
        title = self.ui('上下文窗口')
        title_font = self._section_font(theme['shell']=='paper')
        metrics = QFontMetricsF(title_font)
        # 中英文共用标题列，切换语言时圆点不离开静止指针。
        title_width = max(metrics.horizontalAdvance(title), metrics.horizontalAdvance('上下文窗口'))
        p.setFont(title_font)
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(x, y+2, title_width+2, 18), Qt.AlignVCenter, title)
        if ctx:
            self._hit_regions.append((box, 'context-window', '点击查看最近一次上下文的构成，按日志的实际窗口上限计算'))
            compactions = snap.get('compactions')
            status = compaction_status(compactions, self.display_options.get('compaction_limits', COMPACTION_LIMITS))
            # 暂无计数时只移除圆点与热区，占用率保持原位。
            pct_x = x + title_width + 22
            pct_font = self._font(14, bold=True, mono=True, family=theme['numeric'])
            pct_width = math.ceil(labels.advance(pct_font, '100.0%', scene=theme['shell'] in _ANIMATED_NUMBERS)) + 2
            amount = f"{compact_tokens(ctx['used'])} / {compact_tokens(ctx['limit'])}"
            amount_x = pct_x + pct_width + 6
            amount_box = QRectF(amount_x, y+2, x+width-amount_x, 18)
            p.setFont(self._fit_font(amount, amount_box.width()-2, 13, medium=True, mono=True, family=theme['numeric']))
            self._stat_text(p, amount_box, Qt.AlignRight | Qt.AlignVCenter, amount)
            if status:
                level, tip = status
                target = QRectF(x+title_width+2, y+1.5, 18, 18)
                self._compaction_rect = target
                # 常态不画点，警示出现时保持百分比原位。
                if theme['shell']=='ocean':
                    ocean.drop(p,target.center(),18,theme[level],str(min(compactions,99)) if compactions<100 else '+')
                elif theme['shell']=='industrial':
                    steam.icon(p,'screw',target.center(),15,theme[level] if level!='muted' else None)
                elif theme['shell']=='forest':
                    qt_scenes.forest.icon(p,'cost',target.center(),14,theme[level] if level!='muted' else None)
                elif theme['shell']=='cosmos':
                    qt_scenes.cosmos.black_hole(p,target.center(),theme[level])
                elif level != 'muted':
                    self._draw_compaction_dot(p, target.center(), theme[level])
                self._hit_regions.append((target, 'context-compaction', tip))
            pct = ctx['percent']
            color = theme.get('series1', theme['green'])
            p.setPen(QColor(theme['danger'] if pct >= 95 else theme['fg']))
            p.setFont(pct_font)
            self._stat_text(p, QRectF(pct_x, y+2, pct_width, 18), Qt.AlignVCenter, f'{pct:.1f}%')
            # 同一组累计边界同时用于绘制、鼠标命中和明细高亮，不放大小项。
            scaled = bool(rows and mix['overflow'])
            segments = context_segments(rows, ctx, color, theme['track'])
            # 总占比提供概览，窄色段也能从这里读取。各色段仍显示精确 Token 数。
            if rows:
                summary = '\n'.join(f"{name} · {value * 100 / ctx['limit']:.2f}%"
                                    for _, name, _, value in segments if value)
                if scaled:
                    summary += '\n按快照比例折算'
                self._hit_regions.append((QRectF(pct_x, y+2, pct_width, 18), 'context-share', summary))
            p.save()
            mask = QPainterPath()
            sky = theme['shell']=='cosmos'
            track = QRectF(x, y+21.5, width, 12.5) if sky else QRectF(x, y+22.5, width, 9.5)
            if theme['shell']=='industrial':
                track=QRectF(x+8,y+21,width-16,13)
            if theme['shell']=='forest':
                mask.addRect(track)
            else:
                mask.addRoundedRect(track, 3.5 if sky else 5, 3.5 if sky else 5)
            p.setClipPath(mask, Qt.IntersectClip)
            cursor = track.left()
            total = 0
            for index, (key, name, tint, count) in enumerate(segments):
                total += count
                stop = track.left() + track.width()*min(total, ctx['limit']) / ctx['limit']
                if stop <= cursor:
                    continue
                action = 'context-bar-'+key
                area = QRectF(cursor, y+20, stop-cursor, 15)
                tip = context_tooltip(key, name, count, ctx['limit'])
                if scaled and key != 'free':
                    tip += ' · 按快照比例折算'
                elif key == 'used':
                    tip += ' · 暂无可用分项'
                self._hit_regions.append((area, action, tip))
                active = self._hover_target in (action, 'context-part-'+key)
                if key == 'rest':
                    active |= any(self._hover_target == 'context-part-'+r[0] for r in rows[len(TOP_COLORS):-1])
                bar = QRectF(cursor, track.y(), stop-cursor, track.height())
                if theme['shell']=='ocean' and key=='rest':
                    tint='#9fd0e6'
                if sky:
                    if key == 'free':
                        p.save()
                        p.setClipRect(bar, Qt.IntersectClip)
                        qt_scenes.cosmos.atlas_void(p, track)
                        p.restore()
                    else:
                        qt_scenes.cosmos.atlas_segment(p,bar,'#647b99' if key=='rest' else tint,index)
                elif theme['shell']=='industrial':
                    steam.liquid(p,bar,tint,key=='free')
                elif theme['shell']=='forest' and key!='free':
                    qt_scenes.forest.bevel(p,bar,tint)
                else:
                    p.fillRect(bar, _qcolor(tint,120) if key=="free" and theme["shell"]=="ocean" else QColor(tint))
                if active and sky:
                    qt_scenes.cosmos.atlas_wash(p, bar, theme['fg'], 88)
                elif active:
                    p.fillRect(bar, _qcolor('#ffffff', 43))
                    p.setPen(QPen(QColor(theme['fg']), 1.2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(bar.adjusted(.6, .6, -.6, -.6))
                cursor = stop
            p.restore()
            p.setPen(QColor(theme['muted']))
            if theme['shell']=='industrial':
                self._scene.boiling(p,track.adjusted(1,1,-1,-1),pct,1)
                steam.cylinder(p,track,pct)
                self._scene.sleeve(p,track,3)
            if theme['shell']=='forest':
                p.save()
                qt_scenes.forest.terrarium(p,track,pct,theme)
                p.restore()
            if sky:
                qt_scenes.cosmos.spectrum_bar(p,track,ctx['used']/ctx['limit'],theme)
            if theme['shell']=='ocean':
                ocean.aquarium(p,QRectF(x,y+20.5,width,13),pct/100,theme['accent'])
            record = f'压缩 {compactions} 次' if status else '压缩记录待更新'
            text = f"剩余 {compact_tokens(ctx['free'])}  ·  {record}"
            text = self.ui(text)
            p.setFont(self._fit_font(text, width-76, 12))
            self._stat_text(p, QRectF(x, y+35, width-76, 17), Qt.AlignVCenter, text)
            if status:
                length = QFontMetricsF(p.font()).horizontalAdvance(self.ui(record))
                end = x + QFontMetricsF(p.font()).horizontalAdvance(text)
                self._hit_regions.append((QRectF(end-length, y+35, length, 17), 'context-count', status[1]))
            self._link(p, theme, self._font(12))
            caption = self.ui('收起  ▴' if expanded else '查看构成  ▾')
            link_box = QRectF(x+width-72, y+35, 72, 17)
            if theme['shell']=='ocean':
                caption=caption.rstrip(' ▴▾')
                ocean.minnow(p,link_box.right()-5,link_box.center().y(),9,theme['accent'],-90 if expanded else 90)
                link_box.adjust(0,0,-12,0)
            if theme['shell']=='forest':
                caption=caption.rstrip(' ▴▾')
                qt_scenes.forest.sprite(p,qt_scenes.forest.art.LEAF_A,qt_scenes.forest.art.PETAL_CMAP,link_box.right()-5,link_box.center().y(),8)
                link_box.adjust(0,0,-12,0)
            if sky:
                caption=caption.rstrip(' ▴▾')
                qt_scenes.cosmos.star(p,QPointF(link_box.right()-5,link_box.center().y()),4,theme['accent'])
                link_box.adjust(0,0,-12,0)
            p.drawText(link_box,Qt.AlignRight | Qt.AlignVCenter,caption)
            if expanded:
                if not sky:
                    p.setPen(QPen(border, 1))
                    p.drawLine(QPointF(x, y+54), QPointF(x+width, y+54))
                p.setFont(self._font(11, medium=True))
                p.setPen(QColor(theme['muted']))
                if rows:
                    note = '估算超出快照 · 已按比例折算' if scaled else '本地估算 · 前 3 项分色'
                    self._stat_text(p, QRectF(x,y+56,width-120,16), Qt.AlignVCenter, self.ui(note))
                    p.drawText(QRectF(x+width-130,y+56,66,16), Qt.AlignVCenter | Qt.AlignRight, 'Token')
                    p.drawText(QRectF(x+width-62,y+56,62,16), Qt.AlignVCenter | Qt.AlignRight, self.ui('占窗口'))
                else:
                    note = '正在后台计算上下文分类…' if snap.get('mix_pending') else '分项不可用 · 缺少可识别内容或本地词表'
                    self._stat_text(p, QRectF(x,y+56,width,16), Qt.AlignVCenter, self.ui(note))
                pos = y+74
                for idx, (key, title, tint, tip, value) in enumerate(rows):
                    region = QRectF(x-4, pos, width+8, CONTEXT_ROW)
                    action = 'context-part-'+key
                    if scaled and key != 'free':
                        tip = f"按快照比例折算 · 原估 {mix['counts'][key]:,} Token · {tip}"
                    self._hit_regions.append((region, action, context_tooltip(key, title, value, ctx['limit']) + ' · ' + tip))
                    group = 'rest' if idx >= len(TOP_COLORS) and key != 'free' else key
                    if self._hover_target in (action, 'context-bar-'+group):
                        self._draw_rounded_box(p, region, 4, _qcolor(tint, 46))
                    if theme['shell']=='industrial':
                        p.setPen(QPen(QColor('#393b3a'),.6))
                        p.setBrush(QColor(tint))
                        p.drawEllipse(QPointF(x+4,pos+9),3.8,3.8)
                        p.fillRect(QRectF(x+2,pos+7,2,1),QColor('#fff4cf'))
                    elif theme['shell']=='forest':
                        qt_scenes.forest.sprite(p,qt_scenes.forest.art.LEAF_A,dict(G=tint,L=theme['fg'],g=tint),x+4,pos+9,8)
                    elif sky:
                        qt_scenes.cosmos.star(p,QPointF(x+4,pos+9),5,tint)
                    elif theme['shell']=='ocean':
                        ocean.drop(p,QPointF(x+4,pos+9),10,tint)
                    else:
                        self._draw_rounded_box(p, QRectF(x, pos+5, 8, 8), 2, QColor(tint))
                    p.setFont(self._font(12))
                    p.setPen(QColor(theme['fg']))
                    p.drawText(QRectF(x+15, pos, 120, CONTEXT_ROW), Qt.AlignVCenter, self.ui(title))
                    p.setFont(self._font(13, mono=True, family=theme['numeric']))
                    p.setPen(QColor(theme['muted']))
                    self._stat_text(p, QRectF(x+width-160, pos, 96, CONTEXT_ROW),
                               Qt.AlignVCenter | Qt.AlignRight, compact_tokens(value))
                    share = 100*value/ctx['limit']
                    label = '<0.01%' if 0 < share < .01 else f'{share:.2f}%' if 0 < share < 1 else f'{share:.1f}%'
                    p.setPen(QColor(theme['fg']))
                    self._stat_text(p, QRectF(x+width-62, pos, 62, CONTEXT_ROW), Qt.AlignVCenter | Qt.AlignRight, label)
                    pos += CONTEXT_ROW
                if not sky:
                    p.setPen(QPen(border, 1))
                    p.drawLine(QPointF(x, pos+3), QPointF(x+width, pos+3))
                for i, (title, key) in enumerate((('缓存输入', 'cached'), ('新增输入', 'fresh'), ('本次输出', 'output'))):
                    cell = QRectF(x+i*width/3, pos+8, width/3, 16)
                    p.setFont(self._font(12))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(cell, Qt.AlignCenter, self.ui(title))
                    p.setFont(self._font(12, medium=True, mono=True, family=theme['numeric']))
                    p.setPen(QColor(theme['fg']))
                    self._stat_text(p, cell.translated(0, 17), Qt.AlignCenter, compact_tokens(ctx.get(key)))
        else:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(x, y+30, width, 19), Qt.AlignVCenter, self.ui('等待最新上下文用量及窗口上限'))
        p.restore()

    @staticmethod
    def _lamp_color(state, theme):
        colors = {'match': ('#37ff9e', '#00875b'), 'mismatch': ('#ff3148', '#d21432'),
                  'likely_match': ('#acf2bf', '#378356'), 'likely_mismatch': ('#ffadb4', '#b74e60'),
                  'retry': ('#ffda37', '#966900')}
        if theme['shell']=='industrial':
            return steam.LAMP_COLORS.get(state,theme['muted'])
        if theme['shell'] == 'cosmos':
            return {'match': theme['ok'], 'likely_match': theme['quota_text']['surplus'],
                    'mismatch': theme['danger'], 'likely_mismatch': theme['quota_text']['critical'],
                    'uncertain': theme['warn'], 'retry': theme['warn']}.get(state, theme['muted'])
        if state == 'uncertain':
            state = 'retry'
        return colors[state][0 if theme['dark'] else 1] if state in colors else theme['muted']

    def _paint_probe_lamp(self, p, center, state, theme, color, now=None):
        shell = theme['shell']
        if shell == 'industrial':
            lamp = steam.lamp
        elif shell == 'forest':
            lamp = qt_scenes.forest.mushroom
        elif shell == 'cosmos':
            lamp = qt_scenes.cosmos.binary_star
        elif shell == 'ocean':
            lamp = ocean.angler
        else:
            lamp = None
        if lamp:
            lamp(p, center, state, color, now)
        else:
            self._paint_match_lamp(p, center, state, theme, color)

    def _paint_match_lamp(self, p, center, state, theme, color=None):
        lit = state in ('match', 'mismatch', 'likely_match', 'likely_mismatch', 'retry', 'uncertain')
        color = color or self._lamp_color(state, theme)
        if theme['icon_style'] == 'pixel':
            skin_art.pixel_icon(p, 'lit' if lit else 'lamp', center, 20, color)
            return
        p.save()
        p.translate(center)
        p.setPen(Qt.NoPen)
        # 亮灯只靠填充色区分，不再画光晕和放射线。
        p.setPen(QPen(QColor(color), 2 if theme['icon_style']=='bold' else 1.45, Qt.SolidLine, Qt.RoundCap))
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
        """从十二点向左逆时针消退，绿弧表示剩余时间。"""
        p.save()
        skin_art.dial(p, box, percent, ticks, theme)
        center = box.center()
        green = theme['green']
        # 天/小时和小时/分钟都以首段为主，第二个单位用次要文字色。
        secondary = theme['muted']
        pieces = re.findall(r'\d+[dhms]', text) or [text]
        p.setFont(self._fit_font(text, box.width()-5, 13, mono=True, family=theme['numeric'], bold=True))
        fm = QFontMetricsF(p.font())
        x = center.x() - (sum(fm.horizontalAdvance(v) for v in pieces)+len(pieces)-1)/2
        for index, part in enumerate(pieces):
            ink = secondary if index else green
            p.setPen(QColor(ink if percent is not None else theme['muted']))
            p.drawText(QPointF(x, center.y() + (fm.ascent()-fm.descent())/2), part)
            x += fm.horizontalAdvance(part)+1
        p.restore()

    def _paint_trend(self, p, box, samples, theme, *, show_latest):
        """按所选测速方式绘制已结束轮次，默认选中最新一轮。"""
        p.save()
        if theme['shell']=='industrial' and not theme.get('scene_transparent'):
            steam.paper(p,box)
        else:
            skin_art.tile(p, box, theme, _qcolor(theme['tile'], theme['tile_alpha']), slot=2)
        if not samples:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['muted']))
            p.drawText(box, Qt.AlignCenter, self.ui('正在读取速度曲线…' if self.loading else '等待首笔有效用量'))
            p.restore()
            return
        # 本轮估算只更新末点。落在历史范围内时，旧点不随估算值上下漂移。
        rates = tuple(item['rate'] for item in samples if item['valid'])
        peak = max(rates, default=None)
        history = rates[:-1] if samples[-1].get('provisional') and samples[-1]['valid'] else rates
        floor, ceiling = trend_bounds(history or rates)
        if history and len(history) < len(rates):
            floor, ceiling = min(floor, rates[-1]), max(ceiling, rates[-1])
        left = box.left() + 11
        right = box.right() - 11
        top_pad = {'ocean': 29, 'cosmos': 27, 'forest': 29}.get(theme['shell'], 22)
        top, bottom = box.top() + top_pad, box.bottom() - 7
        if theme['shell']=='industrial':
            left += 18
            right -= 16
            top += 2
            bottom -= 6
            steam.recorder_axes(p, QRectF(left, top, right-left, bottom-top), samples, floor, ceiling, dark=theme['dark'])
        step = (right - left) / max(1, len(samples) - 1)
        first_x = left if len(samples) > 1 else (left + right)/2
        # 常驻仅显示轮数和峰值。悬停时显示所选轮的完整信息，纵轴与坐标不变。
        selected = len(samples) - 1
        hovering = False
        for i, item in enumerate(samples):
            x = first_x + step*i
            hit = QRectF(x-step/2, box.top(), step, box.height()).intersected(box)
            action = f'trend-{i}'
            stamp = time.strftime('%H:%M:%S', time.localtime(item['end'])) if item.get('end') else ''
            if item.get('provisional'):
                stamp = '本轮估算'
            tip = f"#{item.get('number', i+1)}  {stamp}".rstrip()
            if item['valid']:
                basis = '综合吞吐' if item.get('basis') == 'total' else '模型均速 ≈'
                if item.get('rate_method') == 'non_tool':
                    basis = '耗时估算 ≈'
                tip += f"\n{basis}  {item['rate']:.1f} tok/s\n输出 {compact_tokens(item.get('output_tokens'))}"
                if item.get('duration_ms'):
                    tip += ' · ' + short_duration(item['duration_ms'])
            else:
                tip += '\n记录不完整'
            self._hit_regions.append((hit, action, tip))
            if self._hover_target == action:
                selected, hovering = i, True
        row = samples[selected]
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(theme['muted']))
        header = (box.adjusted(12,6,-23,-box.height()+23) if theme['shell']=='industrial'
                  else box.adjusted(10, 4, -10, -box.height()+22))
        heading = self.ui(f'近 {len(samples)} 轮')
        if hovering:
            heading += f"    #{row.get('number', selected+1)}"
        self._stat_text(p, header, Qt.AlignLeft | Qt.AlignVCenter, heading)
        peak_text = self.ui(f'峰值 {peak:.1f}' if peak is not None else '峰值 —')
        rate = row.get('rate')
        if rate is None:
            reading = '—'
        elif theme['shell'] in _FEATURED_SHELLS:
            reading = f'{rate:.1f}'
        else:
            reading = f'{rate:.1f} tok/s'
        show_reading = (show_latest or selected != len(samples)-1) if row['valid'] else hovering
        if theme['shell'] == 'cosmos' and hovering:
            show_reading = True
        self._stat_text(p, header, Qt.AlignRight | Qt.AlignVCenter, reading if show_reading else peak_text)
        if hovering:
            cursor = first_x + selected*step
            p.setPen(QPen(_qcolor(theme['muted'], 74), .9, Qt.DashLine))
            p.drawLine(QPointF(cursor, top-3), QPointF(cursor, bottom+3))
        line_color = trend_color(self.display_options, theme)
        # 所有主题共用一条轨迹。缺测轮只占横轴和悬停区，不补读数，也不切断轨迹。
        points = []
        for idx, item in enumerate(samples):
            if not item['valid']:
                continue
            fraction = (item['rate'] - floor) / (ceiling - floor)
            dot = QPointF(first_x + idx*step, bottom - (bottom-top)*fraction)
            points.append((idx, dot))
        runs = [points] if points else []
        latest = points[-1][0] if points else None
        if theme['shell']=='industrial':
            steam.recorder(p, runs, box, line_color, selected, hovering, latest,
                           self._scene, samples[-1].get('provisional'), theme)
        elif theme['shell']=='forest':
            qt_scenes.forest.fox_chart(p,runs,QRectF(left,top,right-left,bottom-top),line_color,theme,selected,hovering,latest,self._scene)
        elif theme['shell']=='cosmos':
            qt_scenes.cosmos.comet_plot(p,runs,QRectF(left,top,right-left,bottom-top),line_color,theme,selected,hovering,latest,self._scene)
        elif theme['shell']=='ocean':
            result=ocean.wave_chart(p,runs,top,bottom,line_color,theme,selected,hovering,latest)
            self._scene.track_fin(p,result)
        else:
            focus = selected if hovering and row['valid'] else latest
            skin_art.plot(p, runs, focus, top, bottom, line_color, theme)
        p.restore()

    # --- State 2: Expanded Frosted-Glass Detail HUD ---
    def _paint_expanded(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        layout, breakdown = self._expanded_parts(snap)
        self._draw_card_shell(p, w, h, 16.0, theme, layout)
        pad = 16.0
        tile_fill = _qcolor(theme['tile'], theme['tile_alpha'])
        tile_border = _qcolor(theme['border'], max(16, theme['border_alpha'] - 8))

        self._paint_header(p, w, snap, theme, layout, pad)
        if layout.fingerprint.height:
            self._paint_fingerprint(p, w, snap, theme, layout, pad)
        self._paint_turn(p, w, snap, theme, layout, pad, tile_fill, tile_border)
        if layout.quotas.height:
            self._paint_quotas(p, w, snap, theme, layout, pad)
        if layout.cost_title.height:
            self._paint_cost(p, w, snap, theme, layout, pad, breakdown)
        self._paint_anttrail(p, w, theme, layout, pad)
        if layout.note.bottom == layout.toolbar.bottom and not layout.feedback.height:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(pad, 42, w-2*pad, 22), Qt.AlignCenter, self.ui('等待所选模块的数据'))
        self._paint_footer(p, w, h, snap, theme, layout)

    def _paint_header(self, p, w, snap, theme, layout, pad):
        toolbar = layout.toolbar
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        self._draw_status_dot(p, pad + 4.0, toolbar.top + toolbar.height/2, dot_color, snap['header']['pulse'])
        toolbar_left = self._draw_toolbar(p, w, toolbar.top, theme)
        version_box = QRectF(toolbar_left-66, toolbar.top, 58, toolbar.height)
        # 临时提示只替换标题，版本入口始终可见、可点。
        self._paint_brand(p, QRectF(30, toolbar.top, version_box.left()-35, toolbar.height), theme)
        # 版本号平时是普通的次要文字，悬停才显示可点击的底色。
        hovered = self._hover_target == 'version'
        if hovered:
            self._draw_rounded_box(p, version_box, 6, _qcolor(theme['hover_bg'], theme['hover_alpha'] + 10))
        version = self.ui('预览') if self._demo_mode else 'v' + release.VERSION
        p.setFont(self._fit_font(version, version_box.width()-4, 12, mono=not self._demo_mode))
        p.setPen(QColor(theme['accent'] if hovered else theme['muted']))
        p.drawText(version_box, Qt.AlignCenter, version)
        self._hit_regions.append((version_box, 'version', '检查更新'))

    def _paint_fingerprint(self, p, w, snap, theme, layout, pad):
        monitor = snap['watch']
        latest = self._latest_probe()
        running = self.auto_probe.running
        same_target = (running and running.source.thread == self.thread and monitor.get('turn')
                       and running.target.casefold() == (monitor.get('probe_model') or '').casefold()
                       and (running.source.provider or 'openai') == (monitor.get('provider') or 'openai'))
        testing = same_target and running.reason in INSTALL_REASONS.values()
        reviewing = same_target and running.reason == REVIEW
        signal = latest.lamp if latest and not testing else 'idle'
        ink = self._lamp_color(signal, theme)
        title = latest.verdict if signal != 'idle' else latest.status if latest else '暂无结果'
        if testing:
            title = running.reason + '中'
        bar = QRectF(pad, layout.fingerprint.top, w-2*pad, layout.fingerprint.height)
        hovered = self._hover_target in ('model-watch', 'model-probe')
        model, strength, _, tip = fingerprint_card(monitor)
        if snap['feedback']['level'] == 'source':
            model = 'Durable 对话' if snap['feedback']['message'].startswith('Durable') else '待选对话'
            tip = snap['feedback']['message']
        elif model == '模型指纹':
            model = '等待模型记录' if not strength else '模型待核对'
        self._hit_regions.append((bar, 'model-watch', tip))
        title, strength = self.ui(title), self.ui(strength)
        if not monitor.get('turn') or model in ('等待模型记录', '模型待核对', '模型未记录'):
            model = self.ui(model)
        # 判定、推理档位各有固定列。抽检开始和结束时灯、链接与模型名不移位。
        label_w = 110
        badge_font = self._fit_font(title, label_w-6, 13, bold=True)
        lamp_x = bar.right() - label_w - 27
        probe_box = QRectF(bar.right()-label_w-6, bar.top()+21, label_w, 19)
        self._hit_regions.append((probe_box, 'model-probe', '打开数字指纹面板，不会自动发起请求'))
        # 常规状态仅点亮灯与判定文字，强不一致保留高对比警示。
        mismatch = signal == 'mismatch'
        fill = _qcolor(ink, 46) if mismatch else _qcolor(theme['tile'], theme['tile_alpha'])
        edge = _qcolor(theme['accent'], 128) if hovered else None
        if mismatch:
            edge = _qcolor(ink, 220)
        skin_art.tile(p, bar, theme, fill, edge)
        # 先留出档位空间，长模型名从中间省略，悬停可核对完整 ID。
        left = bar.left() + 10
        available = lamp_x - left - 19
        strength_w = 54 if self.ui.en else 66
        name_w = available-strength_w-6 if strength else available
        p.setFont(self._fit_font(model, name_w, 14, bold=True))
        fm = QFontMetricsF(p.font())
        name = fm.elidedText(model, Qt.ElideMiddle, name_w)
        name_box = QRectF(left, bar.top()+2, name_w, 18)
        p.setPen(QColor(theme['fg']))
        if theme['shell']=='forest' and theme['dark']:
            p.setPen(QColor(theme['ink']))
            p.drawText(name_box.translated(1,1), Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setPen(QColor(theme['fg']))
        p.drawText(name_box, Qt.AlignLeft | Qt.AlignVCenter, name)
        if strength:
            tag = QRectF(name_box.right()+6, bar.top()+3, strength_w, 16)
            p.setFont(self._fit_font(strength, strength_w-4, 12))
            p.setPen(QColor(theme['muted']))
            p.drawText(tag, Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(strength, Qt.ElideRight, strength_w-4))
        p.setFont(badge_font)
        badge = QRectF(probe_box.left(), bar.top()+3, label_w, 18)
        if mismatch:
            skin_art.chip(p, badge, theme, ink, badge=True, radius=5)
            p.setPen(QColor('#091b19') if theme['dark'] or theme['shell']=='industrial' else QColor('white'))
        else:
            if theme['shell']=='industrial':
                label_ink = theme['ok'] if signal in ('match','likely_match') else theme['danger'] if signal=='likely_mismatch' else theme['warn'] if signal in ('uncertain','retry') else theme['muted']
                p.setPen(QColor(label_ink))
            else:
                p.setPen(QColor(ink if theme['shell']=='cosmos' else theme['fg'] if signal in ('match','likely_match') else ink))
        p.drawText(badge, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(title, Qt.ElideRight, label_w-4))
        center = QPointF(lamp_x, bar.center().y()+1)
        if theme['shell'] == 'forest' and signal == 'idle' and not same_target and self._scene.moving:
            self._scene.add(QRectF(lamp_x-17,center.y()-20,40,37),
                            lambda painter,now: qt_scenes.forest.mushroom(painter,center,signal,ink,sleep_time=now))
        elif same_target and self._scene and self._scene.enabled:
            extent = 21 if theme['shell']=='industrial' else 17
            self._scene.add(QRectF(lamp_x-extent,center.y()-extent,extent*2,extent*2),
                            lambda painter,now: self._paint_probe_lamp(painter,center,signal,theme,ink,now))
        else:
            self._paint_probe_lamp(p, center, signal, theme, ink)
        signal_tip = '当前对话暂无新版三组抽检结果。旧版记录只在历史中显示。'
        if testing:
            signal_tip = f'{running.reason}中 · 并发 {PROBE_COUNT} 组，可在抽检设置中停止本次。'
        elif latest:
            outcome = '' if latest.winner else ' · ' + latest.status
            signal_tip = f'{latest.reason} · 目标 {latest.target}{outcome}\n{latest.explanation}'
        self._hit_regions.append((QRectF(lamp_x-15, bar.y()+2, bar.right()-lamp_x+13, 21),
                                  'model-probe', signal_tip))
        p.setFont(self._font(12))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(left, bar.top()+21, 54, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   'Probe' if self.ui.en else '模型指纹')
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(theme['muted']))
        info = '最近抽检 ' + probe_time(latest.finished_at) if latest else '暂无三组抽检结果'
        if reviewing:
            info = '复核中 · 最多 6 次'
        elif testing:
            info = f'正在采集 {PROBE_COUNT} 组'
        elif self.install_reason:
            info = self.install_reason + '待就绪'
        elif latest and (self.loading or self.error):
            info = '历史抽检 ' + probe_time(latest.finished_at)
        elif latest and latest.reviewed:
            info = '复核 ' + probe_time(latest.finished_at)
        elif latest and latest.reason in INSTALL_REASONS.values():
            info = latest.reason + ' ' + probe_time(latest.finished_at)
        if self.ui.en and latest and not reviewing and not testing and not self.install_reason and not self.loading and not self.error:
            info = ('MB ' if latest.reviewed else '') + probe_time(latest.finished_at)
        else:
            info = self.ui(info)
        offset = 46 if self.ui.en else 56
        caption_rect = QRectF(left+offset, bar.top()+21, available-offset, 18)
        p.setFont(self._fit_font(info, caption_rect.width(), 12, medium=True))
        self._stat_text(p, caption_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   info if theme['shell']=='industrial' else QFontMetricsF(p.font()).elidedText(info, Qt.ElideRight, caption_rect.width()))
        link = self.ui('数字指纹 ›')
        self._link(p, theme, self._fit_font(link, probe_box.width(), 12, medium=True))
        if theme['shell']=='ocean':
            link=link.rstrip(' ›')
            ocean.minnow(p,probe_box.center().x()+QFontMetricsF(p.font()).horizontalAdvance(link)/2+5,probe_box.center().y(),9,theme['accent'])
            probe_box=probe_box.translated(-4,0)
        if theme['shell']=='forest':
            link=link.rstrip(' ›')
            qt_scenes.forest.sprite(p,qt_scenes.forest.art.LEAF_A,qt_scenes.forest.art.PETAL_CMAP,
                          probe_box.center().x()+QFontMetricsF(p.font()).horizontalAdvance(link)/2+5,probe_box.center().y(),8)
            probe_box=probe_box.translated(-4,0)
        if theme['shell']=='cosmos':
            link=link.rstrip(' ›')
            qt_scenes.cosmos.star(p,QPointF(probe_box.center().x()+QFontMetricsF(p.font()).horizontalAdvance(link)/2+5,probe_box.center().y()),4,theme['accent'])
            probe_box=probe_box.translated(-4,0)
        p.drawText(probe_box, Qt.AlignCenter, link)

    def _paint_speed(self, p, w, snap, theme, layout, pad):
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        y = layout.turn_heading.top
        p.setPen(QColor(theme['fg']))
        label = self.ui('综合吞吐' if snap['turn'].get('basis') == 'total' and not snap['turn'].get('first_wait')
                        else '模型速率')
        p.setFont(self._fit_font(label, 55, 13, bold=True))
        p.drawText(QRectF(pad, y, 56.0, 18.0), Qt.AlignVCenter | Qt.AlignLeft, label)

        # 四列只随面板宽度和语言排版，生成、等用量和并行工具切换时共享边界。
        turn = snap['turn']
        steam_marker = (
            theme['shell'] == 'industrial'
            and not turn.get('first_wait')
            and bool(turn.get('tool_active') or turn.get('output_state')
                     or (turn.get('dragon') and self.display_options.get('wait_style', 'dragon') == 'dragon'))
        )
        sw = 86 if self.ui.en else 74
        srect = QRectF(w-pad-sw, y, sw, 18)
        badge = QRectF(srect.left()-(102 if steam_marker else 92), y, 80 if steam_marker else 88, 18)
        first = QRectF(pad+58, y, badge.left()-pad-62, 18)
        timing = snap['turn']['timing']
        latency = short_duration(timing.get('ttft_ms'))
        prefix = '≈' if timing.get('approximate') and latency != '—' else ''
        status_pill = snap['header']['status_label']
        p.setFont(self._fit_font(status_pill, sw-6, 12, medium=True))
        skin_art.chip(p, srect, theme, dot_color)
        p.setPen(QColor(dot_color))
        p.drawText(srect, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(status_pill, Qt.ElideRight, sw-4))
        mode = snap['cost'].get('speed_mode')
        standard = mode and mode.get('tier') == 'standard' and all(
            mode.get(key) in (None, '', '1') for key in ('included', 'payg'))
        if mode and mode.get('tier') and not standard:
            text, tip = speed_label(mode)
            text = self.ui(text)
            speed_ink = theme['accent'] if mode['tier'] in ('fast','ultrafast') else theme['muted']
            p.setFont(self._fit_font(text, badge.width()-6, 12))
            p.setPen(QColor(speed_ink))
            self._stat_text(p, badge, Qt.AlignRight | Qt.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(text, Qt.ElideRight, badge.width()-6))
            self._hit_regions.append((badge, 'speed-mode', tip))
        first_text = '' if snap['turn'].get('first_wait') else self.ui(f'首 Token {prefix}{latency}')
        p.setFont(self._fit_font(first_text, first.width(), 11))
        p.setPen(QColor(theme['muted']))
        self._stat_text(p, first, Qt.AlignVCenter, first_text)
        self._hit_regions.append((first, 'latency', '≈ 为首个可观测模型事件估算，完成后优先用官方记录'))

        # 实时速度右侧平分给缓存命中率和已完成轮数。
        y = layout.speed.top
        turn, session = snap['turn'], snap['session']
        speed = turn['speed_value'].removeprefix('~')
        active = turn.get('tool_active')
        ink = theme['muted'] if active else theme['fg']
        featured = theme['shell'] in _FEATURED_SHELLS
        max_width = 146
        marker_slot = 18
        digits_left, digits_width = pad + marker_slot, max_width - marker_slot
        if theme['shell']=='industrial':
            spinning = self._spinning_rate(snap)
            count = turn['completed_turns'] if not self.loading else None
            self._scene.instruments(p,y,turn,session,count,spinning,self.ui)
            readout = steam.SPEED_WINDOW.translated(0, y)
            if turn.get('first_wait') and not spinning:
                if self.display_options.get('wait_style') != 'timer':
                    self._paint_activity(p, readout.left() + 8, readout.center().y(), 24, theme, turn)
                    text_box = readout.adjusted(36, 0, -6, 0)
                else:
                    text_box = readout
                p.setPen(QColor('#fff2cf'))
                p.setFont(self._fit_font(turn['wait_text'], text_box.width() - 8, 26, bold=True))
                p.drawText(text_box, Qt.AlignCenter, turn['wait_text'])
            elif steam_marker:
                # 蒸汽滚筒左边缘与面板齐平，活动标示改放标题行状态胶囊左侧，不挤压读数。
                self._paint_speed_marker(p, srect.left() - 19, layout.turn_heading.top + 9, 15, theme, turn, ink)
            self._hit_regions.append((QRectF(pad,y-4,154,layout.speed.height+3),'rate-info',self._rate_tip(turn)))
            return
        if not turn.get('first_wait'):
            self._paint_speed_marker(p,pad,y+(22 if featured else 17),marker_slot-3,theme,turn,ink)
        if turn.get('first_wait'):
            timer = self.display_options.get('wait_style')=='timer'
            center = y+21
            self._paint_activity(p,pad-2,center,44,theme,turn)
            wait_left = pad if timer else pad+46
            p.setPen(QColor(theme['fg']))
            p.setFont(self._fit_font(turn['wait_text'],pad+128-wait_left,36 if timer else 28,bold=True,mono=True, family=theme['numeric']))
            self._stat_text(p, QRectF(wait_left,center-20,pad+128-wait_left,41),Qt.AlignVCenter | Qt.AlignLeft,turn['wait_text'])
        elif theme['shell']=='forest' and self.display_options.get('forest_digits',True) and speed.replace('.','').isdigit():
            qt_scenes.forest.draw_number(p,QRectF(digits_left,y+2,digits_width,42),speed)
        elif theme['shell']=='cosmos' and self.display_options.get('constellation_digits',True):
            qt_scenes.cosmos.draw_number(p,QRectF(digits_left,y,digits_width,46),speed,ink)
        elif theme['shell']=='ocean' and self.display_options.get('sealife_digits', True):
            box = QRectF(digits_left,y+2,digits_width,42)
            ocean.draw_number(p,box,speed,ink,scene=self._scene)
        elif skin_art.use_segments(theme, speed):
            skin_art.seven_segment(p, QRectF(digits_left, y, digits_width, 35), speed, ink)
        elif theme.get('pixel_digits'):
            step = min(5.5 if featured else 4.9, digits_width / max(1, digit_cells(speed)))
            center_y = y + (22 if featured else 17)
            self._draw_pixel_number(p, digits_left, center_y - 3.5*step, speed, step, theme['green'] if theme['shell']=='forest' else ink)
        else:
            p.setFont(skin_art.number_font(theme['digit_style'], 46 if featured else 42, speed, digits_width))
            p.setPen(QColor(theme['accent'] if theme['digit_style']=='din' and not active else ink))
            if theme['shell'] == 'pop':
                digits = p.font()
                fm = QFontMetricsF(digits)
                outline = QPainterPath()
                outline.addText(digits_left, y+17+(fm.ascent()-fm.descent())/2, digits, speed)
                p.strokePath(outline, QPen(QColor(theme['border']), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.fillPath(outline, QColor(ink))
            else:
                # The paper face has descending numerals (notably 4 and 9).
                top = y-14 if theme['shell']=='paper' else (y-3 if featured else y-9)
                p.drawText(QRectF(digits_left, top, digits_width+2, 50), Qt.AlignVCenter | Qt.AlignLeft, speed)
        if not turn.get('first_wait') and not featured:
            p.setFont(self._font(11.5, mono=True, family=theme['numeric']))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(digits_left+2, y+34, digits_width-2, 14), Qt.AlignLeft | Qt.AlignVCenter, 'tok/s')
        self._hit_regions.append((QRectF(pad,y-4,max_width,layout.speed.height+3),'rate-info',self._rate_tip(turn)))

        x = pad + max_width + 4
        cw = (w - pad - x) / 2
        scene_numbers = theme['shell'] in _ANIMATED_NUMBERS

        def stat_width(font, text):
            if scene_numbers:
                return labels.advance(font, text, scene=True)
            return QFontMetricsF(font).horizontalAdvance(text)

        stats = [('缓存命中', session['cache_hit_text'], theme['fg']),
                 ('已完成', str(turn['completed_turns']) + ('' if self.ui.en else ' 轮') if not self.loading else '—', theme['fg'])]
        for name, value, ink in stats:
            name, value = self.ui(name), self.ui(value)
            p.setFont(self._font(12.5))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(x, y+2, cw, 17), Qt.AlignCenter, name)
            font = QFont(self._font(17, medium=True, mono=True, family=theme['numeric']))
            while font.pixelSize()>9 and stat_width(font, value)>cw-4:
                font.setPixelSize(font.pixelSize()-1)
            p.setFont(font)
            p.setPen(QColor(ink))
            rect = QRectF(x, y+20, cw, 20)
            if value.endswith(' 轮'):
                number = value[:-2]
                unit_font = self._font(12)
                width = stat_width(font, number)
                start = x + (cw - width - 4 - QFontMetricsF(unit_font).horizontalAdvance('轮'))/2
                self._stat_text(p, QRectF(start, y+20, width+1, 20), Qt.AlignVCenter, number)
                p.setFont(unit_font)
                p.setPen(QColor(theme['muted']))
                p.drawText(QRectF(start+width+4, y+21, 16, 20), Qt.AlignVCenter, '轮')
            else:
                self._stat_text(p, rect, Qt.AlignCenter, value)
            x += cw

    def _paint_turn(self, p, w, snap, theme, layout, pad, tile_fill, tile_border):
        if layout.speed.height:
            self._paint_speed(p, w, snap, theme, layout, pad)
        turn = snap['turn']
        timing = turn['timing']
        y = layout.timing.top
        if layout.timing.height:
            box = QRectF(pad, y, w-2*pad, layout.timing.height)
            skin_art.tile(p, box, theme, tile_fill, slot=1)
            average = f"近 {timing.get('average_count') or 10} 轮均时"
            entries = [('本轮', timing.get('elapsed_ms', turn['duration_ms'])),
                       (average, timing.get('average_ms')),
                       ('模型', timing.get('model_ms')),
                       ('工具', timing.get('tool_ms'))]
            cell_w = box.width()/4
            if theme['shell']=='industrial':
                steam.time_rulers(p,box,[(name,ms,short_duration(ms)) for name,ms in entries],self.ui)
            if theme['shell']=='forest':
                for column in range(1,4):
                    for dy in range(7,int(box.height()-6),4):
                        qt_scenes.forest.px(p,box.left()+column*cell_w,box.top()+dy,2,2,'#3c7d53')
            if theme['shell']=='cosmos':
                p.setPen(qt_scenes.cosmos.stroke(_qcolor(theme['border'],24),.8))
                for column in range(1,4):
                    x=box.left()+column*cell_w
                    qt_scenes.cosmos.line(p,x,box.top()+7,x,box.bottom()-7)
            for i, (name, duration) in enumerate(entries if theme['shell']!='industrial' else ()):
                name = self.ui(name)
                x = box.left() + cell_w*i
                p.setFont(self._fit_font(name, cell_w-3, 11.5))
                p.setPen(QColor(theme['muted']))
                self._stat_text(p, QRectF(x, y+2, cell_w, 16), Qt.AlignCenter, name)
                p.setFont(self._font(14.5, medium=True, mono=True, family=theme['numeric']))
                p.setPen(QColor(theme['fg']))
                self._stat_text(p, QRectF(x, y+18, cell_w, 18), Qt.AlignCenter, short_duration(duration))
            hint='均时取近 10 轮有效样本 · 模型用时≈本轮减工具（含网络等待）· 并行工具按重叠时间去重'
            if theme['shell']=='industrial':
                hint += '\n怀表长针走秒，短针走分。三条标尺共用最大用时。'
            self._hit_regions.append((box,'time-stats',hint))

        if layout.trend.height:
            box = QRectF(pad, layout.trend.top, w-2*pad, layout.trend.height)
            self._paint_trend(p, box, turn['sparkline'], theme,
                              show_latest=not layout.speed.height or turn['speed_numeric'] is None)
        if layout.context.height:
            self._paint_context(p, QRectF(pad, layout.context.top, w-2*pad, layout.context.height),
                                snap, theme, tile_fill, tile_border)

    @staticmethod
    def _draw_guard_icon(p, center, theme, color):
        if theme['shell']=='industrial':
            steam.icon(p,'guard',center,16)
        elif theme['shell']=='forest':
            qt_scenes.forest.icon(p,'guard',center,18)
        elif theme['shell']=='cosmos':
            qt_scenes.cosmos.icon(p,'guard',center,17,color)
        elif theme['shell']=='ocean':
            ocean.lifebuoy(p,center,16)
        elif theme['icon_style'] == 'pixel':
            skin_art.pixel_icon(p, 'shield', center, 16, color)
        else:
            p.save()
            p.translate(center.x()-8, center.y()-9)
            shield = QPainterPath()
            shield.moveTo(8, 1)
            shield.quadTo(11, 3, 14, 3)
            shield.cubicTo(14, 10, 13, 13, 8, 16)
            shield.cubicTo(3, 13, 2, 10, 2, 3)
            shield.quadTo(5, 3, 8, 1)
            p.setPen(QPen(QColor(color), 2 if theme['icon_style']=='bold' else 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(_qcolor(color, 24))
            p.drawPath(shield)
            bolt = QPainterPath(QPointF(9.5, 3.4))
            for point in [(5,9), (7.9,9), (6.5,13.4), (11.5,7), (8.6,7)]:
                bolt.lineTo(*point)
            p.fillPath(bolt, QColor(color))
            p.restore()

    def _paint_guard(self, p, rect, theme):
        auto = self.auto_probe
        guard = auto.guard
        color = (theme['warn'] if guard.error or auto.guard_batch else
                 theme['fg'] if theme['shell']=='industrial' else theme['ok'] if guard.enabled else theme['accent'])
        hover = self._hover_target == 'quota-guard'
        if hover:
            self._draw_rounded_box(p, rect, 6, _qcolor(color, 40))
        self._draw_guard_icon(p, QPointF(rect.left()+13, rect.center().y()), theme, color)
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(color))
        p.drawText(rect.adjusted(24, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, self.ui('额度守护'))
        hint = guard.error or ('守护执行中' if auto.guard_batch else '已开启' if guard.enabled else '未开启')
        self._hit_regions.append((rect, 'quota-guard', hint + ' · 设置 5 小时和 7 天重置后的动作'))

    def _paint_quotas(self, p, w, snap, theme, layout, pad):
        y = layout.quota_title.top - 5
        p.setPen(QPen(_qcolor(theme['border'], max(22, theme['border_alpha'])), 1.0))
        if theme['shell']=='forest':
            for x in range(int(pad),int(w-pad),5):
                qt_scenes.forest.px(p,x,y,3,2,theme['dim'])
        elif theme['shell'] not in ('ocean', 'cosmos'):
            p.drawLine(QPointF(pad, y), QPointF(w - pad, y))
        if theme['shell'] == 'paper':
            p.drawLine(QPointF(pad, y+2), QPointF(w-pad, y+2))

        y = layout.quota_title.top
        p.setFont(self._section_font(theme['shell']=='paper'))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(pad, y-1, 80.0, 18.0), Qt.AlignVCenter | Qt.AlignLeft, self.ui('账户额度'))
        self._paint_guard(p, QRectF(pad+59, y-2, 79, 20), theme)
        caption = QRectF(pad+142, y, w-2*pad-142, 16)
        p.setFont(self._fit_font(snap['quota_caption'], caption.width(), 12))
        p.setPen(QColor(theme['muted']))
        self._stat_text(p, caption, Qt.AlignVCenter | Qt.AlignRight, snap['quota_caption'])
        y = layout.quotas.top

        quotas = snap['quotas']
        if not quotas:
            refresh = QRectF(w-pad-76, y, 76, 19)
            message = QRectF(pad, y, refresh.left()-pad-5, 19)
            p.setFont(self._fit_font(snap['quota_empty_text'], message.width(), 12))
            p.setPen(QColor(theme['muted']))
            p.drawText(message, Qt.AlignVCenter | Qt.AlignLeft, snap['quota_empty_text'])
            if not self._demo_mode:
                self._hit_regions.append((refresh, 'refresh-quota', self.ui('重读本地额度记录')))
                p.setFont(self._fit_font(self.ui('本地刷新'), refresh.width(), 12))
                p.setPen(QColor(theme['accent']))
                p.drawText(refresh, Qt.AlignVCenter | Qt.AlignRight, self.ui('本地刷新'))
        else:
            for i, q in enumerate(quotas):
                sky = theme['shell']=='cosmos'
                row_height = qt_scenes.cosmos.ROW_HEIGHT if sky else QUOTA_ROW_HEIGHT
                y = layout.quotas.top + row_height * i
                segments = 5 if q.get('window_minutes') == 300 else 7
                # 仙王座较高，利用额度行上下的留白，右侧星图保持原位。
                if sky:
                    height = 56 if segments == 5 else 44
                    box = QRectF(pad-4, y+(row_height-height)/2, 52, height)
                else:
                    box = QRectF(pad+3, y+1, 38, 38)
                sea = theme['shell']=='ocean'
                if not sea and not sky and theme['shell'] not in ('forest','industrial'):
                    self._paint_reset_clock(p, box, q.get('time_left_percent'), q.get('clock_text', '—'), theme, segments)
                unit = {300: '1 小时', 10080: '1 天'}.get(q.get('window_minutes'), '周期的 1/7')
                label = {'cosmos': '星座每条边', 'ocean': '潮汐环每格', 'industrial': '刻度柱每格'}.get(theme['shell'], '圆环每格')
                clock_tip = f"{q['label']} · {label} {unit}"
                if sky:
                    clock_tip += ' · 仙王座' if segments == 5 else ' · 双鱼座西鱼环'
                if q['time_left_percent'] is not None:
                    period_seconds = q['window_minutes'] * 60
                    elapsed_seconds = round(period_seconds * (100 - q['time_left_percent']) / 100)
                    hours, remainder = divmod(elapsed_seconds, 3600)
                    mins, secs = divmod(remainder, 60)
                    clock_tip += f" · 本周期已过 {hours} 小时 {mins} 分 {secs} 秒"
                self._hit_regions.append((box, f'clock-{i}', clock_tip))
                left = pad + 51
                gap = q['pace_gap']
                qcolor = theme['quota_text'][q['alert_level']] if sea or sky else quota_color(gap, theme['dark'], theme.get('quota'))
                tip = f"额度{q['remaining_text']} · 每格为总额度的 1/{segments}"
                if sky:
                    constellation = {5:'仙后座',7:'北斗七星'}.get(segments,'')
                    tip = f"{constellation} · {q['remaining_text']} · 沿星座连线长度显示剩余额度"
                if q['pending']:
                    tip = '等待 Codex 写入该周期的新额度。刷新只重读本机日志，不会请求服务器。'
                elif q['observed_at'] is not None:
                    tip += time.strftime(' · 记录于 %m-%d %H:%M:%S', time.localtime(q['observed_at']))
                if gap is not None:
                    difference = f'{gap:+.1f}'
                    for threshold in (10, 30):
                        if threshold < abs(gap) < threshold + .05:
                            difference = f'>+{threshold}' if gap > 0 else f'<−{threshold}'
                    tip += f" · 时间余 {q['time_left_percent']:.1f}% · 差值 {difference} 个百分点"
                p.setFont(self._font(12))
                p.setPen(QColor(theme['fg']))
                self._stat_text(p, QRectF(left, y+1, 76, 18), Qt.AlignVCenter | Qt.AlignLeft, q['label'])
                start = left + (57 if self.ui.en else 62)
                if q['pace_label']:
                    # 长提示为倒计时和剩余百分比留位，悬停可读全文。
                    label = q['pace_label']
                    limit = w - pad - start - 58 - 67
                    p.setFont(self._fit_font(label, limit, 11, medium=True))
                    fm = QFontMetricsF(p.font())
                    clipped = fm.elidedText(label, Qt.ElideRight, int(limit))
                    if clipped != label:
                        tip += ' · ' + label
                    badge = QRectF(start, y+2, fm.horizontalAdvance(clipped) + 10, 16)
                    if sky:
                        qt_scenes.cosmos.chip(p,badge,theme['quota_bar'][q['alert_level']],radius=8)
                    p.setPen(QColor(qcolor))
                    p.drawText(badge, Qt.AlignCenter, clipped)
                    start = badge.right() + 4
                remaining_font = self._fit_font(q['remaining_text'], 51 if sky else 58, 12 if sky else 13, medium=True, mono=True, family=theme['numeric'])
                if q['reset_text']:
                    # 优先完整显示提示与额度。空间不足时沿用闹钟的紧凑时间格式。
                    space = w - pad - start - 58 - 6
                    reset = q['reset_text']
                    if q['time_left_percent'] and QFontMetricsF(self._font(11)).horizontalAdvance(reset) > space:
                        tip += ' · ' + reset
                        reset = self.ui(q['clock_text'] + '后重置')
                        if QFontMetricsF(self._font(10)).horizontalAdvance(reset) > space:
                            reset = self.ui(q['clock_text'] + '后')
                    p.setFont(self._fit_font(reset, space, 12))
                    p.setPen(QColor(theme['muted']))
                    self._stat_text(p, QRectF(start, y+1, space, 18), Qt.AlignVCenter | Qt.AlignRight, reset)

                if sky:
                    qt_scenes.cosmos.chip(p,QRectF(w-pad-57,y,57,19),theme['quota_bar'][q['alert_level']])
                p.setFont(remaining_font)
                p.setPen(QColor(qcolor))
                text = q['remaining_text'].removeprefix('余 ')
                text_end=w-pad-(5 if sky else 0)
                self._stat_text(p, QRectF(text_end-58, y+1, 58, 18), Qt.AlignVCenter | Qt.AlignRight, text)
                if q['remaining_text'].startswith('余 '):
                    end = text_end-labels.advance(remaining_font, text, scene=theme['shell'] in _ANIMATED_NUMBERS)-4
                    p.setFont(self._font(9 if sky else 11))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(QRectF(end-16, y+1, 16, 18), Qt.AlignVCenter | Qt.AlignRight, '余')

                track_y = y + 22
                track_w = w - pad - left
                p.save()
                if theme['shell']=='industrial':
                    self._scene.meter(p,box,q,segments,left,track_y+1,track_w,qcolor)
                elif theme['shell']=='forest':
                    self._scene.meter(p,box,q,segments,theme,left,track_y+1,track_w,qcolor)
                elif sky:
                    self._scene.meter(p, box, QRectF(left, track_y - 2, track_w, 40), q, segments, theme,
                                      digits=self.display_options.get('constellation_digits', True))
                elif sea:
                    remaining = q['remaining_percent']
                    ocean.channel(p,left,track_y,track_w,remaining,theme['quota_bar'][q['alert_level']],segments,theme)
                    fish = None if remaining is None else QPointF(left+max(6,min(track_w-13,track_w*remaining/100)),track_y+3.5)
                    self._scene.meter(p,box,theme,q,segments,fish)
                else:
                    skin_art.quota_bar(p, left, track_y, track_w, q['remaining_percent'], qcolor, segments, theme)
                self._hit_regions.append((QRectF(left, y+1, track_w, 58 if sky else 32), f'quota-{i}', tip))
                p.restore()

    def _paint_anttrail(self, p, w, theme, layout, pad):
        # 显示费用时与底景标题行对齐；隐藏费用时仅在右下角绘制紧凑小蚂蚁，不占空白模块框。
        y = layout.scenery_top
        shell = theme['shell']
        has_cost = bool(layout.cost_title.height)
        if not has_cost:
            rect = QRectF(w-58, y, 32, layout.ant_footer.height)
        elif shell == 'industrial':
            rect = QRectF(w-pad-35, y, 34, 36)
        elif shell == 'cosmos':
            rect = QRectF(w-70, y, 42, 36)
        elif shell == 'ocean':
            rect = QRectF(w-pad-34, y, 34, 20)
        elif shell == 'forest' or has_cost:
            rect = QRectF(w-pad-34, y-1, 34, 18)
        else:
            rect = QRectF(w-62, y, 34, layout.ant_footer.height)
        hit = QRectF(rect)
        if layout.ant_footer.height:
            # 独立入口避开右下角缩放手柄。
            hit.setRight(min(hit.right(), w-25))
        self._hit_regions.append((hit, 'anttrail', 'AntTrail · 蚁径  —  点击查看简介'))
        # 彩蛋平时用次要色，避免在数据区抢眼。
        hovered = self._hover_target == 'anttrail'
        ink = QColor(theme['accent'] if hovered else theme['faint'])
        if hovered:
            self._draw_rounded_box(p, rect, 6, _qcolor(ink, 38))
        if theme['shell'] == 'industrial':
            if not has_cost:
                steam.clockwork_ant(p, rect.center(), 0.72)
            return  # 显示费用时黄铜蚂蚁由蒸汽主题绘制在铭牌上。
        p.save()
        if theme['shell']=='forest':
            qt_scenes.forest.icon(p,'ant',rect.center(),18 if not has_cost else 25)
            p.restore()
            return
        if theme['shell']=='cosmos':
            self._scene.ant(p,rect)
            p.restore()
            return
        if theme['icon_style'] == 'pixel':
            skin_art.pixel_icon(p, 'ant', rect.center(), 20, ink)
            p.restore()
            return
        p.translate(rect.center())
        if theme['shell']=='ocean':
            p.setPen(ocean.stroke('#267f67',1))
            p.setBrush(QColor('#a4dca8'))
            p.drawEllipse(QRectF(-15,-4,30,11))
            p.scale(.72,.72)
        p.setPen(QPen(ink, 2 if theme['icon_style']=='bold' else 1.25, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        # 俯视小蚂蚁，六足与触角沿身体两侧镜像。
        for side in (-1, 1):
            for x, knee, tip in ((-3, -5, -8), (-2, -2, -1), (0, 2, 5)):
                p.drawPolyline([QPointF(x, side), QPointF(knee, 5*side), QPointF(tip, 7*side)])
            p.drawPolyline([QPointF(6, side), QPointF(9, 4.5*side), QPointF(12, 3.5*side)])
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(-8, 0), 4.3, 3.25)
        p.drawEllipse(QPointF(-1.6, 0), 2.9, 2.3)
        p.drawEllipse(QPointF(4.3, 0), 3.3, 3.15)
        p.restore()

    @staticmethod
    def _inline_cost_cells(width):
        # 费用标题、两笔金额和蚁径入口各占固定位置。
        start, end = 56, width-34
        split = start + round((end-start)*.43)
        return ((start, split-start-2), (split, end-split-2))

    def _paint_cost(self, p, w, snap, theme, layout, pad, breakdown):
        cost = snap['cost']
        y = layout.cost_title.top
        amounts = cost_buttons(cost, self.cost_scope)
        cells = self._inline_cost_cells(w-2*pad) if layout.amounts.top == y else None
        row_height = layout.cost_title.height if cells else 17
        title_box = QRectF(72 if theme['shell']=='industrial' else pad, y, 56 if cells else 150, row_height)
        title = self.ui('费用估算')
        if cost['note']:
            title += ' !'
            p.setFont(self._fit_font(title, title_box.width()-1, 13, bold=True))
            p.setPen(QColor(theme['warn']))
            self._hit_regions.append((title_box, 'cost-notice', cost['note']))
        else:
            p.setFont(self._section_font(theme['shell']=='paper'))
            p.setPen(QColor(theme['fg']))
        p.drawText(title_box, Qt.AlignVCenter, title)
        if theme['shell']=='industrial':
            cells=((55,103),(159,w-2*pad-195))
        elif theme['shell'] == 'cosmos':
            cells = qt_scenes.cosmos.price_cells(w)
        for i, (scope, label) in enumerate(amounts):
            label = self.ui(label)
            col = (w-2*pad)/2
            action = 'cost-' + scope
            left, width = cells[i] if cells else (i*col, col-2)
            rect = QRectF(pad+left, layout.amounts.top, width, layout.amounts.height)
            selected = self.cost_scope == scope
            if selected or self._hover_target == action:
                self._draw_rounded_box(p, rect, 4, _qcolor(theme['accent'], 24))
            p.setPen(QColor(theme['accent'] if selected or self._hover_target == action else theme['fg']))
            if theme['shell']=='industrial':
                label=label.lstrip('▸▾▴▶▼ ')
                # 两格同字号、同基线。为较长的部分费用预留横向压缩余量。
                rect_text=QRectF(rect)
                rect_text.setWidth((rect.width()-10)/.65)
                p.setFont(self._font(13,bold=True))
            elif theme['shell'] in ('cosmos','ocean','forest'):
                draw_icon = (qt_scenes.cosmos.icon if theme['shell']=='cosmos' else
                             qt_scenes.forest.icon if theme['shell']=='forest' else ocean.icon)
                draw_icon(p,'coin',QPointF(rect.left()+6,rect.center().y()),10,theme['accent'])
                label=label.lstrip('▸▾▴▶▼ ')
                right_pad = 2 if cells else 4
                rect_text=rect.adjusted(13,0,-right_pad,0)
                p.setFont(self._fit_font(label,rect_text.width(),13,medium=True,family=theme['numeric']))
            else:
                p.setFont(self._fit_font(label, rect.width()-8, 13, medium=True, family=theme['numeric']))
                rect_text=rect.adjusted(4,0,-4,0)
            # 明细标题和悬停提示始终保留完整金额，汇总栏不截断数字冒充更小的金额。
            tip = self.ui('收起费用明细' if selected else '展开费用明细') + '\n' + label
            scene_numbers = theme['shell'] in _ANIMATED_NUMBERS
            if labels.advance(p.font(), label, scene=scene_numbers) > rect_text.width():
                label = label.replace(',', '')
                if labels.advance(p.font(), label, scene=scene_numbers) > rect_text.width():
                    label = self.ui('部分金额…' if '（部分）' in cost[scope] else '查看金额…')
            if theme['shell']=='industrial':
                steam.fare_window(p, rect, label, selected or self._hover_target == action)
            else:
                self._stat_text(p, rect_text, Qt.AlignVCenter | Qt.TextSingleLine, label)
            self._hit_regions.append((rect, action, tip))
        if breakdown.height:
            title = self.ui(dict(amounts)[self.cost_scope].lstrip('▸▾▴▶▼ '))
            heading = QRectF(pad, layout.detail_top-COST_DETAIL_HEADER, w-2*pad, COST_DETAIL_HEADER)
            close = QRectF(heading.right()-86, heading.top(), 86, heading.height())
            summary = heading.adjusted(3, 0, -90, 0)
            p.setFont(self._fit_font(title, summary.width(), 12, bold=True))
            p.setPen(QColor(theme['fg']))
            self._stat_text(p, summary, Qt.AlignVCenter | Qt.AlignLeft, title)
            button = close.adjusted(7, 1, -1, -1)
            hover = self._hover_target == 'cost-collapse'
            self._draw_rounded_box(p, button, 5, _qcolor(theme['accent'], 40 if hover else 16),
                                   _qcolor(theme['accent'], 125 if hover else 72))
            p.setFont(self._font(11, medium=True))
            p.setPen(QColor(theme['accent']))
            p.drawText(button, Qt.AlignCenter, self.ui('收起明细')+'  ▴')
            self._hit_regions.append((close, 'cost-collapse', '收起费用明细'))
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
                flags = align | Qt.AlignVCenter | wrap
                if cell.literal:
                    p.drawText(text_rect, flags, cell.text)
                else:
                    self._stat_text(p, text_rect, flags, cell.text)
            line_y += breakdown.round_height
            for i, (row, height) in enumerate(breakdown.rows):
                x = pad
                p.setPen(QColor(theme['muted'] if i == 0 else theme['fg']))
                for j, (text, col) in enumerate(zip(row, breakdown.widths)):
                    align = Qt.AlignLeft if j == 0 else Qt.AlignRight
                    self._stat_text(p, QRectF(x, line_y, col-4, height), align | Qt.AlignVCenter | Qt.TextWrapAnywhere, text)
                    x += col
                line_y += height
            p.setPen(QColor(theme['muted']))
            for text, height in breakdown.notes:
                self._stat_text(p, QRectF(pad, line_y, w-2*pad-4, height), WRAPPED_TEXT, text)
                line_y += height
        p.setFont(self._font(9.5))
        p.setPen(QColor(theme['muted']))
        if breakdown.height:
            basis = '按 Codex 企业公开价估算 · 非实际账单'
            p.drawText(QRectF(pad, layout.basis.top, w-2*pad, layout.basis.height), Qt.AlignVCenter, self.ui(basis))
        if cost['note'] and layout.note.height:
            note_rect = QRectF(pad, layout.note.top, w-2*pad, layout.note.height)
            self._stat_text(p, note_rect, WRAPPED_TEXT, cost['note'])
            self._hit_regions.append((note_rect, 'cost-note', cost['note']))

    def _paint_footer(self, p, w, h, snap, theme, layout):
        if snap['feedback']['visible']:
            self._draw_feedback_banner(p, w, layout.feedback.top, snap, theme)

        self._draw_resize_grips(p, w, h, theme)
