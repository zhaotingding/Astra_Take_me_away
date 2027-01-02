"""浮窗副界面的共用控件，不启动独立刷新任务。"""
from html import escape
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QToolButton, QToolTip)
from transparent import contrast
import skin_ocean as ocean
import qt_scenes
import skin_industrial as steam


def control_radius(t, default=6):
    return {'star_pill': 6, 'pebble': 12, 'step': 0, 'cut': 2, 'rect': 1, 'stamp': 1, 'sticker': 5}.get(t['chip_style'], default)


def button_ink(color):
    return '#111317' if contrast(color, '#111317') >= contrast(color, '#ffffff') else '#ffffff'


def swatch_icon(color, other=None):
    # 直接画双色预览，不写临时图标文件。
    image = QPixmap(36, 36)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(1, 1, 16, 16))
        if other:
            p.setBrush(QColor(other))
            p.drawPie(QRectF(1, 1, 16, 16), -90*16, 180*16)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor(128, 128, 128, 130))
        p.drawEllipse(QRectF(1, 1, 16, 16))
    return QIcon(image)


class ThemeCheckBox(QCheckBox):
    """沿用标准复选框的键盘、点击和无障碍行为。"""
    def paintEvent(self, event):
        t = self.window().hud._active_theme()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing,t['shell']!='forest')
            if not self.isEnabled():
                p.setOpacity(.65)
            cy = self.height()/2
            color = t['accent'] if self.isChecked() or self.underMouse() else t['muted']
            p.setPen(QPen(QColor(color), 1))
            p.setBrush(QColor(color) if self.isChecked() else Qt.NoBrush)
            radius = 4 if t['shell']=='cosmos' else control_radius(t, 3)
            if t['shell']=='ocean' and not self.isChecked():
                ocean.bubble(p,9,cy,7)
            else:
                p.drawRoundedRect(QRectF(2, cy-7, 14, 14), radius, radius)
            if self.isChecked():
                p.setPen(QPen(QColor(button_ink(color)), 1.8, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(5, cy), QPointF(8, cy+3))
                p.drawLine(QPointF(8, cy+3), QPointF(13, cy-3))
            if self.hasFocus():
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(t['accent']), 1, Qt.DotLine))
                p.drawRoundedRect(QRectF(.5, cy-9, 17, 18), 4, 4)
            rect = self.rect().adjusted(21, 0, 0, 0)
            p.setPen(QColor(t['fg']))
            p.drawText(rect, Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width()))


def chevron(widget, up=False):
    x, y = widget.width()-14, widget.height()/2
    dy = -2 if up else 2
    with QPainter(widget) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(widget.palette().windowText().color(), 1.45, Qt.SolidLine, Qt.RoundCap))
        for dx in (-4, 4):
            p.drawLine(QPointF(x+dx, y-dy), QPointF(x, y+dy))


class ChoiceBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        chevron(self)


