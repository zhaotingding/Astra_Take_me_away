"""Ocean layout, pointer passthrough and global view switching on the Qt HUD."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from global_ocean import OceanFrame, WAVE_HEIGHT, render_ocean
from global_view import PALETTES, client_frame
from native_window import foreground_window, windows_dll


class OceanTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_resize_debounces_water_and_rejects_stale_worker_image(self):
        sea = OceanFrame()
        try:
            with patch('global_ocean.render_ocean',wraps=render_ocean) as render:
                sea.resize(960,600)
                sea._sync_water()
                sea.pending.result(timeout=5)
                sea._sync_water()
                water=sea.water
                for width in range(970,1101,10):
                    sea.resize(width,600)
                    sea._sync_water()
                    self.assertIs(sea.water,water)
                self.assertEqual(render.call_count,1)
                sea.resize_until=0
                sea._sync_water()
                sea.pending.result(timeout=5)
                sea.night=True
                sea._sync_water()
                self.assertIs(sea.water,water)
                sea.pending.result(timeout=5)
                sea._sync_water()
                self.assertEqual(sea.water,render_ocean(1100,600,True))
                self.assertIsNone(sea.pending)
        finally:
            sea.dispose()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_horizon_between_toolbar_and_title(self):
        for w,h in ((460,320), (1100,740), (1920,1032)):
            with self.subTest(width=w):
                layer = render_ocean(w,h)
                x = round(w*.495)
                # 太阳上半部露出海面，白色浪尖横穿太阳下缘，下面还有独立的细浪。
                gold = [layer.pixelColor(i,40) for i in range(x-24,x+25)]
                self.assertGreaterEqual(sum(c.red()-c.blue()>55 for c in gold),32)
                for y in (range(46,53), range(54,61)):
                    whites = [layer.pixelColor(x,j) for j in y]
                    self.assertTrue(any(c.red()>235 and c.blue()>235 and c.alpha()>90 for c in whites))
                # 左右控件和标题行不叠加强光。
                for left in (0, w-w//6):
                    strip = layer.copy(left,0,w//6,64)
                    self.assertLessEqual(max(bytes(strip.constBits())[3::4]),20)

    def test_sun_water_sand_and_readable_centre(self):
        for w,h in ((460,320), (1100,740), (1920,1032)):
            with self.subTest(width=w):
                layer = render_ocean(w,h)
                self.assertEqual(layer, render_ocean(w,h))
                # 保留轻微的水深变化，但不让光束和波峰洗白标题、正文或输入框。
                centre = layer.copy(w//4,WAVE_HEIGHT,w//2,int(.84*h)-WAVE_HEIGHT)
                self.assertLessEqual(max(bytes(centre.constBits())[3::4]), 50)
                seabed = layer.copy(w//4,int(.84*h),w//2,h-int(.84*h)-20)
                self.assertLessEqual(max(bytes(seabed.constBits())[3::4]), 58)
                tabs = layer.copy(int(w*.09),64,int(w*.82),52)
                self.assertLessEqual(max(bytes(tabs.constBits())[3::4]), 20)
                edge = layer.copy(0,70,int(w*.08),h//2)
                self.assertTrue(any(bytes(edge.constBits())[3::4]))
                canvas = QImage(w,h,QImage.Format_RGB32)
                canvas.fill(QColor(PALETTES['ocean']['surface']))
                with QPainter(canvas) as p:
                    p.drawImage(0,0,layer)
                sun = canvas.pixelColor(round(w*.495),42)
                water = canvas.pixelColor(w//2,h//2)
                sand = canvas.pixelColor(w//2,h-3)
                self.assertGreater(sun.red(), sun.blue())
                self.assertGreater(water.blue(), water.red())
                self.assertGreater(water.lightness(), 185)
                self.assertGreater(sand.red(), sand.blue())
                # 小窗的账号行占据部分深水采样点，单独测量其下方的原始渐变和光束。
                with patch('global_ocean._clear_account_row'):
                    canvas.fill(QColor(PALETTES['ocean']['surface']))
                    with QPainter(canvas) as p:
                        p.drawImage(0,0,render_ocean(w,h))
                def row_red(y):
                    xs = range(45,75)
                    return sum(canvas.pixelColor(round(w*x/100),round(h*y)).red()
                               for x in xs)/len(xs)
                shallow, middle, deep = map(row_red,(.20,.52,.90))
                self.assertGreater(shallow-middle, 7)
                self.assertGreater(middle-deep, 19)
                self.assertGreater(shallow-deep, 35)
                self.assertGreater(canvas.pixelColor(w//3,round(h*.90)).blue()-deep,60)
                self.assertLess(canvas.pixelColor(w-4,round(h*.90)).red(),deep)
                # 取光束之间的浅水和两侧水色，校验与完整浮窗的三个参考色一致。
                for x,depth,ink in ((w//3,.16,'#D5F7FC'),(w-8,.47,'#8EDDEA'),(w-4,.83,'#53B3D3')):
                    actual = canvas.pixelColor(x,round(WAVE_HEIGHT+(h-WAVE_HEIGHT)*depth))
                    for a,b in zip(actual.getRgb(),QColor(ink).getRgb()):
                        self.assertAlmostEqual(a,b,delta=2)
                # 宽光带向左下方移动，接近海床时淡出。
                def sunlight(depth):
                    y = round(WAVE_HEIGHT+(h-WAVE_HEIGHT)*depth)
                    return canvas.pixelColor(round(w*.38),y).red()-canvas.pixelColor(round(w*.64),y).red()
                self.assertLess(sunlight(.06),-2)
                self.assertGreater(sunlight(.33),7)
                self.assertLessEqual(abs(sunlight(.94)),1)

    def test_account_name_and_avatar_are_not_covered_by_sand(self):
        for w,h in ((460,320),(1100,740),(1920,1032)):
            layer = render_ocean(w,h)
            name = layer.copy(4,h-45,222,37)
            self.assertFalse(any(bytes(name.constBits())[3::4]),w)
            self.assertGreater(layer.pixelColor(80,h-2).alpha(),150)

    def test_underwater_text_contrast_after_compositing(self):
        from transparent import contrast
        layer = render_ocean(1100,740)
        def painted(field):
            image = QImage(layer.size(),QImage.Format_RGB32)
            image.fill(QColor(PALETTES['ocean'][field]))
            with QPainter(image) as painter:
                painter.drawImage(0,0,layer)
            return image
        bg = painted('surface')
        text = painted('ink')
        for y in range(64,720,11):
            for x in range(240,860,17):
                ratio = contrast(text.pixelColor(x,y).name(),bg.pixelColor(x,y).name())
                self.assertGreaterEqual(ratio,6,(x,y))

    def test_blue_body_green_links_and_original_sea_background(self):
        from skins import hud_theme
        from transparent import contrast
        sea = PALETTES['ocean']
        hud = hud_theme('ocean')
        self.assertEqual(sea['surface'],'#D5F7FC')
        # 全局强调色与原生速率曲线一致，小浮窗的细字独立保持深绿。
        self.assertEqual(sea['ink'],hud['fg'])
        self.assertEqual(sea['accent'],'#26BD76')
        self.assertGreaterEqual(contrast(hud['accent'],hud['surface']),4.5)
        blue, green = QColor(sea['ink']), QColor(sea['accent'])
        self.assertGreater(blue.blue(),blue.green()+25)
        self.assertGreater(green.green(),green.blue()+25)
        self.assertGreater(contrast(sea['ink'],sea['surface']),5)
        self.assertGreater(contrast(sea['accent'],sea['surface']),2)

    def test_fish_cross_each_way_and_hold_their_formation(self):
        sea = OceanFrame()
        school = sea.school
        school.rng.seed(31)
        directions, sizes, durations = set(), set(), set()
        try:
            for width,height in ((460,320),(1920,1032)):
                area = school.host_area = QRect(-width,-58,width,height)
                for _ in range(12):
                    school._start_pass(100)
                    school.timeline.setPaused(True)
                    directions.add(school.rightward)
                    sizes.add(len(school.fish))
                    duration = school.timeline.duration()
                    durations.add(duration)
                    self.assertTrue(16 <= school.next_at-100-duration/1000 <= 32)
                    fish = list(school.fish)
                    for step in range(21):
                        frame = school._area(step/20)
                        self.assertTrue(area.contains(frame))
                        if step == 0:
                            self.assertEqual(frame.left() if school.rightward else frame.right(),
                                             area.left() if school.rightward else area.right())
                        if step == 20:
                            self.assertEqual(frame.right() if school.rightward else frame.left(),
                                             area.right() if school.rightward else area.left())
                        school._advance(step/20)
                    self.assertEqual(school.fish,fish)
                    self.assertEqual(school.windowOpacity(),0)
                    school.stop()
            self.assertEqual(directions,{True,False})
            self.assertEqual(sizes,{2,3,4,5})
            self.assertGreater(len(durations),3)
        finally:
            sea.dispose()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name=='nt', 'Windows preview menu')
    def test_global_themes_have_their_own_menu_and_relevant_controls(self):
        from hud_qt import QtHUDWindow
        from skins import read_preferences
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
            try:
                w.meter.home.mkdir(exist_ok=True)
                (w.meter.home/'config.toml').write_text('[desktop]\n')
                w.set_skin('forest')
                for click, expected in (('ocean','ocean'), ('cosmos','cosmos'),
                                        ('ocean','ocean'), ('off','off')):
                    menu = w._build_context_menu()
                    view = next(a.menu() for a in menu.actions() if a.text()==w.ui('视图'))
                    parent = next(a.menu() for a in menu.actions() if a.text()==w.ui('外观主题'))
                    scenes = next(a.menu() for a in parent.actions() if a.text()==w.ui('Codex 全局主题'))
                    actions = {a.text(): a for a in scenes.actions() if not a.isSeparator()}
                    self.assertFalse(set(actions).intersection(a.text() for a in view.actions()))
                    entries = {key: actions[w.ui(name)] for key,name in
                               [('ocean','海洋世界'),('cosmos','星空典藏'),('off','关闭')]}
                    self.assertEqual(w.ui('显示星座名称') in actions, w.global_theme=='cosmos')
                    self.assertEqual([k for k,a in entries.items() if a.isChecked()],
                                     [w.global_theme])
                    entries[click].trigger()
                    self.assertEqual(w.skin,'forest')
                    self.assertEqual(bool(w.global_view),expected!='off')
                    self.assertEqual(read_preferences(w.preferences_path)['global_theme'],expected)
                    menu.deleteLater()
                w.set_global_view('ocean')
                w.set_scale(1.25)
                self.assertEqual(read_preferences(w.preferences_path)['skin'],'forest')
                w.set_skin('industrial')
                self.assertIsInstance(w.global_view,OceanFrame)
                self.assertEqual(read_preferences(w.preferences_path)['skin'],'industrial')
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name=='nt','Windows layered windows')
    def test_static_layer_survives_buffer_release_resize_hide_and_restore(self):
        from PySide6.QtTest import QTest
        from hud_fixtures import expose_test_host
        from hud_qt import _qt_host_frame

        class Host(QWidget):
            def paintEvent(self, event):
                with QPainter(self) as p:
                    p.fillRect(self.rect(),QColor(16,48,80))

        host = Host(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        host.setAttribute(Qt.WA_ShowWithoutActivating)
        screen = self.app.primaryScreen().availableGeometry()
        host.setGeometry(screen.left()+30,screen.top()+50,358,210)
        sea = OceanFrame()
        user, gdi = windows_dll('user32'), windows_dll('gdi32')
        user.GetDC.argtypes = [wintypes.HWND]
        user.GetDC.restype = wintypes.HDC
        user.ReleaseDC.argtypes = [wintypes.HWND,wintypes.HDC]
        user.WindowFromPoint.argtypes = [wintypes.POINT]
        user.WindowFromPoint.restype = wintypes.HWND
        gdi.GetPixel.argtypes = [wintypes.HDC,ctypes.c_int,ctypes.c_int]
        gdi.GetPixel.restype = ctypes.c_uint32

        def follow():
            self.app.processEvents()
            frame = _qt_host_frame(client_frame(owner),self.app.screens())
            sea.follow(QRect(frame['x'],frame['y'],frame['width'],frame['height']),hwnd)

        def sample():
            # 只取本测试宿主内三个已核对归属的点，不保存屏幕图像。
            QTest.qWait(60)
            b = client_frame(owner)
            colors = set()
            dc = user.GetDC(None)
            try:
                for f in (.2,.5,.85):
                    x,y = b['x']+int(b['width']*f),b['y']+int(b['height']*f)
                    self.assertEqual(user.WindowFromPoint(wintypes.POINT(x,y)),hwnd)
                    colors.add(gdi.GetPixel(dc,x,y))
            finally:
                user.ReleaseDC(None,dc)
            self.assertNotIn(0xffffffff, colors)
            self.assertEqual(len(colors),1)
            return colors.pop()

        try:
            host.show()
            self.app.processEvents()
            hwnd = int(host.winId())
            owner = dict(hwnd=hwnd,pid=os.getpid())
            expose_test_host(hwnd)
            base = sample()
            follow()
            self.assertEqual(sample(),base)
            sea.water = QImage(sea.size(),QImage.Format_ARGB32_Premultiplied)
            sea.water.fill(QColor(0,255,0,128))
            from global_view import _draw_background
            modes = []
            def observe(painter,bounds,image):
                modes.append(painter.compositionMode())
                _draw_background(painter,bounds,image)
            with patch('global_view._draw_background',side_effect=observe):
                sea.refresh_background()
            self.assertEqual(modes,[QPainter.CompositionMode_SourceOver])
            blended = sample()
            self.assertNotEqual(blended,base)
            host.resize(420,285)
            follow()
            self.assertEqual(sample(),blended)
            host.move(host.x()+10,host.y()+10)
            follow()
            self.assertEqual(sample(),blended)
            sea.suspend()
            self.assertEqual(sample(),base)
            follow()
            self.assertEqual(sample(),blended)
            sea.water.fill(Qt.transparent)
            sea.refresh_background()
            self.assertEqual(sample(),base)
        finally:
            sea.dispose()
            host.close()
            host.deleteLater()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name=='nt','Windows click-through')
    def test_school_moves_without_repainting_water_or_intercepting_mouse(self):
        from hud_fixtures import expose_test_host
        from hud_qt import _qt_host_frame
        host = QWidget(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
        host.setAttribute(Qt.WA_ShowWithoutActivating)
        screen = self.app.primaryScreen().availableGeometry()
        host.setGeometry(screen.left()+30, screen.top()+50, 750, 480)
        sea = OceanFrame()
        try:
            host.show()
            self.app.processEvents()
            hwnd = int(host.winId())
            user = windows_dll('user32')
            user.WindowFromPoint.argtypes = [wintypes.POINT]
            user.WindowFromPoint.restype = wintypes.HWND
            initial = foreground_window()
            expose_test_host(hwnd)
            with patch('global_ocean.motion_allowed',return_value=True):
                for w,h in ((750,480),(600,370)):
                    host.resize(w,h)
                    host.move(host.x()+12,host.y()+7)
                    self.app.processEvents()
                    native = client_frame(dict(hwnd=hwnd,pid=os.getpid()))
                    frame = _qt_host_frame(native,self.app.screens())
                    area = QRect(frame['x'],frame['y'],frame['width'],frame['height'])
                    sea.school.next_at = 0
                    sea.sync(area,hwnd,True)
                    if sea.water is not None:
                        self.assertNotEqual(sea.water.size(),area.size())
                        sea.resize_until = 0
                        sea._sync_water()
                    sea.pending.result(timeout=5)
                    sea.sync(area,hwnd,True)
                    self.app.processEvents()
                    self.assertEqual(sea.geometry(),area)
                    self.assertTrue(sea.school.isVisible())
                    self.assertEqual(sea.water.size(),area.size())
                    self.assertEqual(user.GetWindow(hwnd,3),int(sea.winId()))
                    self.assertEqual(user.GetWindow(int(sea.winId()),3),int(sea.school.winId()))
                    start = sea.school.geometry()
                    with patch('global_ocean.render_ocean',wraps=render_ocean) as redraw:
                        # 防止已排队的计时事件在 processEvents 中把手动定位的中间帧重置到开头。
                        timeline = sea.school.timeline
                        self.assertEqual(timeline.state(),timeline.State.Running)
                        timeline.setPaused(True)
                        timeline.setCurrentTime(timeline.duration()//2)
                        self.app.processEvents()
                        self.assertEqual(timeline.currentTime(),timeline.duration()//2)
                        self.assertNotEqual(sea.school.geometry(),start)
                        self.assertTrue(area.contains(sea.school.geometry()))
                        self.assertLessEqual(abs(sea.school.geometry().center().x()-area.center().x()),1)
                        self.assertLessEqual(sea.school.windowOpacity(),.28)
                        timeline.setCurrentTime(round(timeline.duration()*.90))
                        self.assertGreater(sea.school.windowOpacity(),.50)
                        self.assertGreater(abs(sea.school.x()-start.x()),area.width()*.60)
                        redraw.assert_not_called()
                    self.assertEqual(foreground_window(),initial)
                    for layer in (sea,sea.school):
                        flags = user.GetWindowLongPtrW(int(layer.winId()),-20)
                        self.assertEqual(flags & 0x08080020, 0x08080020)
                        self.assertFalse(flags & 8)
                        pt = layer.geometry().center()-area.topLeft()
                        hit = wintypes.POINT(native['x']+round(pt.x()*native['width']/w),
                                             native['y']+round(pt.y()*native['height']/h))
                        self.assertEqual(user.WindowFromPoint(hit),hwnd)
                    sea.sync(area,hwnd,False)
                    self.assertLessEqual(sea.school.next_at, time.monotonic() + 2)
                    self.assertFalse(sea.school.isVisible())
                    self.assertEqual(sea.school.timeline.state(),sea.school.timeline.State.NotRunning)
                sea.sync(None,hwnd,True)
                self.assertFalse(sea.isVisible())
        finally:
            sea.dispose()
            host.close()
            host.deleteLater()
            self.app.sendPostedEvents(None,QEvent.DeferredDelete)
