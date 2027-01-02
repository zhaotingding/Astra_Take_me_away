"""Secondary dialogs imported on first use."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QPoint, QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QColorDialog,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QStyledItemDelegate,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from label_layout import dropdown_font
from skin_art import dialog_edge
from qt_controls import (
    apply_skin_controls,
    TabButton,
    HelpDot,
    Switch,
    ThemeCheckBox,
    control_styles,
    setting_row,
    swatch_icon,
)
from accounts import GUARD_ACTIONS, GUARD_PERIODS, POLL_SECONDS
from hud_model import (
    COMPACTION_LIMITS,
    MAX_COMPACTION_LIMIT,
    DISPLAY_GROUPS,
    GREEN,
    PACE_LABELS,
    PHRASE_LIMIT,
    display_options,
    quota_alert_level,
    quota_color,
    short_duration,
    trend_color,
)
from native_window import sync_dark_frame
from durable import read_snapshot
from global_view import PALETTES, theme_code
from qt_painters import _qcolor
from qt_actions import DialogActions, _TooltipBubble


class _ChatRow(QStyledItemDelegate):
    # 只绘制可见行，不给整个会话目录创建子控件。
    def paint(self, painter, option, index):
        if not index.data(Qt.UserRole):
            return super().paint(painter, option, index)
        title, _, caption = index.data().rpartition('\n')
        t = self.parent().window()._theme
        painter.save()
        rect = option.rect.adjusted(1, 1, -1, -1)
        if option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setBrush(QColor(t['tile']))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(rect), 6, 6)
        rect.adjust(9, 4, -9, -4)
        font = QFont('Microsoft YaHei UI')
        for i, (text, size, ink) in enumerate(((title, 13, 'fg'), (caption, 11, 'muted'))):
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor(t[ink]))
            row = rect.adjusted(0, i*19, 0, 0)
            row.setHeight(19)
            painter.drawText(row, Qt.AlignVCenter, QFontMetricsF(font).elidedText(text, Qt.ElideRight, row.width()))
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(48)
        size.setWidth(0)
        return size


class _ChatPickerDialog(QWidget):
    """Modern searchable floating conversation picker styled to match the HUD theme."""

    def __init__(self, parent, sessions, current_thread, follow, theme, on_select, on_follow, on_close):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._theme = theme
        self.ui = parent.ui
        # 只调整手选列表，不把列表顺序当作自动绑定证据。
        self._candidates = parent.ambiguous_ids if follow else set()
        self._sessions = sorted(sessions, key=lambda row: row['id'] not in self._candidates)
        self._durable = {ident: dict(name=name) for ident, name in parent.durable_sessions.items()}
        for ident in parent.ipc.get('durable_ids', ()):
            self._durable.setdefault(ident, dict(name=ident[:8]))
        self._snapshot = {}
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
        self._import_btn = QPushButton('导入快照…')
        self._import_btn.setToolTip('导入 Durable 会话的只读 JSON 摘要，不会发起请求。')
        self._import_btn.setStyleSheet(f'color:{accent};border:none;background:transparent;padding:4px')
        self._import_btn.setCursor(Qt.PointingHandCursor)
        self._import_btn.clicked.connect(self._import_snapshot)
        top.addWidget(self._import_btn)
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

        self._follow_btn = QPushButton('自动跟随当前 Codex 对话' if follow else '恢复自动跟随当前对话')
        self._follow_btn.setCursor(Qt.PointingHandCursor)
        self._follow_btn.setStyleSheet(
            f"QPushButton{{color:{accent if follow else fg};background:{tile};border:1px solid {accent if follow else border_rgba};"
            f"border-radius:8px;padding:7px 10px;text-align:left;font-family:'Microsoft YaHei UI';font-size:12px;font-weight:600;}}"
            f"QPushButton:hover{{border:1px solid {accent};}}"
        )
        self._follow_btn.clicked.connect(self._pick_follow)
        root.addWidget(self._follow_btn)

        self._search = QLineEdit()
        self._search.setPlaceholderText('搜索标题、项目或 ID…')
        self._search.setStyleSheet(
            f"QLineEdit{{color:{fg};background:{tile};border:1px solid {border_rgba};border-radius:8px;"
            f"padding:6px 10px;font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QLineEdit:focus{{border:1px solid {accent};}}"
        )
        self._search.textChanged.connect(self._populate)
        root.addWidget(self._search)

        self._list = QListWidget()
        self._list.setItemDelegate(_ChatRow(self._list))
        self._list.setUniformItemSizes(True)
        self._list.setCursor(Qt.PointingHandCursor)
        self._list.setStyleSheet(
            f"QListWidget{{background:transparent;border:none;outline:none;color:{fg};font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QListWidget::item{{padding:7px 9px;border-radius:7px;margin-bottom:2px;}}"
            f"QListWidget::item:hover{{background:{tile};}}"
            f"QListWidget::item:selected{{background:{tile};color:{accent};}}"
        )
        self._list.itemClicked.connect(self._pick_item)
        root.addWidget(self._list, 1)

        self._details = QLabel()
        self._details.setTextFormat(Qt.PlainText)
        self._details.setWordWrap(True)
        self._details.setStyleSheet(f'color:{muted}; background:transparent; font-size:12px;')
        self._details.hide()
        root.addWidget(self._details)
        self._list.setToolTip('本地对话可固定，Durable 仅查看摘要。')
        self.ui.apply(self)
        self._populate('')
        filename = os.environ.get('ASTRA_DURABLE_SNAPSHOT')
        if filename and not parent.account_boundary.generation:
            self._load_snapshot(filename)

    def _import_snapshot(self):
        filename, _ = QFileDialog.getOpenFileName(self, self.ui('导入快照…'), '', 'JSON (*.json)')
        if filename and self.isVisible():
            self._load_snapshot(filename)

    def _load_snapshot(self, filename):
        try:
            self._snapshot = read_snapshot(filename)
        except (OSError, ValueError, OverflowError, RecursionError):
            self._snapshot = {}
            message = '快照不可用，请选择 256 KiB 以内的 Durable JSON 文件。'
        else:
            message = '已载入只读快照 · 不包含实时用量'
        self._populate(self._search.text())
        self.ui.set(self._details, message)
        self._details.show()

    def _populate(self, query):
        self._list.clear()
        self._details.hide()
        q = (query or '').strip().casefold()
        # 远端条目永不送入本地绑定路径，UUID 相同也不会覆盖本地对话。
        remote = {**self._durable, **self._snapshot}
        for row in [*self._sessions, *(dict(item, id='durable/'+ident) for ident,item in remote.items())]:
            ident = str(row.get('id', ''))
            durable = ident.startswith('durable/')
            short = ident.split('/')[-1][:8]
            project = row.get('project', '')
            name = str(row.get('name') or short)
            if project and name == ident[:18]:
                name = project
            if q and not any(q in word.casefold() for word in (name, ident, project) if isinstance(word, str)):
                if not any(q in str(alias).casefold() for alias in row.get('aliases', ())):
                    continue
            if durable:
                caption = self.ui('Durable · 只读') + '  ·  ' + short
            elif ident in self._candidates:
                caption = self.ui('同名候选') + '  ·  ' + short + '…' + ident[-8:]
            else:
                caption = short + (self.ui('  · 当前') if ident == self._current else '')
            if project and project != name:
                caption += '  ·  ' + project
            item = QListWidgetItem(f'{name}\n{caption}')
            item.setData(Qt.UserRole, ident)
            if durable:
                item.setData(Qt.UserRole + 1, row)
            self._list.addItem(item)
        if self._list.count() == 0:
            empty = QListWidgetItem(self.ui('暂无匹配 · 可导入 Durable 快照'))
            empty.setFlags(Qt.NoItemFlags)
            self._list.addItem(empty)

    def _pick_follow(self):
        self._queue_choice(None)

    def _pick_item(self, item):
        ident = item.data(Qt.UserRole)
        if ident and ident.startswith('durable/'):
            row = item.data(Qt.UserRole + 1)
            fields = [self.ui('Durable · 只读'), ident.split('/')[-1][:8]]
            if row.get('model'):
                fields.append(row['model'])
            if row.get('effort'):
                fields.append(row['effort'])
            if row.get('updated'):
                fields.append(time.strftime('%Y-%m-%d %H:%M', time.localtime(row['updated'])))
                if time.time() - row['updated'] > 86400:
                    fields.append(self.ui('历史快照'))
            elif ident.split('/')[-1] in self._snapshot:
                fields.append(self.ui('时间未知'))
            if row.get('duration') is not None:
                fields.append(self.ui('本轮用时') + ' ' + short_duration(row['duration']))
            self._details.setText(' · '.join(fields) + '\n' + self.ui('仅会话信息，无本地用量，不能计算速率或费用。'))
            self._details.show()
        elif ident:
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
        radius = 4 if self._theme['shell'] in ('chamfer','industrial') else 14
        path.addRoundedRect(rect, radius, radius)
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
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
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
        sync_dark_frame(int(self.winId()), bool(t.get('dark')))
        margin = 2 if t['shell'] == 'forest' else 0
        self.layout().setContentsMargins(margin, 0, margin, 0)
        return f"""
            QScrollArea,
    QToolTip, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{background:{t['surface']}}}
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
        for i in range(self.layout().indexOf(self.scroll)):
            natural += self.layout().itemAt(i).sizeHint().height() + self.layout().spacing()
        if self.hud.skin == 'forest':
            # 像素主题的对话框边缘占用上下各两像素，不能算成正文溢出。
            natural += 4
        self.resize(width, natural)
        self.showNormal()
        # Windows 初次显示前返回的标题栏高度可能为零，必须使用显示后的外框尺寸。
        self._fit_screen(self.hud.frameGeometry(), bottom)
        self.scroll.verticalScrollBar().setValue(0)
        self.raise_()
        self.activateWindow()