class Disclosure(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        chevron(self, self.isChecked())


class Summary(QLabel):
    """让布局分配整行剩余宽度，原文供辅助功能和悬停读取。"""
    def __init__(self):
        super().__init__()
        self.setObjectName('sub')
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setTextFormat(Qt.PlainText)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setPen(self.palette().windowText().color())
            text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
            p.drawText(self.rect(), Qt.AlignVCenter, text)


class TabButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.property('industrial') and self.isChecked():
            with QPainter(self) as p:
                bar=QRectF(0,self.height()-3,self.width(),3)
                p.fillRect(bar,steam.metal(bar))
        if self.property('forest') and self.isChecked():
            with QPainter(self) as p:
                for x in range(2,self.width()-3,6):
                    qt_scenes.forest.px(p,x,self.height()-2,4,2,qt_scenes.forest.LEAF)
        if self.property('cosmos') and self.isChecked():
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                for x in (4,self.width()-4):
                    qt_scenes.cosmos.star(p,QPointF(x,self.height()-3),3,qt_scenes.cosmos.ICE)
        if self.property('ocean') and self.isChecked():
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                p.strokePath(ocean.wave(self.width(), 1.1, 21).translated(0,self.height()-2.4),
                             ocean.stroke(ocean.BLUE,1.8))


class HelpDot(QToolButton):
    def __init__(self, text, title='说明'):
        super().__init__()
        self.setObjectName('help')
        self.setText('?')
        self.setToolTip(text)
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.WhatsThisCursor)
        self.setFixedSize(18, 18)
        self.clicked.connect(self.show_help)

    def paintEvent(self,event):
        if self.property('forest'):
            with QPainter(self) as p:
                qt_scenes.forest.stepped(p,QRectF(0,0,18,18),qt_scenes.forest.GOLD if self.underMouse() or self.hasFocus() else '#45945c',3)
                qt_scenes.forest.stepped(p,QRectF(1,1,16,16),'#143321',2)
                p.setPen(QColor(qt_scenes.forest.GOLD))
                p.drawText(self.rect(),Qt.AlignCenter,'?')
            return
        if self.property('ocean'):
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                ocean.drop(p,QPointF(9,9),18,ocean.BLUE,'?')
            return
        super().paintEvent(event)

    def explain(self, ui, text):
        self.setProperty('uiToolTip', text)
        self.setToolTip(ui(text))

    def show_help(self):
        body = escape(self.toolTip()).replace('\n', '<br>')
        QToolTip.showText(self.mapToGlobal(QPoint(0, self.height()+3)),
                          f'<table width="292"><tr><td>{body}</td></tr></table>', self)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            self.show_help()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.show_help()
            return
        super().keyPressEvent(event)


class Switch(QAbstractButton):
    def __init__(self, hud, title, action):
        super().__init__()
        self.theme = hud._active_theme
        self.setAccessibleName(title)
        self.setCheckable(True)
        self.setFixedSize(40, 28)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(action)

    def paintEvent(self, event):
        t = self.theme()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing,t['shell']!='forest')
            if not self.isEnabled():
                p.setOpacity(.5)
            radius = control_radius(t, 9)
            if self.hasFocus() or self.underMouse():
                p.setPen(QPen(QColor(t['accent']), 1))
                p.drawRoundedRect(QRectF(1, 3, 38, 22), radius+2, radius+2)
            p.setPen(Qt.NoPen)
            if t['shell']=='industrial':
                steam.inset(p,QRectF(4,7,32,14))
                if self.isChecked():
                    p.fillRect(QRectF(5,8,15,12),QColor('#175332'))
                rect=QRectF(20 if self.isChecked() else 5,6,15,16)
                p.fillRect(rect,steam.metal(rect,True))
                steam.bolt(p,rect.center().x(),14,3.4)
                return
            if t['shell']=='forest':
                qt_scenes.forest.stepped(p,QRectF(2,4,36,20),t['ink'],3)
                qt_scenes.forest.stepped(p,QRectF(4,6,32,16),t['dim'],2)
                if self.isChecked():
                    qt_scenes.forest.px(p,21,7,14,14,t['border'])
                    qt_scenes.forest.px(p,23,9,10,10,t['accent'])
                    qt_scenes.forest.firefly(p,28,14)
                else:
                    qt_scenes.forest.px(p,5,7,14,14,t['muted'])
                return
            if t['shell']=='cosmos':
                p.setBrush(QColor(t['green'] if self.isChecked() else t['track']))
                p.drawRoundedRect(QRectF(3,5,34,18),9,9)
                center=QPointF(28 if self.isChecked() else 12,14)
                qt_scenes.cosmos.disk(p,center,7,t['bg'])
                qt_scenes.cosmos.star(p,center,5,t['fg'])
                return
            p.setBrush(QColor(t['accent'] if self.isChecked() else t['track'] if t['shell']=='ocean' else t['dim']))
            p.drawRoundedRect(QRectF(3, 5, 34, 18), radius, radius)
            if t['shell']=='ocean':
                ocean.lifebuoy(p,QPointF(28 if self.isChecked() else 12,14),15)
                return
            p.setPen(QPen(QColor(0, 0, 0, 46), 1))
            p.setBrush(QColor(button_ink(t['accent']) if self.isChecked() else '#ffffff'))
            p.drawRoundedRect(QRectF(21 if self.isChecked() else 5, 7, 14, 14), radius, radius)


