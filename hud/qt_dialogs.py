"""Qt secondary windows, menus and example data for the HUD."""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QColorDialog,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from accounts import GUARD_ACTIONS, GUARD_PERIODS, POLL_SECONDS
from hud_model import (DISPLAY_GROUPS, GREEN, PACE_LABELS, PHRASE_LIMIT, VIEW_MODES,
                       display_options, quota_color, trend_color)
from native_window import configure_hwnd
from skins import SKINS
from ui_language import LANGUAGES
import release

from qt_painters import _qcolor

ANTTRAIL_URL = 'https://github.com/zhaotingding/anttrail'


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
        font = QFont('Microsoft YaHei UI')
        font.setPixelSize(12)
        self.setFont(font)
        self._flags = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap | Qt.TextWrapAnywhere

    def show_tip(self, text, anchor_global: QPoint, theme: dict):
        if not text:
            self.hide()
            return
        self._text = text
        self._bg = theme.get('tooltip_bg', '#0f172a')
        self._fg = '#f8fafc'
        self._border = theme.get('border', '#ffffff')
        screen = QApplication.screenAt(anchor_global) or QApplication.primaryScreen()
        avail = screen.availableGeometry().adjusted(6, 6, -6, -6)
        fm = QFontMetricsF(self.font())
        # 用与绘制相同的宽度、换行规则测量，兼顾多行说明和没有空格的长 ID。
        width = min(340, max(1, avail.width()-20),
                    max(math.ceil(fm.horizontalAdvance(line)) for line in text.split('\n'))+1)
        box = QRectF(0, 0, width, 100000)

        def height(value):
            return math.ceil(fm.boundingRect(box, self._flags, value).height())

        limit = min(240, max(1, avail.height()-14))
        if height(text) > limit:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo+hi+1)//2
                if height(text[:mid]+'…') <= limit:
                    lo = mid
                else:
                    hi = mid-1
            self._text = text[:lo].rstrip()+'…'
        w, h = width+20, min(limit, height(self._text))+14
        self.resize(w, h)
        x = anchor_global.x() - w // 2
        y = anchor_global.y() - h - 8
        if y < avail.top():
            y = anchor_global.y() + 26
        x = max(avail.left(), min(x, avail.right()-w+1))
        y = max(avail.top(), min(y, avail.bottom()-h+1))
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
        p.setFont(self.font())
        p.setPen(QColor(self._fg))
        p.drawText(QRectF(10, 7, self.width()-20, self.height()-14), self._flags, self._text)


class _ChatPickerDialog(QWidget):
    """Modern searchable floating conversation picker styled to match the HUD theme."""

    def __init__(self, parent, sessions, current_thread, follow, theme, on_select, on_follow, on_close):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._theme = theme
        self.ui = parent.ui
        self._sessions = list(sessions)
        self._current = current_thread
        self._follow = follow
        self._on_select = on_select
        self._on_follow = on_follow
        self._on_close = on_close
        self._drag_pos = None
        self.setFixedSize(368, 336)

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
        self.ui.apply(self)
        self._populate('')

    def _populate(self, query):
        self._list.clear()
        q = (query or '').strip().casefold()
        for row in self._sessions:
            ident = str(row.get('id', ''))
            name = str(row.get('name') or ident[:18])
            if q and q not in name.casefold() and q not in ident.casefold():
                continue
            badge = self.ui('  · 当前') if ident == self._current else ''
            item = QListWidgetItem(f'{name}   [{ident[:8]}]{badge}')
            item.setData(Qt.UserRole, ident)
            self._list.addItem(item)
        if self._list.count() == 0:
            empty = QListWidgetItem(self.ui('暂无匹配的本地对话记录'))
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


