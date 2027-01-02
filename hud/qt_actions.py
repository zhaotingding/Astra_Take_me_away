"""HUD tooltip, menus and entry points for secondary windows."""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QCursor,
    QFont,
    QFontMetricsF,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from skin_art import dialog_edge
from qt_controls import GITHUB_LIGHT, GITHUB_DARK, control_styles, setting_row
from hud_model import VIEW_MODES
from native_window import configure_hwnd, sync_dark_frame
from skins import GLOBAL_THEMES, SKINS, SKIN_GROUPS
from scene_restart import BACKUP
import release
from qt_painters import _qcolor

ANTTRAIL_URL = 'https://github.com/zhaotingding/anttrail'


class _TooltipBubble(QWidget):
    """Frameless, non-activating frosted tooltip bubble for HUD icon buttons."""

    def __init__(self):
        super().__init__(
            None,
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text = ''
        self._bg = '#0f1114'
        self._fg = '#f2f3f5'
        self._border = '#3a3f46'
        self._radius = 7
        font = QFont('Microsoft YaHei UI')
        font.setPixelSize(12)
        self.setFont(font)
        self._flags = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap | Qt.TextWrapAnywhere

    def show_tip(self, text, anchor_global: QPoint, theme: dict):
        if not text:
            self.hide()
            return
        self._text = text
        self._bg = theme.get('tooltip_bg', '#0f1114')
        self._fg = '#f2f3f5'
        self._border = theme.get('border', '#ffffff')
        self._radius = 4 if theme.get('shell') in ('chamfer','industrial') else 7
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
        path.addRoundedRect(rect, self._radius, self._radius)
        p.fillPath(path, _qcolor(self._bg, 236))
        p.setPen(QPen(_qcolor(self._border, 46), 1.0))
        p.drawPath(path)
        p.setFont(self.font())
        p.setPen(QColor(self._fg))
        p.drawText(QRectF(10, 7, self.width()-20, self.height()-14), self._flags, self._text)


class DialogActions:
    """Secondary UI actions bound to the existing Qt window."""

    def choose(self):
        from qt_dialogs import _ChatPickerDialog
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
        if self.skin=='cosmos' and self._scene.enabled:
            self._scene.walk_start = time.monotonic()
            self.update()
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setStyleSheet(
            f"QMenu{{background:{theme['surface']};border:1px solid {theme['dim']};padding:5px;}}"
            f"QMenu::item{{color:{theme['accent']};font:12px 'Segoe UI';padding:7px 10px;}}"
            f"QMenu::item:selected{{background:{theme['tile']};}}")
        title = self.ui('AntTrail · 蚁径')
        message = self.ui('让智能体在工作中积累经验，让经验跨越对话、模型与智能体，成为项目持续演化的知识。')
        mark = GITHUB_LIGHT if theme['dark'] else GITHUB_DARK
        intro = QLabel(
            f"<b style='color:{theme['accent']}'>{title}</b><p>{message}&nbsp;"
            f"<a href='anttrail'><img src='data:image/png;base64,{mark}' width='16' height='16' "
            "alt='GitHub' style='vertical-align:middle'></a></p>")
        intro.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        intro.setOpenExternalLinks(False)
        intro.setAccessibleName(f"{title} · GitHub")
        intro.setFixedWidth(300)
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color:{theme['fg']};font:12px 'Microsoft YaHei UI';padding:8px 10px;")
        description = QWidgetAction(menu)
        description.setDefaultWidget(intro)
        menu.addAction(description)
        self._tooltip.hide()
        self._collapse_timer.stop()
        self._menu_open = True

        def done():
            self._menu_open = False
            if not self.closed:
                self._hover_after_input()

        def show_url(target):
            if target:
                QToolTip.showText(QCursor.pos(), ANTTRAIL_URL, intro)
            else:
                QToolTip.hideText()

        def open_project(target):
            if target != 'anttrail':
                return
            menu.close()
            if not QDesktopServices.openUrl(QUrl(ANTTRAIL_URL)):
                self._show_toast('无法打开浏览器，请从使用说明访问 AntTrail')

        menu.aboutToHide.connect(done)
        menu.aboutToHide.connect(QToolTip.hideText)
        intro.linkHovered.connect(show_url)
        intro.linkActivated.connect(open_project)
        anchor = self.mapToGlobal((rect.topRight() * self.render_scale).toPoint())
        size = menu.sizeHint()
        menu.popup(anchor - QPoint(size.width(), size.height()+4))

    def _open_homepage(self):
        if not QDesktopServices.openUrl(QUrl(release.HOMEPAGE)):
            self._show_toast('无法打开浏览器，请从使用说明访问项目主页')

    def show_quota_guard(self):
        from qt_dialogs import QuotaGuardDialog
        self._tooltip.hide()
        if self.guard_dialog is None:
            self.guard_dialog = QuotaGuardDialog(self)
        self.guard_dialog.present()

    def show_display_options(self):
        from qt_dialogs import DisplayDialog
        self._tooltip.hide()
        if self.display_dialog is None:
            self.display_dialog = DisplayDialog(self)
        self.display_dialog.present()

    def _menu_icon(self, kind, theme):
        # 菜单按需绘制，沿用浮窗的主题图形与配色。
        image = QPixmap(60, 60)
        image.setDevicePixelRatio(3)
        image.fill(Qt.transparent)
        accent = QColor(theme['fg'] if self.skin == 'transparent' else theme['accent'])
        center = QPointF(10, 10)
        with QPainter(image) as p:
            p.setRenderHint(QPainter.Antialiasing, theme['shell'] != 'forest')
            ink = QColor(theme['danger']) if kind == 'exit' else accent
            p.setPen(QPen(ink, 2 if theme['icon_style'] == 'bold' else 1.65,
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            if kind == 'probe':
                p.translate(center)
                scale = {'industrial': .52, 'forest': .58, 'cosmos': .64, 'ocean': .62}.get(theme['shell'], .78)
                p.scale(scale, scale)
                probe = self._latest_probe()
                state = probe.lamp if probe else 'idle'
                self._paint_probe_lamp(p, QPointF(), state, theme, self._lamp_color(state, theme))
            elif kind == 'guard':
                self._draw_guard_icon(p, center, theme, theme['accent'])
            elif kind in ('settings', 'theme'):
                self._draw_icon(p, kind, QRectF(0, 0, 20, 20), accent, theme)
            elif kind == 'view':
                p.drawRoundedRect(QRectF(2, 3, 16, 14), 2, 2)
                p.drawLine(2, 7, 18, 7)
                p.drawLine(8, 7, 8, 17)
            elif kind == 'chat':
                bubble = QPainterPath(QPointF(4, 3))
                for x, y in ((17, 3), (17, 14), (10, 14), (5, 18), (5, 14), (2, 14), (2, 3)):
                    bubble.lineTo(x, y)
                bubble.closeSubpath()
                p.drawPath(bubble)
                p.drawLine(6, 7, 13, 7)
                p.drawLine(6, 10, 10, 10)
            elif kind == 'refresh':
                for _ in range(2):
                    p.drawArc(QRectF(3, 3, 14, 14), 20*16, 130*16)
                    p.drawLine(4, 3, 4, 7)
                    p.drawLine(4, 7, 8, 7)
                    p.translate(20, 20)
                    p.rotate(180)
            elif kind == 'updates':
                p.drawLine(10, 2, 10, 13)
                p.drawLine(6, 9, 10, 13)
                p.drawLine(10, 13, 14, 9)
                p.drawLine(3, 14, 3, 17)
                p.drawLine(3, 17, 17, 17)
                p.drawLine(17, 14, 17, 17)
            elif kind == 'about':
                p.drawEllipse(center, 8, 8)
                p.drawLine(10, 9, 10, 14)
                p.drawLine(9, 9, 10, 9)
                p.drawPoint(10, 6)
            elif kind == 'beta':
                flask = QPainterPath(QPointF(8, 2))
                for x, y in ((8, 8), (3, 16), (4, 18), (16, 18), (17, 16), (12, 8), (12, 2)):
                    flask.lineTo(x, y)
                p.drawPath(flask)
                p.drawLine(6, 2, 14, 2)
                p.drawLine(6, 12, 14, 12)
            elif kind == 'exit':
                p.drawArc(QRectF(3, 3, 14, 14), 130*16, 280*16)
                p.drawLine(10, 2, 10, 10)
        return QIcon(image)

    def _confirm_exit(self):
        theme = self._active_theme()
        dialog = QDialog(self, Qt.Dialog | Qt.WindowStaysOnTopHint)
        sync_dark_frame(int(dialog.winId()), bool(theme.get('dark')))
        dialog.setWindowTitle(self.ui('退出 Astra'))
        dialog.setStyleSheet(f'''
            QDialog {{background:{theme['surface']};{dialog_edge(theme)}}}
            QLabel {{font:13px 'Microsoft YaHei UI';color:{theme['fg']}}}
            QLabel#title {{font-size:16px;font-weight:600}}
            QPushButton#quit {{color:{theme['danger']};border-color:{theme['danger']}}}
        ''' + control_styles(theme))
        body = QVBoxLayout(dialog)
        body.setContentsMargins(20, 18, 20, 16)
        body.setSpacing(12)
        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(self._menu_icon('exit', theme).pixmap(20, 20))
        header.addWidget(icon)
        title = QLabel(self.ui('确定退出 Astra？'))
        title.setObjectName('title')
        header.addWidget(title, 1)
        body.addLayout(header)
        message = QLabel(self.ui('退出将停止浮窗和后台监测。只想收起面板时，点击浮窗右上角的 × 即可。'))
        message.setFixedWidth(300)
        message.setWordWrap(True)
        body.addWidget(message)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton(self.ui('取消'))
        cancel.setDefault(True)
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(cancel)
        quit_button = QPushButton(self.ui('退出 Astra'))
        quit_button.setObjectName('quit')
        quit_button.setAutoDefault(False)
        quit_button.clicked.connect(dialog.accept)
        buttons.addWidget(quit_button)
        body.addLayout(buttons)
        accepted = dialog.exec() == QDialog.Accepted
        dialog.deleteLater()
        if accepted and not self.closed:
            self.close(manual=True)

    def _sync_scene_transparency(self):
        # 对话框非模态，打开期间右键菜单和恢复默认值也能改变同一项。
        if self.restart_dialog:
            self.restart_dialog.transparent_box.setChecked(self.display_options.get('scene_transparent', True))
        self._refresh_acrylic()
        self.update()

    def _set_scene_option(self, key, checked):
        self.display_options[key] = checked
        self.save_preferences()
        if key == 'scene_transparent':
            self._sync_scene_transparency()
        elif self.global_view:
            self._sync_global_view()

    def _sky_location(self):
        from PySide6.QtWidgets import QDoubleSpinBox
        from sky_atlas import BEIJING

        theme = self._active_theme()
        dialog = QDialog(self, Qt.Dialog | Qt.WindowStaysOnTopHint)
        sync_dark_frame(int(dialog.winId()), bool(theme.get('dark')))
        dialog.setWindowTitle(self.ui('星图观测地'))
        dialog.setStyleSheet(f"""
            QDialog {{background:{theme['surface']};{dialog_edge(theme)}}}
            QLabel {{font:13px 'Microsoft YaHei UI'; color:{theme['fg']}}}
            QDoubleSpinBox {{color:{theme['fg']}; background:{theme['tile']};
                border:1px solid {theme['border']}; border-radius:5px; padding:5px;}}
        """ + control_styles(theme))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        layout.addWidget(QLabel(self.ui('仅在本机计算星图，不自动定位。')))
        layout.addWidget(QLabel(self.ui('面向天顶，北上东左。南纬和西经请输入负数。')))
        site = self.display_options.get('sky_location', BEIJING)
        boxes = []
        for label, value, bound in zip(('纬度', '经度'), site, (90, 180)):
            box = QDoubleSpinBox()
            box.setRange(-bound, bound)
            box.setDecimals(4)
            box.setSuffix('°')
            box.setValue(value)
            box.setMinimumWidth(151)
            box.setAccessibleName(self.ui(label))
            layout.addLayout(setting_row(self.ui(label), box))
            boxes.append(box)

        def reset():
            for field, value in zip(boxes, BEIJING):
                field.setValue(value)

        buttons = QHBoxLayout()
        beijing = QPushButton(self.ui('恢复北京'))
        beijing.clicked.connect(reset)
        buttons.addWidget(beijing)
        buttons.addStretch()
        cancel = QPushButton(self.ui('取消'))
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(cancel)
        save = QPushButton(self.ui('保存设置'))
        save.setObjectName('save')
        save.setDefault(True)
        save.clicked.connect(dialog.accept)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        if dialog.exec() == QDialog.Accepted and not self.closed:
            self.display_options['sky_location'] = [box.value() for box in boxes]
            self.save_preferences()
            if self.global_view:
                self._sync_global_view()
        dialog.deleteLater()

    def _choose_global_theme(self, scene):
        from qt_dialogs import SceneRestartDialog
        if self.set_global_view(scene, interactive=True) and scene in ('cosmos','ocean'):
            self.restart_dialog = SceneRestartDialog(self,scene)
            self.restart_dialog.show_beside_hud(bottom=False)

    def _show_scene_palette(self, *, restore=False):
        from qt_dialogs import ScenePaletteDialog
        if not self.global_view and not restore:
            return
        self._theme_check_at = 0
        if self.palette_dialog:
            self.palette_dialog.deleteLater()
        self.palette_dialog = ScenePaletteDialog(self, restore)
        self.palette_dialog.show_beside_hud(bottom=False)

    def _build_context_menu(self):
        theme = self._active_theme()
        border_c = QColor(theme['border'])
        b_rgba = f'rgba({border_c.red()},{border_c.green()},{border_c.blue()},0.18)'
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu{{background-color:{theme['surface']};color:{theme['fg']};border:1px solid {b_rgba};"
            f"border-radius:10px;padding:5px;font-family:'Microsoft YaHei UI';font-size:12px;}}"
            f"QMenu::item{{padding:6px 22px 6px 10px;border-radius:6px;}}"
            f"QMenu::item:selected{{background-color:{theme['tile']};color:{theme['accent']};}}"
            f"QMenu::item:disabled{{color:{theme['faint']};}}"
            f"QMenu::separator{{height:1px;background:{b_rgba};margin:4px 8px;}}"
        )

        if theme['shell']=='cosmos':
            menu.setStyleSheet(menu.styleSheet() + 'QMenu::item:selected {background:#141d30; border-left:3px solid #66c4ff;}')
        if theme['shell']=='ocean':
            menu.setStyleSheet(menu.styleSheet() + 'QMenu::item:selected {background:#d4ebf5; border-left:3px solid #07699e;}')

        def add(kind, label, callback):
            action = menu.addAction(self._menu_icon(kind, theme), label)
            action.triggered.connect(callback)
            return action

        add('probe', '模型指纹…', lambda: self.show_model_watch(probe=True))
        add('guard', '额度守护…', self.show_quota_guard)
        menu.addSeparator()
        add('settings', '显示设置…', self.show_display_options)
        appearance = menu.addMenu(self._menu_icon('theme', theme), '外观主题')
        themes = appearance.addMenu(self._menu_icon('theme', theme), 'UI 界面主题')
        for title, keys in SKIN_GROUPS:
            if themes.actions():
                themes.addSeparator()
            heading = themes.addAction(self.ui(title))
            heading.setEnabled(False)
            for key in keys:
                action = themes.addAction(self.ui(SKINS[key]))
                action.setCheckable(True)
                action.setChecked(key == self.skin)
                action.triggered.connect(lambda checked=False, skin=key: self.set_skin(skin))
        if os.name == 'nt' and not self._demo_mode:
            scenes = appearance.addMenu(self._menu_icon('view', theme), 'Codex 全局主题')
            group = QActionGroup(scenes)
            for key in GLOBAL_THEMES:
                option = scenes.addAction('关闭' if key == 'off' else SKINS[key])
                option.setCheckable(True)
                option.setChecked(self.global_theme == key)
                group.addAction(option)
                option.triggered.connect(lambda checked=False, scene=key: self._choose_global_theme(scene))
            status = self._scene_status()
            if status:
                scenes.addSeparator()
                label = scenes.addAction(status)
                label.setEnabled(False)
                if self.scene_restart.problem:
                    label.setToolTip(self.ui(self.scene_restart.problem))
            if self.global_view:
                if self.global_theme == 'cosmos' and self.global_view.balance:
                    scenes.addAction('已启用星空边缘校色').setEnabled(False)
                scenes.addAction('全局主题配色…').triggered.connect(self._show_scene_palette)
            if (self.meter.data / BACKUP).is_file() and not self.scene_restart.managed:
                scenes.addAction('恢复原配色…').triggered.connect(lambda: self._show_scene_palette(restore=True))
            if self.global_view:
                for key, label in (('scene_transparent','浮窗背景透明'), ('global_motion','全局动效')):
                    option = scenes.addAction(label)
                    option.setCheckable(True)
                    option.setChecked(self.display_options.get(key, True))
                    option.triggered.connect(lambda checked, name=key: self._set_scene_option(name, checked))
                performance = scenes.addMenu('性能模式')
                modes = QActionGroup(performance)
                for key,label in (('quality','高画质'),('balanced','平衡（默认）'),('eco','节能')):
                    option = performance.addAction(label)
                    option.setCheckable(True)
                    option.setChecked(self.display_options.get('scene_quality','balanced') == key)
                    modes.addAction(option)
                    option.triggered.connect(lambda checked, mode=key: self._set_scene_option('scene_quality',mode))
            if self.global_view and self.global_theme == 'cosmos':
                for key, label, default in (('sky_lines','显示星座连线',True), ('sky_labels','显示星座名称',False)):
                    toggle = scenes.addAction(label)
                    toggle.setCheckable(True)
                    toggle.setChecked(self.display_options.get(key, default))
                    toggle.triggered.connect(lambda checked, name=key: self._set_scene_option(name, checked))
                scenes.addAction('星图观测地…').triggered.connect(self._sky_location)
        view_sub = menu.addMenu(self._menu_icon('view', theme), '视图')
        vg = QActionGroup(view_sub)
        for ident, label in VIEW_MODES.items():
            act = QAction(label, view_sub, checkable=True, checked=(self.view_mode == ident))
            act.triggered.connect(lambda checked=False, m=ident: self.set_view_mode(m))
            vg.addAction(act)
            view_sub.addAction(act)
        view_sub.addSeparator()
        zg = QActionGroup(view_sub)
        for val in (0.75, 1.0, 1.25, 1.5, 2.0):
            label = f'缩放 {val:.0%}' + (' · 默认' if val == 1.0 else '')
            act = QAction(label, view_sub, checkable=True, checked=(abs(self.scale - val) < 0.03))
            act.triggered.connect(lambda checked=False, s=val: self.set_scale(s))
            zg.addAction(act)
            view_sub.addAction(act)
        view_sub.addSeparator()
        view_sub.addAction('恢复默认位置').triggered.connect(self.redock)
        menu.addSeparator()
        add('chat', '切换或跟随对话…', self.choose)
        add('refresh', '刷新对话与额度', self.refresh_chat_and_quota)
        menu.addSeparator()
        if self._demo_mode:
            demo_sub = menu.addMenu(self._menu_icon('view', theme), '体验演示状态')
            dg = QActionGroup(demo_sub)
            for key, label in (
                ('calibrated', '已校准'),
                ('running', '生成中'),
                ('low_quota', '低额度'),
                ('error', '读取异常'),
            ):
                act = QAction(label, demo_sub, checkable=True, checked=(self._demo_state == key))
                act.triggered.connect(lambda checked=False, st=key: self._apply_demo_state(st))
                dg.addAction(act)
                demo_sub.addAction(act)
            menu.addSeparator()

        add('updates', f'设置与更新 · v{release.VERSION}', self.show_updates)
        add('about', '关于本插件', self._open_homepage)
        beta = add('beta', '已加入内测' if self.beta_updates else '加入内测',
                   lambda: self._update_settings().confirm_beta())
        beta.setEnabled(not self.settings_dialog or not self.settings_dialog.working or self.settings_dialog.checking)
        menu.addSeparator()
        add('exit', '退出 Astra', self._confirm_exit)
        for group in (menu, *menu.findChildren(QMenu)):
            if self.ui.en:
                for action in group.actions():
                    action.setText(self.ui(action.text()).replace('&', '&&'))
        return menu

    def _show_context_menu(self, global_pos: QPoint):
        self._tooltip.hide()
        self._expand_timer.stop()
        self._collapse_timer.stop()
        self._menu_open = True
        menu = self._build_context_menu()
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
            compactions=len(self.tail.compactions),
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