class SceneRestartDialog(_ScrollableSettings):
    """只由用户在全局主题子菜单中点击具体主题打开。"""

    def __init__(self, hud, scene):
        super().__init__(hud, 362, 18, 12)
        self.scene = scene
        host = hud.host or {}
        self.target = (host.get('pid'),host.get('hwnd'))
        theme = hud._active_theme()
        self.setWindowTitle('重启 Codex')
        self.setStyleSheet(self.scroll_style(theme) + f"""
            QDialog {{background:{theme['surface']};{dialog_edge(theme)}}}
            QLabel {{font:13px 'Microsoft YaHei UI';color:{theme['fg']}}}
            QLabel#title {{font-size:16px;font-weight:600;color:{theme['accent']}}}
        """ + control_styles(theme))
        title = QLabel('已选择星空典藏' if scene == 'cosmos' else '已选择海洋世界')
        title.setObjectName('title')
        self.body.addWidget(title)
        self.status = QLabel('请先保存工作。现在重启 Codex 应用主题？')
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.transparent_box = ThemeCheckBox('浮窗背景透明')
        self.transparent_box.setCursor(Qt.PointingHandCursor)
        self.transparent_box.setMinimumHeight(24)
        self.transparent_box.setChecked(hud.display_options.get('scene_transparent', True))
        self.transparent_box.clicked.connect(lambda checked: hud._set_scene_option('scene_transparent', checked))
        self.body.addWidget(self.transparent_box, 0, Qt.AlignLeft)
        later = QPushButton('稍后')
        later.setDefault(True)
        later.clicked.connect(self.reject)
        self.footer.addWidget(later)
        self.footer.addStretch()
        restart = QPushButton('重启 Codex')
        restart.setObjectName('done')
        restart.setAutoDefault(False)
        restart.clicked.connect(self.restart)
        self.footer.addWidget(restart)

    def restart(self):
        error = self.hud.scene_restart.start(self.scene, self.target)
        if error:
            self.ui.set(self.status,error)
            self.adjustSize()
            return
        self.accept()


