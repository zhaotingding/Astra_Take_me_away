"""Modeless desktop settings and background update checks."""
from http.client import HTTPException
import subprocess
import sys
import time
from threading import Thread
from urllib.error import HTTPError

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QHBoxLayout, QLabel,
                               QLayout, QProgressBar, QPushButton, QVBoxLayout)
import release
from macos_platform import (LATIN_FONT_CSS, UI_FONT_CSS, login_item_enabled,
                            open_accessibility_settings, set_login_item)
from runtime import CAPTURE_FAILURES, capture_failure_copy
from skins import SKINS
from ui_language import LANGUAGES
import updates


CHECK_SECONDS = 10 * 60
RETRY_SECONDS = 2 * 60


def busy(hud):
    return bool(hud.auto_probe.running or hud.auto_probe.queue or
                (hud._watch_dialog and hud._watch_dialog.task))


class Settings(QDialog):
    result = Signal(object, str)
    progress = Signal(int)

    def __init__(self, hud):
        super().__init__(hud, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.hud = hud
        self.ui = hud.ui
        self.working = False
        self.checking = False
        self.next_check = 0
        self.setWindowTitle('Astra Take Me Away · 设置与更新')
        self.setMinimumWidth(432 if sys.platform == 'darwin' else 390)
        body = QVBoxLayout(self)
        if sys.platform == 'darwin':
            body.setSizeConstraint(QLayout.SetFixedSize)
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(13)
        title = QLabel(f'Astra Take Me Away    v{release.VERSION}')
        title.setObjectName('name')
        body.addWidget(title)
        row = QHBoxLayout()
        row.addWidget(QLabel('浮窗主题'))
        row.addStretch()
        self.theme = QComboBox()
        self.theme.setMinimumWidth(156)
        for key, label in SKINS.items():
            self.theme.addItem(label, key)
        self.theme.activated.connect(lambda index: hud.set_skin(self.theme.itemData(index)))
        row.addWidget(self.theme)
        body.addLayout(row)
        language_row = QHBoxLayout()
        language_row.addWidget(QLabel('Language / 语言'))
        language_row.addStretch()
        self.language_box = QComboBox()
        self.language_box.setMinimumWidth(156)
        self.language_box.setAccessibleName('Language / 语言')
        for code, name in LANGUAGES.items():
            self.language_box.addItem(name, code)
        self.language_box.activated.connect(lambda index: hud.set_language(self.language_box.itemData(index)))
        language_row.addWidget(self.language_box)
        body.addLayout(language_row)
        self.login_btn = None
        if sys.platform == 'darwin':
            login_row = QHBoxLayout()
            login_row.addWidget(QLabel('登录时自动启动'))
            login_row.addStretch()
            self.login_btn = QPushButton()
            self.login_btn.setMinimumWidth(156)
            self.login_btn.clicked.connect(self.toggle_login_item)
            login_row.addWidget(self.login_btn)
            body.addLayout(login_row)
        capture_row = QHBoxLayout()
        self.capture_title = QLabel()
        self.capture_title.setObjectName('capture')
        self.capture_title.setTextFormat(Qt.PlainText)
        self.retry = QPushButton('重试采集')
        self.retry.clicked.connect(self.retry_capture)
        capture_row.addWidget(self.capture_title)
        capture_row.addStretch()
        capture_row.addWidget(self.retry)
        body.addLayout(capture_row)
        self.capture_help = QLabel()
        self.capture_help.setWordWrap(True)
        self.capture_help.setTextFormat(Qt.PlainText)
        if sys.platform == 'darwin':
            self.capture_help.setFixedWidth(388)
        else:
            self.capture_help.setMaximumWidth(372)
        body.addWidget(self.capture_help)
        self.open_ax = QPushButton('打开辅助功能设置')
        self.open_ax.clicked.connect(open_accessibility_settings)
        self.open_ax.hide()
        body.addWidget(self.open_ax)
        channel = QLabel('隔离测试频道' if release.TEST else f'GitHub  ·  {release.REPOSITORY}')
        channel.setObjectName('hint')
        body.addWidget(channel)
        preview_hint = ('开发预览 · 自动安装仅适用于 macOS 正式安装版'
                        if sys.platform == 'darwin'
                        else '开发预览 · 自动安装仅适用于 Windows 安装版')
        self.status = QLabel(f'启动时及每 {CHECK_SECONDS//60} 分钟检查一次稳定版' if getattr(hud, 'resident', False)
                             else preview_hint)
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
        self.open_hud = QPushButton('打开独立浮窗')
        self.open_hud.clicked.connect(self.hud.open_standalone_panel)
        actions.addWidget(self.open_hud)
        self.refresh = QPushButton('检查更新')
        self.refresh.clicked.connect(self.check)
        actions.addWidget(self.refresh)
        self.install = QPushButton('更新并重启')
        self.install.setObjectName('install')
        self.install.clicked.connect(self.upgrade)
        self.install.hide()
        actions.addWidget(self.install)
        body.addLayout(actions)
        self.apply_theme()
        self.ui.apply(self)
        self.sync_language()
        self.sync_login_item()
        self.refresh_capture()
        self.result.connect(self.finish)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_if_due)
        if getattr(hud, 'resident', False):
            # 墙钟时间包含系统休眠，唤醒后无需再等一个完整检查周期。
            self.timer.start(30_000)
            QTimer.singleShot(1800, self, self.check_if_due)

    def sync_language(self):
        self.language_box.setCurrentIndex(self.language_box.findData(self.hud.language))
        for i, title in enumerate(SKINS.values()):
            self.theme.setItemText(i, self.ui(title))
        self.sync_login_item()
        self.refresh_capture()
        self.adjustSize()

    def sync_login_item(self):
        if self.login_btn is not None:
            self.ui.set(self.login_btn, '✓ 已开启' if login_item_enabled() else '未开启')

    def toggle_login_item(self):
        try:
            set_login_item(not login_item_enabled())
        except OSError:
            self.ui.set(self.status, '无法更新登录启动项，请检查系统目录权限。')
        self.sync_login_item()

    def apply_theme(self):
        self.theme.setCurrentIndex(self.theme.findData(self.hud.skin))
        t = self.hud._active_theme()
        ink = '#091b19' if t['dark'] else '#ffffff'
        self.setStyleSheet(f"""
            QDialog {{background:{t['surface']}}}
            QLabel, QPushButton, QComboBox, QAbstractItemView {{color:{t['fg']};font:13px {UI_FONT_CSS}}}
            QLabel#name {{font:bold 17px {LATIN_FONT_CSS}; color:{t['accent']}}}
            QLabel#hint {{color:{t['muted']};font-size:12px}}
            QLabel#capture {{font-weight:bold}}
            QPushButton, QComboBox, QAbstractItemView {{background:{t['tile']};border:1px solid {t['dim']};
                border-radius:6px;padding:7px 12px}}
            QPushButton:hover, QComboBox:hover {{border-color:{t['accent']}}}
            QPushButton#install {{background:{t['accent']};color:{ink};font-weight:bold}}
            QPushButton:disabled {{color:{t['faint']}}}
            QProgressBar {{border:0;background:{t['dim']};border-radius:3px}}
            QProgressBar::chunk {{background:{t['accent']};border-radius:3px}}
        """)

    def refresh_capture(self):
        diag = self.hud.capture_diagnostic
        state = diag.get('state')
        failed = state in CAPTURE_FAILURES
        if failed:
            title, hint = capture_failure_copy(state)
            code = diag.get('winerror')
            label = ('Windows 错误 ' + str(code)) if (code is not None and sys.platform != 'darwin') else ''
            if diag.get('exit_code') is not None:
                label = '退出码 ' + str(diag['exit_code'])
            prefix = ('辅助功能未就绪，可先点下方「打开独立浮窗」手动选对话。'
                      if state == 'accessibility_denied'
                      else '实时浮窗暂时隐藏，正在自动重连。')
            detail = prefix + hint
            detail += '\n诊断码  ' + state + (' · ' + label if label else '')
        elif state == 'no_window':
            title, detail = '等待 Codex 桌面版', '请打开 Codex 桌面版并进入一条对话，浮窗会自动显示。'
        elif state == 'minimized':
            title, detail = 'Codex 已最小化', '还原 Codex 窗口即可恢复浮窗。'
        elif state == 'connected':
            title, detail = '已连接 Codex', '切回 Codex 对话即可查看浮窗。点击输入栏的速率条可展开面板。'
        else:
            title, detail = '正在检测 Codex 窗口…', '检测完成后将自动连接。'
        self.open_ax.setVisible(sys.platform == 'darwin' and state == 'accessibility_denied')
        if (self.ui(title), self.ui(detail)) == (self.capture_title.text(), self.capture_help.text()):
            return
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
        self.apply_theme()
        self.sync_login_item()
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

    def run(self, item):
        if self.working:
            return
        self.working = True
        self.checking = item is None
        self.refresh.setEnabled(False)
        self.install.hide()
        self.bar.setValue(0)
        self.bar.setVisible(bool(item))
        self.ui.set(self.status, f"正在下载 v{item['version']}…" if item else '正在检查稳定版…')

        def progress(percent):
            if not self.hud.closed:
                self.progress.emit(percent)

        def work():
            try:
                value = updates.download(item, progress) if item else updates.check()
                error = ''
            except (OSError, HTTPException, ValueError) as exc:
                reason = str(exc) if isinstance(exc, (ValueError, HTTPError)) else '网络或文件不可用，请稍后重试'
                value, error = None, ('下载失败 · ' if item else '检查失败 · ') + reason
            # 用户从右键菜单退出时，后台检查可能仍在等待网络响应。
            if not self.hud.closed:
                self.result.emit(value, error)

        Thread(target=work, daemon=True).start()

    def finish(self, value, error):
        if self.hud.closed:
            return
        self.bar.hide()
        if self.checking:
            self.next_check = time.time() + (RETRY_SECONDS if error else CHECK_SECONDS)
            self.checking = False
        if error:
            self.ui.set(self.status, error)
        elif isinstance(value, dict) or value is None:
            # 通知独立于用量快照。隐藏时只记状态，恢复显示由 show_overlay 统一绘制。
            if self.hud.update_available != value:
                self.hud.update_available = value
                if self.hud.visible:
                    self.hud.draw()
            self.ui.set(self.status, f"发现新版 v{value['version']} · 签名已验证" if value else '已是最新稳定版')
        elif busy(self.hud):
            self.ui.set(self.status, '抽测尚未结束，已暂停更新。完成后请重试。')
        else:
            try:
                if sys.platform == 'darwin':
                    from macos_updater import launch_macos_update
                    self.installer = launch_macos_update(value)
                else:
                    self.installer = subprocess.Popen([str(value), '/S', '/UPDATE'])
                self.ui.set(self.status, '校验通过，正在安装并重启…')
                self.monitor_install()
                return
            except OSError:
                msg = ('无法启动安装包，请检查系统权限后重试。'
                       if sys.platform == 'darwin'
                       else '无法启动安装包，请检查 Windows 权限后重试。')
                self.ui.set(self.status, msg)
        self.working = False
        self.refresh.setEnabled(True)
        self.install.setVisible(bool(self.hud.update_available and getattr(self.hud, 'resident', False)))
        self.adjustSize()

    def monitor_install(self):
        # Installer asks this instance to close only after staging the replacement.
        if self.installer.poll() is None:
            QTimer.singleShot(500, self, self.monitor_install)
        else:
            msg = ('安装未完成，请检查磁盘空间、抽测和应用目录权限后重试。'
                   if sys.platform == 'darwin'
                   else '安装未完成，请检查磁盘空间、抽测和安装目录后重试。')
            self.finish(None, msg)
