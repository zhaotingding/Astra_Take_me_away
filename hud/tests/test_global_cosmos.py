"""Native click-through, temporary settings and drawing checks for the Codex preview."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from statistics import median
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QRect, Qt, QEvent, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QPushButton, QWidget

from global_cosmos import SkyFrame, paint_sky
from global_view import client_frame
from native_window import foreground_window, windows_dll
from sky_atlas import BEIJING, J2000, NAMES, catalog, project, sidereal_angle, sky_axes


WINTER = 1798551000  # 北京时间 2026-12-29 21:30


class SkyTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_global_black_preserves_native_color_and_matches_panel_base(self):
        from skin_cosmos import shell
        from skins import hud_theme

        panel = QImage(379, 619, QImage.Format_RGB32)
        panel.fill(0xff000003)
        with QPainter(panel) as p:
            shell(p, 379, 619, hud_theme('cosmos'), False, False, (578, 578))
        window = QImage(1920, 1032, QImage.Format_RGB32)
        window.fill(0xff000003)
        with QPainter(window) as p:
            paint_sky(p, 1920, 1032, timestamp=WINTER)

        # 全窗各区都使用原生底色，面板顶部的局部辉光不再扩展到正文。
        def tone(image, y):
            w, h = image.width(), image.height()
            crop = image.copy(w//4, int(y*h), w//2, h//6)
            pixels = bytes(crop.constBits())
            return [median(pixels[c::4]) for c in range(3)]

        for y in (.20, .40, .60):
            self.assertEqual(tone(window, y), [3,0,0])  # BGRA
        self.assertEqual(tone(window,.60),tone(panel,.60))

    def test_only_sparse_stars_stand_out_above_the_reading_column(self):
        image = QImage(1920, 1032, QImage.Format_RGB32)
        image.fill(0xff181818)
        with QPainter(image) as p:
            # 亮星随时刻移入移出，选用已有亮星经过北侧的观测时刻。
            paint_sky(p, image.width(), image.height(), timestamp=WINTER+4*3600)
        # 在标题和正文之间检查合成后的亮星，避开边缘装饰。
        sky = image.copy(570, 65, 774, 110)
        green = bytes(sky.constBits())[1::4]
        bright = sum(value > 120 for value in green)
        self.assertGreater(bright, 0)
        self.assertLess(bright, len(green)//1000)

    def test_faint_stars_cover_sidebar_reading_column_and_composer(self):
        for width, height in ((480,340), (1100,740), (1920,1032)):
            image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                paint_sky(p,width,height,timestamp=WINTER)
            # 星空各区只保留星点、连线和局部辉光。
            for name, x, y, w, h in (('sidebar', .05, .34, .11, .22),
                                      ('text', .30, .20, .40, .48),
                                      ('input', .32, .78, .42, .12)):
                with self.subTest(zone=name, size=(width,height)):
                    crop = image.copy(int(width*x), int(height*y), int(width*w), int(height*h))
                    alpha = bytes(crop.constBits())[3::4]
                    floor = min(alpha)
                    self.assertGreater(alpha.count(0), len(alpha)*.90)
                    self.assertLessEqual(max(alpha), 85 if name == 'sidebar' else 64)
                    self.assertGreater(sum(a > floor+9 for a in alpha), len(alpha)//1500)
            # 四周边缘仍只有稀疏星光，不能在宿主客户区外圈画连续的月面或亮白描边。
            for edge_box in ((width//4, 0, width//2, 4),
                             (0, height//4, 4, height//2),
                             (width-4, height//4, 4, height//2),
                             (width//4, height-8, width//2, 8)):
                edge = image.copy(*edge_box)
                alpha = bytes(edge.constBits())[3::4]
                self.assertEqual(min(alpha), 0)
                self.assertGreater(alpha.count(0), len(alpha)*.85)
                self.assertLess(max(alpha), 90)

    def test_catalog_and_sidereal_rotation(self):
        stars, lines = catalog()
        self.assertEqual(len(stars), 25791)
        self.assertEqual(len(lines), 88)
        self.assertEqual(set(lines), set(NAMES))
        for edges in lines.values():
            self.assertTrue(edges)
            self.assertEqual(len(edges), len({tuple(sorted(edge)) for edge in edges}))
            for a,b in edges:
                self.assertTrue(stars[a][-1] and stars[b][-1])
        self.assertAlmostEqual(sidereal_angle(J2000,0), 280.46061837)
        initial = sidereal_angle(WINTER,116.4)
        self.assertAlmostEqual(sidereal_angle(WINTER+86164.09,116.4), initial, places=4)
        self.assertAlmostEqual(sidereal_angle(WINTER+86400,116.4)-initial, .985647, places=5)

    def test_sky_orientation_horizon_and_angular_scale(self):
        # J2000 的零时角赤道天顶；东侧 90 度在左边，北极在上，背面恒星不可见。
        site = (0,360-sidereal_angle(J2000,0))
        west,south,up = sky_axes(J2000,*site)
        for actual,expected in zip((west,south,up), ((0,-1,0),(0,0,-1),(1,0,0))):
            for a,b in zip(actual,expected):
                self.assertAlmostEqual(a,b)
        stars = [(x,y,z,2.,0.,True) for x,y,z in
                 ((1,0,0),(.8,.6,0),(.8,0,.6),(-1,0,0))]
        with patch('sky_atlas.catalog', return_value=(stars,{'Ori':[[0,1],[0,2],[1,3]]})):
            dots,figures = project(J2000,site,800,600)
            self.assertEqual(len(dots),3)
            self.assertEqual(len(figures['Ori']),2)
            self.assertAlmostEqual(dots[0][0],400)
            self.assertAlmostEqual(dots[1][0],400-500/3)
            self.assertAlmostEqual(dots[2][1],300-500/3)
            self.assertAlmostEqual(figures['Ori'][0][2],dots[1][0])
        winter, figures = project(WINTER, BEIJING, 1920, 1032)
        self.assertIn('Ori', figures)
        self.assertNotIn('Cru', figures)
        self.assertGreater(sum(576 < x < 1344 and 206 < y < 702 for x,y,_,_ in winter),2000)
        self.assertNotIn('Ori', project(WINTER+43200, BEIJING, 1920, 1032)[1])

    def test_hidden_lines_keep_exact_star_field_and_independent_labels(self):
        def render(lines,labels):
            image = QImage(960,600,QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                counts = paint_sky(painter,960,600,timestamp=WINTER,lines=lines,labels=labels)
            return image,counts
        dots,figures = project(WINTER,BEIJING,960,600)
        stars,counts = render(False,False)
        self.assertEqual(counts,(len(dots),len(figures)))
        self.assertNotEqual(stars,render(True,False)[0])
        self.assertNotEqual(stars,render(False,True)[0])
        with patch('global_cosmos.project',return_value=(dots,{})):
            self.assertEqual(stars,render(False,False)[0])

    def test_sky_catalog_retained_on_suspend_and_released_after_dispose(self):
        sky = SkyFrame()
        try:
            catalog()
            sky.suspend()
            self.assertEqual(catalog.cache_info().currsize,1)
        finally:
            sky.dispose()
        self.assertEqual(catalog.cache_info().currsize,0)

    def test_chart_refresh_and_location_changes(self):
        sky = SkyFrame()
        sky.resize(880,560)
        try:
            with patch('global_cosmos.time.time', return_value=WINTER):
                sky._sync_chart(BEIJING, False, False, True)
                sky.pending.result(timeout=5)
                sky._sync_chart(BEIJING, False, False, True)
                base = sky.chart
                self.assertIsNotNone(base)
                self.assertIsNone(sky.pending)
                sky._sync_chart(BEIJING, False, False, False, lines=False)
                sky.pending.result(timeout=5)
                sky._sync_chart(BEIJING, False, False, False, lines=False)
                self.assertNotEqual(sky.chart,base)
                self.assertEqual(sky.chart_key[2],WINTER)
                self.assertIsNone(sky.pending)
                sky._sync_chart(BEIJING, True, False, True)
                sky.pending.result(timeout=5)
                sky._sync_chart(BEIJING, True, False, True)
                self.assertNotEqual(sky.chart, base)
            with patch('global_cosmos.time.time', return_value=WINTER+3600):
                sky._sync_chart(BEIJING, True, False, False)
                self.assertIsNone(sky.pending)
                sky._sync_chart(BEIJING, True, False, True)
                sky.pending.result(timeout=5)
                sky._sync_chart((-32,151), False, False, True)
                sky.pending.result(timeout=5)
                sky._sync_chart((-32,151), False, False, True)
                self.assertEqual(sky.chart_key[2:4], (WINTER+3600,(-32,151)))
                self.assertNotEqual(sky.chart,base)
        finally:
            sky.dispose()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_resize_keeps_cached_sky_until_settled_even_with_motion_off(self):
        sky=SkyFrame()
        try:
            sky.resize(960,600)
            def sync():sky._sync_chart(BEIJING,False,False,False)
            sync()
            sky.pending.result(timeout=5)
            sync()
            original=sky.chart
            for w in range(970,1101,10):
                sky.resize(w,600)
                sync()
                self.assertIsNone(sky.pending)
                self.assertIs(sky.chart,original)
            sky.resize_until=0
            sync()
            sky.pending.result(timeout=5)
            sync()
            self.assertEqual(sky.chart.size(),sky.size())
            self.assertIsNone(sky.pending)
        finally:
            sky.dispose()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_random_passes_are_spaced_and_stable_during_motion(self):
        sky = SkyFrame()
        meteor = sky.meteor
        meteor.rng.seed(79)
        passes = []
        try:
            for now in range(0, 1800, 60):
                meteor._start_pass(now)
                delay = meteor.next_at-now
                self.assertTrue(22 <= delay <= 48)
                passes.append((meteor.x, meteor.y, meteor.rightward, meteor.span, meteor.slope,
                               meteor.scale_factor, meteor.brightness, meteor.timeline.duration(), delay))
                meteor.stop()
            for values in zip(*passes):
                self.assertGreater(len(set(values)), 1)
            self.assertEqual({int(y*3) for _,y,*_ in passes}, {0,1,2})
        finally:
            sky.dispose()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name == 'nt','Windows client area')
    def test_native_input_visibility_reposition_and_restore(self):
        from hud_fixtures import expose_test_host
        from hud_qt import _qt_host_frame
        host = QWidget(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowDoesNotAcceptFocus)
        host.setAttribute(Qt.WA_ShowWithoutActivating)
        screen = self.app.primaryScreen().availableGeometry()
        host.setGeometry(screen.left()+50,screen.top()+60,740,476)
        sky = SkyFrame()
        try:
            host.show()
            self.app.processEvents()
            hwnd = int(host.winId())
            owner = dict(hwnd=hwnd,pid=os.getpid())
            self.assertIsNone(client_frame(dict(owner,pid=os.getpid()+1)))
            previous = foreground_window()
            expose_test_host(hwnd)
            user = windows_dll('user32')
            user.WindowFromPoint.argtypes = [wintypes.POINT]
            user.WindowFromPoint.restype = wintypes.HWND
            with patch('global_cosmos.motion_allowed',return_value=True):
                meteor = sky.meteor
                meteor.rng.seed(17)
                meteor.next_at = 0
                for width, height in ((740,476), (612,391)):
                    host.resize(width,height)
                    host.move(host.x()+10, host.y()+10)
                    self.app.processEvents()
                    native = client_frame(owner)
                    local = _qt_host_frame(native, self.app.screens())
                    area = QRect(local['x'],local['y'],local['width'],local['height'])
                    sky.sync(area, hwnd, True)
                    path = meteor.geometry()
                    sky.sync(area, hwnd, True)
                    self.assertEqual(path, meteor.geometry())
                    self.app.processEvents()
                    self.assertEqual(sky.geometry(), area)
                    self.assertTrue(meteor.isVisible())
                    self.assertTrue(area.contains(meteor.geometry()))
                    self.assertEqual(previous, foreground_window())
                    self.assertEqual(user.GetWindow(hwnd, 3), int(sky.winId()))
                    self.assertEqual(user.GetWindow(int(sky.winId()), 3), int(meteor.winId()))
                    for window in (sky,meteor):
                        handle = int(window.winId())
                        flags = user.GetWindowLongPtrW(handle,-20)
                        self.assertEqual(flags & 0x08080020, 0x08080020)
                        self.assertFalse(flags & 8)
                    for x,y in ((4,25), (native['width']//2,9),(12,native['height']-4),
                                (native['width']//2,native['height']//2),
                                (native['width']//2,native['height']*4//5)):
                        self.assertEqual(user.WindowFromPoint(wintypes.POINT(native['x']+x,native['y']+y)),hwnd)
                meteor.timeline.setCurrentTime(meteor.timeline.duration()//2)
                frame = meteor.grab().toImage().convertToFormat(QImage.Format_ARGB32)
                self.assertGreater(max(bytes(frame.constBits())[3::4]), 50)
                interrupted = time.monotonic()
                sky.sync(area, hwnd, False)
                self.assertGreaterEqual(meteor.next_at, interrupted + 4)
                self.assertLessEqual(meteor.next_at, time.monotonic() + 10)
                self.assertFalse(meteor.isVisible())
                self.assertEqual(meteor.timeline.state(), meteor.timeline.State.NotRunning)
                sky.sync(area, hwnd, True)
                self.assertFalse(meteor.isVisible())
                host.showMinimized()
                self.app.processEvents()
                self.assertIsNone(client_frame(owner))
                sky.suspend()
                self.assertFalse(sky.isVisible())
        finally:
            sky.dispose()
            host.close()
            host.deleteLater()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name == 'nt','Windows client area')
    def test_global_sky_settings_are_independent_of_ui_skin(self):
        from hud_qt import QtHUDWindow
        from skins import read_preferences
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            w=QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
            try:
                w.meter.home.mkdir(exist_ok=True)
                (w.meter.home/'config.toml').write_text('[desktop]\n')
                w.set_skin('ocean')
                def global_menu(menu):
                    themes = next(a.menu() for a in menu.actions() if a.text()==w.ui('外观主题'))
                    return next(a.menu() for a in themes.actions() if a.text()==w.ui('Codex 全局主题'))
                for opening in (True,False):
                    menu=w._build_context_menu()
                    actions = {a.text(): a for a in global_menu(menu).actions()}
                    self.assertEqual(actions[w.ui('星空典藏')].isChecked(),not opening)
                    actions[w.ui('星空典藏' if opening else '关闭')].trigger()
                    self.assertEqual(w.skin,'ocean')
                    prefs=read_preferences(w.preferences_path)
                    self.assertEqual(prefs['skin'],'ocean')
                    self.assertEqual(prefs['global_theme'],'cosmos' if opening else 'off')
                    menu.deleteLater()
                w.set_skin('industrial')
                w.set_global_view('cosmos')
                menu=w._build_context_menu()
                submenu=global_menu(menu)
                labels=next(a for a in submenu.actions() if a.text()==w.ui('显示星座名称'))
                lines=next(a for a in submenu.actions() if a.text()==w.ui('显示星座连线'))
                self.assertTrue(lines.isChecked())
                lines.trigger()
                self.assertFalse(lines.isChecked())
                self.assertFalse(labels.isChecked())
                labels.trigger()
                place=next(a for a in submenu.actions() if a.text()==w.ui('星图观测地…'))
                values=[]
                def edit():
                    dialog = self.app.activeModalWidget()
                    fields = dialog.findChildren(QDoubleSpinBox)
                    values.append([f.value() for f in fields])
                    for field,value in zip(fields,(-33.87,151.21)):
                        field.setValue(value)
                    next(b for b in dialog.findChildren(QPushButton) if b.objectName()=='save').click()
                QTimer.singleShot(50,edit)
                place.trigger()
                self.assertEqual(values,[list(BEIJING)])
                menu.deleteLater()
                w.set_scale(1.25)
                self.assertEqual(read_preferences(w.preferences_path)['skin'],'industrial')
                options=read_preferences(w.preferences_path)['display']
                self.assertTrue(options['sky_labels'])
                self.assertFalse(options['sky_lines'])
                self.assertTrue(options.get('global_motion',True))
                self.assertEqual(options['sky_location'],[-33.87,151.21])
                w.set_skin('forest')
                self.assertIsInstance(w.global_view,SkyFrame)
                self.assertEqual(read_preferences(w.preferences_path)['skin'],'forest')
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)