class ScenePaletteDialog(_ScrollableSettings):
    """Only opened from the global theme menu."""

    def __init__(self, hud, restore=False):
        super().__init__(hud, 468 if hud.ui.en else 418, 18, 12)
        self.skin = None if restore else hud.global_theme
        t = hud._active_theme()
        self.setWindowTitle('恢复原配色' if restore else '全局主题配色')
        self.setStyleSheet(self.scroll_style(t) + f"""
            QDialog {{background:{t['surface']};{dialog_edge(t)}}}
            QLabel {{font:12px 'Microsoft YaHei UI';color:{t['muted']}}}
            QLabel#title {{font-size:16px;font-weight:600;color:{t['fg']}}}
            QLabel#status {{color:{t['accent']}}}
        """ + control_styles(t))
        title = QLabel('恢复 Codex 原配色' if restore else
                       '星空典藏 · 推荐深色' if self.skin=='cosmos' else '海洋世界 · 推荐浅色')
        title.setObjectName('title')
        self.body.addWidget(title)
        problem = None if restore else hud.scene_restart.problem
        if problem:
            reason = QLabel(problem)
            reason.setObjectName('status')
            reason.setWordWrap(True)
            reason.setTextFormat(Qt.PlainText)
            self.body.addWidget(reason)
        if not restore:
            self.add_colors()
        self.status = QLabel()
        self.status.setProperty('collapseEmpty', True)
        self.status.hide()
        self.status.setWordWrap(True)
        self.status.setObjectName('status')
        self.body.addWidget(self.status)
        if not restore:
            self.add_manual_options()
        close = QPushButton('关闭')
        close.clicked.connect(self.reject)
        close.setDefault(True)
        self.footer.addWidget(close)
        self.footer.addStretch()
        apply = QPushButton('恢复原配色' if restore else '应用配色')
        apply.setObjectName('done')
        apply.setAutoDefault(False)
        apply.clicked.connect(self.apply_palette)
        self.footer.addWidget(apply)

    def apply_palette(self):
        self.hud.set_global_view(self.skin or 'off', interactive=True, restore_backup=self.skin is None)
        if self.hud.scene_restart.problem:
            self.ui.set(self.status, self.hud.scene_restart.problem)

    def add_colors(self):
        self.background = QLabel()
        self.background.setWordWrap(True)
        self.body.addWidget(self.background)
        self.update_background(self.hud._scene_color)

        samples = QHBoxLayout()
        for key, name in (('surface','背景'), ('ink','文字'), ('accent','强调色')):
            color = PALETTES[self.skin][key]
            column = QVBoxLayout()
            column.setSpacing(5)
            column.addWidget(QLabel(name))
            button = QPushButton(color)
            button.setAccessibleName(self.ui(name)+' '+color)
            button.setIcon(swatch_icon(color))
            button.setToolTip('复制色值')
            button.clicked.connect(lambda checked=False, value=color: self.copy(value))
            column.addWidget(button)
            samples.addLayout(column, 1)
        self.body.addLayout(samples)
        self.body.addWidget(QLabel(self.ui('推荐主题对比度') + '   ' + str(PALETTES[self.skin]['contrast'])))
        if self.hud.scene_restart.problem:
            path = QLabel('悬停查看 Astra 使用的 config.toml 路径')
            path.setToolTip(str(self.hud.meter.home/'config.toml'))
            self.body.addWidget(path)

    def add_manual_options(self):
        manual = QHBoxLayout()
        manual.addWidget(QLabel('手动设置'))
        manual.addStretch()
        copy = QPushButton('复制主题代码')
        copy.clicked.connect(lambda: self.copy(theme_code(self.skin)))
        manual.addWidget(copy)
        settings = QPushButton('打开 Codex 设置…')
        settings.clicked.connect(self.open_settings)
        manual.addWidget(settings)
        self.body.addLayout(manual)

    def update_background(self, color):
        if self.skin is None:
            return
        self.background.setText(self.ui('当前背景近似色')+'   '+(color.upper() if color else '—')+
                                '   ·   '+self.ui(self.hud._scene_status()))

    def copy(self, value):
        QApplication.clipboard().setText(value)
        if value.startswith('#'):
            self.ui.set(self.status, self.ui('已复制色值')+'  '+value)
        else:
            self.ui.set(self.status, '已复制主题代码。若客户端不支持导入，可点上方色块逐项复制。')

    def open_settings(self):
        if QDesktopServices.openUrl(QUrl('codex://settings')):
            self.accept()
        else:
            self.ui.set(self.status, '请手动打开 Codex 设置 → 外观。')