class _ScrollableSettings(QDialog):
    """正文按工作区滚动，操作按钮固定在可见区域。"""

    def __init__(self, hud, width, margin, spacing):
        super().__init__(hud, Qt.Tool | Qt.WindowStaysOnTopHint)
        self.hud = hud
        self.ui = hud.ui
        self.preferred_width = width
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(spacing)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(margin, 16, margin, 0)
        self.body.setSpacing(spacing)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll, 1)
        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(margin, 0, margin, 16)
        outer.addLayout(self.footer)
        self.winId()
        self.windowHandle().screenChanged.connect(self._screen_changed)

    def scroll_style(self, t):
        return f"""
            QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{background:{t['surface']}}}
            QScrollBar:vertical {{width:10px;background:{t['tile']};border:none}}
            QScrollBar::handle:vertical {{background:{t['muted']};min-height:24px;border-radius:5px}}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0}}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{background:transparent}}
        """

    def _screen_changed(self, screen):
        if self.isVisible() and screen:
            # 等系统应用新 DPI 后，按目标屏幕的工作区重新约束窗口。
            QTimer.singleShot(0, self, self._fit_screen)

    def _fit_screen(self, anchor=None, bottom=False):
        if not self.isVisible():
            return
        screen = self.hud.screen() if anchor is not None else self.screen()
        area = screen.availableGeometry().adjusted(8, 8, -8, -8)
        frame = self.frameGeometry()
        if frame.height() > area.height() or frame.width() > area.width():
            self.resize(self.width()-max(0, frame.width()-area.width()),
                        self.height()-max(0, frame.height()-area.height()))
            frame = self.frameGeometry()
        x, y = frame.left(), frame.top()
        if anchor is not None:
            x = anchor.left() - frame.width() - 12
            if x < area.left():
                x = anchor.right() + 12
            y = anchor.bottom()-frame.height()+1 if bottom else anchor.top()
        self.move(max(area.left(), min(x, area.right()-frame.width()+1)),
                  max(area.top(), min(y, area.bottom()-frame.height()+1)))

    def show_beside_hud(self, *, bottom):
        self.ui.apply(self)
        self.ensurePolished()
        width = self.preferred_width
        content_h = self.body.heightForWidth(width)
        if content_h < 0:
            content_h = self.body.sizeHint().height()
        natural = content_h + self.layout().spacing() + self.footer.sizeHint().height()
        self.resize(width, natural)
        self.showNormal()
        # Windows 初次显示前返回的标题栏高度可能为零，必须使用显示后的外框尺寸。
        self._fit_screen(self.hud.frameGeometry(), bottom)
        self.scroll.verticalScrollBar().setValue(0)
        self.raise_()
        self.activateWindow()


