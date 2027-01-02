"""Qt 模型指纹面板：手动选择指纹库，集中配置自动抽检和逐轮核对。"""
from collections import Counter
import json
from pathlib import Path
import re
import time

from PySide6.QtCore import Qt, QTimer, QRect, QUrl, QSignalBlocker
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
    QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from astra_watch import model_label, clock_text, effort_text, new_question, visible_watch, watch_turn
from skin_art import dialog_edge
from qt_controls import apply_skin_controls, TabButton, ChoiceBox, Disclosure, HelpDot, Summary, Switch, control_styles, setting_row
from accounts import auth_signature
from routing import DURABLE, AMBIGUOUS_HOST
from dubias_local import (BATCH_TIMEOUT, PROBE_COUNT, MODEL_BANK_URL, BANK_ERRORS, ModelBankRun, Detection, ProbeError,
                          modelbank_task, pasted_samples, valid_bank_reply)
from round_history import speed_name
from auto_probe import BANK_REASONS, REVIEW, PROBE_LEVELS, GRADE_RULE, Probe, Turn, probe_time


DUBIAS_URL = 'https://lm.ikale.io/'


def label(text='', name='note', wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setObjectName(name)
    item.setWordWrap(wrap)
    return item


def button(text, action, name=''):
    item = TabButton(text) if name == "tab" else QPushButton(text)
    item.setObjectName(name)
    item.setCursor(Qt.PointingHandCursor)
    item.setAutoDefault(False)
    item.clicked.connect(action)
    return item


def horizontal(*widgets):
    line = QHBoxLayout()
    line.setSpacing(8)
    for child in widgets:
        if child is None:
            line.addStretch()
        else:
            line.addWidget(child)
    return line


def page():
    box = QWidget()
    line = QVBoxLayout(box)
    line.setContentsMargins(0, 4, 0, 0)
    line.setSpacing(10)
    return box, line


def score_text(percent, *, web=False):
    if percent is None:
        return '—'
    if web:
        # 官网仅报告一位小数。0.0% 不是精确的零。
        return f'{percent:.1f}%'
    if 0 < percent < .0001:
        return '<0.0001%'
    return f'{percent:.4f}%' if 0 < percent < 1 else f'{percent:.2f}%'


class ScoreComparison(QFrame):
    """两行始终来自同一批数字，首选概率和目标概率分列。"""
    def __init__(self, ui):
        super().__init__()
        self.ui = ui
        self.setObjectName('card')
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 8, 12, 9)
        grid.setVerticalSpacing(5)
        grid.setHorizontalSpacing(12)
        self.values = []
        for col, title in enumerate(('指纹库', '目标排名', '目标匹配概率', '指纹首选', '首选置信度')):
            grid.addWidget(label(title, 'sub'), 0, col)
            grid.setColumnStretch(col, (15, 16, 19, 31, 16)[col])
        for row, name in enumerate(('Dubias', 'ModelBank'), 1):
            fields = [label(name, 'section')] + [label('', 'metric' if col < 2 else 'field') for col in range(4)]
            self.values.append(fields)
            for col, item in enumerate(fields):
                if col:
                    item.setTextInteractionFlags(Qt.TextSelectableByMouse)
                grid.addWidget(item, row, col)
        self.hide()

    def render(self, probe, result=None, *, target='', pending=False, review=None):
        if not probe and not result:
            self.hide()
            return
        if probe:
            target = probe.target
        bank = probe.bank_score if probe else None
        if result:
            name, prob = result['ranked'][0]
            stats = result.get('target_stats')
        else:
            name, prob, stats = probe.winner, probe.confidence, probe.target_stats
        self.set_row(0, name, None if prob is None else prob*100, stats, target,
                     '复算中…' if pending else '旧版未存', bool(result and probe))
        if bank and 'model' in bank:
            self.set_row(1, bank['model'], bank['percent'], bank.get('target_stats'), target, '旧版未存')
        else:
            note = '未出分' if bank else '此批未测'
            # 首测和复核使用不同题组。只关联进度，复核分数留在对应的原题记录。
            if review:
                if not review.finished_at:
                    note = '复核中' if review.status != '排队中' else '排队中'
                elif review.reviewed:
                    note = '已复核'
                else:
                    note = '已停止' if review.status == '已停止' else '复核失败'
            self.set_row(1, '', None, None, target, note)
            if review:
                self.values[1][1].setToolTip(self.ui(review.status + '\n' + review.explanation))
                if review.finished_at:
                    summary = self.ui('复核') + ' ' + probe_time(review.finished_at)
                    if not review.reviewed and review.used is not None:
                        summary += f' · {review.used}/{PROBE_COUNT}'
                    self.values[1][3].setText(summary)
        self.show()

    def set_row(self, index, name, top, stats, target, missing, replay=False):
        library, position, match, winner, confidence = self.values[index]
        if not index:
            library.setText('Dubias · ' + self.ui('复算') if replay else 'Dubias')
        rank, percent = self.ui(missing), None
        if not name:
            rank = self.ui(missing)
        elif not target:
            rank = self.ui('未指定')
        elif stats:
            if stats['shared']:
                rank = f"#{stats['rank']} · " + self.ui('共用指纹')
            elif stats['rank']:
                rank = f"#{stats['rank']}" + (f" / {stats['total']}" if stats['total'] else '')
                percent = stats['percent']
            elif stats['total'] == stats['shown']:
                rank = self.ui('未收录')
            else:
                rank = (f"Outside top {stats['shown']}" if self.ui.en else f"未进前 {stats['shown']}")
        elif name and name.casefold() == target.casefold():
            rank, percent = '#1', top
        position.setText(rank)
        match.setText(score_text(percent, web=index == 1))
        position.setToolTip(self.ui('多个型号共用一个候选，无法计算单独的匹配概率。')
                            if stats and stats['shared'] else target)
        match.setToolTip(self.ui('目标型号在该库内的相对概率。缺少数据时显示 —。'))
        winner.setText((name if len(name) < 28 else name[:15] + '…' + name[-11:]) or '—')
        winner.setToolTip(name)
        confidence.setText(score_text(top, web=index == 1))