def setting_row(title, control, help_text=''):
    row = QHBoxLayout()
    row.setSpacing(7)
    row.addWidget(QLabel(title))
    if help_text:
        row.addWidget(HelpDot(help_text, title))
    row.addStretch()
    row.addWidget(control)
    return row


def apply_skin_controls(dialog,t):
    for widget in (*dialog.findChildren(HelpDot),*dialog.findChildren(TabButton)):
        for name in ('forest','ocean','cosmos','industrial'):
            widget.setProperty(name,t['shell']==name)
        widget.update()


def control_styles(t):
    radius = control_radius(t)
    extra = ''
    if t['shell']=='industrial':
        extra = """
        QDialog, QWidget#shell {background:qlineargradient(x1:0,y1:0,x2:1,y2:.85,stop:0 #b6b6b2,stop:.52 #deddd5,stop:1 #b6b6b3);}
        QPushButton, QComboBox, QLineEdit, QSpinBox {background:#c5c4bd; border:1px solid #535655;
                    border-top-color:#eae8df; border-left-color:#f6f6ed; border-radius:2px;}
        QPushButton#primary, QPushButton#done, QPushButton#save, QPushButton#install {
           color:#f6f2dc; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #555658,stop:1 #1b1d1e);
           border:1px outset #161719; border-radius:2px;}
        QPushButton#segment:checked {background:#343536; color:#fff5dd; border-color:#121313;}
        QToolButton#help {border-radius:2px;color:#252628;border-color:#484748;}
        """
    if t['shell']=='forest':
        extra = """
        QScrollBar:vertical {width:5px; background:#102919; border:none;}
        QScrollBar::handle:vertical {background:#356445; min-height:20px; border-radius:0;}
        QScrollBar::handle:vertical:hover {background:#4e865b;}
        QPushButton, QComboBox, QSpinBox, QLineEdit {
            background:#143321; border:1px solid #4ea867; border-top-color:#78e88d;
            border-bottom-color:#08170e; border-radius:0px;}
        QPushButton#primary, QPushButton#done, QPushButton#save, QPushButton#install {
            background:#6ef087; color:#08170e; border:2px outset #45945c; border-radius:0px;}
        QPushButton#segment:checked {background:#2c5c3e; color:#eef9dc; border-color:#82f795;}
        QPushButton#tab:checked {color:#82f795; border-bottom-color:transparent;}
        QPushButton:hover, QComboBox:hover {border-color:#f6d56b;}
        """
    if t['shell']=='cosmos':
        extra = '''
        QPushButton, QComboBox {border-color:rgba(133,167,220,0.42)}
        QToolButton#help {border:1px solid #729ad4; color:#d1e1f9; border-radius:9px;}
        QPushButton#primary, QPushButton#done, QPushButton#save, QPushButton#install {color:#070a12;}
        QPushButton#primary:enabled {background:#b7d7ff; border-color:#d5e8ff;}
        QPushButton#primary:enabled:hover {background:#d7eaff;}
        QPushButton#primary:enabled:pressed {background:#8fb5e4;}
        QPushButton#primary:disabled {background:#263957; border-color:#364e71; color:#9eb4d1;}
        '''
    if t['shell']=='ocean':
        extra = '''
        QDialog, QWidget#shell {background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #dcf4ff,stop:0.10 #f2fafd,stop:1 #f2fafd);}
        QPushButton {border-color:rgba(11,111,168,0.35);}
        QPushButton#segment:checked {background:#d4ebf5;}
        QPushButton#tab:checked {border-bottom-color:transparent;}
        QPushButton#bubbleStep {border-radius:14px;background:#def3fc;border:1px solid #88bed4;}
        QPushButton#primary:pressed, QPushButton#done:pressed, QPushButton#save:pressed {background:#064c79;}
        '''
    c = QColor(t['accent'])
    ink = button_ink(t['accent'])
    tint = f'rgba({c.red()},{c.green()},{c.blue()},0.14)'
    return f"""
        QComboBox {{border:1px solid {t['dim']};border-radius:{radius}px;padding:5px 26px 5px 9px;}}
        QComboBox::drop-down {{border:none; width:22px; background:transparent;}}
        QComboBox::down-arrow {{image:none; width:0; height:0;}}
        QComboBox QAbstractItemView {{color:{t['fg']};background:{t['surface']};selection-color:{t['fg']};selection-background-color:{t['tile']};}}
        QPushButton#disclosure {{font-size:13px;font-weight:600;text-align:left;color:{t['fg']};
                                 border:0;background:transparent;padding:7px 6px;}}
        QPushButton#disclosure:hover, QPushButton#disclosure:focus {{background:{t['tile']};}}
        QToolTip {{background:{t['tooltip_bg']};color:#f2f3f5;border:1px solid {t['dim']};padding:6px 8px;}}
        QToolButton#help {{color:{t['muted']};background:transparent;border:1px solid {t['muted']};
                          border-radius:9px;font:600 11px 'Segoe UI';padding:0;}}
        QToolButton#help:hover, QToolButton#help:focus {{color:{t['accent']};border-color:{t['accent']}}}
        QCheckBox {{font:12px 'Microsoft YaHei UI';color:{t['fg']};spacing:5px;padding:3px 0;}}
        QCheckBox:disabled {{color:{t['muted']}}}
        QPushButton {{background:transparent;color:{t['fg']};border:1px solid {t['dim']};border-radius:{radius}px;
                      padding:5px 10px;min-height:16px;}}
        QPushButton:hover, QPushButton:focus {{border-color:{t['accent']}}}
        QPushButton#primary, QPushButton#done, QPushButton#save, QPushButton#install {{
            background:{t['accent']};border-color:{t['accent']};color:{ink};font-weight:600;padding:6px 16px;}}
        QPushButton#tab {{color:{t['muted']};background:transparent;border:0;border-radius:0;
                          border-bottom:2px solid transparent;padding:6px 3px;}}
        QPushButton#tab:!checked {{border-bottom:1px solid {t['dim']};padding-bottom:7px;}}
        QPushButton#tab:checked {{color:{t['accent']};border-bottom-color:{t['accent']};font-weight:600;}}
        QPushButton#tab:hover, QPushButton#tab:focus {{color:{t['fg']}}}
        QPushButton#link, QPushButton#limit {{color:{t['accent']};border:0;padding:3px 5px;background:transparent;}}
        QPushButton#link:hover, QPushButton#link:focus, QPushButton#limit:hover {{background:{tint}}}
        QPushButton#segment {{border-radius:{radius}px;padding:5px 6px;color:{t['muted']}}}
        QPushButton#segment:checked {{background:{tint};color:{t['accent']};border-color:{t['accent']}}}
        QPushButton#segment:focus, QPushButton#primary:focus {{border-color:{t['fg']}}}
        QPushButton:disabled, QPushButton#primary:disabled, QPushButton#save:disabled,
        QPushButton#link:disabled, QPushButton#segment:disabled, QPushButton#limit:disabled {{
            color:{t['faint']};border-color:{t['dim']};background:transparent;}}
        QPushButton#segment:checked:disabled {{color:{t['muted']};background:{tint};border-color:{t['muted']};}}
    """ + extra