class QuotaGuardDialog(_ScrollableSettings):
    def __init__(self, hud):
        super().__init__(hud, 398, 18, 9)
        self.setWindowTitle('Astra  ·  额度守护')
        self.buttons, self.times = {}, {}
        body = self.body
        title = QLabel('额度重置后自动发送')
        title.setObjectName('title')
        body.addWidget(title)
        body.addWidget(QLabel('仅限本机 ChatGPT 订阅。浮窗收起后仍生效。'))
        for period, label in GUARD_PERIODS.items():
            body.addSpacing(5)
            row = QHBoxLayout()
            name = QLabel(label + '额度')
            name.setObjectName('name')
            row.addWidget(name)
            row.addStretch()
            self.times[period] = QLabel()
            row.addWidget(self.times[period])
            body.addLayout(row)
            row = QHBoxLayout()
            group = QButtonGroup(self)
            for mode, text in GUARD_ACTIONS.items():
                button = QPushButton(text)
                button.setAccessibleName(label + '额度 · ' + text)
                button.setCursor(Qt.PointingHandCursor)
                button.setCheckable(True)
                button.setAutoDefault(False)
                group.addButton(button)
                self.buttons[period, mode] = button
                row.addWidget(button, 1)
            body.addLayout(row)
        body.addSpacing(5)
        row = QHBoxLayout()
        name = QLabel('额度轮询间隔')
        name.setObjectName('name')
        row.addWidget(name)
        row.addStretch()
        self.poll_status = QLabel()
        row.addWidget(self.poll_status)
        body.addLayout(row)
        self.intervals = QButtonGroup(self)
        row = QHBoxLayout()
        for seconds in POLL_SECONDS:
            text = f'{seconds} 秒' if seconds < 60 else f'{seconds//60} 分钟'
            button = QPushButton(text)
            button.setCursor(Qt.PointingHandCursor)
            button.setAutoDefault(False)
            button.setCheckable(True)
            button.setStyleSheet('padding:6px 3px')
            self.intervals.addButton(button, seconds)
            row.addWidget(button, 1)
        body.addLayout(row)
        polling_hint = QLabel('开启任一周期后查询订阅额度，检测到提前重置即执行。')
        polling_hint.setWordWrap(True)
        body.addWidget(polling_hint)
        body.addSpacing(5)
        info = QLabel('HELLO 单独发送一条消息。独立抽检并发请求 3 次，含补测最多 6 次。两者均消耗额度，不发送当前聊天正文。'
                      '\n\n同时到点只执行一次，优先抽检。超过重置时间 10 分钟不再补发。')
        info.setObjectName('info')
        info.setWordWrap(True)
        body.addWidget(info)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        footer = self.footer
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton('保存设置')
        self.save_button.setObjectName('save')
        self.save_button.clicked.connect(self.apply)
        footer.addStretch()
        footer.addWidget(cancel)
        footer.addWidget(self.save_button)

    def refresh(self):
        auto = self.hud.auto_probe
        guard = auto.guard
        rows = {q['window_minutes']: q.get('resets_at') for q in self.hud.windows}
        for period, label in self.times.items():
            at = guard.due.get(period) or rows.get(period)
            if type(at) in (float, int) and 0 < at <= time.time()+period*60+60:
                text = time.strftime('%m/%d %H:%M:%S 重置', time.localtime(at))
            else:
                text = '等待该周期的额度快照'
            self.ui.set(label, text)
        poller = self.hud.guard_poller
        hint = '轮询未开启'
        if guard.enabled and not auto.demo:
            if poller.error:
                hint = '查询失败 · 等待重试'
            elif poller.last_read:
                hint = time.strftime('最近查询 %H:%M:%S', time.localtime(poller.last_read))
            else:
                hint = '正在查询订阅额度…'
        self.ui.set(self.poll_status, hint)
        note = guard.error or poller.error or guard.message or '首次读数只作对照。更换账号后自动关闭。'
        if auto.guard_batch:
            note = auto.guard_batch[2] + ' · ' + ('正在发送 HELLO' if auto.sending_hello else '正在独立抽检')
        self.ui.set(self.status, '预览模式 · 不发送请求' if auto.demo else note)

    def apply_theme(self):
        t = self.hud._active_theme()
        accent = QColor(t['accent'])
        tint = f'rgba({accent.red()},{accent.green()},{accent.blue()},0.14)'
        self.setStyleSheet(self.scroll_style(t) + f"""
            QDialog {{background:{t['surface']}}}
            QLabel, QPushButton {{font:12px 'Microsoft YaHei UI';color:{t['muted']}}}
            QLabel#title {{font-size:16px;font-weight:bold;color:{t['fg']}}}
            QLabel#name {{font-size:13px;font-weight:bold;color:{t['fg']}}}
            QLabel#info {{background:{t['tile']};border-radius:7px;padding:10px;color:{t['fg']}}}
            QPushButton {{padding:7px 13px;background:{t['tile']};border:1px solid {t['dim']};border-radius:6px}}
            QPushButton:checked {{background:{tint};border-color:{t['accent']};color:{t['accent']};font-weight:bold}}
            QPushButton:hover {{border-color:{t['accent']}}}
            QPushButton#save {{background:{t['accent']};color:{t['surface']};font-weight:bold}}
        """)

    def apply(self):
        modes = {p: m for (p, m), button in self.buttons.items() if button.isChecked()}
        if self.hud.auto_probe.configure_guard(modes, self.hud.windows, interval=self.intervals.checkedId()):
            self.hud.guard_poller.close()
            self.hud.draw()
            self.accept()
        else:
            self.refresh()

    def present(self):
        self.intervals.button(self.hud.auto_probe.guard.interval).setChecked(True)
        for p, mode in self.hud.auto_probe.guard.modes.items():
            self.buttons[p, mode].setChecked(True)
        self.refresh()
        self.apply_theme()
        self.show_beside_hud(bottom=True)