class QuotaGuardDialog(_ScrollableSettings):
    def __init__(self, hud):
        super().__init__(hud, 398, 18, 9)
        self.setWindowTitle('额度守护')
        self.shown_guard = None
        self.buttons, self.times = {}, {}
        body = self.body
        title = QLabel('额度重置后自动发送')
        title.setObjectName('title')
        header = QHBoxLayout()
        header.addWidget(title)
        header.addWidget(HelpDot('仅限本机 ChatGPT 订阅。浮窗收起后仍生效。\n首次读数只作对照。换号时暂停原账号任务，设置保留。\n'
                                 'HELLO 单独发送一条消息。独立抽检并发请求 3 次，含补测最多 6 次。两者均消耗额度，不发送当前聊天正文。'
                                 '\n同时到点只执行一次，优先抽检。超过重置时间 10 分钟不再补发。', '额度守护'))
        header.addStretch()
        body.addLayout(header)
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
                button.setObjectName('segment')
                button.setEnabled(not hud._demo_mode)
                button.clicked.connect(self.sync_intervals)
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
        row.addWidget(HelpDot('开启任一周期后查询订阅额度，检测到提前重置即执行。', '额度轮询间隔'))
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
            button.setObjectName('segment')
            self.intervals.addButton(button, seconds)
            row.addWidget(button, 1)
        body.addLayout(row)
        body.addWidget(QLabel('自动发送会消耗额度。'))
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
        self.save_button.setEnabled(not hud._demo_mode)
        footer.addStretch()
        footer.addWidget(cancel)
        footer.addWidget(self.save_button)

    def sync_intervals(self):
        enabled = any(b.isChecked() for (_, mode), b in self.buttons.items() if mode != 'off')
        for button in self.intervals.buttons():
            button.setEnabled(enabled and not self.hud._demo_mode)

    def refresh(self):
        auto = self.hud.auto_probe
        guard = auto.guard
        # 打开窗口期间若后台刚完成身份核对，更新控件，避免保存过时的「关闭」。
        if self.shown_guard is not guard:
            self._load_guard(guard)
        editable = not self.hud._demo_mode and not auto.identity_pending
        self.save_button.setEnabled(editable)
        for button in self.buttons.values():
            button.setEnabled(editable)
        rows = {q['window_minutes']: q.get('resets_at') for q in self.hud.windows}
        for period, label in self.times.items():
            at = guard.due.get(period) or rows.get(period)
            if type(at) in (float, int) and 0 < at <= time.time()+period*60+60:
                text = time.strftime('%m/%d %H:%M 重置', time.localtime(at))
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
        note = guard.error or poller.error or guard.message or ''
        if auto.guard_batch:
            note = auto.guard_batch[2] + ' · ' + ('正在发送 HELLO' if auto.sending_hello else '正在独立抽检')
        self.ui.set(self.status, '预览模式 · 不发送请求' if auto.demo else note)
        self.status.setVisible(bool(note) or auto.demo)

    def apply_theme(self):
        t = self.hud._active_theme()
        self.setStyleSheet(self.scroll_style(t) + f"""
            QDialog {{background:{t['surface']};{dialog_edge(t)}}}
            QLabel, QPushButton {{font:12px 'Microsoft YaHei UI';color:{t['muted']}}}
            QLabel#title {{font-size:15px;font-weight:600;color:{t['fg']}}}
            QLabel#name {{font-size:13px;font-weight:600;color:{t['fg']}}}
        """ + control_styles(t))
        apply_skin_controls(self,t)

    def apply(self):
        modes = {p: m for (p, m), button in self.buttons.items() if button.isChecked()}
        if self.hud.auto_probe.configure_guard(modes, self.hud.windows, interval=self.intervals.checkedId()):
            self.hud.guard_poller.close()
            self.hud.draw()
            self.accept()
        else:
            self.refresh()

    def _load_guard(self, guard):
        self.shown_guard = guard
        self.intervals.button(guard.interval).setChecked(True)
        for p, mode in guard.modes.items():
            self.buttons[p, mode].setChecked(True)
        self.sync_intervals()

    def present(self):
        self._load_guard(self.hud.auto_probe.guard)
        self.refresh()
        self.apply_theme()
        self.show_beside_hud(bottom=True)


