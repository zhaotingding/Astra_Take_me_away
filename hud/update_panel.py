"""Modeless desktop settings and background update checks."""
from http.client import HTTPException
import subprocess
import time
from threading import Thread
from urllib.error import HTTPError

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QVBoxLayout)
from native_window import sync_dark_frame
import release
from skin_art import dialog_edge
from qt_controls import apply_skin_controls, ChoiceBox, HelpDot, control_styles
from hud_model import HUD_NAME
from dubias_local import codex_proxy_hint
from runtime import CAPTURE_FAILURES
from skins import SKINS, SKIN_GROUPS
from ui_language import LANGUAGES
import updates


CHECK_SECONDS = 10 * 60
RETRY_SECONDS = 2 * 60
REQUIRE_FULL = 31  # setup.nsi：增量不适用，尚未切换旧程序
INSTALL_ERRORS = {
    2: '另一个安装程序正在运行，请等它结束再试。',
    3: '无法验证旧安装并恢复登记。请检查原目录和文件清单。',
    4: '安装登记与原程序不符。请用完整包检查原安装目录。',
    5: '安装目录受保护或含有其他文件。请选择原安装目录或空目录。',
    8: '安装或回滚未完成。请关闭占用文件的程序，再运行安装包。',
    10: '安装路径无效，请检查路径。',
    11: '无法访问安装目录，请检查权限。',
    20: '旧版未退出。请先结束抽检或计分，再重试。',
    21: '无法备份旧版。请关闭占用程序目录的应用。',
    22: '无法切换程序文件。请解除文件占用后重试。',
    23: '无法完成安装登记或重启。请检查快捷方式及目录权限。',
    24: '安装文件校验失败，请重新下载完整包。',
    25: '安装盘可用空间不足，请清理后重试。',
    26: '暂存或备份目录无法使用。请确认没有其他安装任务。',
    REQUIRE_FULL: '增量包与本机版本不匹配或旧文件缺失。请核对版本或修复原安装。',
}
PROXY_MODES = {'codex': '跟随 Codex 设置', 'system': 'Windows 系统代理', 'custom': '自定义 HTTP 代理'}


def download_label(item):
    asset = item.get('delta', item)
    kind = '增量更新' if 'delta' in item else '完整更新'
    return f"{kind} {asset['size']/1_000_000:.2f} MB"


def busy(hud):
    return bool(hud.auto_probe.running or hud.auto_probe.queue or
                (hud._watch_dialog and hud._watch_dialog.task))