class DisplayDialog(_ScrollableSettings):
    """视图开关只控制呈现，采集、抽检和更新策略不受影响。"""

    def __init__(self, hud):
        super().__init__(hud, 424, 19, 7)
        self.setWindowTitle('Astra  ·  面板设置')
        self.buttons = {}
        self.fields = {}
        self.dots = []
        body = self.body

        def heading(title, hint=''):
            row = QHBoxLayout()
            name = QLabel(title)
            name.setObjectName('heading')
            row.addWidget(name)
            row.addStretch()
            if hint:
                row.addWidget(QLabel(hint))
            body.addLayout(row)
            return row

        def choices(group, keys):
            row = QHBoxLayout()
            row.setSpacing(6)
            for key in keys:
                button = QPushButton()
                button.setCheckable(True)
                button.setAutoDefault(False)
                button.setCursor(Qt.PointingHandCursor)
                button.setAccessibleName(DISPLAY_GROUPS[group][key])
                button.clicked.connect(lambda checked, g=group, k=key: self.toggle(g, k, checked))
                self.buttons[group, key] = button
                row.addWidget(button, 1)
            body.addLayout(row)

        self.limit = QPushButton()
        self.limit.setObjectName('limit')
        self.limit.setAutoDefault(False)
        self.limit.clicked.connect(self.unlimit)
        heading('完整面板').addWidget(self.limit)
        keys = list(DISPLAY_GROUPS['full'])
        choices('full', keys[:3])
        choices('full', keys[3:])
        body.addWidget(QLabel('拖动上下边缘，按上面的顺序优先保留已选模块。'))
        body.addSpacing(4)
        heading('小 UI', '输入栏统计条  /  独立悬浮胶囊')
        choices('mini', DISPLAY_GROUPS['mini'])
        body.addSpacing(4)
        heading('精简速率卡')
        choices('card', DISPLAY_GROUPS['card'])
        body.addSpacing(6)
        modes = heading('测速方式')
        self.rate_buttons = {}
        for key, title in [('model', '模型均速 ≈'), ('total', '综合吞吐')]:
            btn = QPushButton(title)
            btn.setAutoDefault(False)
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked, k=key: self.choose_rate(k))
            self.rate_buttons[key] = btn
            modes.addWidget(btn)
        body.addWidget(QLabel('模型均速扣除可识别的工具等待，综合吞吐按整轮时间计算。'))
        def choice_row(title, key, options):
            line = heading(title)
            buttons = {}
            for value, text in options:
                btn = QPushButton(text)
                btn.setAutoDefault(False)
                btn.setCheckable(True)
                btn.clicked.connect(lambda checked, v=value: self.choose_chart(key, v))
                line.addWidget(btn)
                buttons[value] = btn
            return buttons
        heading('速率曲线颜色', '折线、渐变和速率读数同步变化')
        self.swatches, self.custom_color = self.color_row(body, 'trend_color', '速率曲线颜色')
        heading('扳手动画颜色', '工具执行时显示')
        self.wrench_swatches, self.wrench_custom = self.color_row(body, 'wrench_color', '扳手动画颜色')
        self.wait_buttons = choice_row('首包等待样式','wait_style',
            [('dragon','龙娘思考'),('ring','呼吸圆环'),('timer','纯计时')])
        dragon_row = heading('龙娘动画')
        self.dragon_motion = QPushButton()
        self.dragon_motion.setCheckable(True)
        self.dragon_motion.clicked.connect(lambda checked: self.choose_chart('dragon_motion',checked))
        self.dragon_ink = QPushButton()
        self.dragon_ink.clicked.connect(self.pick_ink)
        for button in (self.dragon_motion, self.dragon_ink):
            button.setAutoDefault(False)
            dragon_row.addWidget(button)
        heading('思考点与圆环颜色', '等待首包时显示')
        self.ring_swatches, self.ring_custom = self.color_row(body, 'ring_color', '思考点与圆环颜色')
        body.addSpacing(4)
        heading('额度提示词', f'每档最多 {PHRASE_LIMIT} 字，留空恢复默认')
        body.addWidget(QLabel('差值 = 剩余额度占比 − 剩余时间占比（百分点）'))
        bands = [('abundant', '差值 > 30', 40), ('surplus', '10 < 差值 ≤ 30', 20),
                 ('normal', '−10 ≤ 差值 ≤ 10', 0), ('critical', '−30 ≤ 差值 < −10', -20),
                 ('severe', '差值 < −30', -40)]
        for key, name, gap in bands:
            row = QHBoxLayout()
            dot = QLabel()
            dot.setFixedSize(10, 10)
            self.dots.append((dot, gap))
            row.addWidget(dot)
            label = QLabel(name)
            label.setFixedWidth(126)
            row.addWidget(label)
            field = QLineEdit()
            field.setAccessibleName(name)
            field.setMaxLength(PHRASE_LIMIT)
            field.setPlaceholderText(PACE_LABELS[key])
            field.textEdited.connect(lambda text, k=key: self.edit_phrase(k, text))
            field.editingFinished.connect(self.hud.save_preferences)
            self.fields[key] = field
            row.addWidget(field)
            body.addLayout(row)
        footer = self.footer
        reset = QPushButton('恢复显示默认值')
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset)
        footer.addWidget(reset)
        footer.addStretch()
        footer.addWidget(QLabel('自动保存'))
        done = QPushButton('完成')
        done.setObjectName('done')
        done.clicked.connect(self.accept)
        footer.addWidget(done)
        self.sync()
        self.apply_theme()

    def apply_theme(self):
        t = self.hud._active_theme()
        accent = QColor(t['accent'])
        tint = f'rgba({accent.red()},{accent.green()},{accent.blue()},0.13)'
        self.setStyleSheet(self.scroll_style(t) + f"""
            QDialog {{background:{t['surface']}}}
            QLabel, QPushButton, QLineEdit {{font:12px 'Microsoft YaHei UI';color:{t['muted']}}}
            QLabel#heading {{color:{t['fg']};font-size:14px;font-weight:bold}}
            QPushButton, QLineEdit {{border:1px solid {t['dim']};border-radius:6px;
                background:{t['tile']};padding:5px 4px;min-height:17px}}
            QLineEdit {{color:{t['fg']};padding-left:9px;font-size:13px}}
            QLineEdit:focus, QPushButton:hover {{border-color:{t['accent']}}}
            QPushButton:checked {{color:{t['accent']};background:{tint};border-color:{t['accent']}}}
            QPushButton#limit {{border:0;background:transparent;color:{t['accent']};padding:1px}}
            QPushButton#limit:disabled {{color:{t['muted']}}}
            QPushButton#done {{padding:5px 22px;background:{t['accent']};color:{t['surface']};font-weight:bold}}
        """)
        for dot, gap in self.dots:
            dot.setStyleSheet(f"background:{quota_color(gap, t['dark'])};border-radius:5px")

    def choose_chart(self, key, value):
        self.hud.display_options[key] = value
        self.apply()

    def pick_ink(self):
        color = QColorDialog.getColor(QColor(self.hud.display_options.get('dragon_ink','#28243d')),
                                      self,self.ui('线稿颜色'))
        if color.isValid():
            self.choose_chart('dragon_ink',color.name())

    def choose_rate(self, key):
        self.hud.display_options['rate_mode'] = key
        self.hud.select_rate()
        self.apply()

    def color_row(self, body, key, title):
        def choose(color):
            self.hud.display_options[key] = color or 'theme'
            self.apply()

        def pick():
            start = trend_color(self.hud.display_options, self.hud._active_theme(), key)
            color = QColorDialog.getColor(QColor(start), self, self.ui(title))
            if color.isValid():
                choose(color.name())

        palette = QHBoxLayout()
        swatches = {}
        for name, color in (('跟随主题', ''), ('蓝色', '#399cff'), ('青色', '#08b8b0'),
                            ('绿色（默认）', GREEN), ('橙色', '#f58b26'), ('粉色', '#ff4b8c'), ('紫色', '#9972ff')):
            chip = QPushButton()
            chip.setAccessibleName(name)
            chip.setToolTip(name)
            chip.setAutoDefault(False)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setCheckable(True)
            chip.setFixedSize(78 if not color else 24, 24)
            chip.clicked.connect(lambda checked=False, c=color: choose(c))
            swatches[color] = chip
            palette.addWidget(chip)
        custom = QPushButton('自选…')
        custom.setAutoDefault(False)
        custom.clicked.connect(pick)
        palette.addWidget(custom)
        body.addLayout(palette)
        return swatches, custom

    def sync_colors(self, current, swatches, custom):
        if current == 'theme':
            current = ''
        for color, chip in swatches.items():
            chip.setChecked(color == current)
            if color:
                chip.setStyleSheet(f'QPushButton {{background:{color};padding:0;min-height:0;'
                                   'border:none;border-radius:12px;color:#101724;font-weight:bold;}')
                self.ui.set(chip, '✓' if current == color else '')
            else:
                self.ui.set(chip, '跟随主题')
                chip.setStyleSheet('QPushButton {min-height:0;padding:1px;}')
        self.ui.set(custom, current.upper() if current not in swatches else '自选…')

    def sync(self):
        options = self.hud.display_options
        self.sync_colors(options.get('trend_color', GREEN), self.swatches, self.custom_color)
        self.sync_colors(options.get('wrench_color', GREEN), self.wrench_swatches, self.wrench_custom)
        self.sync_colors(options.get('ring_color', GREEN), self.ring_swatches, self.ring_custom)
        style = options.get('wait_style','dragon')
        for key, btn in self.wait_buttons.items():
            btn.setChecked(key == style)
        self.dragon_motion.setEnabled(style=='dragon')
        self.dragon_motion.setChecked(options.get('dragon_motion',True))
        self.ui.set(self.dragon_motion,'✓ 已开启' if self.dragon_motion.isChecked() else '点击开启')
        self.dragon_ink.setEnabled(style=='dragon')
        self.ui.set(self.dragon_ink,'线稿颜色 ' + options.get('dragon_ink','#28243d').upper())
        for key, btn in self.rate_buttons.items():
            btn.setChecked(options.get('rate_mode','model') == key)
        for (group, key), button in self.buttons.items():
            visible = key not in options[group]
            last = visible and len(options[group]) == len(DISPLAY_GROUPS[group])-1
            button.setEnabled(not last)
            button.setToolTip(self.ui('每种视图至少保留一项') if last else '')
            button.setChecked(visible)
            self.ui.set(button, ('✓  ' if visible else '') + DISPLAY_GROUPS[group][key])
        limit = options['limit']
        self.ui.set(self.limit, f'最多 {limit} 项 · 取消限制' if limit else '显示全部已选项')
        self.limit.setEnabled(bool(limit))
        for key, field in self.fields.items():
            if not field.hasFocus():
                field.setText(options['phrases'].get(key, self.ui(PACE_LABELS[key])))

    def toggle(self, group, key, checked):
        hidden = self.hud.display_options[group]
        if checked:
            hidden.remove(key)
        else:
            hidden.append(key)
        self.apply()

    def edit_phrase(self, key, text):
        phrases = self.hud.display_options['phrases']
        if text.strip() and text.strip() != self.ui(PACE_LABELS[key]):
            phrases[key] = text.strip()
        else:
            phrases.pop(key, None)
        self.hud.draw()

    def done(self, result):
        # 按 Esc 或关闭窗口时，编辑框可能尚未失去焦点。
        if not self.hud.closed:
            self.hud.save_preferences()
        super().done(result)

    def reset(self):
        self.hud.display_options = display_options()
        self.hud.select_rate()
        self.apply()

    def unlimit(self):
        self.hud.display_options['limit'] = 0
        self.apply()

    def apply(self):
        self.sync()
        self.hud._strip_paint_key = None
        self.hud.draw()
        self.hud.save_preferences()

    def present(self):
        self.sync()
        self.apply_theme()
        self.show_beside_hud(bottom=False)