class _DisplayPages(QStackedWidget):
    """窗口按最长页面预留空间，滚动条只看当前页面。"""

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        if self.currentWidget():
            size.setHeight(self.currentWidget().minimumSizeHint().height())
        return size


class _ColorButton(QPushButton):
    """保留原按钮文字和交互，只分开绘制需要补字的下拉箭头。"""

    def _parts(self):
        if not self.text().endswith('   ▾') or QApplication.style().objectName() != 'windows11':
            return None
        option = QStyleOptionButton()
        self.initStyleOption(option)
        metrics = option.fontMetrics
        # 此组样式中图标为 16px，箭头宽 6px。其他布局仍由 Qt 完整处理。
        if (option.direction != Qt.LeftToRight or option.icon.isNull() or option.iconSize != QSize(16, 16)
                or (metrics.ascent(), metrics.descent()) != (12, 3) or self.devicePixelRatioF() != 1):
            return None
        arrow = dropdown_font(self.font())
        space = ' \u200a'
        if arrow is None or metrics.horizontalAdvance(space) != 6:
            return None
        # 只在临时样式参数中预留等宽位置，text()、翻译、快捷键和辅助功能保持不变。
        option.text = option.text[:-1] + space
        return option, arrow, metrics.size(Qt.TextShowMnemonic, option.text)

    def sizeHint(self):
        parts = self._parts()
        if parts is None:
            return super().sizeHint()
        option, _, text = parts
        content = QSize(text.width() + option.iconSize.width() + 4, max(text.height(), option.iconSize.height()))
        return self.style().sizeFromContents(QStyle.CT_PushButton, option, content, self)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        parts = self._parts()
        if parts is None:
            return super().paintEvent(event)
        option, arrow, text = parts
        rect = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self)
        # 文字与色块一起居中。取文字右边缘最后 6px，基线按原按钮的字体度量取整。
        x = rect.x() + (rect.width() + option.iconSize.width() + text.width()) // 2 - 6
        metrics = option.fontMetrics
        y = rect.y() + (rect.height() + metrics.ascent() - metrics.descent()) // 2 + 1
        with QStylePainter(self) as painter:
            painter.drawControl(QStyle.CE_PushButton, option)
            painter.setFont(arrow)
            painter.setPen(option.palette.buttonText().color())
            painter.drawText(x, y, '▾')


