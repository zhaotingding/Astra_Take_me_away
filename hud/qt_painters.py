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
    QPen,
    QRadialGradient,
)

from composer import composer_inks, pace_ink
from astra_watch import fingerprint_card
from auto_probe import REVIEW, INSTALL_REASONS, PROBE_COUNT, probe_time
from hud_model import QUOTA_ROW_HEIGHT, compact_tokens, format_duration_ms, quota_color
from hud_model import short_duration, speed_label
from hud_model import CONTEXT_ROW, GREEN, GREEN_LIGHT, TOP_COLORS, context_rows, context_segments, context_tooltip, trend_color
from hud_model import HUD_NAME, cost_buttons
from pixel import GLYPHS, digit_cells
from skins import SKINS
import release

WRAPPED_TEXT = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWrapAnywhere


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
    def _font(size, bold=False, mono=False, medium=False):
        family = 'Consolas' if mono else 'Microsoft YaHei UI'
        f = QFont(family)
        f.setPixelSize(max(7, int(round(size))))
        if bold:
            f.setWeight(QFont.Bold)
        elif medium:
            f.setWeight(QFont.DemiBold)
        return f

    def _fit_font(self, text, width, size, **style):
        """常用内容用大字，长数值只在本列内缩小，不改变布局高度。"""
        font = self._font(size, **style)
        while size > 9 and QFontMetricsF(font).horizontalAdvance(text) > width:
            size -= 1
            font = self._font(size, **style)
        return font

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

    def _draw_icon(self, p: QPainter, kind: str, rect: QRectF, color: QColor):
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

    def _draw_card_shell(self, p: QPainter, w: float, h: float, radius: float, theme: dict):
        rect = QRectF(0.6, 0.6, w - 1.2, h - 1.2)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        # Translucent frosted glass base with subtle top-to-bottom depth gradient
        top_c = _qcolor(theme['surface'], theme['surface_alpha'])
        bot_c = _qcolor(theme['bg'], 255 if theme['surface_alpha'] == 255 else min(252, theme['surface_alpha'] + 14))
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

    def _draw_toolbar(self, p: QPainter, w: float, y: float, theme: dict):
        items = [
            ('theme', f'切换主题（当前：{SKINS.get(self.skin, self.skin)}）'),
            ('settings', '设置（也可右键打开）'),
            ('collapse', '取消固定并收起' if self.view_mode == 'expanded' else '收起到小浮窗'),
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
            self._draw_icon(p, action, rect, color)
        if self.update_available:
            start_x -= btn_size + gap
            self._paint_update_notice(p, QRectF(start_x, y, btn_size, btn_size))
        return start_x

    def _draw_resize_grips(self, p: QPainter, w: float, h: float, theme: dict):
        if self.pin:
            return
        if self._display_state == 'expanded':
            for edge, y in (('top', 0), ('bottom', h-10)):
                tag = 'resize-' + edge
                rect = QRectF(24, y, w-48, 10)
                self._hit_regions.append((rect, tag, '上下拖动调整显示模块 · 双击显示全部已选模块'))
                active = self._hover_target == tag
                ink = _qcolor(theme['accent'] if active else theme['muted'], 230 if active else 95)
                self._draw_rounded_box(p, QRectF(w/2-17, y+4, 34, 2.5), 1.25, ink)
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

    def _small_probe_badge(self):
        probe = self._latest_probe()
        if not probe or probe.signal == 'idle':
            if self._demo_mode:
                return self.ui('示例判定'), '#99edb7', False
            return None
        strong = probe.confidence_grade == '相当可信'
        if probe.signal == 'match':
            return self.ui('模型一致'), '#067341' if strong else '#99edb7', strong
        if probe.signal == 'mismatch':
            return self.ui('模型不一致' if strong else '疑似不一致'), '#db1427' if strong else '#ffa6af', strong
        if probe.signal == 'retry':
            return self.ui('可重试'), '#ffdb53', False
        return self.ui('模型存疑'), '#ffdb53', False

    def _badge_width(self, text, narrow):
        # 宽栏按最长标签留位，切换判定或额度档位时速度不左右跳。
        fm = QFontMetricsF(self._font(9 if narrow else 11, bold=True))
        widest = max(fm.horizontalAdvance(self.ui(t)) for t in ('模型不一致', '疑似不一致', '模型存疑'))
        return math.ceil(fm.horizontalAdvance(text) if narrow else widest) + (4 if narrow else 7)

    def _paint_small_probe(self, p, badge, left, cy, narrow=False):
        text, color, dark = badge
        p.save()
        p.setFont(self._font(9 if narrow else 11, bold=True))
        width = self._badge_width(text, narrow)
        rect = QRectF(left, cy-8.5, width, 17)
        self._draw_rounded_box(p, rect, 5, QColor(color))
        p.setPen(QColor('#ffffff' if dark else '#15191e'))
        p.drawText(rect, Qt.AlignCenter, text)
        p.restore()
        return rect.right()

    def _paint_update_notice(self, p, rect):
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
            lines.append('仍含网络及调度时间')
        return '\n'.join(lines)

    def _paint_speed_marker(self, p, x, y, size, theme, turn, ink):
        # 字号和数字坐标只取决于数值。波浪号、扳手共用左侧的固定方格。
        if turn.get('tool_active'):
            self._paint_wrench(p, x, y, size, theme)
        elif turn.get('dragon') and self.display_options.get('wait_style','dragon') == 'dragon':
            self._paint_dragon(p, QRectF(x,y-size/2,size,size),theme,turn['dragon'])
        elif turn['speed_value'].startswith('~'):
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
        animate = self.display_options.get('dragon_motion', True) and mood not in ('cheer', 'surprise')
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

    def _paint_activity(self, p, x, y, size, theme, turn):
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
        left = 1 + self._badge_width(badge[0], narrow) + gap if badge else 1
        turn = snap.get('turn', {})
        if speed and not waiting and turn.get('fallback'):
            speed = speed.replace(' tok/s', ' ' + self.ui('综合'))
        activity = (turn.get('tool_active') or turn.get('first_wait') or turn.get('provisional')
                    or turn.get('dragon') or turn.get('speed_numeric') is not None)
        icon = 0
        if speed and activity and (not waiting or turn.get('dragon') == 'surprise'):
            if turn.get('first_wait'):
                icon = 0 if self.display_options.get('wait_style')=='timer' else (20 if narrow else 24)
            else:
                icon = 13 if narrow else 16
            speed = speed.removeprefix('~')
        left += icon
        font = _inline_speed_font()
        pace_width = 0
        if pace:
            space = right - left - QFontMetricsF(font).horizontalAdvance(speed) - gap
            for size in (13, 12, 11, 10):
                pace_font = self._font(size)
                pace_width = QFontMetricsF(pace_font).horizontalAdvance(pace)
                if pace_width <= space:
                    break
            small = _inline_speed_font()
            small.setPixelSize(10)
            room = right - left - gap - QFontMetricsF(small).horizontalAdvance(speed)
            if pace_width > room:
                pace = QFontMetricsF(pace_font).elidedText(pace, Qt.ElideRight, max(0, int(room)))
                pace_width = QFontMetricsF(pace_font).horizontalAdvance(pace)
            right -= pace_width + gap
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
        x = left if badge and not hidden else max(left, right - speed_width)
        if badge:
            self._paint_small_probe(p, badge, x-left+1, h/2, narrow)
        if speed:
            if icon:
                if turn.get('first_wait'):
                    self._paint_activity(p, x-icon, h/2, icon, self._active_theme(), turn)
                else:
                    self._paint_speed_marker(p,x-icon,h/2,icon-1,self._active_theme(),turn,primary)
            if turn:
                self._hit_regions.append((QRectF(x-icon,0,speed_width+icon,h),'expand-pill',self._rate_tip(turn)))
            p.drawText(QPointF(x, (h+metrics.ascent()-metrics.descent())/2), speed)
        if pace:
            p.setFont(pace_font)
            p.setPen(QColor(pace_ink(self.composer_background, snap['lowest_quota'])))
            p.drawText(QRectF(x+speed_width+gap, 0, pace_width+1, h), Qt.AlignVCenter | Qt.AlignLeft, pace)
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
        left = self._paint_small_probe(p, badge, 30, cy) + 5 if badge else 30
        speed = snap['turn']['speed_value'].removeprefix('~')
        active = snap['turn'].get('tool_active') and 'speed' not in hidden
        unit = self.ui('综合') if snap['turn'].get('fallback') else 'tok/s'
        ink = theme['muted'] if active else theme['fg']
        start = left
        if snap['turn'].get('first_wait') and 'speed' not in hidden:
            if self.display_options.get('wait_style')!='timer':
                self._paint_activity(p,left,cy,27,theme,snap['turn'])
                left += 30
        elif 'speed' not in hidden and (active or snap['turn'].get('provisional') or snap['turn'].get('dragon')
                                       or snap['turn'].get('speed_numeric') is not None):
            self._paint_speed_marker(p, left, cy, 17, theme, snap['turn'], ink)
            left += 18
        if 'speed' in hidden:
            sep_x = left
        elif snap['turn'].get('first_wait'):
            p.setFont(self._font(14,medium=True,mono=True))
            p.setPen(QColor(theme['fg']))
            text = snap['turn']['wait_text']
            p.drawText(QRectF(left,0,74,h), Qt.AlignVCenter | Qt.AlignLeft, text)
            sep_x = left+QFontMetricsF(p.font()).horizontalAdvance(text)+6
        elif theme.get('pixel_digits'):
            step = min(2.4, 57 / max(1, digit_cells(speed)))
            end_x = self._draw_pixel_number(p, left, cy - 7 * step / 2.0, speed, step, ink)
            p.setFont(self._font(10, mono=True))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(end_x+3, 0, 33, h), Qt.AlignVCenter | Qt.AlignLeft, unit)
            sep_x = end_x + 36
        else:
            text = speed + ' ' + unit
            font = _inline_speed_font()
            reserve = 30 if 'pace' in hidden and not snap['pill_secondary'].get('action') else 88
            while font.pixelSize() > 10 and QFontMetricsF(font).horizontalAdvance(text) > w-left-reserve:
                font.setPixelSize(font.pixelSize()-1)
            p.setFont(font)
            p.setPen(QColor(ink))
            width = QFontMetricsF(font).horizontalAdvance(text)
            p.drawText(QRectF(left, 0, width+1, h), Qt.AlignVCenter | Qt.AlignLeft, text)
            sep_x = left + width + 7
        if 'speed' not in hidden:
            self._hit_regions.append((QRectF(start,0,sep_x-start,h),'expand-pill',self._rate_tip(snap['turn'])))
        sec = snap['pill_secondary']
        quota = snap['lowest_quota']
        if 'pace' in hidden and not sec.get('action'):
            sec = None
        elif quota and quota['pace_label'] and not sec.get('action'):
            sec = dict(text=quota['pace_label'], pace_gap=quota['pace_gap'], tone='quota')
        if sec is None and 'speed' in hidden and not badge:
            sec = dict(text=self.ui('待抽检'), tone='muted')
        if sec:
            if sep_x > 30:
                p.setPen(QPen(_qcolor(theme['border'], max(34, theme['border_alpha'])), 1.0))
                p.drawLine(QPointF(sep_x, 11.0), QPointF(sep_x, h - 11.0))
            chip_rect = QRectF(sep_x + 5, 8.0, w - 32 - sep_x, h - 16.0)
            ink = (quota_color(sec['pace_gap'], theme['dark']) if 'pace_gap' in sec
                   else self._tone_color(theme, sec['tone']))
            if sec.get('action'):
                self._hit_regions.append((chip_rect, sec['action'], '点击处理异常'))
                self._draw_rounded_box(p, chip_rect, 7.0, _qcolor(ink, 36), _qcolor(ink, 110), 1.0)
            p.setFont(self._fit_font(sec['text'], chip_rect.width()-2, 12, medium=bool(sec.get('action'))))
            p.setPen(QColor(ink if sec['tone'] != 'muted' else theme['muted']))
            elided = QFontMetricsF(p.font()).elidedText(sec['text'], Qt.ElideRight, int(chip_rect.width()-2))
            p.drawText(chip_rect, Qt.AlignCenter, elided)

        # Subtle expand chevron on right
        chev_rect = QRectF(w - 26.0, 8.0, 18.0, h - 16.0)
        if self.update_available:
            self._paint_update_notice(p, chev_rect)
            return
        self._hit_regions.append((chev_rect, 'expand-pill', '单击展开详情面板'))
        p.setPen(QPen(_qcolor(theme['muted'], 185), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx, cy2 = chev_rect.center().x(), chev_rect.center().y()
        p.drawLine(QPointF(cx - 3.2, cy2 + 1.5), QPointF(cx, cy2 - 1.8))
        p.drawLine(QPointF(cx, cy2 - 1.8), QPointF(cx + 3.2, cy2 + 1.5))

    def _paint_brand(self, p, rect, theme):
        self._hit_regions.append((rect, 'drag-title', '位置已锁定，右键可解锁' if self.pin else '拖动移动面板'))
        p.setFont(self._fit_font(HUD_NAME, rect.width(), 13, bold=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, HUD_NAME)

    # --- State 2: Compact Card ---
    def _paint_compact(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, 14.0, theme)
        # Header
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        self._draw_status_dot(p, 18.0, 22.0, dot_color, snap['header']['pulse'])
        tb_left = self._draw_toolbar(p, w, 11.0, theme)

        self._paint_brand(p, QRectF(29, 11, tb_left-35, 22), theme)

        hidden = self.display_options['card']
        # Hero Speed + Status/Duration badge
        if 'speed' not in hidden and snap['turn'].get('first_wait'):
            self._paint_activity(p,12,56,36,theme,snap['turn'])
            left = 16 if self.display_options.get('wait_style')=='timer' else 52
            p.setPen(QColor(theme['fg']))
            p.setFont(self._fit_font(snap['turn']['wait_text'],104,24,bold=True,mono=True))
            p.drawText(QRectF(left,37,104,36),Qt.AlignVCenter | Qt.AlignLeft,snap['turn']['wait_text'])
            self._hit_regions.append((QRectF(12,37,137,36),'rate-info',self._rate_tip(snap['turn'])))
        elif 'speed' not in hidden:
            speed = snap['turn']['speed_value'].removeprefix('~')
            active = snap['turn'].get('tool_active')
            ink = theme['muted'] if active else theme['fg']
            left = 37
            self._paint_speed_marker(p, 14, 55, 20, theme, snap['turn'], ink)
            if theme.get('pixel_digits'):
                step = min(4.2, (w - 130.0) / max(1, digit_cells(speed)))
                end_x = self._draw_pixel_number(p, left, 42.0, speed, step, ink)
                sx = end_x + 4.0
            else:
                p.setFont(self._font(28, bold=True, mono=True))
                fm = QFontMetricsF(p.font())
                p.setPen(QColor(ink))
                p.drawText(QRectF(left, 38.0, 150.0, 34.0), Qt.AlignVCenter | Qt.AlignLeft, speed)
                sx = left + fm.horizontalAdvance(speed) + 4.0
            self._hit_regions.append((QRectF(12,38,sx+35,36),'rate-info',self._rate_tip(snap['turn'])))
            p.setFont(self._font(11.5, mono=True))
            p.setPen(QColor(theme['muted']))
            unit = self.ui('综合') if snap['turn'].get('fallback') else 'tok/s'
            p.drawText(QRectF(sx, 50.0, 46.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, unit)

        # Status + duration pill on right
        if 'status' not in hidden:
            dur = snap['turn']['duration_text']
            badge_txt = f"{snap['header']['status_label']}" + (f' · {dur}' if dur != '—' else '')
            if snap['turn'].get('tool_active') or snap['turn'].get('first_wait'):
                badge_txt = snap['header']['status_label']
            p.setFont(self._font(10.5, medium=True))
            bw = QFontMetricsF(p.font()).horizontalAdvance(badge_txt) + 14.0
            brect = QRectF(w - 16.0 - bw, 46.0, bw, 20.0)
            self._draw_rounded_box(p, brect, 10.0, _qcolor(dot_color, 34))
            p.setPen(QColor(dot_color))
            p.drawText(brect, Qt.AlignCenter, badge_txt)

        # Bottom summary line: completed turns and quota.
        bottom_y = 42.0 if 'speed' in hidden and 'status' in hidden else 84.0
        if 'rounds' not in hidden:
            p.setFont(self._font(11))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(16.0, bottom_y, 48.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, self.ui('已完成'))
            p.setFont(self._font(11.5, medium=True))
            p.setPen(QColor(theme['fg']))
            done = '—' if self.loading else str(snap['turn']['completed_turns']) + ('' if self.ui.en else ' 轮')
            p.drawText(QRectF(62.0, bottom_y, 118.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, done)

        lq = snap['lowest_quota']
        if not lq and 'quota' not in hidden:
            p.setPen(QColor(theme['muted']))
            p.setFont(self._font(11))
            p.drawText(QRectF(16, bottom_y, w-32, 20), Qt.AlignVCenter | Qt.AlignRight, self.ui('额度待刷新'))
        if lq and 'quota' not in hidden:
            qcol = quota_color(lq['pace_gap'], theme['dark'])
            qtxt = f"{lq['short_label']} {lq['remaining_text']}"
            urgent = lq['urgent']
            p.setFont(self._font(10.5, medium=urgent, mono=True))
            qw = QFontMetricsF(p.font()).horizontalAdvance(qtxt) + (12.0 if urgent else 2.0)
            qrect = QRectF(w - 16.0 - qw, bottom_y, qw, 20.0)
            if urgent:
                self._draw_rounded_box(p, qrect, 6.0, _qcolor(qcol, 34))
            p.setPen(QColor(qcol))
            p.drawText(qrect, Qt.AlignCenter if urgent else (Qt.AlignVCenter | Qt.AlignRight), qtxt)

        if snap['feedback']['visible']:
            self._draw_feedback_banner(p, w, h-44.0, snap, theme)
        self._draw_resize_grips(p, w, h, theme)

    def _paint_context(self, p, box, snap, theme, fill, border):
        ctx = snap['context_window']
        expanded = self.context_open and bool(ctx)
        rows = context_rows(snap, theme['dark'])
        mix = snap.get('context_mix')
        self._draw_rounded_box(p, box, 9, fill, border, .8)
        p.save()
        x, y, width = box.x()+10, box.y(), box.width()-20
        p.setFont(self._font(13, medium=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(x, y+5, 94, 17), Qt.AlignVCenter, self.ui('上下文窗口'))
        if ctx:
            self._hit_regions.append((box, 'context-window', '点击查看最近一次上下文的构成，按日志的实际窗口上限计算'))
            pct = ctx['percent']
            color = GREEN if theme['dark'] else GREEN_LIGHT
            p.setPen(QColor(theme['danger'] if pct >= 95 else color))
            p.setFont(self._font(14, bold=True, mono=True))
            p.drawText(QRectF(x+74, y+4, 54, 19), Qt.AlignVCenter, f'{pct:.1f}%')
            p.setFont(self._font(13, medium=True, mono=True))
            p.setPen(QColor(theme['fg']))
            amount = f"{compact_tokens(ctx['used'])} / {compact_tokens(ctx['limit'])}"
            p.drawText(QRectF(x+130, y+4, width-130, 19), Qt.AlignRight | Qt.AlignVCenter, amount)
            # 同一组累计边界同时用于绘制、鼠标命中和明细高亮，不放大小项。
            scaled = bool(rows and mix['overflow'])
            segments = context_segments(rows, ctx, color, theme['dim'])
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
                if scaled and key != 'free':
                    tip += ' · 按快照比例折算'
                elif key == 'used':
                    tip += ' · 暂无可用分项'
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
            p.setPen(QColor(theme['muted']))
            text = f"剩余 {compact_tokens(ctx['free'])}  ·  压缩记录 {snap['compactions']} 次"
            text = self.ui(text)
            p.setFont(self._fit_font(text, width-76, 12))
            p.drawText(QRectF(x, y+40, width-76, 18), Qt.AlignVCenter, text)
            p.setFont(self._font(12))
            p.setPen(QColor(color))
            p.drawText(QRectF(x+width-72, y+40, 72, 18), Qt.AlignRight | Qt.AlignVCenter,
                       self.ui('收起  ▴' if expanded else '查看构成  ▾'))
            if expanded:
                p.setPen(QPen(border, 1))
                p.drawLine(QPointF(x, y+62), QPointF(x+width, y+62))
                p.setFont(self._font(11, medium=True))
                p.setPen(QColor(theme['muted']))
                if rows:
                    note = '估算超出快照 · 已按比例折算' if scaled else '本地估算 · 前 3 项分色'
                    p.drawText(QRectF(x,y+65,width-120,17), Qt.AlignVCenter, self.ui(note))
                    p.drawText(QRectF(x+width-130,y+65,66,17), Qt.AlignVCenter | Qt.AlignRight, 'Token')
                    p.drawText(QRectF(x+width-62,y+65,62,17), Qt.AlignVCenter | Qt.AlignRight, self.ui('占窗口'))
                else:
                    note = '正在后台计算上下文分类…' if snap.get('mix_pending') else '分项不可用 · 缺少可识别内容或本地词表'
                    p.drawText(QRectF(x,y+65,width,17), Qt.AlignVCenter, self.ui(note))
                pos = y+84
                for idx, (key, title, tint, tip, value) in enumerate(rows):
                    region = QRectF(x-4, pos, width+8, CONTEXT_ROW)
                    action = 'context-part-'+key
                    if scaled and key != 'free':
                        tip = f"按快照比例折算 · 原估 {mix['counts'][key]:,} Token · {tip}"
                    self._hit_regions.append((region, action, context_tooltip(key, title, value, ctx['limit']) + ' · ' + tip))
                    group = 'rest' if idx >= len(TOP_COLORS) and key != 'free' else key
                    if self._hover_target in (action, 'context-bar-'+group):
                        self._draw_rounded_box(p, region, 4, _qcolor(tint, 46))
                    self._draw_rounded_box(p, QRectF(x, pos+5, 8, 8), 2, QColor(tint))
                    p.setFont(self._font(12))
                    p.setPen(QColor(theme['fg']))
                    p.drawText(QRectF(x+15, pos, 120, CONTEXT_ROW), Qt.AlignVCenter, self.ui(title))
                    p.setFont(self._font(13, mono=True))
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
                    p.setFont(self._font(12))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(cell, Qt.AlignCenter, self.ui(title))
                    p.setFont(self._font(12, medium=True, mono=True))
                    p.setPen(QColor(theme['fg']))
                    p.drawText(cell.translated(0, 17), Qt.AlignCenter, compact_tokens(ctx.get(key)))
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
        if state == 'uncertain':
            state = 'retry'
        return colors[state][0 if theme['dark'] else 1] if state in colors else theme['muted']

    def _paint_match_lamp(self, p, center, state, theme):
        lit = state in ('match', 'mismatch', 'likely_match', 'likely_mismatch', 'retry', 'uncertain')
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
        # 每格扣掉刻度宽度后再按时间填充，平头端点不会吞掉小缺口。
        center = box.center()
        radius = box.width()/2
        separator = 1.7
        step = 360 / ticks
        gap = math.degrees(separator / radius)
        remaining = (percent or 0) * ticks / 100
        green = GREEN if theme['dark'] else GREEN_LIGHT
        p.setPen(QPen(QColor(green), 2.7, Qt.SolidLine, Qt.FlatCap))
        for i in range(ticks):
            fraction = min(1, remaining-i)
            if fraction <= 0:
                break
            start = 90 - i*step - gap/2
            p.drawArc(box, round(start*16), -round((step-gap)*fraction*16))
        for i in range(ticks):
            angle = math.tau*i/ticks
            direction = QPointF(math.sin(angle), -math.cos(angle))
            p.setPen(QPen(QColor(theme['surface']), separator, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(center+direction*(radius-2.3), center+direction*(radius+2.3))
            p.setPen(QPen(QColor(theme['fg']), 1.25, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(center+direction*(radius+1.6), center+direction*(radius+3.2))
        p.setPen(QPen(QColor(theme['muted']), 2.3, Qt.SolidLine, Qt.RoundCap))
        for direction in (-1, 1):
            x, y = box.center().x(), box.top()
            p.drawLine(QPointF(x+direction*10, y-1), QPointF(x+direction*14, y+2))
        # 天/小时和小时/分钟都以首段为主，保留第二个单位的对比色。
        secondary = '#ffbf64' if theme['dark'] else '#ac5100'
        pieces = re.findall(r'\d+[dhms]', text) or [text]
        p.setFont(self._fit_font(text, box.width()-5, 13, mono=True, bold=True))
        fm = QFontMetricsF(p.font())
        x = center.x() - (sum(fm.horizontalAdvance(v) for v in pieces)+len(pieces)-1)/2
        for index, part in enumerate(pieces):
            ink = secondary if index else green
            p.setPen(QColor(ink if percent is not None else theme['muted']))
            p.drawText(QPointF(x, center.y() + (fm.ascent()-fm.descent())/2), part)
            x += fm.horizontalAdvance(part)+1
        p.restore()

    def _paint_trend(self, p, box, samples, theme):
        """按所选测速方式绘制已结束轮次，默认选中最新一轮。"""
        p.save()
        self._draw_rounded_box(p, box, 9, _qcolor(theme['tile'], theme['tile_alpha']),
                               _qcolor(theme['border'], 30), 0.8)
        if not samples:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['muted']))
            p.drawText(box, Qt.AlignCenter, self.ui('正在读取速度曲线…' if self.loading else '等待首笔有效用量'))
            p.restore()
            return
        peak = max((item['rate'] for item in samples if item['valid']), default=None)
        mid_label = f'{peak/2:.1f}' if peak else '—'
        p.setFont(self._font(12, mono=True))
        left = box.left() + 19 + QFontMetricsF(p.font()).horizontalAdvance(mid_label)
        right = box.right() - 11
        top, bottom = box.top() + 29, box.bottom() - 29
        step = (right - left) / max(1, len(samples) - 1)
        first_x = left if len(samples) > 1 else (left + right)/2
        selected = len(samples) - 1
        for i in range(len(samples)):
            x = first_x + step*i
            hit = QRectF(x-step/2, box.top(), step, box.height()).intersected(box)
            action = f'trend-{i}'
            self._hit_regions.append((hit, action, ('综合吞吐' if samples[i].get('basis') == 'total' else '模型均速 ≈')
                                      if samples[i]['valid'] else '记录不完整'))
            if self._hover_target == action:
                selected = i
        row = samples[selected]
        count = len(samples)
        stamp = time.strftime('%H:%M:%S', time.localtime(row['end'])) if row.get('end') else ''
        if row.get('provisional'):
            stamp = self.ui('本轮估算')
        heading = f"近 {count} 轮    #{row.get('number', selected+1)}   {stamp}"
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(theme['muted']))
        header = box.adjusted(10, 4, -10, -box.height()+22)
        heading = self.ui(heading)
        p.drawText(header, Qt.AlignLeft | Qt.AlignVCenter, heading)
        detail = (f"输出 {compact_tokens(row.get('output_tokens'))} · {format_duration_ms(row.get('duration_ms'))}"
                  if row['valid'] else '记录不完整')
        if row.get('provisional'):
            detail = f"输出 {compact_tokens(row['output_tokens'])}"
        detail = self.ui(detail)
        space = header.width() - QFontMetricsF(p.font()).horizontalAdvance(heading) - 8
        p.setFont(self._fit_font(detail, space, 12, medium=True))
        p.drawText(header, Qt.AlignRight | Qt.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(detail, Qt.ElideRight, max(1, space)))
        cursor = first_x + selected*step
        p.setFont(self._font(12, mono=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(box.left()+6, (top+bottom)/2-13, left-box.left()-14, 18),
                   Qt.AlignRight | Qt.AlignVCenter, mid_label)
        p.setFont(self._font(10, mono=True))
        p.drawText(QRectF(box.left()+4, (top+bottom)/2+1, left-box.left()-11, 14),
                   Qt.AlignRight | Qt.AlignVCenter, 'tok/s')
        p.setPen(QPen(_qcolor(theme['muted'], 74), .9, Qt.DashLine))
        p.drawLine(QPointF(left, (top+bottom)/2), QPointF(right, (top+bottom)/2))
        p.drawLine(QPointF(cursor, top-3), QPointF(cursor, bottom+3))
        line_color = trend_color(self.display_options, theme)
        # 按缺失点断开，每段内的平滑连接不超过相邻两个测量值。
        runs = []
        for idx, item in enumerate(samples):
            if not item['valid']:
                continue
            if not idx or not samples[idx-1]['valid']:
                runs.append([])
            dot = QPointF(first_x + idx*step, bottom - (bottom-top)*item['rate']/(peak or 1))
            runs[-1].append((idx, dot))
        fade = QLinearGradient(0, top, 0, bottom)
        fade.setColorAt(0, _qcolor(line_color, 62))
        fade.setColorAt(1, _qcolor(line_color, 2))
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
            p.setPen(QPen(QColor(line_color), 2))
            p.drawPath(line)
            for idx, dot in run:
                if idx == selected:
                    p.setPen(QPen(QColor(line_color), 2))
                    p.setBrush(QColor(theme['surface']))
                    radius = 3.8
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(line_color))
                    radius = 1.8
                p.drawEllipse(dot, radius, radius)
        cy = box.bottom()-13
        p.setPen(QPen(QColor(line_color), 2.5, Qt.SolidLine, Qt.RoundCap))
        key_x = box.left()+11
        p.drawLine(QPointF(key_x, cy), QPointF(key_x+10, cy))
        p.setFont(self._font(12))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(key_x+16, cy-9, 35, 18), Qt.AlignVCenter, self.ui('速度'))
        peak_text = f'峰值  {peak:.1f} tok/s' if peak is not None else '峰值  —'
        p.drawText(QRectF(right-140, cy-9, 140, 18), Qt.AlignRight | Qt.AlignVCenter, self.ui(peak_text))
        p.setFont(self._font(14, medium=True, mono=True))
        p.setPen(QColor(line_color))
        rate = row.get('rate')
        p.drawText(QRectF(key_x+44, cy-9, 122, 18), Qt.AlignVCenter, f'{rate:.1f} tok/s' if rate is not None else '—')
        p.restore()

    # --- State 3: Expanded Frosted-Glass Detail HUD ---
    def _paint_expanded(self, p: QPainter, w: float, h: float, snap: dict, theme: dict):
        self._draw_card_shell(p, w, h, 16.0, theme)
        pad = 16.0
        tile_fill = _qcolor(theme['tile'], theme['tile_alpha'])
        tile_border = _qcolor(theme['border'], max(16, theme['border_alpha'] - 8))

        layout, breakdown = self._expanded_parts(snap)
        self._paint_header(p, w, snap, theme, layout, pad)
        if layout.fingerprint.height:
            self._paint_fingerprint(p, w, snap, theme, layout, pad)
        self._paint_turn(p, w, snap, theme, layout, pad, tile_fill, tile_border)
        if layout.quotas.height:
            self._paint_quotas(p, w, snap, theme, layout, pad)
        if layout.cost_title.height:
            self._paint_cost(p, w, snap, theme, layout, pad, breakdown)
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
        self._paint_brand(p, QRectF(30, toolbar.top, version_box.left()-35, toolbar.height), theme)
        ink = theme['accent']
        self._draw_rounded_box(p, version_box, 6, _qcolor(ink, 40 if self._hover_target == 'version' else 22),
                               _qcolor(ink, 68), .8)
        version = self.ui('预览') if self._demo_mode else 'v' + release.VERSION
        p.setFont(self._fit_font(version, version_box.width()-4, 12, medium=True, mono=not self._demo_mode))
        p.setPen(QColor(ink))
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
        hovered = self._hover_target == 'model-watch'
        model, strength, _, tip = fingerprint_card(monitor)
        if model == '模型指纹':
            model = '等待模型记录' if not strength else '模型待核对'
        self._hit_regions.append((bar, 'model-watch', tip))
        title, strength = self.ui(title), self.ui(strength)
        if not monitor.get('turn') or model in ('等待模型记录', '模型待核对', '模型未记录'):
            model = self.ui(model)
        badge_font = self._fit_font(title, 102, 13, bold=True)
        label_w = max(76, math.ceil(QFontMetricsF(badge_font).horizontalAdvance(title)) + 10)
        lamp_x = bar.right() - label_w - 27
        probe_box = QRectF(bar.right()-label_w-6, bar.top()+23, label_w, 21)
        self._hit_regions.append((probe_box, 'model-probe', '打开数字指纹面板，不会自动发起请求'))
        lit = signal != 'idle'
        self._draw_rounded_box(p, bar, 8, _qcolor(ink, 50 if signal == 'mismatch' else 36 if hovered else 20),
                               _qcolor(ink, 230 if signal == 'mismatch' else 135 if lit else 55))
        # 先留出档位空间，长模型名从中间省略，悬停可核对完整 ID。
        left = bar.left() + 10
        available = lamp_x - left - 19
        p.setFont(self._font(12, medium=True))
        strength_w = min(available * .46, QFontMetricsF(p.font()).horizontalAdvance(strength) + 12) if strength else 0
        p.setFont(self._fit_font(model, available-strength_w-8, 14, bold=True))
        fm = QFontMetricsF(p.font())
        name = fm.elidedText(model, Qt.ElideMiddle, available-strength_w-7)
        name_box = QRectF(left, bar.top()+3, fm.horizontalAdvance(name)+1, 19)
        p.setPen(QColor(theme['fg']))
        p.drawText(name_box, Qt.AlignLeft | Qt.AlignVCenter, name)
        if strength:
            tag = QRectF(name_box.right()+6, bar.top()+4, strength_w, 17)
            accent = theme['accent']
            self._draw_rounded_box(p, tag, 5, _qcolor(accent, 35))
            p.setFont(self._font(12, medium=True))
            p.setPen(QColor(accent))
            p.drawText(tag, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(strength, Qt.ElideRight, strength_w-4))
        p.setFont(badge_font)
        badge = QRectF(probe_box.left(), bar.top()+4, label_w, 19)
        if lit:
            self._draw_rounded_box(p, badge, 5, QColor(ink))
            p.setPen(QColor('#091b19') if theme['dark'] else QColor('white'))
        else:
            p.setPen(QColor(ink))
        p.drawText(badge, Qt.AlignCenter, title)
        self._paint_match_lamp(p, QPointF(lamp_x, bar.center().y()+1), signal, theme)
        signal_tip = '当前对话暂无新版三组抽检结果。旧版记录只在历史中显示。'
        if testing:
            signal_tip = f'{running.reason}中 · 并发 {PROBE_COUNT} 组，可在指纹配置中停止本次。'
        elif latest:
            outcome = '' if latest.winner else ' · ' + latest.status
            signal_tip = f'{latest.reason} · 目标 {latest.target}{outcome}\n{latest.explanation}'
        self._hit_regions.append((QRectF(lamp_x-15, bar.y()+2, bar.right()-lamp_x+13, 21),
                                  'model-probe', signal_tip))
        p.setFont(self._font(13, bold=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(left, bar.top()+23, 54, 19), Qt.AlignLeft | Qt.AlignVCenter,
                   'Probe' if self.ui.en else '模型指纹')
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(theme['muted']))
        info = '最近抽检 ' + probe_time(latest.finished_at) if latest else '暂无三组抽检结果'
        if reviewing:
            info = '复核中 · 额外 3 次'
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
        caption_rect = QRectF(left+offset, bar.top()+23, available-offset, 19)
        p.setFont(self._fit_font(info, caption_rect.width(), 12, medium=True))
        p.drawText(caption_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(info, Qt.ElideRight, caption_rect.width()))
        p.setPen(QColor(theme['accent']))
        link = self.ui('数字指纹 ›')
        p.setFont(self._fit_font(link, probe_box.width(), 12, medium=True))
        p.drawText(probe_box, Qt.AlignCenter, link)

    def _paint_speed(self, p, w, snap, theme, layout, pad):
        dot_color = self._tone_color(theme, snap['header']['status_tone'])
        y = layout.header_bottom
        p.setPen(QPen(_qcolor(theme['border'], max(22, theme['border_alpha'])), 1.0))
        p.drawLine(QPointF(pad, y), QPointF(w - pad, y))

        y = layout.turn_heading.top
        p.setFont(self._font(13, medium=True))
        p.setPen(QColor(theme['muted']))
        label = self.ui('综合吞吐' if snap['turn'].get('basis') == 'total' and not snap['turn'].get('first_wait')
                        else '模型速率')
        p.setFont(self._fit_font(label, 55, 13, medium=True))
        p.drawText(QRectF(pad, y, 56.0, 18.0), Qt.AlignVCenter | Qt.AlignLeft, label)

        # 首 Token 延迟与速度档分别来自时序、计价记录。
        timing = snap['turn']['timing']
        latency = short_duration(timing.get('ttft_ms'))
        prefix = '≈' if timing.get('approximate') and latency != '—' else ''
        status_pill = snap['header']['status_label']
        p.setFont(self._font(12, medium=True))
        sw = QFontMetricsF(p.font()).horizontalAdvance(status_pill) + 13
        srect = QRectF(w-pad-sw, y, sw, 18)
        self._draw_rounded_box(p, srect, 9, _qcolor(dot_color, 34))
        p.setPen(QColor(dot_color))
        p.drawText(srect, Qt.AlignCenter, status_pill)
        mode = snap['cost'].get('speed_mode')
        text, tip = speed_label(mode)
        text = self.ui(text)
        speed_ink = theme['accent'] if mode and mode['tier'] in ('fast','ultrafast') else theme['muted']
        width = min(srect.left()-pad-166, QFontMetricsF(p.font()).horizontalAdvance(text)+14)
        badge = QRectF(srect.left()-5-width, y, width, 18)
        self._draw_rounded_box(p, badge, 6, _qcolor(speed_ink, 28))
        p.setPen(QColor(speed_ink))
        p.drawText(badge, Qt.AlignCenter, QFontMetricsF(p.font()).elidedText(text, Qt.ElideRight, width-6))
        self._hit_regions.append((badge, 'speed-mode', tip))
        first = QRectF(pad+58, y, badge.left()-pad-62, 18)
        first_text = self.ui(f'首 Token 延迟 {prefix}{latency}')
        if snap['turn'].get('first_wait'):
            first_text = ''
        if QFontMetricsF(self._font(11)).horizontalAdvance(first_text) > first.width():
            first_text = self.ui(f'首 Token {prefix}{latency}')
        p.setFont(self._fit_font(first_text, first.width(), 12))
        p.setPen(QColor(theme['fg']))
        p.drawText(first, Qt.AlignVCenter, first_text)
        self._hit_regions.append((first, 'latency', '≈ 为首个可观测模型事件估算，完成后优先用官方记录'))

        # 实时速度右侧平分给缓存命中率和已完成轮数。
        y = layout.speed.top
        turn, session = snap['turn'], snap['session']
        speed = turn['speed_value'].removeprefix('~')
        active = turn.get('tool_active')
        ink = theme['muted'] if active else theme['fg']
        max_width = 129
        digits_left, digits_width = pad+24, max_width-24
        if not turn.get('first_wait'):
            self._paint_speed_marker(p,pad,y+18,20,theme,turn,ink)
        if turn.get('first_wait'):
            timer = self.display_options.get('wait_style')=='timer'
            self._paint_activity(p,pad-2,y+22,48,theme,turn)
            wait_left = pad if timer else pad+48
            p.setPen(QColor(theme['fg']))
            p.setFont(self._fit_font(turn['wait_text'],pad+128-wait_left,38 if timer else 30,bold=True,mono=True))
            p.drawText(QRectF(wait_left,y,pad+128-wait_left,45),Qt.AlignVCenter | Qt.AlignLeft,turn['wait_text'])
        elif theme.get('pixel_digits'):
            step = min(5.4, digits_width / max(1, digit_cells(speed)))
            self._draw_pixel_number(p, digits_left, y + 19 - 3.5*step, speed, step, ink)
        else:
            p.setFont(self._fit_font(speed,digits_width,46,bold=True,mono=True))
            p.setPen(QColor(ink))
            p.drawText(QRectF(digits_left, y-6, digits_width+2, 49), Qt.AlignVCenter | Qt.AlignLeft, speed)
        p.setFont(self._font(13, mono=True))
        p.setPen(QColor(theme['muted']))
        if not turn.get('first_wait'):
            p.drawText(QRectF(digits_left, y+36, digits_width, 16), Qt.AlignCenter, 'tok/s')
        self._hit_regions.append((QRectF(pad,y-4,max_width,58),'rate-info',self._rate_tip(turn)))

        x = pad + max_width + 4
        cw = (w - pad - x) / 2
        stats = [('缓存命中', session['cache_hit_text'], theme['ok']),
                 ('已完成', str(turn['completed_turns']) + ('' if self.ui.en else ' 轮') if not self.loading else '—', theme['fg'])]
        for name, value, ink in stats:
            name, value = self.ui(name), self.ui(value)
            p.setFont(self._font(13))
            p.setPen(QColor(theme['muted']))
            p.drawText(QRectF(x, y+4, cw, 18), Qt.AlignCenter, name)
            font = QFont(self._font(17, medium=True, mono='轮' not in value))
            while font.pixelSize()>9 and QFontMetricsF(font).horizontalAdvance(value)>cw-4:
                font.setPixelSize(font.pixelSize()-1)
            p.setFont(font)
            p.setPen(QColor(ink))
            p.drawText(QRectF(x, y+23, cw, 20), Qt.AlignCenter, value)
            x += cw

    def _paint_turn(self, p, w, snap, theme, layout, pad, tile_fill, tile_border):
        if layout.speed.height:
            self._paint_speed(p, w, snap, theme, layout, pad)
        turn = snap['turn']
        timing = turn['timing']
        y = layout.timing.top
        if layout.timing.height:
            box = QRectF(pad, y, w-2*pad, layout.timing.height)
            self._draw_rounded_box(p, box, 9, tile_fill, tile_border, .8)
            average = f"近 {timing.get('average_count') or 10} 轮均时"
            entries = [('本轮用时', timing.get('elapsed_ms', turn['duration_ms'])),
                       (average, timing.get('average_ms')),
                       ('模型用时 ≈', timing.get('model_ms')),
                       ('工具用时', timing.get('tool_ms'))]
            cell_w = box.width()/4
            for i, (name, duration) in enumerate(entries):
                name = self.ui(name)
                x = box.left() + cell_w*i
                p.setFont(self._fit_font(name, cell_w-3, 12))
                p.setPen(QColor(theme['muted']))
                p.drawText(QRectF(x, y+3, cell_w, 17), Qt.AlignCenter, name)
                p.setFont(self._font(15, medium=True, mono=True))
                p.setPen(QColor(theme['fg']))
                p.drawText(QRectF(x, y+20, cell_w, 20), Qt.AlignCenter, short_duration(duration))
            self._hit_regions.append((box, 'time-stats', '均时取近 10 轮有效样本 · 模型用时≈本轮减工具（含网络等待）· 并行工具按重叠时间去重'))

        if layout.trend.height:
            box = QRectF(pad, layout.trend.top, w-2*pad, layout.trend.height)
            self._paint_trend(p, box, snap['turn']['sparkline'], theme)
        if layout.context.height:
            self._paint_context(p, QRectF(pad, layout.context.top, w-2*pad, layout.context.height),
                                snap, theme, tile_fill, tile_border)

    def _paint_guard(self, p, rect, theme):
        auto = self.auto_probe
        guard = auto.guard
        color = (theme['warn'] if guard.error or auto.guard_batch else
                 theme['ok'] if guard.enabled else theme['accent'])
        hover = self._hover_target == 'quota-guard'
        self._draw_rounded_box(p, rect, 6, _qcolor(color, 57 if hover else 27))
        p.save()
        p.translate(rect.left()+5, rect.top()+1)
        shield = QPainterPath()
        shield.moveTo(8, 1)
        shield.quadTo(11, 3, 14, 3)
        shield.cubicTo(14, 10, 13, 13, 8, 16)
        shield.cubicTo(3, 13, 2, 10, 2, 3)
        shield.quadTo(5, 3, 8, 1)
        p.setPen(QPen(QColor(color), 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(_qcolor(color, 24))
        p.drawPath(shield)
        bolt = QPainterPath(QPointF(9.5, 3.4))
        for point in [(5,9), (7.9,9), (6.5,13.4), (11.5,7), (8.6,7)]:
            bolt.lineTo(*point)
        p.fillPath(bolt, QColor(color))
        p.restore()
        p.setFont(self._font(12, medium=True))
        p.setPen(QColor(color))
        p.drawText(rect.adjusted(24, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, self.ui('额度守护'))
        hint = guard.error or ('守护执行中' if auto.guard_batch else '已开启' if guard.enabled else '未开启')
        self._hit_regions.append((rect, 'quota-guard', hint + ' · 设置 5 小时和 7 天重置后的动作'))

    def _paint_quotas(self, p, w, snap, theme, layout, pad):
        y = layout.quota_title.top - 10
        p.setPen(QPen(_qcolor(theme['border'], max(22, theme['border_alpha'])), 1.0))
        p.drawLine(QPointF(pad, y), QPointF(w - pad, y))

        y = layout.quota_title.top
        p.setFont(self._font(13, medium=True))
        p.setPen(QColor(theme['muted']))
        p.drawText(QRectF(pad, y-1, 80.0, 18.0), Qt.AlignVCenter | Qt.AlignLeft, self.ui('账户额度'))
        self._paint_guard(p, QRectF(pad+59, y-2, 79, 20), theme)
        caption = QRectF(pad+142, y, w-2*pad-142, 16)
        p.setFont(self._fit_font(snap['quota_caption'], caption.width(), 12))
        p.setPen(QColor(theme['faint']))
        p.drawText(caption, Qt.AlignVCenter | Qt.AlignRight, snap['quota_caption'])
        y = layout.quotas.top

        quotas = snap['quotas']
        if not quotas:
            p.setFont(self._font(12))
            p.setPen(QColor(theme['faint']))
            p.drawText(QRectF(pad, y, w - pad * 2, 18.0), Qt.AlignVCenter | Qt.AlignLeft, snap['quota_empty_text'])
        else:
            for i, q in enumerate(quotas):
                y = layout.quotas.top + QUOTA_ROW_HEIGHT * i
                box = QRectF(pad+3, y+3, 38, 38)
                segments = 5 if q.get('window_minutes') == 300 else 7
                self._paint_reset_clock(p, box, q.get('time_left_percent'), q.get('clock_text', '—'), theme, segments)
                unit = {300: '1 小时', 10080: '1 天'}.get(q.get('window_minutes'), '周期的 1/7')
                clock_tip = f"{q['label']} · 圆环每格 {unit}"
                if q['time_left_percent'] is not None:
                    period_seconds = q['window_minutes'] * 60
                    elapsed_seconds = round(period_seconds * (100 - q['time_left_percent']) / 100)
                    hours, remainder = divmod(elapsed_seconds, 3600)
                    mins, secs = divmod(remainder, 60)
                    clock_tip += f" · 本周期已过 {hours} 小时 {mins} 分 {secs} 秒"
                self._hit_regions.append((box, f'clock-{i}', clock_tip))
                left = pad + 51
                gap = q['pace_gap']
                # 横条保持五档色，浅色主题的文字加深以保证可读性。
                bar_color = quota_color(gap)
                qcolor = bar_color if theme['dark'] else quota_color(gap, False)
                tip = f"额度{q['remaining_text']} · 每格为总额度的 1/{segments}"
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
                p.drawText(QRectF(left, y+1, 76, 18), Qt.AlignVCenter | Qt.AlignLeft, q['label'])
                start = left + QFontMetricsF(p.font()).horizontalAdvance(q['label']) + 7
                if q['pace_label']:
                    # 长提示为倒计时和剩余百分比留位，悬停可读全文。
                    label = q['pace_label']
                    limit = w - pad - start - 58 - 63
                    p.setFont(self._fit_font(label, limit, 11, medium=True))
                    fm = QFontMetricsF(p.font())
                    clipped = fm.elidedText(label, Qt.ElideRight, int(limit))
                    if clipped != label:
                        tip += ' · ' + label
                    badge = QRectF(start, y+2, fm.horizontalAdvance(clipped) + 10, 16)
                    self._draw_rounded_box(p, badge, 5, _qcolor(bar_color, 43))
                    p.setPen(QColor(qcolor))
                    p.drawText(badge, Qt.AlignCenter, clipped)
                    start = badge.right() + 4
                remaining_font = self._fit_font(q['remaining_text'], 58, 13, medium=True, mono=True)
                if q['reset_text']:
                    # 优先完整显示提示与额度。空间不足时沿用闹钟的紧凑时间格式。
                    remaining_width = QFontMetricsF(remaining_font).horizontalAdvance(q['remaining_text'])
                    space = w - pad - start - remaining_width - 8
                    reset = q['reset_text']
                    if q['time_left_percent'] and QFontMetricsF(self._font(11)).horizontalAdvance(reset) > space:
                        tip += ' · ' + reset
                        reset = self.ui(q['clock_text'] + '后重置')
                        if QFontMetricsF(self._font(10)).horizontalAdvance(reset) > space:
                            reset = self.ui(q['clock_text'] + '后')
                    p.setFont(self._fit_font(reset, space, 12))
                    p.setPen(QColor(theme['muted']))
                    p.drawText(QRectF(start, y+1, space, 18), Qt.AlignVCenter | Qt.AlignRight, reset)

                p.setFont(remaining_font)
                p.setPen(QColor(qcolor))
                p.drawText(QRectF(w-pad-58, y+1, 58, 18), Qt.AlignVCenter | Qt.AlignRight, q['remaining_text'])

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
                    fade.setColorAt(0, _qcolor(bar_color, 205))
                    fade.setColorAt(1, QColor(bar_color))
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

    def _paint_anttrail(self, p, rect, theme):
        self._hit_regions.append((rect, 'anttrail', 'AntTrail · 蚁径  —  查看 Skill 自加载介绍'))
        ink = QColor(theme['accent'])
        if self._hover_target == 'anttrail':
            self._draw_rounded_box(p, rect, 6, _qcolor(ink, 38))
        p.save()
        p.translate(rect.center())
        p.setPen(QPen(ink, 1.25, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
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

    def _paint_cost(self, p, w, snap, theme, layout, pad, breakdown):
        cost = snap['cost']
        y = layout.cost_title.top
        p.setFont(self._font(13, medium=True))
        p.setPen(QColor(theme['fg']))
        p.drawText(QRectF(pad, y, 150, 17), Qt.AlignVCenter, self.ui('费用估算 · 美元'))
        self._paint_anttrail(p, QRectF(w-pad-34, y-1, 34, 19), theme)
        for i, (scope, label) in enumerate(cost_buttons(cost, self.cost_scope)):
            label = self.ui(label)
            col = (w-2*pad)/2
            action = 'cost-' + scope
            rect = QRectF(pad+i*col, layout.amounts.top, col-2, layout.amounts.height)
            selected = self.cost_scope == scope
            if selected or self._hover_target == action:
                self._draw_rounded_box(p, rect, 4, _qcolor(theme['accent'], 24))
            p.setFont(self._fit_font(label, rect.width()-8, 13, medium=True))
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
            p.drawText(QRectF(pad, layout.basis.top, w-2*pad, layout.basis.height), Qt.AlignVCenter, self.ui(basis))
        if cost['note']:
            note_rect = QRectF(pad, layout.note.top, w-2*pad, layout.note.height)
            p.drawText(note_rect, WRAPPED_TEXT, cost['note'])
            self._hit_regions.append((note_rect, 'cost-note', cost['note']))

    def _paint_footer(self, p, w, h, snap, theme, layout):
        if snap['feedback']['visible']:
            self._draw_feedback_banner(p, w, layout.feedback.top, snap, theme)

        # Transient toast chip (e.g. "缩放 125%" / "主题：凝霜浅雾")
        if self._toast_text and time.monotonic() < self._toast_until:
            p.setFont(self._font(10, medium=True))
            message = QFontMetricsF(p.font()).elidedText(self._toast_text, Qt.ElideRight, w-28)
            tw = QFontMetricsF(p.font()).horizontalAdvance(message) + 18.0
            trect = QRectF((w - tw) / 2.0, h - 26.0, tw, 20.0)
            self._draw_rounded_box(p, trect, 10.0, _qcolor(theme['tooltip_bg'], 228))
            p.setPen(QColor('#f8fafc'))
            p.drawText(trect, Qt.AlignCenter, message)

        self._draw_resize_grips(p, w, h, theme)