class DialogActions:
    """Secondary UI actions bound to the existing Qt window."""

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
        intro.setText(self.ui(intro.text()))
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

    def _open_homepage(self):
        if not QDesktopServices.openUrl(QUrl(release.HOMEPAGE)):
            self._show_toast('无法打开浏览器，请从使用说明访问项目主页')

    def show_quota_guard(self):
        self._tooltip.hide()
        if self.guard_dialog is None:
            self.guard_dialog = QuotaGuardDialog(self)
        self.guard_dialog.present()

    def show_display_options(self):
        if self.display_dialog is None:
            self.display_dialog = DisplayDialog(self)
        self.display_dialog.present()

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

        menu.addAction('切换或跟随对话…').triggered.connect(self.choose)
        act_retry = menu.addAction('重新读取当前对话数据')
        act_retry.triggered.connect(self.retry_read)
        menu.addAction('数字指纹与配置…').triggered.connect(lambda: self.show_model_watch(probe=True))
        menu.addSeparator()

        pin_view = menu.addAction('固定完整面板')
        pin_view.setCheckable(True)
        pin_view.setChecked(self.view_mode == 'expanded')
        pin_view.triggered.connect(self.toggle_pin_view)
        panel_sub = menu.addMenu('面板设置')
        hover = panel_sub.addAction('悬停打开详情面板')
        hover.setCheckable(True)
        hover.setChecked(self.hover_opens_panel)
        hover.toggled.connect(self.set_hover_opens_panel)
        panel_sub.addSeparator()
        panel_sub.addAction('自定义显示与额度提示词…').triggered.connect(self.show_display_options)

        view_sub = menu.addMenu('视图模式')
        vg = QActionGroup(view_sub)
        for ident, label in VIEW_MODES.items():
            act = QAction(label, view_sub, checkable=True, checked=(self.view_mode == ident))
            act.triggered.connect(lambda checked=False, m=ident: self.set_view_mode(m))
            vg.addAction(act)
            view_sub.addAction(act)

        menu.addAction(f'检查更新 · v{release.VERSION}').triggered.connect(self.show_updates)
        menu.addAction('关于本插件').triggered.connect(self._open_homepage)
        language = menu.addMenu('Language / 语言')
        choices = QActionGroup(language)
        for code, name in LANGUAGES.items():
            action = QAction(name, language, checkable=True, checked=self.language == code)
            action.triggered.connect(lambda checked=False, choice=code: self.set_language(choice))
            choices.addAction(action)
            language.addAction(action)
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
        lock = menu.addAction('解锁位置  ·  当前已锁定' if self.pin else '锁定位置  ·  当前可拖动')
        lock.setCheckable(True)
        lock.setChecked(self.pin)
        lock.triggered.connect(self.toggle_pin)
        act_dock = menu.addAction('恢复独立浮窗右下角位置')
        act_dock.triggered.connect(self.redock)

        menu.addAction('额度守护…').triggered.connect(self.show_quota_guard)
        menu.addAction('刷新额度快照').triggered.connect(lambda: self.request_quota_refresh())

        menu.addSeparator()
        menu.addAction('彻底退出插件').triggered.connect(lambda: self.close(manual=True))
        for group in (menu, *menu.findChildren(QMenu)):
            if group is not language and self.ui.en:
                for action in group.actions():
                    action.setText(self.ui(action.text()))
        try:
            menu.exec(global_pos)
        finally:
            self._menu_open = False
            menu.deleteLater()
            if not self.closed:
                self._hover_after_input()

    def _init_demo_data(self):
        from datetime import datetime, timezone
        from pathlib import Path
        from telemetry import SessionTelemetry
        from astra_watch import TARGET

        t = SessionTelemetry(Path('demo-session'), 'demo-0001')
        base = int(time.time()) - 400
        iso = lambda off: datetime.fromtimestamp(base + off, timezone.utc).isoformat().replace('+00:00', 'Z')
        for ident, sec, dur_ms, out_tok, reas_tok, in_tok in (
            ('t1', 0, 18000, 480, 180, 12000),
            ('t2', 20, 26000, 910, 320, 19000),
            ('t3', 50, 14000, 620, 210, 15000),
            ('t4', 70, 34000, 1080, 500, 24000),
            ('t5', 110, 22000, 690, 290, 21000),
            ('t6', 140, 100000, 4220, 1810, 38500),
        ):
            t.consume(dict(type='event_msg', timestamp=iso(sec), payload=dict(type='task_started', turn_id=ident)))
            t.consume(dict(type='turn_context', timestamp=iso(sec+1),
                           payload=dict(turn_id=ident, model=TARGET, effort='high')))
            t.consume(dict(type='token_usage_record', timestamp=iso(sec + 2), payload=dict(
                thread_id='demo-0001', turn_id=ident, model=TARGET, response_id='r-' + ident,
                usage=dict(input_tokens=in_tok, cached_input_tokens=int(in_tok * 0.8),
                           output_tokens=out_tok, reasoning_output_tokens=reas_tok, total_tokens=in_tok + out_tok),
            )))
            t.consume(dict(type='event_msg', timestamp=iso(sec + dur_ms // 1000), payload=dict(
                type='task_complete', turn_id=ident, duration_ms=dur_ms)))
        t.totals = dict(input_tokens=1_256_000, cached_input_tokens=1_000_000, cache_write_input_tokens=0,
                        output_tokens=42_000, reasoning_output_tokens=18_000, total_tokens=1_298_000)
        self.thread = t.session
        # 与真实会话共用初始化，逐轮核对页打开时需要对应的读取锁。
        self.accept_tail(t)
        self.sessions = [
            dict(id='demo-0001', name='重构统计浮窗交互与外观', files=[]),
            dict(id='demo-0002', name='排查 Windows 焦点与毛玻璃渲染', files=[]),
            dict(id='demo-0003', name='优化 Token 吞吐平滑滤波算法', files=[]),
            dict(id='demo-0004', name='编写本地插件市场打包脚本', files=[]),
        ]
        self.app_active = True
        self.loading = False
        self.total = 1_298_000
        self.quota_caption = '演示数据'
        self.cost = dict(turn='$0.38', session='$2.65', currency='USD', note='')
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
        # 预览也要能试到七个模块。仅生成显示数据，不写入真实账单和抽检历史。
        self.performance.update(
            timing=dict(ttft_ms=2300, average_ms=43200, average_count=6,
                        elapsed_ms=18400, model_ms=14500, tool_ms=3900),
            context_window=dict(used=155040, limit=258400, free=103360, percent=60,
                                cached=120000, fresh=34000, output=1040),
            context_mix=dict(counts=dict(exchange=105000, messages=32000, tools=18040), overflow=False))
        self.draw()

    def _on_demo_tick(self):
        if self.closed or not self._demo_mode:
            return
        if self._demo_state == 'running':
            elapsed = max(1.0, time.monotonic() - self._demo_started_at)
            self.performance['duration_ms'] = int(elapsed * 1000)
            self.rate = round(52.0 + 4.5 * math.sin(elapsed * 0.7), 1)
            self.performance['timing'].update(elapsed_ms=int(elapsed*1000), model_ms=int(elapsed*1000)-3900)
        self.draw()