class Settings(QDialog):
    result = Signal(object, str)
    progress = Signal(int)

    def __init__(self, hud, *, defer_controls=False):
        super().__init__(hud, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.hud = hud
        self.ui = hud.ui
        self.working = False
        self.checking = False
        self.checking_beta = hud.beta_updates
        self.full_fallback = None
        self.next_check = 0
        self.setWindowTitle(HUD_NAME + ' · 设置与更新')
        self.setMinimumWidth(390)
        body = QVBoxLayout(self)
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(13)
        # 产品名用正文色，版本号作为次要信息靠右。
        title_row = QHBoxLayout()
        title = QLabel(HUD_NAME)
        title.setObjectName('name')
        version = QLabel(f'v{release.VERSION}')
        version.setObjectName('hint')
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(version)
        self.refresh = QPushButton('检查更新')
        self.refresh.clicked.connect(self.check)
        title_row.addWidget(self.refresh)
        body.addLayout(title_row)
        channel = '稳定版和内测版' if hud.beta_updates else '稳定版'
        self.status = QLabel(f'启动时及每 {CHECK_SECONDS//60} 分钟检查一次{channel}' if getattr(hud, 'resident', False)
                             else '开发预览 · 自动安装仅适用于 Windows 安装版')
        self._initial_status = self.status.text()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        body.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(6)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.progress.connect(self.bar.setValue)
        body.addWidget(self.bar)
        actions = QHBoxLayout()
        actions.addStretch()
        self.install = QPushButton('更新并重启')
        self.install.setObjectName('install')
        self.install.clicked.connect(self.upgrade)
        self.install.hide()
        actions.addWidget(self.install)
        body.addLayout(actions)
        # 后台仍按原节拍检查并记录更新。首次打开时再创建下面的设置项和原生窗口。
        self._controls_ready = False
        if not defer_controls:
            self._ensure_controls()
        self.result.connect(self.finish)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_if_due)
        if getattr(hud, 'resident', False):
            # 墙钟时间包含系统休眠，唤醒后无需再等一个完整检查周期。
            self.timer.start(30_000)
            QTimer.singleShot(1800, self, self.check_if_due)

    def _ensure_controls(self):
        if self._controls_ready:
            return
        hud, body = self.hud, self.layout()
        # 与直接打开一致，先按启动提示完成标签换行测量，再显示最新的后台检查结果。
        current = self.status.property('uiText')
        install_visible = not self.install.isHidden()
        if install_visible:
            self.install.hide()
        if current is not None:
            self.ui.set(self.status, self._initial_status)
        row = QHBoxLayout()
        row.addWidget(QLabel('浮窗主题'))
        row.addStretch()
        self.theme = ChoiceBox()
        self.theme.setMinimumWidth(196)
        self.group_rows = {}
        for title, keys in SKIN_GROUPS:
            index = self.theme.count()
            self.group_rows[index] = title
            self.theme.addItem(self.ui(title))
            header = self.theme.model().item(index)
            header.setFlags(Qt.NoItemFlags)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            for key in keys:
                self.theme.addItem(self.ui(SKINS[key]), key)
        self.theme.setMaxVisibleItems(self.theme.count())
        self.theme.activated.connect(lambda index: hud.set_skin(self.theme.itemData(index)))
        row.addWidget(self.theme)
        body.addLayout(row)
        language_row = QHBoxLayout()
        language_row.addWidget(QLabel('Language / 语言'))
        language_row.addStretch()
        self.language_box = ChoiceBox()
        self.language_box.setMinimumWidth(156)
        self.language_box.setAccessibleName('Language / 语言')
        for code, name in LANGUAGES.items():
            self.language_box.addItem(name, code)
        self.language_box.activated.connect(lambda index: hud.set_language(self.language_box.itemData(index)))
        language_row.addWidget(self.language_box)
        body.addLayout(language_row)
        proxy_row = QHBoxLayout()
        proxy_row.addWidget(QLabel('抽检代理'))
        proxy_row.addStretch()
        self.proxy = QPushButton()
        self.proxy.setMinimumWidth(196)
        self.proxy.clicked.connect(self.choose_proxy)
        self.proxy.setEnabled(not hud._demo_mode)
        proxy_row.addWidget(self.proxy)
        body.addLayout(proxy_row)
        beta_row = QHBoxLayout()
        beta_row.addWidget(QLabel('内测计划'))
        beta_row.addStretch()
        self.beta = QPushButton()
        self.beta.setEnabled(not self.working or self.checking)
        self.beta.clicked.connect(self.confirm_beta)
        beta_row.addWidget(self.beta)
        body.addLayout(beta_row)
        def divider():
            rule = QFrame()
            rule.setObjectName('rule')
            rule.setFixedHeight(1)
            body.addWidget(rule)

        divider()
        capture_row = QHBoxLayout()
        self.capture_title = QLabel()
        self.capture_title.setObjectName('capture')
        self.capture_title.setTextFormat(Qt.PlainText)
        self.retry = QPushButton('重试采集')
        self.retry.clicked.connect(self.retry_capture)
        self.capture_dot = QLabel('●')
        self.capture_tip = HelpDot('', '说明')
        capture_row.addWidget(self.capture_dot)
        capture_row.addWidget(self.capture_title)
        capture_row.addWidget(self.capture_tip)
        capture_row.addStretch()
        capture_row.addWidget(self.retry)
        body.addLayout(capture_row)
        self.capture_help = QLabel()
        self.capture_help.setWordWrap(True)
        self.capture_help.setTextFormat(Qt.PlainText)
        self.capture_help.setMaximumWidth(372)
        body.addWidget(self.capture_help)
        divider()
        channel = QLabel('隔离测试频道' if release.TEST else f'GitHub  ·  {release.REPOSITORY}')
        channel.setObjectName('hint')

        footer = QHBoxLayout()
        footer.addWidget(channel)
        footer.addStretch()
        self.about = QPushButton('关于本插件 ↗')
        self.about.setObjectName('link')
        self.about.clicked.connect(lambda: self.hud._open_homepage())
        footer.addWidget(self.about)
        body.addLayout(footer)
        self._controls_ready = True
        self.apply_theme()
        self.ui.apply(self)
        self.sync_language()
        self.refresh_capture()
        if current is not None:
            self.ui.set(self.status, current)
        if install_visible:
            self.install.show()
        if current is not None and not self.working:
            self.adjustSize()

    def sync_proxy(self):
        if not self._controls_ready:
            return
        mode = self.hud.auto_probe.proxy
        self.ui.set(self.proxy, PROXY_MODES.get(mode, PROXY_MODES['custom']))

    def choose_proxy(self):
        self._ensure_controls()
        auto = self.hud.auto_probe
        login = auto.login
        dialog = QDialog(self, Qt.Dialog | Qt.WindowStaysOnTopHint)
        dialog.setWindowTitle(self.ui('抽检代理'))
        body = QVBoxLayout(dialog)
        body.setContentsMargins(20, 18, 20, 18)
        body.setSpacing(12)
        title = QLabel(self.ui('抽检代理'))
        title.setObjectName('name')
        body.addWidget(title)
        choice = ChoiceBox()
        for mode, label in PROXY_MODES.items():
            choice.addItem(self.ui(label), mode)
        custom = auto.proxy not in PROXY_MODES
        choice.setCurrentIndex(choice.findData('custom' if custom else auto.proxy))
        body.addWidget(choice)
        address = QLineEdit(auto.proxy if custom else '')
        address.setPlaceholderText('http://127.0.0.1:7897')
        address.setAccessibleName(self.ui('HTTP 代理地址'))
        body.addWidget(address)
        hint = QLabel()
        hint.setWordWrap(True)
        hint.setFixedWidth(336)
        body.addWidget(hint)
        scope = QLabel(self.ui('按当前账号保存，从下一批抽检或守护请求生效。不修改系统或 Codex 设置。'))
        scope.setObjectName('hint')
        scope.setWordWrap(True)
        scope.setFixedWidth(336)
        body.addWidget(scope)
        error = QLabel()
        error.setWordWrap(True)
        error.setFixedWidth(336)
        error.setStyleSheet("color:" + self.hud._active_theme()['warn'])
        error.hide()
        body.addWidget(error)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(self.ui('取消'))
        save = QPushButton(self.ui('保存设置'))
        save.setObjectName('save')
        save.setDefault(True)
        row.addWidget(cancel)
        row.addWidget(save)
        body.addLayout(row)

        def refresh():
            mode = choice.currentData()
            address.setVisible(mode == 'custom')
            if mode == 'codex':
                message = codex_proxy_hint(auto.home)
            elif mode == 'system':
                message = '让 Codex CLI 使用 Windows 系统代理。请先开启系统代理，旧版 CLI 可改用自定义地址。'
            else:
                message = '填写可信的 HTTP 代理地址和端口。无需开启 TUN，不支持账号或密码。'
            hint.setText(self.ui(message))
            error.hide()
            dialog.adjustSize()

        def apply():
            mode = choice.currentData()
            value = address.text().strip() if mode == 'custom' else mode
            if login != auto.login:
                message = '登录状态已变化，请重新打开面板。'
            elif mode == 'custom' and not value.startswith('http://'):
                message = '请输入 HTTP 代理地址和端口，不含账号、密码或路径。'
            elif auto.set_options(auto.override, auto.review_enabled, proxy=value):
                dialog.accept()
                return
            else:
                message = auto.error
            error.setText(self.ui(message))
            error.show()
            dialog.adjustSize()

        choice.currentIndexChanged.connect(refresh)
        cancel.clicked.connect(dialog.reject)
        save.clicked.connect(apply)
        refresh()
        dialog.exec()
        dialog.deleteLater()
        self.sync_proxy()

    def confirm_beta(self):
        if self.working and not self.checking:
            return
        self._ensure_controls()
        joining = not self.hud.beta_updates
        dialog = QDialog(self if self.isVisible() else self.hud, Qt.Dialog | Qt.WindowStaysOnTopHint)
        dialog.setWindowTitle(self.ui('参加内测' if joining else '退出内测'))
        dialog.setStyleSheet(self.styleSheet())
        body = QVBoxLayout(dialog)
        body.setContentsMargins(22, 18, 22, 18)
        body.setSpacing(12)
        title = QLabel(self.ui('参加 Astra 内测？' if joining else '退出 Astra 内测？'))
        title.setObjectName('name')
        body.addWidget(title)
        text = ('内测版更新更频繁，可能有更多错误或不稳定的功能。加入后会收到内测更新提醒，是否安装由你决定。可随时退出。'
                if joining else '退出后只接收稳定版更新提醒。已安装的版本会保留，直到有更新的稳定版。')
        message = QLabel(self.ui(text))
        message.setWordWrap(True)
        message.setFixedWidth(324)
        body.addWidget(message)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton(self.ui('取消'))
        confirm = QPushButton(self.ui('确认加入' if joining else '确认退出'))
        cancel.setDefault(True)
        confirm.setAutoDefault(False)
        cancel.clicked.connect(dialog.reject)
        confirm.clicked.connect(dialog.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        body.addLayout(buttons)
        accepted = dialog.exec() == QDialog.Accepted
        dialog.deleteLater()
        if not accepted or self.hud.closed:
            return
        self.hud.beta_updates = joining
        if not self.hud.save_preferences():
            self.hud.beta_updates = not joining
            self.ui.set(self.status, '无法保存内测设置，请检查文件权限。')
            self.present()
            return
        self.sync_language()
        self.hud.update_available = None
        self.install.hide()
        self.hud.draw()
        if not self.working:
            self.check()

    def sync_language(self):
        if not self._controls_ready:
            return
        self.sync_proxy()
        self.ui.set(self.beta, '已加入内测' if self.hud.beta_updates else '参加内测')
        self.beta.setToolTip(self.ui('点击退出内测' if self.hud.beta_updates else '点击了解内测计划'))
        self.language_box.setCurrentIndex(self.language_box.findData(self.hud.language))
        for i in range(self.theme.count()):
            label = self.group_rows.get(i) or SKINS[self.theme.itemData(i)]
            self.theme.setItemText(i, self.ui(label))
        self.adjustSize()

    def apply_theme(self):
        if not self._controls_ready:
            return
        self.theme.setCurrentIndex(self.theme.findData(self.hud.skin))
        t = self.hud._active_theme()
        sync_dark_frame(int(self.winId()), bool(t.get('dark')))
        self._capture_theme = None
        self.setStyleSheet(f"""
            QDialog {{background:{t['surface']};{dialog_edge(t)}}}
            QLabel, QPushButton, QComboBox, QLineEdit, QAbstractItemView {{color:{t['fg']};font:13px 'Microsoft YaHei UI'}}
            QFrame#rule {{background:{t['dim']};}}
            QLabel#name {{font:600 15px 'Segoe UI'; color:{t['fg']}}}
            QLabel#hint {{color:{t['muted']};font-size:12px}}
            QLabel#capture {{font-weight:600}}
            QPushButton, QComboBox, QLineEdit, QAbstractItemView {{background:{t['tile']};border:1px solid {t['dim']};
                border-radius:6px;padding:7px 12px}}
            QPushButton:hover, QComboBox:hover {{border-color:{t['accent']}}}
            QPushButton:disabled {{color:{t['faint']}}}
            QProgressBar {{border:0;background:{t['dim']};border-radius:3px}}
            QProgressBar::chunk {{background:{t['accent']};border-radius:3px}}
        """ + control_styles(t))
        apply_skin_controls(self,t)

    def refresh_capture(self):
        if not self._controls_ready:
            return
        diag = self.hud.capture_diagnostic
        state = diag.get('state')
        failed = state in CAPTURE_FAILURES
        if failed:
            title, hint = CAPTURE_FAILURES[state]
            code = diag.get('winerror')
            label = 'Windows 错误 ' + str(code) if code is not None else ''
            if diag.get('exit_code') is not None:
                label = '退出码 ' + str(diag['exit_code'])
            detail = '实时浮窗暂时隐藏，正在自动重连。' + hint
            detail += '\n诊断码  ' + state + (' · ' + label if label else '')
        elif state == 'no_window':
            title, detail = '等待 Codex 桌面版', '请打开 Codex 桌面版并进入一条对话，浮窗会自动显示。'
        elif state == 'minimized':
            title, detail = 'Codex 已最小化', '还原 Codex 窗口即可恢复浮窗。'
        elif state == 'connected':
            title, detail = '已连接 Codex', '切回 Codex 对话即可查看浮窗。点击输入栏的速率条可展开面板。'
        else:
            title, detail = '正在检测 Codex 窗口…', '检测完成后将自动连接。'
        theme = self.hud._active_theme()
        tone = theme['warn'] if failed else theme['ok'] if state == 'connected' else theme['muted']
        if (self._capture_theme, self.ui(title), self.ui(detail)) == (
                tone, self.capture_title.text(), self.capture_help.text()):
            return
        self._capture_theme = tone
        self.capture_dot.setStyleSheet('color:' + tone)
        self.capture_help.setVisible(failed)
        self.capture_tip.setVisible(not failed)
        self.capture_tip.explain(self.ui, detail)
        self.ui.set(self.capture_title, title)
        self.capture_title.setStyleSheet("color:" + self.hud._active_theme()['warn'] if failed else '')
        self.ui.set(self.capture_help, detail)
        self.retry.setVisible(failed)
        if self.isVisible():
            self.adjustSize()

    def retry_capture(self):
        self.hud.retry_capture()
        self.retry.setEnabled(False)
        self.ui.set(self.retry, '重试中…')
        QTimer.singleShot(1200, self, self.retry_ready)

    def retry_ready(self):
        self.ui.set(self.retry, '重试采集')
        self.retry.setEnabled(True)
        self.refresh_capture()

    def present(self):
        self._ensure_controls()
        self.apply_theme()
        self.sync_proxy()
        self.refresh_capture()
        # 重新打开时恢复最小化的窗口，并跟随浮窗所在屏幕。
        self.showNormal()
        self.adjustSize()
        anchor = self.hud.frameGeometry().center()
        screen = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(anchor if area.contains(anchor) else area.center())
        self.move(max(area.left(), min(frame.left(), area.right()-frame.width()+1)),
                  max(area.top(), min(frame.top(), area.bottom()-frame.height()+1)))
        self.raise_()
        self.activateWindow()

    def check_if_due(self):
        if not self.hud.closed and not self.working and time.time() >= self.next_check:
            self.check()

    def check(self):
        self.run(None)

    def upgrade(self):
        if busy(self.hud):
            self.ui.set(self.status, '正在抽测或计分，请完成后再更新。')
        elif self.hud.update_available and getattr(self.hud, 'resident', False):
            self.run(self.hud.update_available)

    def run(self, item, *, fallback=False):
        if self.working:
            return
        self.working = True
        self.checking = item is None
        beta = self.hud.beta_updates
        self.checking_beta = beta
        if self._controls_ready:
            self.beta.setEnabled(self.checking)
        self.refresh.setEnabled(False)
        self.install.hide()
        self.bar.setValue(0)
        self.bar.setVisible(bool(item))
        self.full_fallback = None
        if item:
            message = '增量不可用，改为下载' if fallback else '正在下载'
            self.ui.set(self.status, f"{message} · {download_label(item)}")
            if 'delta' in item:
                if not item.get('delta_only'):
                    self.full_fallback = {k:v for k,v in item.items() if k != 'delta'}
                item = dict(item['delta'], version=item['version'])
        else:
            self.ui.set(self.status, '正在检查稳定版和内测版…' if beta else '正在检查稳定版…')

        def progress(percent):
            if not self.hud.closed:
                self.progress.emit(percent)

        def work():
            try:
                value = updates.download(item, progress) if item else updates.check(
                    beta=beta, cache_dir=self.hud.meter.data)
                error = ''
            except (OSError, HTTPException, ValueError) as exc:
                reason = str(exc) if isinstance(exc, (ValueError, HTTPError)) else '网络或文件不可用，请稍后重试'
                value, error = None, ('下载失败 · ' if item else '检查失败 · ') + reason
            # 用户从右键菜单退出时，后台检查可能仍在等待网络响应。
            if not self.hud.closed:
                self.result.emit(value, error)

        Thread(target=work, daemon=True).start()

    def use_full(self):
        # 只回退一次，沿用用户点击时同一份已验签清单中的完整包。
        item, self.full_fallback = self.full_fallback, None
        self.working = False
        self.hud.update_available = item
        if busy(self.hud):
            self.finish(None, '抽测尚未结束，已暂停更新。完成后请重试。')
        else:
            self.run(item, fallback=True)

    def finish(self, value, error):
        if self.hud.closed:
            return
        self.bar.hide()
        if self.checking:
            # The user can switch channels while a background request is outstanding.
            if self.checking_beta != self.hud.beta_updates:
                self.working = self.checking = False
                self.check()
                return
            cached = isinstance(value, dict) and value.get('_cached')
            self.next_check = time.time() + (RETRY_SECONDS if error or cached else CHECK_SECONDS)
            self.checking = False
            if error and self.hud.update_available:
                error += '\n' + self.ui('上次已验证的更新') + ' v' + self.hud.update_available['version']
        if error:
            if self.full_fallback:
                self.use_full()
                return
            self.ui.set(self.status, error)
        elif isinstance(value, dict) or value is None:
            # 通知独立于用量快照。隐藏时只记状态，恢复显示由 show_overlay 统一绘制。
            if self.hud.update_available != value:
                self.hud.update_available = value
                if self.hud.visible:
                    self.hud.draw()
            if value:
                label = '发现内测版 v' if value.get('channel') == release.BETA_BRANCH else '发现新版 v'
                summary = f"{label}{value['version']} · 签名已验证"
                if value.get('_cached'):
                    summary = self.ui('未确认最新版本，保留上次已验证的更新') + ' v' + value['version']
            else:
                if self.hud.beta_updates:
                    summary = '暂无更新的稳定版或内测版'
                elif release.BETA_VERSION.fullmatch(release.VERSION):
                    summary = '暂无更高版本的稳定版'
                else:
                    summary = '已是最新稳定版'
            if value and ('size' in value or 'delta' in value):
                summary += '\n' + download_label(value)
            self.ui.set(self.status, summary)
        elif busy(self.hud):
            self.ui.set(self.status, '抽测尚未结束，已暂停更新。完成后请重试。')
        else:
            try:
                self.installer = subprocess.Popen([str(value), '/S', '/UPDATE'])
                self.ui.set(self.status, '校验通过，正在安装并重启…')
                self.monitor_install()
                return
            except OSError:
                if self.full_fallback:
                    self.use_full()
                    return
                self.ui.set(self.status, '无法启动安装包，请检查 Windows 权限后重试。')
        self.full_fallback = None
        self.working = False
        self.refresh.setEnabled(True)
        self.install.setVisible(bool(self.hud.update_available and getattr(self.hud, 'resident', False)))
        if self._controls_ready:
            self.beta.setEnabled(True)
            self.adjustSize()

    def monitor_install(self):
        # NSIS asks this instance to close only after staging the replacement.
        code = self.installer.poll()
        if code is None:
            QTimer.singleShot(500, self, self.monitor_install)
        elif code == REQUIRE_FULL and self.full_fallback and not self.hud.closed:
            self.use_full()
        else:
            self.full_fallback = None
            reason = INSTALL_ERRORS.get(code, '安装程序意外退出，请检查系统提示。')
            self.finish(None, f'安装失败 · {code}\n{reason}')