class DisplayDialog(_ScrollableSettings):
    """视图开关只控制呈现，采集、抽检和更新策略不受影响。"""

    def __init__(self, hud):
        super().__init__(hud, 424, 19, 7)
        self.setWindowTitle('显示设置')
        self.buttons = {}
        self.fields = {}
        self.dots = []
        # 分类按钮和页脚固定，滚动只影响当前页。
        tabs = QHBoxLayout()
        tabs.setContentsMargins(16, 12, 16, 0)
        tabs.setSpacing(0)
        self.layout().insertLayout(0, tabs)
        self.pages = _DisplayPages()
        self.body.addWidget(self.pages)
        self.tabs = QButtonGroup(self)
        sections = []
        for index, name in enumerate(('显示', '外观', '提醒')):
            tab = TabButton(name)
            tab.setObjectName('tab')
            tab.setCheckable(True)
            tab.setAutoDefault(False)
            tab.setCursor(Qt.PointingHandCursor)
            tabs.addWidget(tab, 1)
            self.tabs.addButton(tab, index)
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(9)
            sections.append(layout)
            self.pages.addWidget(page)
        self.tabs.button(0).setChecked(True)
        self.tabs.idClicked.connect(self.pages.setCurrentIndex)
        self.pages.currentChanged.connect(self.pages.updateGeometry)
        self.pages.currentChanged.connect(lambda: self.scroll.verticalScrollBar().setValue(0))
        body = sections[0]

        def heading(title, hint=''):
            row = QHBoxLayout()
            name = QLabel(title)
            name.setObjectName('heading')
            row.addWidget(name)
            if hint:
                row.addWidget(HelpDot(hint, title))
            row.addStretch()
            body.addLayout(row)
            return row

        def choices(group, keys):
            row = QHBoxLayout()
            row.setSpacing(6)
            for key in keys:
                button = ThemeCheckBox()
                button.setCursor(Qt.PointingHandCursor)
                button.setAccessibleName(DISPLAY_GROUPS[group][key])
                button.clicked.connect(lambda checked, g=group, k=key: self.toggle(g, k, checked))
                self.buttons[group, key] = button
                row.addWidget(button, 1)
            body.addLayout(row)

        hover_title = '悬停展开面板和显示提示'
        self.hover_toggle = Switch(hud, hover_title, hud.set_hover_opens_panel)
        self.hover_toggle.setEnabled(not hud._demo_mode)
        body.addLayout(setting_row(hover_title, self.hover_toggle))
        self.pin_toggle = Switch(hud, '锁定位置', hud.toggle_pin)
        body.addLayout(setting_row('锁定位置', self.pin_toggle, '锁定后禁止拖动和缩放，切换视图时保留。'))
        self.limit = QPushButton()
        self.limit.setObjectName('limit')
        self.limit.setAutoDefault(False)
        self.limit.clicked.connect(self.unlimit)
        heading('完整面板', '拖动上下边缘可收放模块。勾选项超过上限时自动取消限制。').addWidget(self.limit)
        keys = list(DISPLAY_GROUPS['full'])
        choices('full', keys[:3])
        choices('full', keys[3:])
        body.addSpacing(4)
        heading('输入栏统计条与独立悬浮胶囊', '输入栏统计条和独立悬浮胶囊共用。')
        choices('mini', DISPLAY_GROUPS['mini'])
        body.addSpacing(6)
        body = sections[2]
        heading('上下文压缩提醒', '按本机记录计数，仅提醒')
        limits = QHBoxLayout()
        limits.setSpacing(3)
        self.compaction_boxes = []
        for i, title in enumerate(('正常上限', '紧张上限')):
            field = QSpinBox()
            field.setAccessibleName(title)
            field.setRange(i, MAX_COMPACTION_LIMIT - 1 + i)
            field.setKeyboardTracking(False)
            field.setButtonSymbols(QSpinBox.NoButtons)
            field.setAlignment(Qt.AlignCenter)
            field.setFixedWidth(43)
            field.valueChanged.connect(lambda value, index=i: self.change_compaction_limit(index, value))
            self.compaction_boxes.append(field)
            limits.addWidget(QLabel(title))
            minus, plus = QPushButton('−'), QPushButton('+')
            for button, change in ((minus, field.stepDown), (plus, field.stepUp)):
                button.setAccessibleName(title + ' ' + button.text())
                button.setAutoDefault(False)
                button.setFixedSize(28, 28)
                button.setObjectName('bubbleStep')
                button.setStyleSheet('padding:0;min-height:0;')
                button.clicked.connect(change)
            limits.addWidget(minus)
            limits.addWidget(field)
            limits.addWidget(plus)
            if not i:
                limits.addStretch()
        body.addLayout(limits)
        ranges = QHBoxLayout()
        self.compaction_ranges = []
        for tone in ('muted', 'warn', 'danger'):
            if self.compaction_ranges:
                ranges.addStretch()
            dot, label = QLabel(), QLabel()
            dot.setFixedSize(7, 7)
            self.compaction_ranges.append((tone, dot, label))
            ranges.addWidget(dot)
            ranges.addWidget(label)
        body.addLayout(ranges)
        body.addSpacing(4)
        body = sections[0]
        modes = heading('测速方式', '模型均速 · 扣除可识别的工具等待，适合观察生成速度。\n'
                        '综合吞吐 · 包含工具等待，按整轮时间计算。\n\n'
                        '输出 600 Token · 整轮 30 秒 · 工具等待 10 秒\n'
                        '模型均速    600 ÷ (30 − 10) = 30 tok/s\n综合吞吐    600 ÷ 30 = 20 tok/s')
        self.rate_buttons = {}
        for key, title in [('model', '模型均速'), ('total', '综合吞吐')]:
            btn = QPushButton(title)
            btn.setAutoDefault(False)
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked, k=key: self.choose_rate(k))
            self.rate_buttons[key] = btn
            btn.setObjectName('segment')
            modes.addWidget(btn)
        body = sections[1]
        def choice_row(title, key, options):
            line = heading(title)
            buttons = {}
            for value, text in options:
                btn = QPushButton(text)
                btn.setAutoDefault(False)
                btn.setCheckable(True)
                btn.clicked.connect(lambda checked, v=value: self.choose_chart(key, v))
                btn.setObjectName('segment')
                line.addWidget(btn)
                buttons[value] = btn
            return buttons
        heading('颜色')
        self.color_menu = None
        self.color_buttons = {}
        for key, title in (('trend_color', '速率曲线颜色'), ('wrench_color', '扳手动画颜色'),
                           ('ring_color', '思考点与圆环颜色'), ('render_color', '渲染动画颜色')):
            button = _ColorButton()
            button.setAutoDefault(False)
            button.setFixedWidth(164)
            button.setAccessibleName(title)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, k=key: self.show_colors(k))
            self.color_buttons[key] = button
            body.addLayout(setting_row(title, button))
        body.addSpacing(4)
        self.wait_buttons = choice_row('首包等待样式','wait_style',
            [('dragon','龙娘思考'),('ring','呼吸圆环'),('timer','纯计时')])
        dragon_row = heading('龙娘动画')
        self.dragon_label = dragon_row.itemAt(0).widget()
        self.dragon_motion = Switch(hud, '龙娘动画', lambda checked: self.choose_chart('dragon_motion', checked))
        self.dragon_motion.setEnabled(not hud._demo_mode)
        self.dragon_ink = QPushButton()
        self.dragon_ink.setAccessibleName('线稿颜色')
        self.dragon_ink.setFixedSize(22, 22)
        self.dragon_ink.setAutoDefault(False)
        self.dragon_ink.clicked.connect(self.pick_ink)
        self.ink_label = QLabel('线稿')
        dragon_row.addWidget(self.dragon_motion)
        dragon_row.addSpacing(10)
        dragon_row.addWidget(self.ink_label)
        dragon_row.addWidget(self.dragon_ink)
        def skin_options(motion, title, digits, digit_title):
            first = body.count()
            toggle = Switch(hud, title, lambda on: self.choose_chart(motion, on))
            body.addLayout(setting_row(title, toggle))
            fallback = '经典绿点阵' if digits=='forest_digits' else '简洁'
            buttons = choice_row('数字样式', digits, [(True,digit_title),(False,fallback)]) if digits else None
            controls = []
            for i in range(first, body.count()):
                line = body.itemAt(i).layout()
                controls.extend(line.itemAt(j).widget() for j in range(line.count()) if line.itemAt(j).widget())
            return controls, toggle, buttons

        self.ocean_controls, self.ocean_motion, self.sealife_buttons = skin_options(
            'ocean_motion','海洋动效','sealife_digits','海洋生物')
        self.cosmos_controls, self.cosmos_motion, self.constellation_buttons = skin_options(
            'cosmos_motion','宇宙动效','constellation_digits','星座连线')
        self.forest_controls, self.forest_motion, self.forest_buttons = skin_options(
            'forest_motion','森林动效','forest_digits','森林插画')
        self.steam_controls, self.steam_motion, _ = skin_options('steam_motion','机械动效',None,None)
        self.roll_controls, self.drum_motion, _ = skin_options('drum_motion','滚轮滑动',None,None)
        self.margin_controls, self.margin_motion, _ = skin_options('margin_motion','边缘动效',None,None)
        body = sections[2]
        body.addSpacing(4)
        heading('额度提示词', f'每档最多 {PHRASE_LIMIT} 字，留空恢复默认\n差值 = 剩余额度占比 − 剩余时间占比（百分点）')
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
        for section in sections:
            section.addStretch()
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
        self.setStyleSheet(self.scroll_style(t) + f"""
            QDialog {{background:{t['surface']};{dialog_edge(t)}}}
            QLabel, QPushButton, QLineEdit, QSpinBox {{font:12px 'Microsoft YaHei UI';color:{t['muted']}}}
            QLabel#heading {{color:{t['fg']};font-size:13px;font-weight:600}}
            QPushButton, QLineEdit {{border:1px solid {t['dim']};border-radius:6px;
                background:transparent;padding:5px 4px;min-height:17px}}
            QLineEdit {{color:{t['fg']};background:{t['tile']};padding-left:9px;font-size:13px}}
            QSpinBox {{background:{t['tile']};color:{t['fg']};border:1px solid {t['dim']};
                border-radius:5px;padding:4px 6px;min-height:18px}}
            QSpinBox:focus, QLineEdit:focus, QPushButton:hover, QPushButton:focus {{border-color:{t['accent']}}}
        """ + control_styles(t))
        apply_skin_controls(self,t)
        self.sync_colors(t)
        for control in self.steam_controls+self.roll_controls:
            control.setVisible(self.hud.skin=='industrial')
        for control in self.forest_controls:
            control.setVisible(self.hud.skin == 'forest')
        for control in self.margin_controls:
            control.setVisible(self.hud.skin not in ('cosmos','ocean','forest','industrial','transparent'))
        for control in self.ocean_controls:
            control.setVisible(self.hud.skin == 'ocean')
        for control in self.cosmos_controls:
            control.setVisible(self.hud.skin == 'cosmos')
        for dot, gap in self.dots:
            color = (t['quota_bar'][quota_alert_level(gap)] if self.hud.skin == 'cosmos'
                     else quota_color(gap, t['dark'], t.get('quota')))
            dot.setStyleSheet(f"background:{color};border-radius:5px")
        for tone, dot, _ in self.compaction_ranges:
            dot.setStyleSheet(f"background:{t[tone]};border-radius:3px")

    def change_compaction_limit(self, index, value):
        # 保留刚编辑的数值，越过另一档时只移动相邻界限。
        normal, tight = (box.value() for box in self.compaction_boxes)
        if normal >= tight:
            if index == 0:
                tight = value + 1
            else:
                normal = value - 1
        if (normal, tight) == COMPACTION_LIMITS:
            self.hud.display_options.pop('compaction_limits', None)
        else:
            self.hud.display_options['compaction_limits'] = [normal, tight]
        self.apply()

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

    # 四项共用一个按需创建的菜单。未设值跟随数据绿，theme 跟随强调色。
    def show_colors(self, key):
        if self.color_menu is None:
            self.color_menu = QMenu(self)
            self.color_menu.triggered.connect(self.choose_color)
        menu = self.color_menu
        menu.clear()
        self.color_key = key
        t = self.hud._active_theme()
        menu.setStyleSheet(f"QMenu {{background:{t['surface']};color:{t['fg']};border:1px solid {t['dim']};padding:4px}}"
                           "QMenu::item {padding:5px 16px 5px 30px;border-radius:4px}"
                           f"QMenu::item:selected {{background:{t['tile']};color:{t['accent']}}}")
        current = self.hud.display_options.get(key, '')
        for name, color in (('恢复默认颜色', ''), ('跟随主题', 'theme'), ('蓝色', '#399cff'),
                            ('青色', '#08b8b0'), ('绿色', GREEN), ('橙色', '#f58b26'),
                            ('粉色', '#ff4b8c'), ('紫色', '#9972ff')):
            if color == '#399cff':
                menu.addSeparator()
            icon = swatch_icon(t['accent'], t['muted']) if color == 'theme' else swatch_icon(color or t['green'])
            action = menu.addAction(icon, self.ui(name) + ('   ✓' if current == color else ''))
            action.setData(color)
        menu.addSeparator()
        menu.addAction(self.ui('自定义颜色')+'…').setData('custom')
        button = self.color_buttons[key]
        menu.popup(button.mapToGlobal(QPoint(0, button.height()+2)))

    def choose_color(self, action):
        key, color = self.color_key, action.data()
        if color == 'custom':
            start = trend_color(self.hud.display_options, self.hud._active_theme(), key)
            value = QColorDialog.getColor(QColor(start), self, self.color_buttons[key].accessibleName())
            if not value.isValid():
                return
            color = value.name()
        if color:
            self.hud.display_options[key] = color
        else:
            self.hud.display_options.pop(key, None)
        self.apply()

    def sync_colors(self, t):
        for key, button in self.color_buttons.items():
            option = self.hud.display_options.get(key)
            color = trend_color(self.hud.display_options, t, key)
            caption = '跟随主题' if option == 'theme' else color.upper() if option else '主题默认'
            self.ui.set(button, caption+'   ▾')
            button.setIcon(swatch_icon(color, t['muted'] if option == 'theme' else None))
            button.setToolTip(color.upper())

    def sync(self):
        options = self.hud.display_options
        self.hover_toggle.setChecked(self.hud.hover_opens_panel)
        self.pin_toggle.setChecked(self.hud.pin)
        normal, tight = options.get('compaction_limits', COMPACTION_LIMITS)
        for box, value in zip(self.compaction_boxes, (normal, tight)):
            with QSignalBlocker(box):
                box.setValue(value)
        first = f'0–{normal}' if normal else '0'
        middle = f'{normal+1}–{tight}' if tight > normal+1 else str(tight)
        for (_, _, label), text in zip(self.compaction_ranges,
                (f'正常 {first}', f'紧张 {middle}', f'建议新开 ≥{tight+1}')):
            self.ui.set(label, text)
        self.sync_colors(self.hud._active_theme())
        style = options.get('wait_style','dragon')
        for key, btn in self.wait_buttons.items():
            btn.setChecked(key == style)
        for control in (self.dragon_label, self.dragon_motion, self.ink_label, self.dragon_ink):
            control.setVisible(style == 'dragon')
        self.dragon_motion.setEnabled(style=='dragon' and not self.hud._demo_mode)
        self.dragon_motion.setChecked(options.get('dragon_motion',True))
        self.steam_motion.setChecked(options.get('steam_motion',options.get('margin_motion',True)))
        self.drum_motion.setChecked(options.get('drum_motion',True))
        self.drum_motion.setEnabled(self.steam_motion.isChecked())
        self.forest_motion.setChecked(options.get('forest_motion',options.get('margin_motion',True)))
        for value,button in self.forest_buttons.items():
            button.setChecked(options.get('forest_digits',True)==value)
        self.margin_motion.setChecked(options.get('margin_motion', True))
        self.cosmos_motion.setChecked(options.get('cosmos_motion', True))
        for value, button in self.constellation_buttons.items():
            button.setChecked(options.get('constellation_digits', True) == value)
        self.ocean_motion.setChecked(options.get('ocean_motion', True))
        for value, button in self.sealife_buttons.items():
            button.setChecked(options.get('sealife_digits', True) == value)
        color = options.get('dragon_ink', '#28243d')
        self.dragon_ink.setToolTip(color.upper())
        self.dragon_ink.setStyleSheet(f'background:{color}; border:1px solid #9298a1; padding:0; min-height:0;')
        for key, btn in self.rate_buttons.items():
            btn.setChecked(options.get('rate_mode','model') == key)
        for (group, key), button in self.buttons.items():
            visible = key not in options[group]
            last = visible and len(options[group]) == len(DISPLAY_GROUPS[group])-1
            button.setEnabled(not last)
            button.setToolTip(self.ui('每种视图至少保留一项') if last else '')
            button.setChecked(visible)
            self.ui.set(button, DISPLAY_GROUPS[group][key])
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
            limit = self.hud.display_options['limit']
            if group == 'full' and 0 < limit < len(DISPLAY_GROUPS['full']) - len(hidden):
                self.hud.display_options['limit'] = 0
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
        self.hud._sync_scene_transparency()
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