class ModelPanel(QDialog):
    def __init__(self, host):
        # 独立工具窗保留键盘和粘贴能力，不创建 Python 任务栏按钮。
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.keep_visible = self.centered = False
        self.host = host
        self.ui = host.ui
        self.task = None
        self.pending_probe = None
        self.chat_names = {}
        self.replay_job = self.replay_probe = None
        self.replays = {}
        self.skin = None
        self.rendered = self.session = self.choices_key = None
        self.setWindowTitle('模型指纹 · Astra-Take-me-away')
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName('modelPanel')
        frame = QVBoxLayout(self)
        frame.setContentsMargins(1, 1, 1, 1)
        frame.setSpacing(0)
        wrap = QWidget()
        wrap.setObjectName('shell')
        frame.addWidget(wrap)
        body = QVBoxLayout(wrap)
        body.setContentsMargins(16, 12, 16, 14)
        body.setSpacing(10)
        self.close_btn = button('×', self.reject, 'close')
        self.close_btn.setAccessibleName('关闭模型指纹')
        self.close_btn.setToolTip('关闭  Esc')
        self.close_btn.setFixedSize(28, 28)
        self.identity = label('跟随本轮设置', 'sub')
        self.close_btn.setToolTip('收起面板，点击浮窗或桌面快捷方式可重新打开')
        body.addLayout(horizontal(label('模型指纹', 'title'), self.identity, None, self.close_btn))
        self.probe_tab = button('数字指纹', lambda: self.select(), 'tab')
        self.config_tab = button('抽检设置', lambda: self.select(config=True), 'tab')
        for tab in (self.probe_tab, self.config_tab):
            tab.setCheckable(True)
        tab_row = horizontal(self.probe_tab, self.config_tab)
        tab_row.setSpacing(0)
        body.addLayout(tab_row)

        self.stack = QStackedWidget()
        self.digital, line = page()
        line.setSpacing(6)
        self.dubias_choice = button('Dubias', lambda: self.choose_library(False), 'segment')
        self.bank_choice = button('ModelBank', lambda: self.choose_library(True), 'segment')
        for choice in (self.dubias_choice, self.bank_choice):
            choice.setCheckable(True)
            choice.setFixedWidth(105)
        self.dubias_choice.setChecked(True)
        self.libraries = QStackedWidget()
        self.dubias_scroll = self.scroll_page(self.probe_page())
        self.bank_scroll = self.scroll_page(self.bank_page())
        self.libraries.addWidget(self.dubias_scroll)
        self.libraries.addWidget(self.bank_scroll)
        self.bank_history.hide()
        self.bank_controls(None)
        line.addLayout(horizontal(label('手动抽测', 'section'), self.dubias_choice,
                                  self.bank_choice, None, self.dubias_open, self.bank_open))
        line.addWidget(self.libraries, 1)
        self.stack.addWidget(self.digital)
        self.config_scroll = self.scroll_page(self.config_page())
        self.stack.addWidget(self.config_scroll)
        body.addWidget(self.stack, 1)
        self.poll = QTimer(self)
        self.poll.setInterval(450)
        self.poll.timeout.connect(self.refresh)
        self.probe_timer = QTimer(self)
        self.probe_timer.setInterval(300)
        self.probe_timer.timeout.connect(self.poll_probe)
        self.select()
        self.ui.apply(self)
        self.adjust_history_widths()

    def adjust_history_widths(self):
        self.probe_records.setColumnWidth(2, 89 if self.ui.en else 78)
        self.probe_records.setColumnWidth(7, 100 if self.ui.en else 114)

    def refresh_language(self):
        # Keep pending requests, selected turn, drafts and copied numbers intact.
        self.adjust_history_widths()
        self.rendered = self.last_rows = None
        self.bank_key = None
        if self.bank_text:
            self.show_task_prompts(modelbank_task(self.bank_text)[1])
        self.turn.blockSignals(True)
        for i in range(self.turn.count()):
            self.turn.setItemText(i, self.ui(self.turn.itemData(i, Qt.UserRole + 1)))
        self.turn.blockSignals(False)
        self.translate_efforts()
        self.refresh()
        self.refresh_bank_history()

    def add_turn(self, text, ident=None):
        self.turn.addItem(self.ui(text), ident)
        self.turn.setItemData(self.turn.count()-1, text, Qt.UserRole + 1)

    @staticmethod
    def scroll_page(content):
        # 分开计算滚动高度，避免较长的配置页给数字指纹页留出空白。
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        return scroll

    def audit_section(self):
        box, line = page()
        self.title = label('', 'signal')
        self.turn = ChoiceBox()
        self.turn.setFixedWidth(210)
        self.turn.setAccessibleName('选择核对轮次')
        self.turn.currentIndexChanged.connect(self.changed_turn)
        self.audit_effort = label('', 'sub')
        line.addLayout(horizontal(self.title, self.audit_effort, None, self.turn))
        card = QFrame()
        card.setObjectName('card')
        fields = QGridLayout(card)
        fields.setContentsMargins(12, 9, 12, 9)
        fields.setHorizontalSpacing(16)
        fields.setVerticalSpacing(6)
        fields.setColumnStretch(1, 1)
        self.fields = []
        for i, text in enumerate(('本轮设置', '用量模型', '模型改路', '服务端指纹', '本轮取样', '独立抽检')):
            fields.addWidget(label(text, 'sub'), i, 0)
            cell = label('', 'field', True)
            cell.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.fields.append(cell)
            fields.addWidget(cell, i, 1)
        self.fields[3].setToolTip('仅显示本地用量记录中的 system_fingerprint，缺失时不推算。')
        line.addWidget(card)
        self.message = label('', 'note', True)
        self.message.setMinimumHeight(36)
        line.addWidget(self.message)
        self.count = label('', 'sub')
        line.addLayout(horizontal(label('逐请求明细', 'section'), HelpDot('* 表示档位取自当时的设置。日志和推理 token 数都不能证明实际算力。', '逐请求明细'), None, self.count))
        self.table = QTreeWidget()
        self.table.setAccessibleName('本轮请求记录')
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHeaderLabels(['时间', '用量模型', '档位', '速度档', '推理 token'])
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(1, QHeaderView.Stretch)
        for i, width in ((0, 71), (2, 87), (3, 65), (4, 82)):
            self.table.header().setSectionResizeMode(i, QHeaderView.Fixed)
            self.table.setColumnWidth(i, width)
        self.table.setFixedHeight(110)
        line.addWidget(self.table, 1)
        self.copy_btn = button('复制取样题', self.copy_challenge)
        self.copy_btn.setFixedWidth(126)
        self.copy_btn.setToolTip('不会自动发送。将题目单独发到想测的对话，回复会在本机计分。\n单独发到要测的对话，按正常用量计。单样本只给排名。')
        line.addLayout(horizontal(self.copy_btn, None))
        line.addStretch()
        return box

    def copy_challenge(self):
        QApplication.clipboard().setText(new_question())
        self.ui.set(self.copy_btn, '已复制取样题')
        QTimer.singleShot(2400, self, self.reset_copy)

    def reset_copy(self):
        self.ui.set(self.copy_btn, '复制取样题')

    def select(self, *, config=False):
        page = self.config_scroll if config else self.digital
        self.stack.setCurrentWidget(page)
        self.probe_tab.setChecked(page is self.digital)
        self.config_tab.setChecked(page is self.config_scroll)
        self.keep_visible = self.centered or (page is self.digital and self.bank_choice.isChecked())
        if page is self.digital:
            bank = self.bank_choice.isChecked()
            self.dubias_open.setVisible(not bank)
            self.bank_open.setVisible(bank)
            self.libraries.currentWidget().verticalScrollBar().setValue(0)
        else:
            self.rendered = None
            page.verticalScrollBar().setValue(0)
            if self.audit_toggle.isChecked():
                QTimer.singleShot(0, self, self.position_audit)
        self.refresh()
        if self.isVisible():
            area = self.screen().availableGeometry().adjusted(8, 8, -8, -8)
            self.resize(self.width(), min(self.page_height(), round(area.height()*.85)))
            if self.geometry().bottom() > area.bottom():
                self.move(self.x(), area.bottom() - self.height() + 1)

    def page_height(self):
        if self.config_tab.isChecked():
            return 550
        # 仅在主动开页时定高。后台新数据不改变窗口位置和大小。
        history = self.host.auto_probe.history
        if self.bank_choice.isChecked():
            return 710 if self.bank_text or any(p.reason in BANK_REASONS for p in history) else 496
        return 738 if history or self.task or self.result_msg.text() else 468

    def choose_library(self, bank):
        self.dubias_choice.setChecked(not bank)
        self.bank_choice.setChecked(bank)
        self.libraries.setCurrentWidget(self.bank_scroll if bank else self.dubias_scroll)
        self.select()

    def toggle_audit(self, expanded):
        self.live_section.setVisible(expanded)
        self.rendered = None
        self.refresh()
        # 只在用户手动展开时定位，定时刷新不滚动、不改变窗口位置。
        QTimer.singleShot(0, self, self.position_audit)

    def position_audit(self):
        if self.config_tab.isChecked():
            top = self.audit_toggle.y() - 4 if self.audit_toggle.isChecked() else 0
            self.config_scroll.verticalScrollBar().setValue(top)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < 52 and self.windowHandle():
            self.windowHandle().startSystemMove()
            return
        super().mousePressEvent(event)

    def present(self, probe=False, centered=False):
        self.apply_theme()
        if not self.isVisible() and self.sample_source:
            self.sync_samples(force=True)
        self.centered = centered
        if centered:
            self.turn.setCurrentIndex(0)
        self.select(config=not (probe or centered))
        g = self.host.frameGeometry()
        host = self.host.host
        if centered and host:
            g = QRect(host['x'], host['y'], host['width'], host['height'])
        screen = QApplication.screenAt(g.center()) or QApplication.primaryScreen()
        area = screen.availableGeometry().adjusted(8, 8, -8, -8)
        self.resize(min(842, area.width()), min(self.page_height(), round(area.height()*.85)))
        x = g.left() - self.width() - 10
        if x < area.left():
            x = g.right() + 10
        y = g.top()
        if centered:
            center = g.center() if host else area.center()
            x, y = center.x() - self.width()//2, center.y() - self.height()//2
        self.move(max(area.left(), min(x, area.right()-self.width()+1)),
                  max(area.top(), min(y, area.bottom()-self.height()+1)))
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.poll.start()
        self.refresh()

    def hideEvent(self, event):
        self.stop_replay()
        self.poll.stop()
        super().hideEvent(event)

    def changed_turn(self):
        self.rendered = None
        self.refresh()

    def stop_replay(self):
        if self.replay_job:
            self.replay_job.close()
        self.replay_job = self.replay_probe = None

    def related_review(self, probe):
        if not probe or not probe.finished_at or probe.reason in BANK_REASONS:
            return None
        auto = self.host.auto_probe
        return next((p for p in (auto.running, *auto.queue, *auto.history)
                     if p and p.reason == REVIEW and p.review_of == probe.finished_at
                     and p.source.thread == probe.source.thread and p.target == probe.target), None)

    def refresh_comparison(self):
        # 旧记录没有目标分数时，只在用户正在查看它时离线复算。结果不写回原判定。
        bank = self.bank_choice.isChecked()
        probe = self.bank_source if bank else self.sample_source
        view = self.bank_compare if bank else self.dubias_compare
        if self.replay_job and (probe is not self.replay_probe or self.task):
            self.stop_replay()
        if not probe or self.task:
            return
        key = probe.finished_at
        if len(self.replays) > self.host.auto_probe.history.maxlen:
            retained = {p.finished_at for p in self.host.auto_probe.history}
            self.replays = {stamp:r for stamp,r in self.replays.items() if stamp in retained}
        if (not self.host._demo_mode and key not in self.replays and probe.winner and probe.target
                and probe.target_stats is None and probe.samples and probe.used == PROBE_COUNT
                and probe.winner.casefold() != probe.target.casefold()):
            try:
                if not self.replay_job:
                    slots = [dict(text=s['text'], expected_count=s['expected_count']) for s in probe.samples]
                    self.replay_job = Detection(slots, target=probe.target)
                    self.replay_probe = probe
                if self.replay_job.proc.poll() is not None:
                    self.replays[key] = self.replay_job.read()
                elif time.monotonic() - self.replay_job.start > 45:
                    self.replays[key] = None
            except (OSError, ValueError):
                self.replays[key] = None
            if key in self.replays:
                self.stop_replay()
        view.render(probe, self.replays.get(key), pending=self.replay_job is not None, review=self.related_review(probe))
        if key in self.replays and self.replays[key] is None:
            view.values[0][1].setText(self.ui('复算失败'))

    def refresh(self):
        if not self.isVisible():
            return
        self.apply_theme()
        self.refresh_auto()
        if self.stack.currentWidget() is self.digital:
            self.refresh_effort()
            self.refresh_comparison()
            return
        self.stop_replay()
        host = self.host
        self.ui.set(self.identity, '独立抽测  ·  ' + self.effort_choice.currentText().split('（')[0])
        self.identity.setToolTip('')
        if not self.audit_toggle.isChecked():
            return
        current = visible_watch(host)
        tail = host.tail
        if self.session != host.thread:
            self.session = host.thread
            self.rendered = self.choices_key = None
        if not current['turn'] or not tail:
            self.turn.blockSignals(True)
            self.turn.clear()
            self.add_turn('跟随本轮')
            self.turn.blockSignals(False)
            self.rendered = self.choices_key = None
            self.paint_reading(current)
            return
        lock = host.read_locks[tail.session]
        if not lock.acquire(blocking=False):
            return
        try:
            # 历史列表只显示本对话的时间和轮号，避免在浮层再复制问题正文。
            key = (tail.price_epoch, tail.turn, len(tail.turns))
            if key != self.choices_key:
                last = self.turn.currentData() if self.choices_key else None
                self.turn.blockSignals(True)
                self.turn.clear()
                turns = sorted(((r['start'], k) for k, r in tail.turns.items() if r['start']), reverse=True)
                self.add_turn('跟随本轮  ·  ' + clock_text(current['start'], True))
                for i, (stamp, ident) in enumerate(turns):
                    if ident != tail.turn:
                        self.add_turn(f'第 {len(turns)-i} 轮  ·  {clock_text(stamp, True)}', ident)
                self.turn.setCurrentIndex(max(0, self.turn.findData(last)) if last else 0)
                self.turn.blockSignals(False)
                self.choices_key = key
            selected = self.turn.currentData()
            probe = host.auto_probe.lookup(host.thread, selected or tail.turn)
            stamp = (key, selected, tail.price_revision, current['state'], len(host._turn_rank.results),
                     probe.display_status if probe else None)
            if self.rendered == stamp:
                return
            data = watch_turn(tail, selected) if selected else current
            host._turn_rank.poll(host.thread, data)
            self.rendered = stamp
        finally:
            lock.release()
        self.paint_reading(data)

    def paint_reading(self, data):
        self.ui.set(self.audit_effort, '跟随本轮设置' if not data['turn'] else '按该轮核对  ·  ' + data['setting_effort'])
        self.ui.set(self.title, data['title'])
        self.title.setStyleSheet('color:' + self.palette_data[data['tone']])
        rank = self.host._turn_rank.current(self.host.thread, data)
        probe = self.host.auto_probe.lookup(self.host.thread, data['turn'])
        self.fields[5].setToolTip(self.ui(probe.explanation if probe else '独立请求只作参考，不代表当前回答。'))
        values = (f"{data['settings']}  ·  {data['setting_effort']}" if data['effort'] else '等待读取',
                  data['models'] or '未记录', '；'.join(data['routes']) or ('未见改路事件' if data['turn'] else '待核对'),
                  ' / '.join(data['fingerprints']) or '日志未提供', rank or '本轮未取样',
                  f'{probe.reason} · {effort_text(probe.source.effort)} · {probe.display_status}' if probe else '暂无记录')
        for cell, text in zip(self.fields, values):
            self.ui.set(cell, text)
        self.ui.set(self.message, data['message'])
        self.ui.set(self.count, f"已记录 {data['count']} 条  ·  最新在前")
        scroll = self.table.verticalScrollBar().value()
        self.table.setUpdatesEnabled(False)
        self.table.clear()
        for entry in reversed(data['requests']):
            suffix = '*' if entry['effort'] and not entry['direct'] else ''
            value = entry['reasoning']
            cells = [clock_text(entry['at']), entry['model'] or '未记录',
                     effort_text(entry['effort']) + suffix, speed_name(entry['tier']) or '—',
                     f'{value:,}' if value is not None else '—']
            item = QTreeWidgetItem([self.ui(value) for value in cells])
            item.setTextAlignment(4, Qt.AlignRight | Qt.AlignVCenter)
            item.setToolTip(1, self.ui(cells[1]))
            item.setToolTip(2, self.ui('当时生效的设置' if suffix else '请求自身的档位记录' if entry['direct'] else '未记录'))
            if entry['model_mismatch']:
                item.setForeground(1, QColor(self.palette_data['warn']))
            if entry['effort_mismatch']:
                item.setForeground(2, QColor(self.palette_data['warn']))
            self.table.addTopLevelItem(item)
        count = self.table.topLevelItemCount()
        row_height = self.table.sizeHintForRow(0) if count else self.table.fontMetrics().height()+8
        self.table.setFixedHeight(min(230, self.table.header().sizeHint().height()+max(3, count)*row_height+4))
        self.table.verticalScrollBar().setValue(scroll)
        self.table.setUpdatesEnabled(True)

    def empty_bars(self):
        for elements in self.bars:
            for element in elements:
                element.hide()

    def clear_samples(self):
        self.show_samples(None, follow=False)
        self.empty_bars()
        self.ui.set(self.result_title, '')
        self.ui.set(self.result_msg, '')
        self.result_help.hide()

    def sample_edited(self):
        self.empty_bars()
        self.result_help.show()
        self.ui.set(self.result_title, '本地计分')
        self.ui.set(self.result_msg, '数字已编辑，点击「本地计分」重新计算。')
        self.sample_source = None
        self.sample_origin.hide()
        self.dubias_compare.hide()
        self.follow_samples = False
        self.raw_btn.hide()
        self.ui.set(self.sample_title, '自填样本 · 不写入历史')
        self.update_sample_buttons()

    def update_sample_buttons(self):
        self.update_counts(self.inputs, self.copy_buttons, self.sample_labels)

    def update_counts(self, inputs, copies, labels):
        for i, (edit, copy, title) in enumerate(zip(inputs, copies, labels)):
            count = len(re.findall(r'\d+', edit.toPlainText()))
            self.ui.set(title, f'样本 {i+1}' + (f' · {count} 个' if count else ''))
            self.ui.set(copy, '复制')
            copy.setEnabled(bool(count))

    def copy_slot(self, index, bank=False):
        inputs, copies = (self.bank_inputs, self.bank_copies) if bank else (self.inputs, self.copy_buttons)
        value = inputs[index].toPlainText()
        if value:
            QApplication.clipboard().setText(value)
            self.ui.set(copies[index], '已复制')

    def chat_name(self, probe):
        thread = probe.source.thread
        if thread == '额度守护':
            return self.ui(thread)
        return self.chat_names.get(thread) or ('#' + thread[-8:] if thread else '—')

    def show_origin(self, widget, probe):
        # 对话标题仅来自本机目录。保留用户原文，不能跟随当前窗口换成另一条对话。
        if not probe:
            widget.hide()
            return
        title = self.chat_name(probe)
        thread = probe.source.thread
        model = probe.target or '—'
        picked = probe.decision_model or '—'
        if widget is self.bank_origin and probe.bank_score and 'model' in probe.bank_score:
            picked = probe.bank_score['model']
        caption = (self.ui('触发对话') + '  ' + title + '   ·   ' + self.ui('请求模型') + '  ' + model
                   + ' / ' + effort_text(probe.source.effort) + ' / ' + (probe.source.provider or 'openai')
                   + '   ·   ' + self.ui(probe.reason) + '   ·   ' + self.ui('指纹首选') + '  ' + picked)
        if widget.text() != caption:
            widget.setText(caption)
        widget.setToolTip(title + '\n' + thread)
        widget.show()

    def show_samples(self, probe, *, follow, raw=False):
        self.sample_source = probe
        self.follow_samples = follow
        self.sample_thread = self.host.thread
        self.show_origin(self.sample_origin, probe)
        self.dubias_compare.render(probe, self.replays.get(probe.finished_at) if probe else None,
                                   review=self.related_review(probe))
        slots = probe.samples if probe else None
        self.raw_btn.setVisible(bool(slots and any(s['raw'] for s in slots)))
        self.ui.set(self.raw_btn, '看计分数字' if raw else '看原始数字')
        self.raw_view = raw
        if probe:
            mode = '原始数字' if raw else '计分数字'
            if not slots:
                mode = '此批未保存数字'
            scope = '最近' if follow else '回看'
            self.ui.set(self.sample_title, f'{scope} {probe_time(probe.finished_at)} · {probe.reason} · {mode}')
        else:
            self.ui.set(self.sample_title, '本对话暂无样本' if follow else '自填样本 · 不写入历史')
        for i, edit in enumerate(self.inputs):
            slot = slots[i] if slots else None
            text = slot['text'] if slot else ''
            if slot and raw and slot['raw']:
                text = slot['raw']
            edit.blockSignals(True)
            edit.setPlainText(text)
            edit.setPlaceholderText(self.ui(slot['issue'] if slot else '粘贴数字'))
            edit.blockSignals(False)
        self.update_sample_buttons()

    def sync_samples(self, force=False):
        if self.task:
            return
        changed = self.sample_thread != self.host.thread
        if not force and not changed and not self.follow_samples:
            return
        latest = self.host._latest_probe()
        if force or changed or latest is not self.sample_source:
            self.show_samples(latest, follow=True)
            self.show_saved_summary(latest)

    def show_saved_summary(self, probe):
        self.empty_bars()
        self.result_help.setVisible(bool(probe))
        self.ui.set(self.result_title, '原批次结果' if probe else '')
        self.ui.set(self.result_msg, probe.explanation if probe else '')
        if probe and probe.reviewed:
            self.ui.set(self.result_title, REVIEW + ' · ' + probe.verdict)

    def select_record(self, item, column):
        if self.task:
            return
        stamp = item.data(0, Qt.UserRole)
        probe = next((p for p in self.host.auto_probe.history if stamp and p.finished_at == stamp), None)
        if probe:
            bank = probe.reason in BANK_REASONS
            self.choose_library(bank)
            if bank:
                self.refresh_bank_history(select=probe)
            else:
                self.show_samples(probe, follow=False)
                self.show_saved_summary(probe)

    def busy(self, running):
        for item in (self.clear_btn, self.score_btn, self.latest_btn, self.raw_btn, *self.inputs):
            item.setEnabled(not running)
        self.refresh_effort()
        for item in (self.bank_paste, self.bank_file, self.dubias_choice, self.bank_choice):
            item.setEnabled(not running)
        self.stop_btn.setVisible(running)
        if running:
            self.probe_timer.start()
        else:
            self.probe_timer.stop()

    def refresh_effort(self):
        watch = visible_watch(self.host)
        target = self.pending_probe.target if self.pending_probe else self.host.auto_probe.target(watch)
        current = self.host.auto_probe.sampling_effort(watch.get('probe_effort')) if target else ''
        name = model_label(target)
        short = name if len(name) <= 33 else name[:17] + '…' + name[-14:]
        for heading in (self.probe_heading, self.bank_heading):
            self.ui.set(heading, '独立抽测  ·  ' + short)
            heading.setToolTip(target)
        info = ('自定义模型' if self.host.auto_probe.override else '跟随对话')
        self.probe_guide.setText(self.ui(info))
        self.probe_help.explain(self.ui, self.probe_notice() + ' 不发送聊天正文。')
        self.review_cost.setVisible(self.host.auto_probe.review_enabled)
        effort = self.task.effort if self.task and not self.task.manual else current
        self.bank_controls(effort)
        if self.task:
            caption = '正在抽测或计分…'
        elif self.host.auto_probe.running:
            caption = '等待自动抽检完成'
        elif self.host._demo_mode:
            caption = '预览模式 · 不发送请求'
        elif not target:
            caption = '等待读取模型'
        elif not effort:
            caption = '等待读取本轮推理档位'
        else:
            caption = f'并发抽测 3 组 · {effort_text(effort)} · 使用额度'
        self.ui.set(self.bank_run, caption)
        if self.stack.currentWidget() is self.digital:
            if self.bank_choice.isChecked():
                self.refresh_bank_history()
            provider = self.pending_probe.source.provider if self.pending_probe else watch.get('provider')
            identity = self.ui(f"独立抽测  ·  {short} / {effort_text(effort)} · {provider or '默认'}")
            self.identity.setText(self.identity.fontMetrics().elidedText(identity, Qt.ElideMiddle, max(200, self.width()-165)))
            self.identity.setToolTip(target + ' · ' + (provider or 'openai'))
        latest = self.host._latest_probe()
        blocked = (latest and latest.preflight_failed and latest.source.provider == watch.get('provider', '')
                   and not self.task and not self.host.auto_probe.running)
        hint = '上次未发请求 · ' + latest.detail.splitlines()[-1] if blocked and latest.detail else ''
        if not effort and not self.task and not hint:
            if self.host.route_status in (DURABLE, AMBIGUOUS_HOST):
                hint = self.host.route_status
            elif str(self.host.error).endswith('FileNotFoundError') or self.host.route_status == '等待当前对话的本地记录':
                hint = '未找到这条对话的本地日志。日志仅保存在远端时，无法读取档位或发起独立抽检。'
        if not hint and self.host.auto_probe.running and self.host.auto_probe.running.reason == REVIEW:
            hint = 'ModelBank 复核 · 额外最多 6 次请求，消耗额度或 API 费用'
        if not hint and self.host.auto_probe.override and target != watch.get('probe_model'):
            hint = '固定目标与对话模型不同，结果仅在记录中显示。'
        self.ui.set(self.route_hint, hint)
        self.route_hint.setVisible(bool(hint))
        if self.host.auto_probe.running:
            self.run_btn.setEnabled(False)
            self.ui.set(self.run_btn, '额度守护发送中' if self.host.auto_probe.sending_hello else '自动抽检中 · 本批结束后可手动抽测')
            return
        self.run_btn.setEnabled(bool(effort) and not self.task and not self.host._demo_mode)
        if not target:
            self.ui.set(self.run_btn, '等待读取模型')
            return
        self.ui.set(self.run_btn, f'并发抽测 {PROBE_COUNT} 组 · {effort_text(effort)} · 使用额度' if effort else '等待本轮推理档位 · 暂不抽测')

    def run_probe(self, manual, *, bank=False):
        self.stop_replay()
        if self.task:
            return
        # 刷新间隔内自动批次可能已启动。粘贴样本的本地计分仍然可用。
        if bank:
            if self.bank_import_failed or manual or (self.bank_text and not self.bank_confirm.isChecked()):
                return
            if not self.bank_source and any(e.toPlainText().strip() for e in self.bank_inputs):
                return
        if not manual and self.host.auto_probe.running:
            self.refresh_effort()
            return
        self.empty_bars()
        self.result_help.show()
        try:
            if manual:
                slots = self.sample_source.samples if self.sample_source else None
                if slots and any(s['text'] for s in slots):
                    # 保留缺失位置与原题要求的数字数，原始数字仅供核对。
                    samples = [dict(text=s['text'], expected_count=s['expected_count']) for s in slots]
                else:
                    samples = pasted_samples([box.toPlainText() for box in self.inputs])
                target = self.sample_source.target if self.sample_source else self.host.auto_probe.target(visible_watch(self.host))
                self.task = Detection(samples, target=target)
            else:
                watch = visible_watch(self.host)
                effort = self.host.auto_probe.sampling_effort(watch.get('probe_effort'))
                if not effort or self.host._demo_mode:
                    raise ValueError('未读到本轮推理档位，未发起请求。')
                auto = self.host.auto_probe
                if auto.login != auth_signature(auto.home):
                    raise ValueError('登录状态已变化，请重新打开面板。')
                provider = watch.get('provider', '')
                target = auto.target(watch)
                if not target:
                    raise ValueError('模型 ID 不可用，未发起请求。')
                source = Turn(self.host.thread, watch['turn'], time.time(), False, effort, provider,
                              watch.get('probe_model', ''))
                self.pending_probe = Probe(source, '手动抽测', '抽测中', target=target, manual=True)
                if bank:
                    self.pending_probe.reason = 'ModelBank 原题'
                    if self.bank_text:
                        self.task = Detection(effort=effort, provider=provider, bank_task=self.bank_text,
                                              target=target, **auto.connection)
                        self.bank_confirm.setChecked(False)
                    else:
                        self.bank_one_click = True
                        self.task = ModelBankRun(effort=effort, provider=provider, target=target, **auto.connection)
                        self.bank_summary.clear()
                else:
                    self.task = Detection(effort=effort, provider=provider, target=target, **auto.connection)
                    self.pending_probe.reason = '手动三次'
                self.pending_probe.attempts = 0 if self.bank_one_click else 1
        except ValueError as exc:
            self.ui.set(self.result_title, exc.status if isinstance(exc, ProbeError) else '未开始')
            self.ui.set(self.result_msg, str(exc))
            if bank:
                self.ui.set(self.bank_status, '未启动 · ' + str(exc))
            if self.pending_probe:
                self.finish_probe(exc.status if isinstance(exc, ProbeError) else '启动失败',
                                  str(exc) if isinstance(exc, ProbeError) else '请检查抽测配置。')
            return
        except OSError as exc:
            self.ui.set(self.result_title, '无法启动检测')
            self.ui.set(self.result_msg, f'请检查本机 Codex 和 Dubias 安装（{type(exc).__name__}）。')
            if bank:
                self.ui.set(self.bank_status, self.result_msg.property('uiText'))
            if self.pending_probe:
                self.finish_probe('启动失败', self.result_msg.property('uiText'))
            return
        self.busy(True)
        self.ui.set(self.result_title, '正在本机计分…' if manual else '正在独立抽测…')
        self.ui.set(self.result_msg, '正在载入参考库。' if manual else f'并发采集 {PROBE_COUNT} 组数字。仅被拒的组换语言补测一次。')
        if bank:
            self.ui.set(self.result_msg, 'ModelBank 原题 · 失败组原题重试一次。此处只显示 Dubias 本地评分。')
            self.ui.set(self.bank_status, self.task.phase if self.bank_one_click else '正在采集原题回复，请保留原网页。')

    def poll_probe(self):
        task = self.task
        if not task:
            return
        elapsed = int(time.monotonic() - task.start)
        if self.bank_local:
            if task.proc.poll() is None:
                if elapsed > 45:
                    self.finish_probe('超时', '本地计分超时')
                return
            try:
                result = task.read()
                if self.bank_source:
                    self.replays[self.bank_source.finished_at] = result
                self.bank_compare.render(self.bank_source, result, target=task.target)
                ranking = '  /  '.join(f'{m} {p:.1%}' if p is not None else m for m, p in result['ranked'])
                self.ui.set(self.bank_summary, f"Dubias 本地 · 有效 {result['used']}/3\n{ranking}")
            except (ValueError, OSError) as exc:
                self.ui.set(self.bank_summary, str(exc))
            finally:
                self.finish_probe()
            return
        if self.bank_one_click:
            try:
                done = task.step()
            except (ValueError, OSError) as exc:
                status = exc.status if isinstance(exc, ProbeError) else '检测异常'
                note = str(exc) if isinstance(exc, ValueError) else '请检查浏览器、Codex CLI 和临时目录。'
                self.finish_probe(status, note)
                return
            self.pending_probe.attempts = int(task.started)
            if not done:
                self.ui.set(self.bank_status, f'{task.phase} · 已用 {elapsed} 秒')
                return
        elif task.proc.poll() is None:
            if elapsed > (45 if task.manual else BATCH_TIMEOUT):
                self.finish_probe('超时', '抽测超时，可重新取样。')
                self.ui.set(self.result_title, '检测超时')
                self.ui.set(self.result_msg, '已停止本批请求。')
            elif not task.manual:
                self.ui.set(self.result_title, f'正在独立抽测  ·  已用 {elapsed} 秒')
                if self.pending_probe and self.pending_probe.reason == 'ModelBank 原题':
                    self.ui.set(self.bank_status, self.result_title.property('uiText'))
            return
        try:
            result = task.read()
        except (ValueError, OSError) as exc:
            self.ui.set(self.result_title, exc.status if isinstance(exc, ProbeError) else '检测异常')
            self.ui.set(self.result_msg, str(exc))
            if self.pending_probe:
                self.pending_probe.status = exc.status if isinstance(exc, ProbeError) else '检测异常'
                self.pending_probe.detail = str(exc) if isinstance(exc, ProbeError) else '无法读取检测结果。'
                self.pending_probe.samples = exc.samples if isinstance(exc, ProbeError) else None
        else:
            if self.pending_probe:
                if self.bank_one_click:
                    self.pending_probe.bank_score = task.bank_score
                self.pending_probe.ranked(result)
            elif task.manual:
                if self.sample_source:
                    self.replays[self.sample_source.finished_at] = result
                self.dubias_compare.render(self.sample_source, result, target=task.target)
            kind = '本地复测' if task.manual else '独立抽测 · ' + effort_text(task.effort)
            verdict = '  ·  ' + self.pending_probe.verdict if self.pending_probe else ''
            stamp = clock_text(time.time())
            if task.manual and self.sample_source:
                stamp = '原批次 ' + probe_time(self.sample_source.finished_at)
            self.ui.set(self.result_title, f"{kind}  ·  {stamp}  ·  有效 {result['used']}/{PROBE_COUNT}{verdict}")
            counts = ' / '.join(str(n) if n is not None else '失败' for n in result['counts'])
            summary = f"各组数字数  {counts}    ·    库内前 3 名，共 {result['bank']} 个候选。"
            if self.pending_probe and not self.pending_probe.covered:
                summary += '\n目标未收录，仅显示最相似候选'
            self.ui.set(self.result_msg, summary + ('\n' + result['replacement_note'] if result.get('replacement_note') else ''))
            for i, ((model, prob), (name, bar, value)) in enumerate(zip(result['ranked'], self.bars), 1):
                self.ui.set(name, f'{i}    {model}')
                name.show()
                if prob is not None:
                    bar.setValue(round(prob * 1000))
                    self.ui.set(value, '<0.1%' if 0 < prob < .0005 else f'{prob:.1%}')
                    bar.show()
                    value.show()
        finally:
            self.finish_probe()

    def finish_probe(self, status='', detail=''):
        used_compat = bool(self.task and self.task.used_compat)
        cli_version = getattr(self.task, 'cli_version', '')
        native_url = getattr(self.task, 'native_url', False)
        bank = self.pending_probe and self.pending_probe.reason == 'ModelBank 原题'
        if self.task:
            if bank and self.bank_one_click:
                self.pending_probe.bank_score = self.task.bank_score or {'error':'rank' if self.task.started else 'task'}
            if bank and not status and valid_bank_reply(self.task.bank_reply):
                self.pending_probe.bank_reply = self.task.bank_reply
            self.task.close()
            self.task = None
        if self.pending_probe:
            if status:
                self.pending_probe.status, self.pending_probe.detail = status, detail
            if self.bank_one_click and bank and not self.pending_probe.bank_score:
                self.pending_probe.bank_score = {'error':'task'}
            self.host.auto_probe.record(self.pending_probe, review=not bank, used_compat=used_compat,
                                        cli_version=cli_version, native_url=native_url)
            if bank:
                p = self.pending_probe
                self.refresh_bank_history(select=p)
            latest = self.host._latest_probe()
            if not bank and self.pending_probe.source.thread == self.host.thread and latest is not self.pending_probe:
                self.show_samples(self.pending_probe, follow=False)
            elif latest is self.pending_probe or self.host.thread != self.sample_thread:
                self.show_samples(latest, follow=True)
            if self.pending_probe.source.thread != self.host.thread:
                self.ui.set(self.result_title, '其他对话的手动抽测 · ' + probe_time(self.pending_probe.finished_at))
            self.pending_probe = None
            self.refresh_auto()
            self.host.draw()
        if self.bank_local and status:
            self.ui.set(self.bank_summary, '本地计分已停止' if status == '已停止' else detail)
        self.bank_local = self.bank_one_click = False
        self.busy(False)

    def cancel(self):
        if self.bank_local:
            self.finish_probe('已停止', '本地计分已停止')
            return
        self.finish_probe('已停止', '手动抽测已停止。')
        self.ui.set(self.result_title, '已停止')
        self.ui.set(self.result_msg, '不会再发新请求。已经发送的请求仍可能占用额度。')

    def shutdown(self):
        self.stop_replay()
        self.pending_probe = None
        self.finish_probe()
        self.hide()
        self.deleteLater()

    def probe_notice(self):
        if self.host.auto_probe.review_enabled:
            return '并发请求 3 次，仅被拒的组换语言补测一次，最多 6 次。存疑或不一致时由 ModelBank 复核，失败组原题重试一次。复核额外消耗额度或 API 费用，两库合计最多 12 次。'
        return '并发请求 3 次，仅被拒的组换语言补测一次，最多 6 次。消耗额度或 API 费用。'

    def save_target(self, *, follow=False):
        auto = self.host.auto_probe
        value = '' if follow else self.model_input.text().strip()
        if auto.set_options(value, auto.review_enabled):
            self.model_input.setText(auto.override)
            self.host.draw()
        self.refresh()

    def save_effort(self):
        auto = self.host.auto_probe
        auto.set_options(auto.override, auto.review_enabled, effort=self.effort_choice.currentData())
        self.refresh()

    def translate_efforts(self):
        names = {'low': '低（Low）', 'medium': '中（Medium）',
                 'high': '高（High）', 'xhigh': '超高（Extra High）'}
        with QSignalBlocker(self.effort_choice):
            for i, level in enumerate(PROBE_LEVELS):
                title = effort_text(level) if self.ui.en or level not in names else names[level]
                self.effort_choice.setItemText(i, self.ui('跟随对话') if level == 'follow' else title)

    def disable_all(self):
        auto = self.host.auto_probe
        if auto.review_enabled:
            auto.set_options(auto.override, False)
        self.set_auto(False, False, False)

    def toggle_review(self, checked):
        auto = self.host.auto_probe
        auto.set_options(auto.override, checked)
        self.refresh()

    def config_page(self):
        box, line = page()
        line.setSpacing(8)
        self.auto_mode = label('', 'note')
        self.all_off = button('全部关闭', self.disable_all)
        line.addWidget(label('抽检目标', 'section'))
        target_card = QFrame()
        target_card.setObjectName('card')
        target_rows = QVBoxLayout(target_card)
        target_rows.setContentsMargins(12, 10, 12, 10)
        line.addWidget(target_card)
        auto = self.host.auto_probe
        self.model_login = (auto.login, auto.identity)
        self.model_input = QLineEdit(auto.override)
        self.model_input.setPlaceholderText('跟随对话 · 输入模型 ID 可固定')
        self.model_input.setAccessibleName('抽检模型')
        self.model_input.returnPressed.connect(self.save_target)
        self.model_apply = button('应用', self.save_target)
        self.model_follow = button('跟随对话', lambda: self.save_target(follow=True))
        target_rows.addLayout(horizontal(label('模型', 'field'), self.model_input, self.model_apply, self.model_follow))
        self.effort_choice = ChoiceBox()
        self.effort_choice.setAccessibleName('抽检推理强度')
        self.effort_choice.setFixedWidth(166)
        for level in PROBE_LEVELS:
            self.effort_choice.addItem('', level)
        self.translate_efforts()
        self.effort_choice.setCurrentIndex(self.effort_choice.findData(auto.effort_mode))
        self.effort_choice.currentIndexChanged.connect(self.save_effort)
        target_rows.addLayout(setting_row('推理强度', self.effort_choice, '仅用于独立抽检，不改对话设置。'))
        self.model_status = label('', 'field')
        target_rows.addLayout(setting_row('当前目标', self.model_status))
        self.review_toggle = Switch(self.host, 'ModelBank 复核', self.toggle_review)
        for item in (self.model_input, self.model_apply, self.model_follow, self.effort_choice, self.review_toggle):
            item.setDisabled(self.host._demo_mode)
        self.request_hint = HelpDot('', '自动触发')
        line.addSpacing(4)
        line.addLayout(horizontal(label('自动触发', 'section'), self.request_hint, self.auto_mode, None, self.all_off))
        card = QFrame()
        card.setObjectName('card')
        rows = QVBoxLayout(card)
        rows.setContentsMargins(12, 7, 12, 7)
        rows.setSpacing(5)
        self.toggles = []
        for title in ('每日首轮', '新对话首轮', '随机抽检'):
            toggle = Switch(self.host, title, self.save_auto)
            self.toggles.append(toggle)
            row = setting_row(title, toggle)
            rows.addLayout(row)
        self.rate = QSpinBox()
        self.rate.setRange(1, 100)
        self.rate.setSuffix('%')
        self.rate.setFixedSize(64, 28)
        self.rate.setButtonSymbols(QSpinBox.NoButtons)
        self.rate.setAlignment(Qt.AlignCenter)
        self.rate.setAccessibleName('随机抽检概率')
        self.rate.setKeyboardTracking(False)
        self.rate.setValue(self.host.auto_probe.percent)
        self.rate.valueChanged.connect(self.save_auto)
        minus = button('−', self.rate.stepDown)
        plus = button('+', self.rate.stepUp)
        self.rate_controls = (minus, self.rate, plus)
        for control in self.rate_controls:
            if control is not self.rate:
                control.setFixedSize(28, 28)
            control.setStyleSheet('padding:0;min-height:0;')
            row.insertWidget(row.count()-1, control)
        review = setting_row('ModelBank 复核', self.review_toggle, '按所选模型和推理强度抽检，复核沿用同一档位。')
        review.insertWidget(3, label('可能额外消耗额度', 'sub'))
        rows.addLayout(review)
        line.addWidget(card)
        self.auto_hint = label('', 'note', True)
        line.addWidget(self.auto_hint)
        self.stop_auto = button('停止本次', self.cancel_auto)
        self.stop_auto.setToolTip('停止当前抽检，保留开关。已发请求仍可能消耗额度。')
        self.auto_status = Summary()
        self.history_link = button('查看记录 ›', lambda: self.choose_library(False), 'link')
        summary_row = horizontal(self.auto_status, self.stop_auto, self.history_link)
        summary_row.setStretch(0, 1)
        line.addLayout(summary_row)
        divider = QFrame()
        divider.setObjectName('rule')
        divider.setFixedHeight(1)
        line.addWidget(divider)
        self.audit_toggle = Disclosure('逐轮核对')
        self.audit_toggle.setAutoDefault(False)
        self.audit_toggle.setObjectName('disclosure')
        self.audit_toggle.setCursor(Qt.PointingHandCursor)
        self.audit_toggle.clicked.connect(self.toggle_audit)
        self.audit_toggle.setCheckable(True)
        self.audit_toggle.setAccessibleName('逐轮核对')
        line.addWidget(self.audit_toggle)
        self.live_section = self.audit_section()
        self.live_section.hide()
        line.addWidget(self.live_section)
        line.addStretch()
        self.last_rows = None
        return box

    def record_table(self):
        table = QTreeWidget()
        table.setRootIsDecorated(False)
        table.itemClicked.connect(self.select_record)
        table.setToolTip('点击已完成的记录查看该批数字')
        table.setHeaderLabels(['完成时间', '触发对话', '触发方式', '档位', '指纹首选', '有效', '置信度', '判定', '请求模型'])
        table.header().moveSection(8, 4)
        table.headerItem().setToolTip(8, '触发时指定的模型 ID')
        table.headerItem().setToolTip(4, '指纹库排名第一的候选，未出分时显示状态')
        table.header().setStretchLastSection(True)
        table.setHorizontalScrollMode(QTreeWidget.ScrollPerPixel)
        for index, width in enumerate((82, 130, 68, 63, 111, 43, 57, 114, 113)):
            table.setColumnWidth(index, width)
        table.headerItem().setToolTip(5, '新版每批 3 次，显示有效组数 / 3。旧版单组排名和缺失数据单独标记。')
        table.headerItem().setToolTip(6, '复核行显示 ModelBank 首选概率，其余显示 Dubias 首选概率。')
        table.headerItem().setToolTip(7, GRADE_RULE)
        table.setMinimumHeight(108)
        return table

    def save_auto(self):
        self.set_auto(*(t.isChecked() for t in self.toggles))

    def set_auto(self, daily, new, random):
        self.host.auto_probe.configure(new, random, self.rate.value(), daily=daily)
        if not self.host.auto_probe.enabled:
            self.host._check_install_probe({}, False)
        self.refresh_auto()
        self.host.draw()

    def cancel_auto(self):
        self.host.auto_probe.cancel()
        self.refresh_auto()

    def refresh_auto(self):
        auto = self.host.auto_probe
        enabled = auto.enabled
        if self.rate.value() != auto.percent:
            self.rate.blockSignals(True)
            self.rate.setValue(auto.percent)
            self.rate.blockSignals(False)
        for control in self.rate_controls:
            control.setEnabled(auto.random and not self.host._demo_mode)
        watch = visible_watch(self.host)
        target = auto.target(watch)
        if (auto.login, auto.identity) != self.model_login:
            self.model_login = (auto.login, auto.identity)
            self.model_input.setText(auto.override)
        with QSignalBlocker(self.effort_choice):
            self.effort_choice.setCurrentIndex(self.effort_choice.findData(auto.effort_mode))
        self.review_toggle.setChecked(auto.review_enabled)
        self.model_follow.setEnabled(not self.host._demo_mode and bool(auto.override or self.model_input.text()))
        status = self.ui('自定义模型' if auto.override else '跟随对话') + ' · ' + (target or self.ui('等待读取模型'))
        self.model_status.setText(self.model_status.fontMetrics().elidedText(status, Qt.ElideMiddle, max(130, self.width()-304)))
        self.model_status.setToolTip(target)
        self.request_hint.explain(self.ui, '每日首轮 · 按本地日期，首次发送消息时抽检，续聊也算。\n'
                                  '新对话首轮 · 每个新对话的首轮抽检一次。\n'
                                  '随机抽检 · 每轮独立抽签，工具调用和重试不另算。默认 20%。\n\n' + self.probe_notice() + ' 不发送聊天正文，模型或档位未知时跳过。\n'
                                  '安装或更新后读到档位会抽检一次。同一轮命中多项只抽一批。')
        self.ui.set(self.auto_mode, auto.mode)
        self.all_off.setEnabled((enabled or auto.review_enabled) and not self.host._demo_mode)
        for toggle, checked in zip(self.toggles, (auto.daily, auto.new, auto.random)):
            toggle.setChecked(checked)
            toggle.setDisabled(self.host._demo_mode or auto.identity_pending)
        hint = '自动抽检已关闭。'
        if enabled:
            hint = '启动自动抽检会消耗额度或 API 费用。'
            if auto.daily:
                today = time.strftime('%Y-%m-%d')
                hint = ('今日首轮已触发。' if auto.last_daily == today else '等待今日首轮。') + hint
        provider = visible_watch(self.host).get('provider') or 'openai'
        if enabled and (provider, target.casefold()) in auto.paused_providers:
            hint = f'{provider} · {target} · model_not_found · 仅暂停该模型，手动抽测成功后恢复。'
        self.ui.set(self.auto_hint, '演示模式不启动自动抽检。' if self.host._demo_mode else auto.history_error or auto.error or hint)
        if auto.running and auto.running.reason == REVIEW:
            self.ui.set(self.auto_hint, REVIEW + ' · ' + auto.running.status + ' · 额外最多 6 次请求')
        self.stop_auto.setVisible(bool(auto.running))
        self.stop_auto.setEnabled(bool(auto.running))
        self.refresh_records()

    def refresh_records(self):
        auto = self.host.auto_probe
        self.sync_samples()
        # 首行与浮窗使用同一条完成记录。其他对话、排队和手动任务都保留。
        latest = self.host._latest_probe()
        running = None if auto.sending_hello else auto.running
        items = [p for p in (latest, self.pending_probe, running) if p]
        items.extend(auto.queue)
        items.extend(p for p in auto.history if p is not latest)
        # 同名对话追加短 ID，找不到目录项的历史记录也保留可辨认的标识。
        threads = {p.source.thread for p in items}
        names = {}
        if threads:
            for session in self.host.sessions:
                ident = session['id']
                if ident in threads:
                    value = str(session.get('name') or '')
                    if value and value != ident[:18]:
                        names[ident] = ' '.join(value.split())
        counts = Counter(names.values())
        self.chat_names = {ident: f'{name} · {ident[-8:]}' if counts[name] > 1 else name
                           for ident, name in names.items()}
        self.show_origin(self.sample_origin, self.sample_source)
        self.show_origin(self.bank_origin, self.bank_source)
        summary = f'{len(items)} 条' if items else '暂无抽检记录'
        if latest:
            summary += ' · 首行对应浮窗'
        elif (self.host.thread == self.host.confirmed_thread == self.host.load_target
              and any(p.source.thread == self.host.thread for p in auto.history)
              and (self.host.loading or self.host.error)):
            summary += ' · 本对话历史抽检'
        elif not self.host.loading and any(p.legacy and p.source.thread == self.host.thread for p in auto.history):
            summary += ' · 旧版记录仅供查看'
        elif items:
            if self.host.loading and self.host.follow and (not self.host.thread or self.host.thread != self.host.confirmed_thread):
                summary += ' · 待确认对话'
            else:
                summary += ' · 本对话暂无抽检'
        if auto.queue:
            summary += f' · {len(auto.queue)} 排队'
        self.ui.set(self.probe_status, auto.history_error or summary)
        self.probe_status.setVisible(bool(items or auto.history_error))
        self.probe_empty.setVisible(not items and not auto.history_error)
        recent = latest or next(iter(auto.history), None)
        entry = running or self.pending_probe or recent
        brief = summary
        if entry:
            brief = ' · '.join(filter(None, (probe_time(entry.finished_at) if entry.finished_at else '',
                                           entry.reason, entry.verdict if entry.finished_at and entry.winner else entry.status)))
        self.ui.set(self.auto_status, brief)
        self.auto_status.setToolTip(self.ui(brief + '\n' + summary if entry else summary))
        rows = [(probe_time(p.finished_at) if p.finished_at else '—', p.finished_at, p is latest,
                 self.chat_name(p), p.reason,
                 effort_text(p.source.effort), p.decision_model if p.reviewed else p.status, p.samples_text,
                 f"{p.bank_score['percent']:.1f}%" if p.reviewed else p.confidence_text,
                 p.verdict, p.lamp, p.source.thread, p.target, '抽检模型 · ' + (p.target or '—') + '\n' + p.explanation) for p in items]
        if self.last_rows == rows:
            return
        table = self.probe_records
        table.setVisible(bool(rows))
        table.clear()
        for stamp, at, pinned, name, reason, effort, status, used, confidence, verdict, signal, thread, target, detail in rows:
            item = QTreeWidgetItem([stamp, name, *map(self.ui, (reason, effort, status, used, confidence, verdict)), target or '—'])
            item.setToolTip(8, target or '—')
            if reason == 'ModelBank 原题':
                item.setText(2, 'ModelBank')
            if reason == REVIEW:
                item.setText(2, self.ui('复核'))
                item.setToolTip(2, self.ui(REVIEW))
            item.setData(0, Qt.UserRole, at)
            item.setForeground(7, QColor(self.host._lamp_color(signal, self.palette_data)))
            if pinned:
                font = table.font()
                font.setBold(True)
                item.setFont(0, font)
                item.setForeground(0, QColor(self.palette_data['accent']))
            item.setToolTip(0, self.ui(time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(at)) if at else '等待完成'))
            item.setToolTip(1, name + '\n' + thread)
            item.setToolTip(3, self.ui('请求推理档位 · ' + effort))
            for column in (4, 5, 6, 7):
                item.setToolTip(column, self.ui(status + ('\n' + detail if detail else '')))
            table.addTopLevelItem(item)
        table.scrollToTop()
        self.last_rows = rows

    def bank_page(self):
        box, line = page()
        line.setSpacing(7)
        self.bank_text = self.bank_set = ''
        self.bank_source = self.bank_key = None
        self.bank_import_failed = False
        self.bank_local = self.bank_one_click = False
        self.bank_open = button('打开 ModelBank ↗', self.open_bank, 'link')
        self.bank_open.setToolTip('可选的手动检测入口。一键抽测无需打开官网。')
        self.bank_count = label('暂无记录', 'sub')
        self.bank_count.hide()
        line.addLayout(horizontal(label('ModelBank 抽检记录', 'section'), None, self.bank_count))
        self.bank_empty = label('暂无抽检记录', 'sub')
        self.bank_empty.setAlignment(Qt.AlignCenter)
        self.bank_empty.setMinimumHeight(30)
        line.addWidget(self.bank_empty)
        self.bank_history = QTreeWidget()
        self.bank_history.setRootIsDecorated(False)
        self.bank_history.setToolTip('选择一条记录查看原始数字及两边的结果。')
        self.bank_history.setHeaderLabels(['完成时间', '档位', 'ModelBank 首选', '置信度', 'Dubias 首选 / 状态', '置信度',
                                          '触发对话', '请求模型'])
        self.bank_history.header().moveSection(6, 1)
        self.bank_history.header().moveSection(7, 3)
        self.bank_history.header().setStretchLastSection(True)
        self.bank_history.setHorizontalScrollMode(QTreeWidget.ScrollPerPixel)
        self.bank_history.setColumnWidth(6, 145)
        for col, width in ((0,82),(1,63),(2,122),(3,58),(4,128),(5,58),(7,115)):
            self.bank_history.setColumnWidth(col, width)
        self.bank_history.itemClicked.connect(self.bank_selection)
        line.addWidget(self.bank_history)
        self.bank_paste = button('粘贴题组', lambda: self.load_bank_task(QApplication.clipboard().text()), 'link')
        self.bank_file = button('离线任务…', self.load_bank_file, 'link')
        self.bank_change = button('更换题组', self.reset_bank)
        self.bank_heading = label('', 'section')
        self.bank_help = HelpDot('需安装 Edge 或 Chrome。取题失败时不会发起模型请求。\n'
                                 '自动取题并回填 3 组数字，失败组原题重试一次。最多 6 次，消耗额度或 API 费用。', 'ModelBank')
        line.addLayout(horizontal(self.bank_heading, self.bank_help, None,
                                  self.bank_change, self.bank_paste, self.bank_file))
        self.bank_guide = label('', 'note', True)
        line.addWidget(self.bank_guide)
        self.bank_questions = QPlainTextEdit()
        self.bank_questions.setReadOnly(True)
        self.bank_questions.setFixedHeight(175)
        self.bank_questions.setAccessibleName('ModelBank 官网原题')
        line.addWidget(self.bank_questions)
        self.bank_confirm = QPushButton('已核对三道原题 · 继续')
        self.bank_confirm.setObjectName('primary')
        self.bank_confirm.setAutoDefault(False)
        self.bank_confirm.setCheckable(True)
        self.bank_confirm.setCursor(Qt.PointingHandCursor)
        self.bank_confirm.toggled.connect(self.refresh_effort)
        self.bank_run = button('', lambda: self.run_probe(False, bank=True), 'primary')
        self.bank_stop = button('停止', self.cancel)
        self.bank_copy = button('复制三组回复 JSON · 回官网查看结果', self.copy_bank_reply, 'primary')
        line.addLayout(horizontal(self.bank_confirm, self.bank_run, self.bank_stop, self.bank_copy, None))
        self.bank_status = label('', 'note', True)
        self.bank_status.setProperty('collapseEmpty', True)
        self.bank_status.hide()
        line.addWidget(self.bank_status)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setObjectName('rule')
        line.addWidget(divider)
        self.bank_info = label('手动样本', 'section')
        self.bank_raw = button('看原始数字', self.toggle_bank_raw)
        self.bank_raw.setCheckable(True)
        self.bank_raw.hide()
        self.bank_clear = button('清空输入', self.clear_bank_inputs)
        self.bank_rules = HelpDot('双库冲突、目标收录不明时保留存疑。只有首测和复核都支持不一致时才亮大红灯。', '手动样本')
        line.addLayout(horizontal(self.bank_info, self.bank_rules, None, self.bank_raw, self.bank_clear))
        self.bank_origin = label('', 'field', True)
        self.bank_origin.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.bank_origin.hide()
        line.addWidget(self.bank_origin)
        self.bank_compare = ScoreComparison(self.ui)
        line.addWidget(self.bank_compare)
        self.bank_inputs, self.bank_copies, self.bank_labels = self.sample_fields(line, bank=True)
        self.bank_score = button('本地计分', self.score_bank)
        self.bank_hint = label('Dubias 计分 · 不发请求', 'sub')
        line.addLayout(horizontal(self.bank_score, None, self.bank_hint))
        self.bank_summary = label('', 'field', True)
        line.addWidget(self.bank_summary)
        line.addStretch()
        return box

    def bank_controls(self, effort):
        # 每一步只展示当前可执行的主操作。题组确认与付费抽测保持分离。
        loaded = bool(self.bank_text)
        checked = self.bank_confirm.isChecked()
        saved = bool(self.bank_source and self.bank_source.bank_reply)
        self.bank_raw.setVisible(bool(saved and self.bank_source.filtered_reply and not self.task))
        ready = bool(self.bank_payload())
        filled = any(e.toPlainText().strip() for e in self.bank_inputs)
        busy = bool(self.task)
        collecting = bool(self.pending_probe and self.pending_probe.reason == 'ModelBank 原题')
        review = loaded and not checked and not collecting
        self.bank_questions.setVisible(review)
        self.bank_confirm.setVisible(review)
        self.bank_confirm.setEnabled(review and not busy)
        quick = not self.bank_import_failed and not loaded and (not filled or self.bank_source is not None)
        self.bank_run.setVisible(quick or (loaded and (checked or collecting) and not filled))
        self.bank_run.setEnabled(bool((quick or (loaded and checked and not filled)) and effort and not busy
                                      and not self.host.auto_probe.running and not self.host._demo_mode))
        self.bank_paste.setVisible(not loaded and not collecting and not saved)
        self.bank_file.setVisible(not loaded and not collecting and not saved)
        self.bank_change.setVisible(loaded or ready or self.bank_import_failed)
        self.ui.set(self.bank_change, '手动复测' if saved else '返回一键抽测')
        manual_return = ready and not (self.bank_source and self.bank_source.bank_score)
        self.bank_copy.setVisible(manual_return and not collecting)
        self.bank_copy.setEnabled(manual_return and not busy)
        self.bank_stop.setVisible((collecting or self.bank_local) and busy)
        self.bank_history.setEnabled(not busy)
        self.bank_change.setEnabled(not busy)
        self.bank_clear.setEnabled(not busy)
        samples_visible = not (review or collecting)
        self.bank_clear.setVisible(samples_visible and not saved)
        for field in (self.bank_info, self.bank_rules, self.bank_score, self.bank_hint, *self.bank_inputs,
                      *self.bank_copies, *self.bank_labels):
            field.setVisible(samples_visible)
        self.bank_score.setEnabled(not busy and filled)
        for edit in self.bank_inputs:
            edit.setReadOnly(busy or saved)
        if self.bank_import_failed:
            guide = '未载入有效题组。请重新导入，或点击「返回一键抽测」。'
        elif manual_return and not collecting:
            guide = '回到取题时的原网页，点「交给 Agent → 导入回复」，粘贴后点「检查并填入 → 查看检测结果」。'
        elif collecting:
            guide = '自动取题 → 并发抽测 → 双库计分，无需打开浏览器。' if self.bank_one_click else '正在并发采集三组回复，请保留取题网页。'
        elif review:
            guide = '核对下方三题均来自 ModelBank，且只要求输出数字。确认后才会显示抽测按钮。'
        elif checked and filled:
            guide = '请按原题顺序填完三组纯数字回复，或清空输入后使用并发抽测。'
        else:
            guide = '' if (quick or checked) else '手动样本仅在本机计分。清空后可开始新一轮自动取题。'
        self.bank_guide.setVisible(bool(guide))
        self.ui.set(self.bank_guide, guide)

    def open_dubias(self):
        self.keep_visible = True
        if not QDesktopServices.openUrl(QUrl(DUBIAS_URL)):
            self.ui.set(self.result_title, '打开官网失败')
            self.ui.set(self.result_msg, '请在浏览器访问 ' + DUBIAS_URL)

    def open_bank(self):
        if not QDesktopServices.openUrl(QUrl(MODEL_BANK_URL)):
            self.ui.set(self.bank_status, '无法打开浏览器，请访问 https://modelbank.ai/zh/verify')

    def load_bank_file(self):
        name, _ = QFileDialog.getOpenFileName(self, self.ui('选择 ModelBank 离线任务'), '', self.ui('离线任务 (*.txt)'))
        if name:
            try:
                with Path(name).open(encoding='utf-8-sig') as f:
                    self.load_bank_task(f.read(20001))
            except (OSError, UnicodeError):
                self.load_bank_task('')
                self.ui.set(self.bank_status, '无法读取文件，请选择官网的 UTF-8 离线任务。')

    def reset_bank(self):
        if self.task:
            return
        self.bank_import_failed = False
        self.bank_text = self.bank_set = ''
        self.bank_questions.clear()
        self.bank_confirm.setChecked(False)
        self.clear_bank_inputs()
        self.ui.set(self.bank_status, '点击并发抽测即可自动取题。粘贴题组仅用于手动复测。')

    def show_task_prompts(self, questions):
        self.bank_questions.setPlainText('\n\n'.join(
            self.ui(f"第 {i} 题 · {q['expected_count']} 个数字") + '\n' + q['prompt']
            for i, q in enumerate(questions, 1)))

    def load_bank_task(self, text):
        if self.task:
            return
        try:
            ident, questions = modelbank_task(text)
        except ValueError as exc:
            self.bank_import_failed = True
            self.bank_text = self.bank_set = ''
            self.bank_questions.clear()
            self.bank_confirm.setChecked(False)
            self.ui.set(self.bank_status, str(exc))
        else:
            self.reset_bank()
            self.bank_text, self.bank_set = text, ident
            self.show_task_prompts(questions)
            self.ui.set(self.bank_info, '本次回复 · 抽测后自动填入，也可按原题顺序粘贴')
            self.ui.set(self.bank_status, '题组 ' + ident + ' · 仅载入，不自动发送')
        self.refresh_effort()

    def refresh_bank_history(self, select=None):
        rows = [p for p in self.host.auto_probe.history if p.reason in BANK_REASONS]
        key = tuple((p.finished_at, self.chat_name(p)) for p in rows)
        if key == self.bank_key and select is None:
            return
        first = self.bank_key is None
        self.bank_key = key
        self.bank_history.clear()
        self.bank_empty.setVisible(not rows)
        self.bank_count.setVisible(bool(rows))
        self.bank_history.setVisible(bool(rows))
        self.ui.set(self.bank_count, f'{len(rows)} 条 · 点击回看' if rows else '暂无记录')
        for p in rows:
            scored = p.bank_score and 'model' in p.bank_score
            winner = p.bank_score['model'] if scored else ('未出分' if p.bank_score else '手动回填')
            confidence = f"{p.bank_score['percent']:.1f}%" if scored else '—'
            item = QTreeWidgetItem([probe_time(p.finished_at), effort_text(p.source.effort), self.ui(winner),
                                    confidence, self.ui(p.status), p.confidence_text, self.chat_name(p), p.target or '—'])
            item.setToolTip(6, self.chat_name(p) + '\n' + p.source.thread)
            item.setToolTip(7, p.target or '—')
            item.setData(0, Qt.UserRole, p.finished_at)
            item.setToolTip(2, self.ui('抽检模型 · ' + p.target + '\n' + winner + '  ' + confidence))
            item.setToolTip(4, self.ui(p.explanation))
            self.bank_history.addTopLevelItem(item)
        if rows:
            # 横向滚动条也占用视口，按当前字体和系统缩放保证前三行完整可读。
            table = self.bank_history
            chrome = table.header().sizeHint().height() + table.horizontalScrollBar().sizeHint().height()
            table.setFixedHeight(chrome + 2*table.frameWidth() + max(25, table.sizeHintForRow(0))*min(3, len(rows)))
        if select is None and first and not self.bank_text:
            select = next((p for p in rows if p.source.thread == self.host.thread), None)
        if select is not None:
            self.show_bank_record(select)
        elif self.bank_source and self.bank_source not in rows:
            self.clear_bank_inputs()

    def bank_selection(self, item, column):
        if self.task:
            return
        stamp = item.data(0, Qt.UserRole)
        p = next((p for p in self.host.auto_probe.history if p.finished_at == stamp), None)
        if p:
            self.show_bank_record(p)
            self.refresh_effort()

    def show_bank_record(self, p):
        self.bank_import_failed = False
        self.bank_text = self.bank_set = ''
        self.bank_confirm.setChecked(False)
        self.bank_questions.clear()
        self.bank_source = p
        self.bank_raw.setChecked(False)
        self.ui.set(self.bank_raw, '看原始数字')
        self.show_origin(self.bank_origin, p)
        self.bank_compare.render(p, self.replays.get(p.finished_at))
        reply = p.bank_reply
        for i, edit in enumerate(self.bank_inputs):
            value = reply['answers'][i] if reply else (p.samples[i]['text'] if p.samples else '')
            edit.blockSignals(True)
            edit.setPlainText(value)
            edit.blockSignals(False)
        self.update_counts(self.bank_inputs, self.bank_copies, self.bank_labels)
        kind = '已过滤的回填数字' if p.filtered_reply else '原始回复' if reply else '本批样本'
        self.ui.set(self.bank_info, kind + ' · ' + probe_time(p.finished_at))
        self.ui.set(self.bank_status, '对应题组 ' + reply['set'] if reply else f'{p.status} · 本批无法整组回填，请检查下方状态。')
        self.ui.set(self.bank_copy, '复制三组回复 JSON · 回官网查看结果')
        self.ui.set(self.bank_summary, f'Dubias 本地 · {p.status} · {p.confidence_text}' if p.winner else p.detail)
        if p.bank_score:
            score = p.bank_score
            if 'model' in score:
                note = ' · 置信度不足' if score['uncertain'] else ''
                verdict = p.decision_block or p.verdict
                self.ui.set(self.bank_status, f"{verdict}  ·  ModelBank  ·  {score['model']}   {score['percent']:.1f}%{note}")
            else:
                self.ui.set(self.bank_status, BANK_ERRORS[score['error']] if reply else f'{p.status} · {p.detail}')
            self.ui.set(self.bank_summary, f'Dubias  ·  {p.status}   {p.confidence_text}' if p.winner else 'Dubias · ' + p.status)
        if p.reason == REVIEW:
            self.ui.set(self.bank_summary, p.explanation)
            if not p.reviewed:
                self.ui.set(self.bank_status, '复核未完成，保留原抽检结果。' + ('\n' + p.detail if p.detail else ''))
        elif p.decision_block or p.filtered_reply:
            self.ui.set(self.bank_summary, p.explanation)
        self.bank_controls(None)

    def toggle_bank_raw(self, checked):
        p = self.bank_source
        if not p or not p.filtered_reply:
            return
        for edit, slot, reply in zip(self.bank_inputs, p.samples, p.bank_reply['answers']):
            edit.blockSignals(True)
            edit.setPlainText((slot['raw'] or reply) if checked else reply)
            edit.blockSignals(False)
        self.ui.set(self.bank_raw, '看回填数字' if checked else '看原始数字')
        self.ui.set(self.bank_info, ('原始数字' if checked else '已过滤的回填数字') + ' · ' + probe_time(p.finished_at))
        self.update_counts(self.bank_inputs, self.bank_copies, self.bank_labels)

    def clear_bank_inputs(self):
        self.bank_source = None
        self.bank_origin.hide()
        self.bank_compare.hide()
        self.bank_history.clearSelection()
        for edit in self.bank_inputs:
            edit.blockSignals(True)
            edit.clear()
            edit.blockSignals(False)
        self.ui.set(self.bank_info, '本次回复 · 也可按原题顺序粘贴' if self.bank_text else '手动样本')
        self.ui.set(self.bank_summary, '')
        self.ui.set(self.bank_status, '已载入题组 ' + self.bank_set if self.bank_set else '')
        self.update_bank_samples()

    def update_bank_samples(self):
        self.ui.set(self.bank_summary, '')
        if self.bank_source and not self.bank_source.bank_reply:
            self.bank_source = None
            self.bank_origin.hide()
            self.bank_compare.hide()
            self.ui.set(self.bank_info, '手动样本')
            self.ui.set(self.bank_status, '自填样本只用于本地复测。')
        self.update_counts(self.bank_inputs, self.bank_copies, self.bank_labels)
        self.ui.set(self.bank_copy, '复制三组回复 JSON · 回官网查看结果')
        self.refresh_effort()

    def bank_payload(self):
        if self.bank_source and self.bank_source.bank_reply:
            return self.bank_source.bank_reply
        if self.bank_set and self.bank_confirm.isChecked():
            reply = dict(set=self.bank_set, answers=[e.toPlainText() for e in self.bank_inputs])
            if valid_bank_reply(reply):
                return reply
        return None

    def copy_bank_reply(self):
        reply = self.bank_payload()
        auto = self.host.auto_probe
        if self.bank_source and (not auto.login or auto.login != auth_signature(auto.home)):
            self.ui.set(self.bank_status, '登录发生变化，请重新打开面板。')
            return
        if reply and valid_bank_reply(reply):
            QApplication.clipboard().setText(json.dumps(reply, ensure_ascii=False))
            self.ui.set(self.bank_copy, '已复制 · 请在原网页点「导入回复」')

    def score_bank(self):
        if self.task:
            return
        try:
            slots = self.bank_source.samples if self.bank_source else None
            samples = ([dict(text=s['text'], expected_count=s['expected_count']) for s in slots]
                       if slots and any(s['text'] for s in slots)
                       else pasted_samples([e.toPlainText() for e in self.bank_inputs]))
            self.stop_replay()
            target = self.bank_source.target if self.bank_source else self.host.auto_probe.target(visible_watch(self.host))
            self.task = Detection(samples, target=target)
        except (ValueError, OSError) as exc:
            self.ui.set(self.bank_summary, str(exc))
            return
        self.bank_local = True
        self.busy(True)
        self.ui.set(self.bank_summary, '正在用 Dubias 本地计分…')

    def sample_fields(self, line, bank=False):
        inputs = []
        copies, labels = [], []
        row = QHBoxLayout()
        for i in range(PROBE_COUNT):
            column = QVBoxLayout()
            column.setSpacing(4)
            caption = label(f'样本 {i+1}', 'sub')
            copy = button('复制', lambda checked=False, n=i: self.copy_slot(n, bank), 'link')
            copy.setAccessibleName(f'复制第 {i+1} 组数字')
            copy.setEnabled(False)
            copies.append(copy)
            labels.append(caption)
            column.addLayout(horizontal(caption, None, copy))
            edit = QPlainTextEdit()
            edit.setAccessibleName(('ModelBank ' if bank else '') + f'数字样本 {i+1}')
            edit.setPlaceholderText(f'粘贴第 {i+1} 组数字' if bank else '粘贴数字')
            edit.textChanged.connect(self.update_bank_samples if bank else self.sample_edited)
            edit.setFixedHeight(78)
            edit.setTabChangesFocus(True)
            edit.setToolTip('复制整组数字，保留原顺序。编辑或粘贴仅用于本地计分，不修改已保存的样本。')
            inputs.append(edit)
            column.addWidget(edit)
            row.addLayout(column, 1)
        line.addLayout(row)
        return inputs, copies, labels

    def probe_page(self):
        box, line = page()
        line.setSpacing(6)
        self.probe_status = label('', 'sub')
        self.dubias_open = button('打开 Dubias ↗', self.open_dubias, 'link')
        self.grade_hint = HelpDot(GRADE_RULE + '\n抽检结果仅适用于独立样本。关闭面板后抽检继续，退出浮窗后停止。', '全部抽检记录')
        line.addLayout(horizontal(label('全部抽检记录', 'section'), self.grade_hint,
                                  None, self.probe_status))
        self.probe_empty = label('暂无抽检记录', 'sub')
        self.probe_empty.setAlignment(Qt.AlignCenter)
        self.probe_empty.setMinimumHeight(30)
        line.addWidget(self.probe_empty)
        self.probe_records = self.record_table()
        # 有余量时多展示几条历史，矮窗口仍优先为抽测与样本留出空间。
        self.probe_records.setMinimumHeight(116)
        self.probe_records.setMaximumHeight(144)
        line.addWidget(self.probe_records, 1)
        self.probe_heading = label('', 'section')
        self.probe_guide = label('', 'note', True)
        self.probe_help = HelpDot('', '独立抽测')
        line.addLayout(horizontal(self.probe_heading, self.probe_help, self.probe_guide, None))
        self.run_btn = button(f'并发抽测 {PROBE_COUNT} 组 · 使用额度', lambda: self.run_probe(False), 'primary')
        self.run_btn.setMinimumWidth(220)
        self.stop_btn = button('停止', self.cancel)
        self.stop_btn.hide()
        # 主操作按内容宽度靠左，不再铺满整行。
        self.review_cost = label('复核可能额外消耗额度或 API 费用', 'sub', True)
        commands = horizontal(self.run_btn, self.stop_btn, self.review_cost)
        commands.setStretch(2, 1)
        line.addLayout(commands)
        self.route_hint = label('', 'note', True)
        self.route_hint.hide()
        line.addWidget(self.route_hint)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setObjectName('rule')
        line.addWidget(divider)
        self.sample_source = self.sample_thread = None
        self.follow_samples = True
        self.sample_title = label('最近一次抽检', 'section')
        self.latest_btn = button('最近一次', lambda: self.sync_samples(force=True))
        self.raw_btn = button('看原始数字', lambda: self.show_samples(
            self.sample_source, follow=self.follow_samples, raw=not self.raw_view))
        self.raw_btn.hide()
        self.raw_btn.setToolTip('原始数字仅供核对。复测仍使用去除越界值并按题目长度截取后的计分数字。')
        line.addLayout(horizontal(self.sample_title, None, self.raw_btn, self.latest_btn))
        self.sample_origin = label('', 'field', True)
        self.sample_origin.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sample_origin.hide()
        line.addWidget(self.sample_origin)
        self.dubias_compare = ScoreComparison(self.ui)
        line.addWidget(self.dubias_compare)
        self.inputs, self.copy_buttons, self.sample_labels = self.sample_fields(line)
        self.score_btn = button('本地计分', lambda: self.run_probe(True))
        self.clear_btn = button('清空输入', self.clear_samples)
        line.addLayout(horizontal(self.score_btn, self.clear_btn, None, label('仅本机计分 · 不发请求', 'sub')))
        self.result_title = label('', 'section')
        self.result_msg = label('', 'note', True)
        self.result_help = HelpDot('置信度只在库内候选之间分配，无法据此核实推理档位、预算或模型权重。', '手动结果')
        line.addLayout(horizontal(self.result_title, self.result_help, None))
        self.result_help.hide()
        line.addWidget(self.result_msg)
        for field in (self.result_msg, self.result_title):
            field.setProperty('collapseEmpty', True)
            field.hide()
        self.bars = []
        for _ in range(3):
            model = label('', 'field')
            model.setMinimumWidth(195)
            progress = QProgressBar()
            progress.setRange(0, 1000)
            progress.setFixedHeight(7)
            progress.setTextVisible(False)
            value = label('', 'field')
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setMinimumWidth(60)
            line.addLayout(horizontal(model, progress, value))
            self.bars.append((model, progress, value))
        self.empty_bars()
        line.addStretch()
        return box

    def apply_theme(self):
        t = self.host._active_theme()
        key = (t['surface'], t['fg'], t['accent'])
        if key == self.skin:
            return
        self.skin = key
        self.palette_data = t
        self.last_rows = None
        self.rendered = None
        surface, tile, fg, muted = (t[k] for k in ('surface', 'tile', 'fg', 'muted'))
        accent, edge = t['accent'], t['dim']
        outline = dialog_edge(t, f'border:1px solid {edge};border-radius:15px;', frameless=True)
        self.setStyleSheet(f"""
            QWidget {{font-family: "Microsoft YaHei UI"; font-size: 12px; color:{fg};}}
            QWidget#shell {{background:{surface}; {outline}}}
            QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget, QLabel {{background: transparent;}}
            QScrollArea > QWidget {{background:{surface};}}
            QLabel#title {{font-size:17px; font-weight:600;}}
            QLabel#section {{font-size:13px; font-weight:600;}}
            QLabel#signal {{font-size:16px; font-weight:600;}}
            QLabel#sub {{color:{muted}; font-size:11px;}}
            QLabel#note {{color:{muted}; font-size:12px;}}
            QLabel#field {{font-weight:500;}}
            QLabel#metric {{color:{accent};font-size:13px;font-weight:600;}}
            QFrame#card {{background:{tile}; border-radius:9px;}}
            QFrame#rule {{background:{edge};}}
            QTreeWidget,QLineEdit,QPlainTextEdit,QComboBox,QPushButton,QSpinBox {{
                background:{tile}; color:{fg}; border:1px solid {edge}; border-radius:7px; padding:6px 9px;}}
            QPlainTextEdit {{padding:5px; font-family:"Consolas","Microsoft YaHei UI";}}
            QComboBox QAbstractItemView {{color:{fg}; background:{tile}; selection-background-color:{edge};}}
            QTreeWidget {{background:{surface}; padding:0; border-radius:6px; outline:0;}}
            QTreeWidget::item {{height:25px; padding:0 3px; border-bottom:1px solid {edge};}}
            QTreeWidget::item:selected {{background:{tile}; color:{accent};}}
            QHeaderView::section {{background:{tile}; color:{muted}; font-size:11px; border:none; padding:5px 6px;}}
            QHeaderView {{background:{tile};}}
            QPushButton#close {{background:transparent; color:{muted}; font-size:20px; padding:0; border:0;}}
            QPushButton#close:hover {{background:{tile}; color:{fg};}}
            QComboBox:hover, QPlainTextEdit:focus {{border-color:{accent}}}
            QScrollBar:vertical {{border:none; width:7px; background:transparent;}}
            QScrollBar::handle:vertical {{background:{muted}; border-radius:3px; min-height:20px;}}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0;}}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{background:transparent;}}
            QProgressBar {{background:{edge}; border:none; border-radius:3px;}}
            QProgressBar::chunk {{background:{accent}; border-radius:3px;}}
        """ + control_styles(t))
        apply_skin_controls(self,t)