# Primer Octicons mark-github-16, rendered at 3x for inline Qt text. See installer/THIRD-PARTY.md.
GITHUB_LIGHT = (
    "iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAYAAABXAvmHAAAACXBIWXMAAA9hAAAPYQGoP6dpAAAEVElEQVRogd2ZX4gVZRiH"
    "n++srun6r7TVUlGz6KKsCBOkmzBdjbDMgsgiCClSlKKICvKmuoguIxAq6Ka/kN1FaSRqJGRZWlYXJbsQSeWqtWtuWPp0MXNy"
    "OnvOzjdzzlmh383umXnf9/e8M2e+78z3BVogdQ6wFFgMXAHMBaYDXYDAH8ARoBf4BvgU2BFC+LkV/qWkXqBuVPdaTmfU3er9"
    "6uTRBO9SN6sDJcHr6aj6qDquneAd6gPq4RaC16pPvUcNrYafpX7WRvBa7VIvbBX8dbb3qjdSr7qwWfg71ZPnAL6qQfWWsvB3"
    "nUPwrE47QhN1HxZ1EbAbGF+q+9brBLAkhHCw9sSwBtSZwOfArFEAK6JeYHEIoT978D8NqB3Ax8CSBkVOA6vS/68F7gCuaRJs"
    "H7AV2E8ya78HVBrE7gSWhhCsHqhtYB3wykhmIYRFNTk9wIvAZSnAdyRX6zhwDDgDTAXOB+YAVwFjgIPAxhDCrpp6+4GrR2C4"
    "O4TwxrCj6nj1x5wH6s16FdVJ6gp16gjGWZ/r1brPl/puDkOv2lmNz96qTcDsHP+BegdDCIMhhG0hhN/yGgghDIUQPgkhDDUI"
    "OZlTYh6wofqhAqBOAZ7IMwfa91vlrGJGvqfUSXD2Dqwi+Y7maW5ZqgK6JCJmGnAznG3g1sjiF5chipXJj7jc5yjV6mrSOJMp"
    "O0bL2kafSl0WyfK72ol6U2TCjnbDZ5rYHsm0sgL0RNZ9qZ3QJb16KsCVEYEC28rzFNZ2kgkwTwsrwPyIwL4QwvHmmOIVQhgA"
    "DkWEzq8A3RGBPzWHVEq/RMR0V4CJ7SZpo7oqwKmIwJi71GrFeJ6qAEcjAheYTt2jodRrQUTo0QrQnxsGHcDypqiKaUXqmaf+"
    "CsmSX4weLM9TWLFe/RXgQGTwcnVpSaBoqSuBGyPDD6LeFjlta7JyNq2N8DPMf6nKag1qd4EE1T22YTFWna5+UYDjjDq9mvxl"
    "wSa+Vi9vIfwi9VBBhv3ZAhtG6PJI+rdWQ+ozasyLUCPwueoW9e+C8KqbsoUmqydqAvap3en5merbDQqdVF9X16oL1EZLIqjn"
    "mVztTeq2kuCmrFNqi2+pCTqsPq3OTs93qFtzCn+kTshpIG/VIUYv1ys+w+Qtp1Z9prOw2qnuLAOf8Zmg/tAE/AmTLa26xR9p"
    "kPRkJqbeaLHVBus8DXzubaKBx0cqPEb9qk5Sv5mhUx2rrlEfVm+IBc/kd6mnSsB/q47NK36peqxO8rNFQXN8DhSEHzR2w0Pt"
    "cfgI8ZctXJUw/sVdk2E8dunnX4P1Dh//h9SHzLuNcfU/KNDAY2VN1lr/u/qr+o76gvqq+n2bGjitri8FnzFaacTCVxsa+FO9"
    "vSn4jNk89cNRbGCfze5QNjBdZ7Kr3ooG3m9w1TerY1oOnzGeaPIg92WM95ao81wmf0B9Xr2oaJ3SW/rpVVpNsm30Wggh9tW0"
    "mt8J3JcyvBWzOfK/1D+nphj5g8boUgAAAABJRU5ErkJggg=="
)
GITHUB_DARK = (
    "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"
    "TkSuQmCC"
)
