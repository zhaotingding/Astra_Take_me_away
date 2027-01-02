"""Exercise mouse gestures, animation and host polling together on a real Qt HUD."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from placement import OverlayPlacement
from skins import read_preferences

if importlib.util.find_spec('PySide6'):
    from PySide6.QtCore import QLocale, QEvent, QPoint, QPointF, Qt, QTimer
    from PySide6.QtGui import QMouseEvent, QImage, QPainter
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from shiboken6 import isValid
    from hud_qt import QtHUDWindow
    from hud_fixtures import record_painters


@unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
class HUDInteractionTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        # Existing label and menu assertions exercise the Chinese UI on every host.
        with patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')):
            self.w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
        self.addCleanup(self.w.meter.db.close)
        self.addCleanup(self.dispose_window)
        w = self.w
        # 交互用例默认覆盖全部可选模块，新装默认值另用空资料目录验证。
        w.display_options['full'] = []
        # Keep the synthetic monitor away from real screens so Windows cannot change the test window's DPI.
        host_height = 1104
        host_top = min(screen.geometry().top() for screen in self.app.screens()) - 2 * host_height
        w.host = dict(hwnd=101, x=-4000, y=host_top, width=2048, height=host_height,
                      work=[-4000, host_top, -1952, host_top + host_height], device_pixel_ratio=1.25)
        w.placement = OverlayPlacement([2029, 879])
        w.scale = 1.2222672202554166
        w.pin = False
        w.app_active = True
        w.show_overlay()
        self.pointer = w.geometry().center()
        cursor = patch('hud_qt.QCursor')
        cursor.start().pos.side_effect = lambda: self.pointer
        self.addCleanup(cursor.stop)
        self.app.processEvents()

    def dispose_window(self):
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def finish_animation(self):
        anim = self.w._morph_anim
        anim.setCurrentTime(anim.duration())
        self.w.repaint()

    def use_pill(self):
        if self.w.view_mode != 'auto':
            self.w.set_view_mode('auto')
            self.finish_animation()

    def expand(self):
        self.use_pill()
        self.w.set_hover_opens_panel(True)
        self.w._set_hover(True, force=True)
        self.w._commit_hover_expand()
        self.finish_animation()

    def collapse(self):
        self.w._set_hover(False, force=True)
        self.w._commit_hover_collapse()
        self.finish_animation()

    def hit(self, action):
        self.w.repaint()
        rect = next(rect for rect, key, _ in self.w._hit_regions if key == action)
        return self.w.mapToGlobal((rect.center()*self.w.render_scale).toPoint())

    def mouse(self, kind, point):
        w = self.w
        self.pointer = point
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
        event = QMouseEvent(kind, QPointF(w.mapFromGlobal(point)), QPointF(point), button, buttons, Qt.NoModifier)
        QApplication.sendEvent(w, event)

    def assert_stable(self, geometry):
        w = self.w
        for _ in range(3):
            w.position(w.host)
            w.draw()
            self.assertEqual(w.geometry(), geometry)

    def test_background_import_and_menu_do_not_load_unselected_scenes_or_secondary_windows(self):
        import subprocess
        # 冷启动必须独立验证，避免前面用例的模块缓存掩盖提前加载。
        program = """
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from hud_qt import QtHUDWindow
from update_panel import Settings
import qt_scenes
app = QApplication([])
with TemporaryDirectory() as temp:
    root = Path(temp)
    (root/'data').mkdir()
    (root/'data/ui-settings.json').write_text('{"skin":"industrial","global_theme":"ocean","ocean_default_applied":true}')
    w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
    try:
        w.settings_dialog = Settings(w, defer_controls=True)
        assert w.skin == 'industrial'
        menu = w._build_context_menu()
        assert menu.actions()
        unexpected = {'qt_dialogs','skin_cosmos','global_cosmos','skin_forest'}.intersection(sys.modules)
        assert not unexpected, unexpected
        from qt_dialogs import DisplayDialog, QuotaGuardDialog
        assert DisplayDialog and QuotaGuardDialog
        for name, module in [('forest','skin_forest'),('cosmos','skin_cosmos'),('sky','global_cosmos')]:
            scene = getattr(qt_scenes, name)
            assert scene is sys.modules[module] and scene is getattr(qt_scenes, name)
    finally:
        w.close()
        w.meter.db.close()
"""
        subprocess.run([sys.executable, '-B', '-s', '-c', program],
                       cwd=Path(__file__).resolve().parents[1], check=True, timeout=30)

    def test_color_buttons_keep_native_size_pixels_and_text(self):
        from PySide6.QtWidgets import QPushButton
        from qt_dialogs import DisplayDialog
        w = self.w
        dialog = w.display_dialog = DisplayDialog(w)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        w.show_display_options()
        dialog.pages.setCurrentIndex(1)
        self.app.processEvents()
        button = dialog.color_buttons['trend_color']
        native = QPushButton(button.parentWidget())
        native.setAutoDefault(False)
        native.setFixedWidth(button.width())
        native.setIcon(button.icon())
        native.resize(button.size())
        native.ensurePolished()
        for label in ('主题默认', '跟随主题', 'Theme default', 'Theme', '#FE1122'):
            for pressed in (False, True):
                with self.subTest(label=label, pressed=pressed):
                    for control in (button, native):
                        control.setText(label + '   ▾')
                        control.setDown(pressed)
                        control.setAttribute(Qt.WA_UnderMouse, False)
                        control.clearFocus()
                    self.assertEqual(button.text(), native.text())
                    self.assertEqual(button.sizeHint(), native.sizeHint())
                    self.assertEqual(button.minimumSizeHint(), native.minimumSizeHint())
                    self.assertEqual(button.grab().toImage(), native.grab().toImage())
        with patch('label_layout.enabled', return_value=False):
            self.assertIsNone(button._parts())
            self.assertEqual(button.grab().toImage(), native.grab().toImage())
        button.setLayoutDirection(Qt.RightToLeft)
        self.assertIsNone(button._parts())

    def test_all_themes_render_across_views_and_keep_speed_and_quota_targets(self):
        from composer import ComposerStrip
        from skins import SKINS
        w = self.w
        w._init_demo_data()
        w.display_options['trend_color'] = '#9972ff'
        for mode in ('expanded', 'floating', 'auto'):
            w.set_view_mode(mode)
            w.panel_open = False
            if mode == 'auto':
                w.composer_strip = ComposerStrip.fit(dict(x=0,y=0,width=500,height=100,composer_slot=(20,60,460,88)))
            reference = None
            images = set()
            for skin in SKINS:
                w.set_skin(skin)
                w._toast_until = 0
                w.draw()
                self.finish_animation()
                image = w.grab().toImage()
                self.assertFalse(image.isNull())
                self.assertEqual(w.display_options['trend_color'], '#9972ff')
                self.assertEqual(read_preferences(w.preferences_path)['skin'], skin)
                if mode == 'expanded':
                    targets = {k: rect for rect,k,_ in w._hit_regions if k in ('model-watch','rate-info','clock-0','quota-0','settings')}
                    self.assertEqual(len(targets), 5)
                    if reference is None:
                        reference = targets
                    expected = reference.copy()
                    if skin=='industrial':
                        expected['rate-info']=reference['rate-info'].adjusted(0,0,8,9)
                        for key in ('clock-0','quota-0'):
                            expected[key]=reference[key].translated(0,20)
                    if skin=='cosmos':
                        expected['clock-0'] = reference['clock-0'].adjusted(-7,2,7,20)
                        expected['quota-0'] = reference['quota-0'].adjusted(0,0,0,26)
                    self.assertEqual(targets, expected)
                if mode != 'auto' and skin != 'transparent':
                    images.add(hash(bytes(image.constBits())))
            if mode != 'auto':
                self.assertEqual(len(images), 9)

    def test_cosmos_display_options_are_independent_and_reduce_motion(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('cosmos')
        w._toast_text = ''
        w._toast_until = 0
        self.finish_animation()
        with patch('skin_scene.motion_allowed',return_value=True):
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            w._apply_demo_state('running')
            w.grab()
            self.assertTrue(w._activity_timer.isActive())
            self.assertFalse(w._scene.region.contains(w.rect().center()))
            w.repaint()  # Flush the full draw queued by the change of state.
            targets = list(w._hit_regions)
            with patch.object(w,'_paint_expanded',wraps=w._paint_expanded) as paint:
                w.repaint(w._scene.region)
                paint.assert_not_called()
            self.assertEqual(w._hit_regions,targets)
            w.show_display_options()
            d = w.display_dialog
            QTest.mouseClick(d.tabs.button(1),Qt.LeftButton)
            self.assertTrue(d.cosmos_motion.isVisible())
            self.assertFalse(d.ocean_motion.isVisible())
            self.assertTrue(d.constellation_buttons[True].isChecked())
            QTest.mouseClick(d.constellation_buttons[False],Qt.LeftButton)
            QTest.mouseClick(d.cosmos_motion,Qt.LeftButton)
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            prefs=read_preferences(w.preferences_path)
            self.assertEqual(prefs['skin'],'cosmos')
            for key in ('cosmos_motion','constellation_digits'):
                self.assertFalse(prefs['display'][key])
            w.set_skin('ocean')
            self.assertTrue(d.ocean_motion.isVisible())
            self.assertTrue(d.ocean_motion.isChecked())
            self.assertFalse(d.cosmos_motion.isVisible())
            w.set_skin('cosmos')
            QTest.mouseClick(d.cosmos_motion,Qt.LeftButton)
            d.accept()
        with patch('skin_scene.motion_allowed',return_value=False):
            w.grab()
            self.assertFalse(w._activity_timer.isActive())

    def test_cosmos_meteor_crosses_sky_during_wait_tools_and_generation(self):
        from random import Random
        w = self.w
        w.set_skin('cosmos')
        w._init_demo_data()
        w._apply_demo_state('running')
        snap = w.hud_snapshot()
        w._scene.rng=Random(23)
        with patch.object(w,'hud_snapshot',return_value=snap), patch('skin_scene.motion_allowed',return_value=True):
            w.draw()
            self.finish_animation()
            w._scene.next_meteor=None
            with patch('skin_scene.time.monotonic',return_value=100):
                w.grab()
            self.assertIsNone(w._scene.flight)
            self.assertTrue(106<=w._scene.next_meteor<=114)
            gaps=[]
            for first,tool in ((True,False),(False,True),(False,False)):
                snap['turn'].update(first_wait=first,tool_active=tool,wait_text='1.2s')
                snap['turn']['timing'].update(tool_names=['exec'] if tool else [],tool_count=int(tool),
                                              tool_elapsed_ms=500 if tool else 0)
                due=w._scene.next_meteor
                with patch('skin_scene.time.monotonic',return_value=due):
                    w.draw()
                    w.grab()
                flight=w._scene.flight
                self.assertGreater(flight.band.width(),90)
                gaps.append(w._scene.next_meteor-flight.end)
                with patch('skin_scene.time.monotonic',return_value=due+flight.duration/2):
                    w.grab()
                    self.assertIs(w._scene.flight,flight)
                with patch('skin_scene.time.monotonic',return_value=w._scene.next_meteor-.01):
                    w.grab()
                    self.assertIsNone(w._scene.flight)
            self.assertTrue(all(6<=gap<=14 for gap in gaps))
            self.assertEqual(len(set(gaps)),3)
            w.display_options['cosmos_motion']=False
            w.grab()
            self.assertIsNone(w._scene.flight)
            self.assertIsNone(w._scene.next_meteor)
            self.assertFalse(w._activity_timer.isActive())

    def test_idle_meteors_use_passive_refresh_and_reschedule_without_interrupting_flight(self):
        from random import Random
        w = self.w
        w._init_demo_data()
        w.set_skin('cosmos')
        w._apply_demo_state('calibrated')
        w._toast_text = ''
        w._toast_until = 0
        self.finish_animation()
        scene = w._scene
        scene.rng = Random(19)
        scene.next_meteor = None
        snap = w.hud_snapshot()
        with patch.object(w, 'hud_snapshot', return_value=snap), patch('skin_scene.motion_allowed', return_value=True), \
                patch('skin_scene.time.monotonic', return_value=100) as clock:
            w.draw()
            w.repaint()
            due = scene.next_meteor
            self.assertTrue(120 <= due <= 145)
            self.assertFalse(w._activity_timer.isActive())
            with patch.object(w, 'update', wraps=w.update) as update:
                clock.return_value = due - 1
                w._ui_draw()
                update.assert_not_called()
                clock.return_value = due
                w._ui_draw()
                update.assert_called()
            w.repaint()
            flight = scene.flight
            self.assertIsNotNone(flight)
            self.assertTrue(w._activity_timer.isActive())
            self.assertTrue(20 <= scene.next_meteor-flight.end <= 45)
            clock.return_value = due + .3
            snap['turn']['active'] = True
            w.draw()
            w.grab()
            self.assertIs(scene.flight, flight)
            self.assertTrue(6 <= scene.next_meteor-flight.end <= 14)
            clock.return_value = flight.end + .1
            snap['turn']['active'] = False
            w.draw()
            w.grab()
            self.assertIsNone(scene.flight)
            self.assertTrue(20 <= scene.next_meteor-clock.return_value <= 45)
            self.assertFalse(w._activity_timer.isActive())
            snap['turn']['active'] = True
            w.draw()
            w.grab()
            self.assertTrue(6 <= scene.next_meteor-clock.return_value <= 14)

    def test_cosmos_idle_meteors_respect_motion_and_view(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('cosmos')
        w._apply_demo_state('calibrated')
        with patch('skin_scene.motion_allowed',return_value=True):
            for view in ('expanded','floating'):
                w.set_view_mode(view)
                w.panel_open = False
                w.draw()
                self.finish_animation()
                w.grab()
                self.assertEqual(w._scene.next_meteor is not None,view != 'floating')
                self.assertFalse(w._activity_timer.isActive())
            w.set_view_mode('expanded')
            self.finish_animation()
            w.display_options['cosmos_motion'] = False
            w.grab()
            self.assertIsNone(w._scene.next_meteor)
        with patch('skin_scene.motion_allowed',return_value=False):
            w.display_options['cosmos_motion'] = True
            w.grab()
            self.assertIsNone(w._scene.next_meteor)
            self.assertFalse(w._activity_timer.isActive())

    @unittest.skipUnless(sys.platform == 'win32', 'Windows global themes')
    def test_global_theme_transparent_panel_and_pill_default_and_opt_out(self):
        w = self.w
        w._init_demo_data()
        self.assertNotIn('scene_transparent', w.display_options)

        def toggle():
            menu = w._build_context_menu()
            scenes = menu
            for label in ('外观主题', 'Codex 全局主题'):
                scenes = next(a.menu() for a in scenes.actions() if a.text() == w.ui(label))
            action = next(a for a in scenes.actions() if a.text() == w.ui('浮窗背景透明'))
            checked = action.isChecked()
            action.trigger()
            menu.deleteLater()
            return checked

        def check_layer(clear):
            w.draw()
            self.finish_animation()
            w.grab()
            image = w._scene.layer.toImage().convertToFormat(QImage.Format_ARGB32)
            alpha = bytes(image.constBits())[3::4]
            # 保留实色文字，空白处仍能拖动。检查整张底图以捕捉未去掉的海洋卡片。
            self.assertGreater(alpha.count(255), 100)
            if clear:
                self.assertGreater(alpha.count(1), len(alpha)*.65)
            else:
                self.assertGreater(alpha.count(255), len(alpha)*.85)

        for skin, style in [('cosmos', 'black'), ('ocean', 'light')]:
            with self.subTest(skin=skin):
                w.set_skin(skin)
                w.set_view_mode('expanded')
                w.set_global_view(skin)
                w._scene_style = style
                with patch.object(w.global_view, 'isVisible', return_value=True), patch.object(w, '_sync_global_view'):
                    check_layer(True)
                    self.assertTrue(toggle())
                    self.assertFalse(read_preferences(w.preferences_path)['display']['scene_transparent'])
                    check_layer(False)
                    self.assertFalse(toggle())
                    self.assertTrue(read_preferences(w.preferences_path)['display']['scene_transparent'])
                    check_layer(True)
                    for target in ('anttrail', 'cost-turn', 'model-watch'):
                        rect = next(r for r, k, _ in w._hit_regions if k == target)
                        self.assertEqual(w._hit_test(rect.center())[0], target)
                    w._scene_style = 'mid'
                    check_layer(False)
                    w._scene_style = style
                    w.set_view_mode('floating')
                    check_layer(True)
                    w.set_skin('ocean' if skin == 'cosmos' else 'cosmos')
                    check_layer(True)
                    w.set_skin(skin)
                    self.assertTrue(toggle())
                    check_layer(False)
                    self.assertFalse(toggle())
                check_layer(False)
                w.set_global_view('off')
                check_layer(False)
                self.assertTrue(read_preferences(w.preferences_path)['display']['scene_transparent'])
                w.set_global_view(skin)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows global themes')
    def test_transparent_hud_all_skins_follow_the_global_background(self):
        from global_view import PALETTES
        from skins import SKINS, hud_theme
        from transparent import contrast
        w = self.w
        w._init_demo_data()
        w.display_options['scene_transparent'] = True
        for scene, style in [('ocean','light'), ('cosmos','black')]:
            w.set_global_view(scene)
            w._scene_style = style
            with patch.object(w.global_view, 'isVisible', return_value=True):
                for skin in SKINS:
                    w.set_skin(skin)
                    for mode in ('expanded', 'floating'):
                        with self.subTest(scene=scene, skin=skin, mode=mode):
                            w.set_view_mode(mode)
                            w.draw()
                            self.finish_animation()
                            image = w.grab().toImage().convertToFormat(QImage.Format_ARGB32)
                            alpha = bytes(image.constBits())[3::4]
                            self.assertGreater(alpha.count(1), len(alpha)*.50)
                            self.assertGreater(alpha.count(255), 100)
                            self.assertFalse(w._acrylic_active)
                            theme = w._frame_theme()
                            self.assertEqual(theme['digit_style'], hud_theme(skin)['digit_style'])
                            for key in ('fg', 'muted', 'accent'):
                                self.assertGreaterEqual(contrast(theme[key], PALETTES[scene]['surface']), 4.5)
                            if mode == 'expanded':
                                for target in ('model-watch','anttrail','cost-turn'):
                                    rect = next(r for r,k,_ in w._hit_regions if k == target)
                                    self.assertEqual(w._hit_test(rect.center())[0], target)
                    self.assertEqual(w.skin, skin)
                    self.assertEqual(w.global_theme, scene)

    def test_cosmos_panel_and_pill_share_global_black_to_the_bottom(self):
        from PySide6.QtGui import QColor
        from global_view import PALETTES
        from skin_cosmos import Scene
        from skins import hud_theme
        theme = hud_theme('cosmos')
        black = QColor(PALETTES['cosmos']['surface']).rgba()
        scene = Scene()
        for pill, height in ((False, 670), (False, 210), (True, 34)):
            with self.subTest(pill=pill, height=height):
                image = QImage(410, height, QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                with QPainter(image) as painter:
                    painter.setRenderHint(QPainter.Antialiasing)
                    scene.scenery(painter, 410, height, theme, pill, False,
                                  SimpleNamespace(scenery_top=height-52))
                # 避开外框，星点及其微光之外应保留原生底色。费用行也有星星。
                for top in (8, height//2-8, height-24):
                    pixels = [image.pixel(x, y) for x in range(20, 390) for y in range(top, top+16)]
                    self.assertGreater(pixels.count(black), len(pixels)*.93)
                    if not pill and top == height-24:
                        self.assertLess(pixels.count(black), len(pixels))

    def test_cosmos_modules_leave_sky_visible_except_hover_and_warning(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        import skin_art
        import skin_cosmos as cosmos
        from skins import hud_theme
        theme = hud_theme('cosmos')
        sky = QImage(320, 70, QImage.Format_ARGB32_Premultiplied)
        sky.fill(QColor(theme['surface']))
        with QPainter(sky) as p:
            cosmos.night_sky(p, 320, 70)
        box = QRectF(8, 8, 304, 54)
        image = sky.copy()
        with QPainter(image) as p:
            for slot in range(4):
                skin_art.tile(p, box, theme, QColor(theme['tile']), slot=slot)
            cosmos.comet_plot(p, [], box, theme['green'], theme, 0, False, None)
        self.assertEqual(image, sky)
        for ticks in (5, 7):
            image = sky.copy()
            with QPainter(image) as p:
                cosmos.constellation_bar(p, box, 58, ticks, 'normal', theme)
            self.assertEqual(image.copy(9, 8, 302, 3), sky.copy(9, 8, 302, 3))
            self.assertEqual(image.copy(10, 15, 30, 23), sky.copy(10, 15, 30, 23))
            self.assertNotEqual(image, sky)
        for warning in (False, True):
            image = sky.copy()
            ink = QColor(theme['danger'] if warning else theme['accent'])
            fill = QColor(ink) if warning else QColor(theme['tile'])
            if warning:
                fill.setAlpha(46)
            with QPainter(image) as p:
                skin_art.tile(p, box, theme, fill, ink)
            # 深蓝背景叠加半透明警示后仍含蓝色，比较叠加前后的色差。
            before, after = sky.pixelColor(160, 35), image.pixelColor(160, 35)
            red_gain = after.red() - before.red()
            blue_gain = after.blue() - before.blue()
            if warning:
                self.assertGreater(red_gain, blue_gain)
                self.assertNotEqual(image.pixelColor(8, 35), sky.pixelColor(8, 35))
            else:
                self.assertGreater(blue_gain, red_gain)
                self.assertEqual(image.pixelColor(8, 35), sky.pixelColor(8, 35))

    def test_cosmos_comet_bridges_missing_turns_without_inventing_dots(self):
        from PySide6.QtGui import QColor
        from PySide6.QtCore import QRectF
        from skin_cosmos import comet_plot
        from skins import hud_theme
        t = hud_theme('cosmos')
        def plot(groups, hover=False, selected=1):
            image = QImage(160, 50, QImage.Format_RGB32)
            image.fill(QColor(t['tile']))
            with QPainter(image) as p:
                p.setRenderHint(QPainter.Antialiasing)
                runs = [[(i, QPointF(10+35*i,15)) for i in group] for group in groups]
                comet_plot(p,runs,QRectF(10,5,140,40),t['green'],t,selected,hover,4)
            return image
        full = plot([[0,1,2,3,4]])
        # The history now fades from left to right. Extra turns must not leave dots.
        sparse = plot([[0,2,3,4]])
        self.assertEqual(full.copy(42,6,6,17),sparse.copy(42,6,6,17))
        self.assertLess(full.pixelColor(25,15).green(),full.pixelColor(60,15).green())
        self.assertNotEqual(full,plot([[0,1,2,3,4]],True))
        # The soft wake adds light outside the stroke, even during a flat run.
        self.assertGreater(full.pixelColor(132, 13).green(), full.pixelColor(45, 13).green()+10)
        on_head = plot([[0,1,2,3,4]],True,4)
        self.assertEqual(full.pixelColor(121,11),on_head.pixelColor(121,11))
        gap = plot([[0,1],[3,4]])
        self.assertEqual(gap,plot([[0,1,3,4]]))
        self.assertEqual(gap,plot([[0,1],[3,4]],True,2))
        self.assertNotEqual(gap.pixelColor(80,15),QColor(t['tile']))
        self.assertNotEqual(gap.pixelColor(150,15),QColor(t['tile']))
        self.assertNotEqual(plot([[1]]).pixelColor(45,15),QColor(t['tile']))

        # 末尾中断一轮或多轮，星头与亮尾都停在最后一段有效曲线上。
        empty = plot([])
        for last in (3, 2):
            interrupted = plot([list(range(last + 1))])
            x = 10 + 35 * last
            self.assertEqual(interrupted.pixelColor(x, 15), full.pixelColor(150, 15))
            self.assertGreater(interrupted.pixelColor(x - 18, 13).green(), empty.pixelColor(x - 18, 13).green() + 10)
            self.assertEqual(interrupted.pixelColor(x + 35, 15), empty.pixelColor(x + 35, 15))

        # 缺口后只恢复一个有效点，也有完整彗尾，末尾缺测仍留空。
        resumed = plot([[0, 1], [3]])
        self.assertEqual(resumed.pixelColor(115, 15), full.pixelColor(150, 15))
        self.assertEqual(resumed, plot([[0, 1, 3]]))
        self.assertNotEqual(resumed.pixelColor(80, 15), empty.pixelColor(80, 15))
        self.assertEqual(resumed.pixelColor(150, 15), empty.pixelColor(150, 15))

    def test_cosmos_atlas_uses_real_usage_and_stable_engraving(self):
        import skin_cosmos as cosmos
        from PySide6.QtCore import QRectF
        from skins import hud_theme
        # 空余区只画星点。常态与临界用量均无上下边线、两端卷饰。
        track = QRectF(10, 8, 280, 14)
        for fraction in (0.199, 0.95, 1):
            image = QImage(300, 30, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                cosmos.atlas_void(p, track)
                cosmos.spectrum_bar(p, track, fraction, hud_theme('cosmos'))
            self.assertTrue(all(image.pixelColor(150, y).alpha() == 0 for y in (8, 9, 21, 22)))
            self.assertTrue(all(image.pixelColor(x, 15).alpha() == 0 for x in (7, 293)))
            self.assertGreater(image.pixelColor(150, 15).alpha(), 0)
        w = self.w
        w._init_demo_data()
        w.set_skin('cosmos')
        w._toast_text = ''
        w._toast_until = 0
        self.finish_animation()
        snap = w.hud_snapshot()
        snap['context_mix'] = None
        with patch.object(w,'hud_snapshot',return_value=snap), patch('skin_scene.motion_allowed',return_value=False):
            for used in (0, 1, 9499, 9500, 9700, 10000):
                with self.subTest(used=used):
                    snap['context_window'].update(used=used, limit=10000, free=10000-used, percent=used/100)
                    w.draw()
                    with patch.object(cosmos,'eclipse',wraps=cosmos.eclipse) as corona:
                        w.grab()
                        self.assertEqual(corona.called,used>=9500)
                    bars = {key:rect for rect,key,_ in w._hit_regions if key.startswith('context-bar-')}
                    width = sum(rect.width() for rect in bars.values())
                    filled = bars['context-bar-used'].width() if used else 0
                    self.assertAlmostEqual(filled/width,used/10000)
                    self.assertFalse(w._activity_timer.isActive())
        first = cosmos.atlas_band(112.5,13.5,'#347f79',0).toImage()
        cosmos.atlas_band.cache_clear()
        self.assertEqual(first,cosmos.atlas_band(112.5,13.5,'#347f79',0).toImage())

    def test_cosmos_stat_digits_cover_expanded_sections_and_respect_switch(self):
        import skin_cosmos as cosmos
        w = self.w
        w._init_demo_data()
        w.set_skin('cosmos')
        w.set_view_mode('expanded')
        w.cost.update(turn='$10.67', session='$1,755.37')
        w.performance['context_window'].update(used=186048, free=72352, percent=72)
        w.display_options['cosmos_motion'] = False
        with patch.object(cosmos, 'draw_stat', wraps=cosmos.draw_stat) as draw:
            w.draw()
            self.finish_animation()
            w.grab()
            texts = [call.args[3] for call in draw.call_args_list]
            for value in ('79.6%', '6', '18.4s', '72.0%', '5 小时额度', '7 天额度'):
                self.assertIn(value, texts)
            for value in ('186.0K', '$10.67', '$1,755.37'):
                self.assertTrue(any(value in text for text in texts), value)
            # 仙王座上下两行必须连续绘制，拼回完整读数。西鱼环保持单行。
            hourly, weekly = w._paint_snapshot['quotas']
            self.assertTrue(any(a.endswith('h') and a+b == hourly['clock_text']
                                for a,b in zip(texts, texts[1:])))
            self.assertIn(weekly['clock_text'], texts)
            self.assertFalse(any('GPT-' in text for text in texts))
            draw.reset_mock()
            w.display_options['constellation_digits'] = False
            w.draw()
            w.grab()
            draw.assert_not_called()

    def test_cosmos_dials_hits_spectrum_and_price_cells(self):
        w=self.w
        w._init_demo_data()
        w.cost.update(turn='$10.67',session='$1,755.37')
        w.performance['context_window'].update(used=250648,free=7752,percent=97)
        for lang in ('zh','en'):
            w.set_language(lang)
            w.set_skin('ocean')
            w.draw()
            self.finish_animation()
            w.grab()
            baseline = w.logical_height
            bars = {k:rect.width() for rect,k,_ in w._hit_regions if k.startswith('context-bar-')}
            self.assertIn('context-bar-free',bars)
            w.set_skin('cosmos')
            w.draw()
            self.finish_animation()
            w.grab()
            self.assertEqual(w.logical_height,baseline+42+17)  # Two taller star charts and a separate price heading.
            self.assertEqual(bars,{k:rect.width() for rect,k,_ in w._hit_regions if k.startswith('context-bar-')})
            rects = {key:rect for rect,key,_ in w._hit_regions}
            self.assertEqual(rects['clock-1'].center().y()-rects['clock-0'].center().y(),62)
            self.assertLess(rects['clock-0'].bottom(), rects['clock-1'].top())
            for i in (0,1):
                clock = rects[f'clock-{i}']
                tip = next(tip for _, key, tip in w._hit_regions if key == f'clock-{i}')
                self.assertIn(('星座每条边 1 小时', '星座每条边 1 天')[i], tip)
                if lang == 'en':
                    self.assertIn('Each constellation edge', w.ui(tip))
                    self.assertIn(('Cepheus','Circlet of Pisces')[i], w.ui(tip))
                self.assertIn(('仙王座','双鱼座西鱼环')[i], tip)
                self.assertEqual((clock.width(), clock.height()), (52, 56 if i == 0 else 44))
                self.assertLess(clock.right(), rects[f'quota-{i}'].left())
                self.assertEqual(w._hit_test(clock.center()+QPointF(23,0))[0], f'clock-{i}')
            self.assertLess(rects['quota-0'].bottom(),rects['quota-1'].top())
            self.assertEqual(rects['cost-turn'].top(),rects['anttrail'].top()+17)
            self.assertEqual(rects['cost-turn'].top(),rects['cost-session'].top())
            self.assertEqual(rects['cost-session'].height(),20)
            self.assertLess(rects['cost-turn'].right(),rects['cost-session'].left())
            self.assertLess(rects['cost-session'].right(),rects['anttrail'].left())
            for key in ('clock-0','quota-0','clock-1','quota-1','cost-turn','cost-session','anttrail'):
                self.assertEqual(w._hit_test(rects[key].center())[0],key)
            w.display_options['full']=['quota']
            w.draw()
            self.finish_animation()
            w.grab()
            self.assertNotIn('quota-1',{k for _,k,_ in w._hit_regions})
            w.display_options['full']=[]

    def test_ocean_controls_persist_and_keep_other_themes_unchanged(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('ocean')
        w.show_display_options()
        dlg = w.display_dialog
        QTest.mouseClick(dlg.tabs.button(1),Qt.LeftButton)
        self.assertTrue(dlg.ocean_motion.isVisible())
        self.assertTrue(dlg.sealife_buttons[True].isChecked())
        QTest.mouseClick(dlg.sealife_buttons[False],Qt.LeftButton)
        QTest.mouseClick(dlg.ocean_motion,Qt.LeftButton)
        prefs = read_preferences(w.preferences_path)
        self.assertFalse(prefs['display']['sealife_digits'])
        self.assertFalse(prefs['display']['ocean_motion'])
        w.set_skin('obsidian')
        self.assertFalse(dlg.ocean_motion.isVisible())
        w.set_skin('ocean')
        self.assertFalse(dlg.ocean_motion.isChecked())
        self.assertTrue(dlg.sealife_buttons[False].isChecked())
        dlg.accept()

    def test_animation_bounds_follow_widget_scale_independently_of_display_dpi(self):
        from PySide6.QtGui import QPaintEvent
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        w.set_view_mode('expanded')
        with patch('skin_scene.motion_allowed', return_value=True):
            for skin in ('ocean', 'cosmos', 'forest', 'industrial'):
                w.set_skin(skin)
                for scale in (1, 1.25):
                    w.set_scale(scale)
                    self.finish_animation()
                    for dpr in (1, 1.5, 2):
                        with self.subTest(skin=skin, scale=scale, dpr=dpr):
                            image = QImage(w.size() * dpr, QImage.Format_ARGB32_Premultiplied)
                            image.setDevicePixelRatio(dpr)
                            with QPainter(image) as painter:
                                w._paint_frame(painter, QPaintEvent(w.rect()))
                            scene = w._scene
                            self.assertAlmostEqual(scene.layer.devicePixelRatio(), dpr * w.render_scale)
                            self.assertFalse(scene.region.isEmpty())
                            self.assertTrue(w.rect().contains(scene.region.boundingRect()))
                            if dpr == 1:
                                expected = scene.region
                            else:
                                self.assertEqual(scene.region, expected)

    def test_idle_frame_rebuilds_identically_and_keeps_animated_layers(self):
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        with patch('time.monotonic', return_value=5000) as now, patch('time.time', return_value=1798750000):
            for skin in ('industrial', 'ocean', 'forest', 'cosmos'):
                with self.subTest(skin=skin), patch('skin_scene.motion_allowed', return_value=False):
                    w.set_skin(skin)
                    w._apply_demo_state('calibrated')
                    w._toast_text = ''
                    self.finish_animation()
                    initial = w.grab().toImage()
                    scene = w._scene
                    targets = list(w._hit_regions)
                    self.assertFalse(scene.jobs)
                    now.return_value = scene.last + .99
                    scene.release_idle_layer()
                    self.assertIsNotNone(scene.layer)
                    now.return_value = scene.last + 1
                    with QPainter(scene.layer):
                        scene.release_idle_layer()
                        self.assertIsNotNone(scene.layer)
                    plate = scene.backdrop
                    scene.release_idle_layer()
                    self.assertIsNone(scene.layer)
                    self.assertIs(scene.backdrop, plate)
                    self.assertEqual(w.grab().toImage(), initial)
                    self.assertIsNotNone(scene.layer)
                    self.assertEqual(w._hit_regions, targets)
                with patch('skin_scene.motion_allowed', return_value=True):
                    w._apply_demo_state('running')
                    w.draw()
                    w.grab()
                    self.assertTrue(scene.jobs)
                    now.return_value = scene.last + 3
                    scene.release_idle_layer()
                    self.assertIsNotNone(scene.layer)

    def test_fresh_ocean_wait_tool_and_running_keep_overlays_local(self):
        w = self.w
        self.assertEqual(w.skin, 'ocean')
        w._init_demo_data()
        w._apply_demo_state('running')
        w._toast_text = ''
        w._toast_until = 0
        snap = w.hud_snapshot()
        with patch('skin_scene.motion_allowed',return_value=True), patch.object(w,'hud_snapshot',return_value=snap):
            for mode in ('expanded','floating'):
                w.set_view_mode(mode)
                w.panel_open = False
                for first, tool in ((True,False), (False,True), (False,False)):
                    snap['turn'].update(first_wait=first,tool_active=tool,wait_text='1.7s',output_state=None)
                    snap['turn']['timing'].update(tool_names=['exec'] if tool else [],tool_count=int(tool),
                                                  tool_elapsed_ms=500 if tool else 0)
                    w.draw()
                    self.finish_animation()
                    w.grab()
                    self.assertTrue(w._activity_timer.isActive(), (mode,first,tool))
                    regions = list(w._hit_regions)
                    with patch.object(w, '_paint_expanded', wraps=w._paint_expanded) as full:
                        w.repaint(w._scene.region)
                        full.assert_not_called()
                    self.assertEqual(w._hit_regions, regions)
            w.display_options['ocean_motion'] = False
            w.grab()
            self.assertFalse(w._activity_timer.isActive())

    def test_ocean_shallow_background_and_single_shell_fill(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from skins import hud_theme
        from skin_ocean import chip, shell
        from transparent import contrast
        theme = hud_theme('ocean')
        image = QImage(348, 235, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        with QPainter(image) as p:
            shell(p, 348, 235, theme, False, False, (192,192,197))
        for y in range(135, 191, 5):
            bg = image.pixelColor(265, y).name()
            self.assertGreaterEqual(contrast(theme['fg'],bg), 4.5)
            self.assertGreaterEqual(contrast(theme['quota_text']['abundant'],bg), 4.5)
        image.fill(Qt.transparent)
        with QPainter(image) as p:
            chip(p, QRectF(0, 0, 92, 19), QColor(10, 120, 90, 128), True)
        self.assertEqual(max(image.pixelColor(x,y).alpha() for x in range(92) for y in range(19)),128)

    def test_ocean_lamp_is_on_the_result_side_and_retains_status_colors(self):
        from skin_ocean import angler
        w = self.w
        theme = w._active_theme()
        def lamp(signal):
            image=QImage(40,40,QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                angler(p,QPointF(20,20),signal,w._lamp_color(signal,theme))
            self.assertGreater(image.pixelColor(28,11).alpha(),0)
            self.assertEqual(image.pixelColor(11,11).alpha(),0)
            return image.pixelColor(30,12)
        green,red,yellow = lamp('match'),lamp('mismatch'),lamp('uncertain')
        self.assertGreater(green.green(),green.red())
        self.assertGreater(red.red(),red.green())
        self.assertGreater(min(yellow.red(),yellow.green()),yellow.blue())
        self.assertGreater(lamp('idle').blue(),220)

    def test_ocean_animation_is_local_and_respects_motion_and_quota_reset(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('ocean')
        w._toast_text = ''
        w._toast_until = 0
        self.finish_animation()
        with patch('skin_scene.motion_allowed', return_value=True):
            w._apply_demo_state('calibrated')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            w._apply_demo_state('running')
            w.grab()
            self.assertTrue(w._activity_timer.isActive())
            self.assertFalse(w._scene.region.contains(w.rect().center()))
            before = list(w._hit_regions)
            with patch.object(w,'update') as update:
                w._on_activity_tick()
                update.assert_called_once_with(w._scene.region)
            self.assertEqual(before,w._hit_regions)
            w._apply_demo_state('low_quota')
            w.grab()
            w.windows[0]['remaining_percent'] = 100
            w.draw()
            w.grab()
            start = w._scene.reset_at[300]
            self.assertTrue(w._activity_timer.isActive())
            w.grab()
            self.assertEqual(w._scene.reset_at[300],start)
            w.display_options['ocean_motion'] = False
            w._apply_demo_state('running')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
        w.display_options['ocean_motion'] = True
        with patch('skin_scene.motion_allowed', return_value=False):
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
        w.set_skin('obsidian')
        self.assertIsNone(w._scene)

    def test_tide_and_quota_are_independent_and_refill_once(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('ocean')
        w._toast_text = ''
        w._toast_until = 0
        now = time.time()
        with patch('skin_scene.motion_allowed',return_value=True):
            w.windows = [dict(window_minutes=300,remaining_percent=23,resets_at=now+3600)]
            w.draw()
            self.finish_animation()
            w.grab()
            tide = next(tip for _,k,tip in w._hit_regions if k=='clock-0')
            self.assertIn('潮汐环每格 1 小时',tide)
            self.assertAlmostEqual(w._paint_snapshot['quotas'][0]['time_left_percent'],20,delta=.2)
            w.windows[0]['remaining_percent']=96
            w.draw()
            w.grab()
            self.assertNotIn(300,w._scene.reset_at)
            w.windows[0].update(remaining_percent=99,resets_at=now+5*3600)
            w.draw()
            w.grab()
            stamp = w._scene.reset_at[300]
            w.grab()
            self.assertEqual(stamp,w._scene.reset_at[300])
            w._scene.reset_at[300] = time.monotonic()-1
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            w.windows[0].update(remaining_percent=None,resets_at=None,pending=True)
            w.draw()
            self.assertFalse(w.grab().isNull())
            self.assertIsNone(w._paint_snapshot['quotas'][0]['time_left_percent'])

    def test_aquarium_preserves_context_hits_and_accurate_readings(self):
        w = self.w
        w._init_demo_data()
        expected = None
        for theme in ('obsidian','ocean'):
            w.set_skin(theme)
            w.context_open=True
            w.draw()
            self.finish_animation()
            w.grab()
            hits={key:(rect.width(),tip) for rect,key,tip in w._hit_regions if key.startswith('context-bar-')}
            self.assertIn('context-bar-free',hits)
            if expected is not None:
                self.assertEqual(expected,hits)
            expected=hits

    def test_featured_themes_and_progress_in_both_languages(self):
        from skins import SKINS
        w=self.w
        self.assertEqual(list(SKINS)[:4],['ocean','cosmos','forest','industrial'])
        self.assertEqual(w.skin,'ocean')
        for expected in ('cosmos','forest','industrial','obsidian'):
            w.cycle_skin()
            self.assertEqual(w.skin,expected)
        w.show_settings()
        box=w.settings_dialog.theme
        for lang, suffix in (('zh',' · 打磨中'),('en',' · WIP')):
            w.set_language(lang)
            for key in SKINS:
                i=box.findData(key)
                name=box.itemText(i)
                self.assertEqual(name.endswith(suffix),key not in ('ocean','forest','cosmos','industrial','transparent'),name)
                self.assertTrue(box.model().item(i).isEnabled())
        w.settings_dialog.hide()

    def test_steam_wait_drums_follow_first_rate_in_all_views(self):
        import skin_industrial as steam
        from composer import ComposerStrip
        w=self.w
        w._init_demo_data()
        w.set_skin('industrial')
        w._apply_demo_state('running')
        snap=w.hud_snapshot()
        snap['turn'].update(first_wait=True,wait_text='1.7s',dragon='think',tool_active=False,output_state='')
        snap['composer']=('1.7s','',False)
        with patch('skin_scene.motion_allowed',return_value=True), patch.object(w,'hud_snapshot',return_value=snap):
            for mode in ('expanded','floating','auto'):
                w.set_view_mode(mode)
                w.panel_open=False
                if mode=='auto':
                    w.composer_strip=ComposerStrip.fit(dict(x=0,y=0,width=500,height=100,composer_slot=(20,60,174,88)))
                w.draw()
                self.finish_animation()
                with patch.object(w,'_paint_dragon') as dragon, patch.object(steam,'waiting',wraps=steam.waiting) as drums:
                    w.grab()
                    dragon.assert_not_called()
                    self.assertTrue(drums.called,mode)
                    box=drums.call_args.args[1]
                    with patch.object(steam,'draw_drum',wraps=steam.draw_drum) as roll:
                        frame=QImage(360,650,QImage.Format_ARGB32)
                        with QPainter(frame) as painter:
                            steam.waiting(painter,box,1.2)
                            steam.waiting(painter,box,1.3)
                        wheels = 4 if box.width() >= 90 else 3
                        self.assertEqual(roll.call_count, 2 * wheels)
                        for a,b in zip(roll.call_args_list[:wheels],roll.call_args_list[wheels:]):
                            self.assertEqual(a.args[1],b.args[1])
                            self.assertNotEqual(a.args[4],b.args[4])
                    self.assertTrue(w._activity_timer.isActive(),mode)
                    self.assertEqual(w._activity_timer.interval(),66)
                    w.display_options['steam_motion']=False
                    w.grab()
                    self.assertIsNone(drums.call_args.args[-1])
                    self.assertFalse(w._activity_timer.isActive(),mode)
                    w.display_options['steam_motion']=True
            w.composer_strip=None
            w.set_view_mode('expanded')
            self.finish_animation()
            with patch.object(steam,'waiting') as drums:
                snap['turn'].update(first_wait=False,dragon='',speed_value='--',speed_numeric=None)
                snap['header']['status_code']='waiting'
                w.grab()
                self.assertTrue(drums.called)
                drums.reset_mock()
                snap['turn'].update(speed_value='42.2',speed_numeric=42.2)
                snap['header']['status_code']='running'
                w.grab()
                drums.assert_not_called()
                self.assertEqual(w._scene.drums.text,'042.2')

    def test_steam_rolling_counters_and_motion_controls(self):
        from skin_industrial import ROLL_SECONDS
        w=self.w
        w._init_demo_data()
        w.set_skin('industrial')
        w._toast_text=''
        w._toast_until=0
        self.finish_animation()
        snap=w.hud_snapshot()
        snap['turn'].update(speed_value='42.2',speed_numeric=42.2,completed_turns=139,active=False)
        snap['quotas'][1]['clock_text']='6d20h'
        w._scene.clocks.clear()  # Establish a fresh initial reading for this fixture.
        with patch('skin_scene.motion_allowed',return_value=True), patch.object(w,'hud_snapshot',return_value=snap):
            w.draw()
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            snap['turn'].update(speed_value='42.3',speed_numeric=42.3,completed_turns=140)
            snap['turn']['timing']['elapsed_ms']=18500
            snap['quotas'][1]['clock_text']='6d19h'
            snap['session'].update(cache_hit_text='81.2%',cache_hit_percent=81.2)
            w.draw()
            w.grab()
            self.assertEqual(set(w._scene.drums.slots),{-1})
            self.assertEqual({s.direction for s in w._scene.clocks[10080][2].values()},{-1})
            self.assertEqual(set(w._scene.clocks[10080][2]),{('h',0),('h',1)})
            self.assertEqual(set(w._scene.clocks['turns'][2]),{('',0),('',1)})
            self.assertNotIn('cache', w._scene.clocks)
            self.assertNotIn('pressure', w._scene.clocks)
            self.assertNotIn('time0',w._scene.clocks)
            self.assertTrue(w._activity_timer.isActive())
            self.assertEqual(w._activity_timer.interval(),16)
            w.repaint()
            with patch.object(w,'_paint_expanded',wraps=w._paint_expanded) as full:
                w.repaint(w._scene.region)
                full.assert_not_called()
            QTest.qWait(round(ROLL_SECONDS*1000)+150)
            self.assertFalse(w._activity_timer.isActive())
            w.show_display_options()
            d=w.display_dialog
            QTest.mouseClick(d.tabs.button(1),Qt.LeftButton)
            self.assertTrue(d.steam_motion.isVisible())
            self.assertTrue(d.drum_motion.isChecked())
            QTest.mouseClick(d.drum_motion,Qt.LeftButton)
            snap['turn']['speed_value']='76.2'
            w.draw()
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            self.assertFalse(w._scene.drums.slots)
            QTest.mouseClick(d.steam_motion,Qt.LeftButton)
            self.assertFalse(d.drum_motion.isEnabled())
            self.assertFalse(read_preferences(w.preferences_path)['display']['drum_motion'])
            self.assertFalse(read_preferences(w.preferences_path)['display']['steam_motion'])
            d.accept()
        w.display_options.update(steam_motion=True,drum_motion=True)
        with patch('skin_scene.motion_allowed',return_value=False):
            w._apply_demo_state('running')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())

    def test_steam_instrument_ranges_unknown_readings_and_live_needle(self):
        from skin_industrial import pressure_limit
        self.assertEqual([pressure_limit(n) for n in (0,100,101,346.2,401)], [100,100,200,400,800])
        w = self.w
        w._init_demo_data()
        w.set_skin('industrial')
        w.set_view_mode('expanded')
        self.finish_animation()
        snap = w.hud_snapshot()
        snap['turn'].update(speed_value='346.2',speed_numeric=346.2,completed_turns=12345)
        snap['session'].update(cache_hit_percent=0,cache_hit_text='0.0%')
        with patch.object(w,'hud_snapshot',return_value=snap):
            w.draw()
            w.grab()
            self.assertEqual(w._scene.drums.text,'346.2')
            self.assertNotIn('pressure', w._scene.clocks)
            self.assertNotIn('cache', w._scene.clocks)
            self.assertEqual(w._scene.clocks['turns'][0],'12345')
            snap['turn'].update(speed_value='--',speed_numeric=None)
            snap['session'].update(cache_hit_percent=None,cache_hit_text='—')
            w.draw()
            w.grab()
            self.assertNotIn('pressure',w._scene.clocks)
            self.assertNotIn('cache',w._scene.clocks)
            self.assertTrue(any(k=='time-stats' and '怀表长针走秒' in tip for _,k,tip in w._hit_regions))

    def test_steam_speed_window_and_outer_ticks_clear_each_other(self):
        import skin_industrial as steam
        from PySide6.QtCore import QRectF
        from ui_language import Language

        scene = steam.Scene()
        scene.roll = False
        frame = QImage(348, steam.SPEED_HEIGHT, QImage.Format_ARGB32_Premultiplied)
        session = dict(cache_hit_text='99.8%', cache_hit_percent=99.8)
        with QPainter(frame) as painter:
            for rate, expected_text in ((0, '000.0'), (4.8, '004.8'), (52.2, '052.2'),
                                        (100, '100.0'), (346.2, '346.2'), (1234.5, '1234.5')):
                frame_rects = []
                turn = dict(speed_numeric=rate, speed_value=f'{rate:.1f}')
                with (patch.object(steam, 'drum_tile', wraps=steam.drum_tile) as drums,
                      patch.object(steam, 'counter_cell', wraps=steam.counter_cell) as cells):
                    scene.instruments(painter, 0, turn, session, 22, False, Language('zh'))
                self.assertEqual(scene.drums.text, expected_text)
                count = len(expected_text) - 1
                self.assertEqual(drums.call_count, count)
                speed_rects, _ = steam.speed_drum_slots(steam.SPEED_WINDOW, count)
                speed = QRectF()
                for rect in speed_rects:
                    speed = speed.united(rect)
                rounds = QRectF()
                for cell in cells.call_args_list:
                    rounds = rounds.united(cell.args[1])
                self.assertGreater(speed.height(), rounds.height() * 2.5)
                self.assertGreater(speed.width(), rounds.width() * 3.0)
                self.assertLess(abs(speed.left() - 18), 1)
                self.assertLess(abs(speed.center().x() - steam.SPEED_WINDOW.center().x()), 1)
                self.assertLess(speed.right(), 170)
            # 核对大滚筒右侧暖金刻度齿与金色压印数字像素均存在（末帧为 1234.5，共 5 只滚筒）。
            first_slot = steam.speed_drum_slots(steam.SPEED_WINDOW, 5)[0][0]
            tick_colors = [frame.pixelColor(int(first_slot.right()) - 1, y)
                           for y in range(round(first_slot.top()) + 6, round(first_slot.bottom()) - 6)]
            self.assertTrue(any(c.red() > 95 and c.green() > 85 and c.red() > c.blue() + 12 for c in tick_colors))
            # 尚无测速读数时仍保留四只独立凹框黑底滚筒（以「–」占位，不留空白缺口）。
            frame.fill(Qt.transparent)
            with patch.object(steam, 'drum_tile', wraps=steam.drum_tile) as idle_drums:
                scene.instruments(painter, 0, dict(speed_numeric=None, speed_value='--'), session, None, False, Language('zh'))
            self.assertEqual([c.args[0] for c in idle_drums.call_args_list], ['–', '–', '–', '–'])
            self.assertEqual(scene.drums.text, '')
            idle_slot = steam.speed_drum_slots(steam.SPEED_WINDOW, 4)[0][0]
            self.assertLess(frame.pixelColor(round(idle_slot.center().x()), round(idle_slot.top() + 6)).lightness(), 70)

    def test_steam_session_plate_shows_three_or_more_digits_and_cache_thermometer(self):
        from skin_industrial import Scene, ROLL_SECONDS, SPEED_HEIGHT
        from ui_language import Language

        scene = Scene()
        scene.enabled = scene.roll = True
        scene.widget_scale = 1
        image = QImage(348, SPEED_HEIGHT, QImage.Format_ARGB32_Premultiplied)
        scene.bounds = image.rect()

        def render(count, percent=99.8, lang='zh'):
            image.fill(Qt.transparent)
            scene.jobs.clear()
            with QPainter(image) as painter:
                session = dict(
                    cache_hit_percent=percent, cache_hit_text='—' if percent is None else f'{percent:.1f}%'
                )
                scene.session_plate(painter, 0, session, count, Language(lang))
            return image.copy()

        first = render(22)
        self.assertEqual(scene.clocks['turns'][0], '022')
        # 60、80、100 的标线在 x=201、259、317，液管中心在 y=30。只数玻璃管中的红色，不含球泡。
        for percent, end in ((None, None), (0, None), (59.9, None), (60, 201), (80, 259), (100, 317)):
            other = render(22, percent)
            self.assertFalse(scene.running())
            self.assertNotEqual(first, other)
            self.assertEqual(first.copy(178, 38, 154, 17), other.copy(178, 38, 154, 17))
            self.assertEqual(other.pixelColor(193, 30).green() < 80, percent is not None)
            liquid = [x for x in range(198, 321) if other.pixelColor(x, 30).green() < 80]
            if end is None:
                self.assertFalse(liquid)
            else:
                self.assertAlmostEqual(max(liquid) + 1, end, delta=1)
        for count in (0, 9, 10, 99, 100, 999, 1000, 12345):
            render(count)
            text, _, slots = scene.clocks['turns']
            self.assertEqual(text, str(count).zfill(3))
            if count in (10, 100, 1000):
                self.assertEqual(len(slots), len(str(count)))
                self.assertTrue(scene.running())
            scene.last += ROLL_SECONDS + 0.01
            self.assertFalse(scene.running())
        render(None)
        self.assertEqual(scene.clocks['turns'][0], '—')
        self.assertNotEqual(render(22), render(22, lang='en'))

    def test_steam_stopwatch_and_rulers_use_distinct_times(self):
        from PySide6.QtCore import QRectF
        from skin_industrial import RULER_HEIGHT, time_rulers
        from hud_model import short_duration

        def render(elapsed, model):
            entries = [('Turn', elapsed), ('Average', 4000), ('Model', model), ('Tool', 2000)]
            image = QImage(632, 2 * RULER_HEIGHT, QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                p.scale(2, 2)
                time_rulers(p, QRectF(0, 0, 316, RULER_HEIGHT), [(k, v, short_duration(v)) for k, v in entries], str)
            return image

        current = render(15000, None)
        later = render(75000, 0)
        # 经过一分钟，秒针仍在右边，分针前进，三条单行标尺不受怀表时间影响。
        # 2x 下怀表中心位于 (50, 54)，分针上端在 (50, 36..54)，秒针右端在 (68..83, 54)。
        self.assertNotEqual(current.copy(32, 34, 36, 40), later.copy(32, 34, 36, 40))
        self.assertEqual(current.copy(68, 48, 16, 12), later.copy(68, 48, 16, 12))
        self.assertNotEqual(current.copy(68, 48, 16, 12), render(30000, None).copy(68, 48, 16, 12))
        # 单行标尺起点 x=179、终点 267（2x 下 358..534），三行红色游标线位于 y≈21 / 50 / 79。
        for image, markers in ((current, [534, None, 446]), (later, [534, 358, 446])):
            for i, x in enumerate(markers):
                y_scan = round(2 * (3.0 + i * 14.5 + 7.6))
                marks = [u for u in range(352, 540) if image.pixelColor(u, y_scan).name() == '#a3291b']
                if x is None:
                    self.assertFalse(marks)
                else:
                    self.assertTrue(any(abs(x - u) <= 1 for u in marks))

    def test_steam_cost_fraction_and_whole_share_baseline(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFontMetricsF
        from skin_industrial import fare_window

        # 只比较数字的墨迹，排除本身有上下延伸的美元符号。
        face = self.w._font(13, bold=True)
        metrics = QFontMetricsF(face)
        for text in ('本轮  $22.22', '本对话  $222.22', 'Chat  $222.22'):
            image = QImage(484, 88, QImage.Format_RGB32)
            image.fill(Qt.white)
            with QPainter(image) as p:
                p.scale(4, 4)
                p.setFont(face)
                fare_window(p, QRectF(0, 0, 121, 22), text, False)
            origin = 59.5 - metrics.horizontalAdvance(text) / 2

            def bounds(start, end):
                x0 = round(4 * (origin + metrics.horizontalAdvance(text[:start])))
                x1 = round(4 * (origin + metrics.horizontalAdvance(text[:end])))
                pixels = [
                    y for x in range(x0, x1) for y in range(14, 74) if image.pixelColor(x, y).green() < 75
                ]
                return min(pixels), max(pixels)

            integer = bounds(text.index('$') + 1, text.index('.'))
            fraction = bounds(text.index('.') + 1, len(text))
            for left, right in zip(integer, fraction):
                self.assertAlmostEqual(left, right, delta=1)

    def test_steam_movement_is_clipped_and_has_independent_rotors(self):
        import skin_industrial as steam
        def image_at(angle):
            image = QImage(240, 208, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                p.scale(4,4)
                p.setRenderHint(QPainter.Antialiasing)
                steam.movement(p, QPointF(4,4), angle)
            return image
        first, second = image_at(0), image_at(12)
        self.assertEqual(first.pixelColor(12,12).alpha(),0)
        self.assertEqual(first, image_at(0))
        for x,y in ((13,13),(33,13),(33,31)):
            cx, cy = (x+4)*4, (y+4)*4
            self.assertEqual(first.pixelColor(cx,cy), second.pixelColor(cx,cy))
            self.assertNotEqual(first.copy(cx-24,cy-24,48,48),second.copy(cx-24,cy-24,48,48))

    def test_steam_raised_labels_have_bold_faces_and_lit_upper_edges(self):
        from PySide6.QtGui import QColor,QFont
        from skin_industrial import stamped_label
        face=QFont("Segoe UI")
        face.setPixelSize(14)
        from skin_industrial import StampedPainter
        sample=QImage(70,24,QImage.Format_ARGB32)
        with StampedPainter(sample) as painter:
            painter.setFont(face)
            self.assertTrue(painter.font().bold())
            self.assertFalse(face.bold())
            face=painter.font()
        mark=stamped_label('COST',face,QColor('#121416').rgba(),70,24,Qt.AlignCenter,3).toImage()
        pixels=[mark.pixelColor(x,y) for x in range(mark.width()) for y in range(mark.height())]
        self.assertTrue(any(150<c.alpha()<235 and c.lightness()<64 for c in pixels))
        mid=mark.width()//2
        bar=stamped_label('I',face,QColor('#121416').rgba(),70,24,Qt.AlignCenter,3).toImage()
        stroke=[bar.pixelColor(mid,y) for y in range(bar.height()) if bar.pixelColor(mid,y).alpha()>100]
        self.assertGreater(stroke[0].lightness(),stroke[-1].lightness()+100)
        self.assertTrue(any(c.alpha()>120 and c.lightness()>195 for c in pixels))
        self.assertTrue(any(c.alpha()>235 and c.lightness()<64 for c in pixels))

    def test_steam_boil_respects_fill_and_motion(self):
        from PySide6.QtGui import QColor
        from PySide6.QtCore import QRectF
        from skin_industrial import boil
        def sample(now):
            img=QImage(150,20,QImage.Format_RGB32)
            img.fill(QColor('black'))
            with QPainter(img) as p:
                boil(p,QRectF(5,2,85,12),now)
            return img
        self.assertNotEqual(sample(.2),sample(.8))
        self.assertEqual(sample(None),sample(None))
        self.assertEqual(sample(.2).copy(90,0,60,20),sample(None).copy(90,0,60,20))

    def test_steel_cache_preserves_scaled_texture_pixels(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from skin_industrial import steel_texture
        for name, source in (
            ('steam-steel.jpg', QRectF(70,95,548,990)),
            ('steam-plates.jpg', QRectF(34,281,604,132)),
            ('steam-nameplate.jpg', QRectF(68,36,606,110)),
        ):
            full = QImage(str(Path(__file__).resolve().parents[1]/name))
            cached = steel_texture(name)
            self.assertFalse(cached.isNull())
            self.assertLess(cached.sizeInBytes(),full.sizeInBytes())
            local = source.translated(-cached.offset())
            self.assertEqual(full.copy(source.toRect()), cached.copy(local.toRect()))

            def draw(image, rect):
                result = QImage(560,400,QImage.Format_ARGB32_Premultiplied)
                result.fill(QColor('#707075'))
                with QPainter(result) as p:
                    p.setRenderHint(QPainter.Antialiasing)
                    p.setRenderHint(QPainter.SmoothPixmapTransform,smooth)
                    p.scale(scale,scale)
                    p.setOpacity(.27)
                    p.drawImage(QRectF(2,2,312,51),image,rect)
                    p.drawImage(QRectF(64,71,242,44),image,rect)
                return result

            for scale in (0.7,1,1.13906757163338,1.25,1.5,2,2.25):
                for smooth in (False,True):
                    with self.subTest(name=name,scale=scale,smooth=smooth):
                        self.assertEqual(draw(full,source),draw(cached,local))

    def test_steam_lamp_and_sight_glass_share_data_and_hit_geometry(self):
        from skin_industrial import lamp,steel_texture
        from skins import hud_theme
        for name in ('steam-steel.jpg','steam-plates.jpg','steam-nameplate.jpg'):
            self.assertFalse(steel_texture(name).isNull())
        w=self.w
        w._init_demo_data()
        w.set_skin('industrial')
        w.draw()
        self.finish_animation()
        snap=w._paint_snapshot
        snap['context_window'].update(used=9600,free=400,limit=10000,percent=96)
        snap['context_mix']=dict(counts=dict(messages=8100,tools=1300,system=200),overflow=False)
        w.grab()
        bars=[r.width() for r,a,_ in w._hit_regions if a.startswith('context-bar-')]
        self.assertEqual(len(bars),4)
        for actual,expected in zip(bars,[.81,.13,.02,.04]):
            self.assertAlmostEqual(actual/sum(bars),expected)
        t=hud_theme('industrial')
        states=set()
        for state in ('idle','match','likely_match','uncertain','likely_mismatch','mismatch'):
            image=QImage(48,48,QImage.Format_RGB32)
            image.fill(0)
            with QPainter(image) as painter:
                lamp(painter,QPointF(24,24),state,w._lamp_color(state,t))
            states.add(bytes(image.constBits()))
        self.assertEqual(len(states),6)

    def test_forest_options_and_local_animation(self):
        w=self.w
        w._init_demo_data()
        w.display_options.update(margin_motion=False)
        w.set_skin('forest')
        w._toast_text=''
        w._toast_until=0
        self.finish_animation()
        with patch('skin_scene.motion_allowed',return_value=True):
            w._apply_demo_state('running')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            w.show_display_options()
            d=w.display_dialog
            QTest.mouseClick(d.tabs.button(1),Qt.LeftButton)
            self.assertTrue(d.forest_motion.isVisible())
            self.assertFalse(d.forest_motion.isChecked())
            QTest.mouseClick(d.forest_motion,Qt.LeftButton)
            w.grab()
            self.assertTrue(w._activity_timer.isActive())
            self.assertTrue(w._scene.moving)
            self.assertFalse(w._scene.region.contains(QPoint(80,80)))
            w.repaint()
            hits=list(w._hit_regions)
            with patch.object(w,'_paint_expanded',wraps=w._paint_expanded) as full:
                w.repaint(w._scene.region)
                full.assert_not_called()
            self.assertEqual(hits,w._hit_regions)
            QTest.mouseClick(d.forest_buttons[False],Qt.LeftButton)
            prefs=read_preferences(w.preferences_path)['display']
            self.assertTrue(prefs['forest_motion'])
            self.assertFalse(prefs['forest_digits'])
            self.assertFalse(prefs['margin_motion'])
            w.set_skin('ocean')
            self.assertFalse(d.forest_motion.isVisible())
            w.set_skin('forest')
            d.accept()
            w._apply_demo_state('calibrated')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
            w.windows[0]['remaining_percent']=100
            w.draw()
            w.grab()
            self.assertTrue(w._activity_timer.isActive())
            self.assertIn(300,w._scene.reset_at)
            w._scene.reset_at[300]=time.monotonic()-1
            w.grab()
            self.assertFalse(w._activity_timer.isActive())
        with patch('skin_scene.motion_allowed',return_value=False):
            w._apply_demo_state('running')
            w.grab()
            self.assertFalse(w._activity_timer.isActive())

    def test_forest_digits_share_highlights_and_two_moss_rows(self):
        from forest_sprites import DIGITS
        for ch in '0123456789':
            rows = DIGITS[ch]
            self.assertEqual(len(rows), 12)
            for row, shade in zip(rows[1:11], 'LGGGGGggMm'):
                self.assertEqual(set(row) - {'.', 'K'}, {shade}, ch)

    def test_forest_settings_scroll_only_when_required(self):
        w = self.w
        w.set_skin('forest')
        w.show_display_options()
        self.app.processEvents()
        d = w.display_dialog
        bar = d.scroll.verticalScrollBar()
        self.assertFalse(hasattr(d, '_forest_trim'))
        self.assertEqual(d.scroll.verticalScrollBarPolicy(), Qt.ScrollBarAsNeeded)
        d.resize(d.width(), d.sizeHint().height()+80)
        self.app.processEvents()
        self.assertFalse(bar.isVisible())
        d.resize(d.width(), 230)
        self.app.processEvents()
        self.assertTrue(bar.isVisible())
        self.assertLessEqual(bar.width(), 6)
        d.accept()

    def test_forest_pill_keeps_pixel_digits_with_all_fields(self):
        w=self.w
        w._init_demo_data()
        w.set_skin('forest')
        w.set_view_mode('floating')
        w.panel_open=False
        w.draw()
        self.finish_animation()
        labels = []
        class Capture:
            def drawText(self, *args):
                labels.append(args[-1])
                return super().drawText(*args)
        with patch.object(w,'_draw_pixel_number',wraps=w._draw_pixel_number) as digits, record_painters(Capture):
            w.grab()
            self.assertTrue(digits.called)
            self.assertEqual(digits.call_args.args[3],'42.2')
        self.assertNotIn('tok/S', labels)
        self.assertNotIn('tok/s', labels)
        self.assertNotIn('t/s', labels)
        from PySide6.QtGui import QColor
        image = QImage(16, 16, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        with QPainter(image) as p:
            p.setRenderHint(QPainter.Antialiasing)
            w._draw_pixel_number(p, 0, 0, '4', 2, '#6ef087')
        self.assertTrue(all(image.pixelColor(x,6)==QColor('#6ef087') for x in range(10)))

    def test_featured_themes_omit_tok_unit_in_floating_views(self):
        w = self.w
        w._init_demo_data()
        for skin in ('ocean', 'cosmos', 'forest', 'industrial'):
            w.set_skin(skin)
            for mode in ('expanded', 'floating'):
                with self.subTest(skin=skin, mode=mode):
                    w.set_view_mode(mode)
                    w.panel_open = False
                    w.draw()
                    self.finish_animation()
                    drawn = []
                    class Capture:
                        def drawText(self, *args):
                            drawn.extend(x for x in args if isinstance(x, str))
                            return super().drawText(*args)
                    with record_painters(Capture):
                        w.grab()
                    self.assertFalse(any('tok/s' in t.lower() for t in drawn), (skin, mode, drawn))
        w.set_skin('obsidian')
        w.set_view_mode('floating')
        w.panel_open = False
        w.draw()
        self.finish_animation()
        drawn = []
        class CapturePlain:
            def drawText(self, *args):
                drawn.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)
        with record_painters(CapturePlain):
            w.grab()
        self.assertTrue(any('tok/s' in t for t in drawn), drawn)

    def test_forest_character_states_and_number_alignment(self):
        from PySide6.QtCore import QRectF
        from skins import hud_theme
        import skin_forest as forest
        w=self.w
        t=hud_theme('forest')
        def painted(draw):
            im=QImage(48,44,QImage.Format_RGB32)
            im.fill(0)
            with QPainter(im) as p:
                draw(p)
            return bytes(im.constBits())
        lamps=set()
        for state in ('idle','match','likely_match','uncertain','mismatch','likely_mismatch'):
            color=w._lamp_color(state,t)
            lamps.add(painted(lambda p:forest.mushroom(p,QPointF(24,22),state,color)))
        self.assertEqual(len(lamps),6)
        poses=set()
        for band in ('abundant','surplus','normal','critical','severe'):
            poses.add(painted(lambda p:forest.squirrel(p,24,22,band)))
        self.assertEqual(len(poses),5)
        for size in ((111,39),(77,28)):
            anchors=[]
            for value in ('9.9','10.0','100.0'):
                left,step,pitch=forest.number_geometry(value,QRectF(0,0,*size))
                self.assertGreaterEqual(left,-.001)
                anchors.append(round(left+len(value.split('.')[0])*step,2))
            self.assertEqual(len(set(anchors)),1)
        self.assertEqual(len({tuple(forest.art.DIGITS[str(i)]) for i in range(10)}),10)

    def test_grouped_theme_picker_and_native_inline_type(self):
        from skins import SKINS, SKIN_GROUPS
        from composer import ComposerStrip
        w = self.w
        w.show_settings()
        box = w.settings_dialog.theme
        for lang in ('zh','en'):
            w.set_language(lang)
            self.assertEqual([box.itemData(i) for i in range(box.count()) if box.itemData(i)], list(SKINS))
            self.assertEqual([box.itemText(i) for i in range(box.count()) if not box.model().item(i).isEnabled()],
                             [w.ui(group) for group, _ in SKIN_GROUPS])
        w.settings_dialog.hide()
        w.composer_strip = ComposerStrip.fit(dict(x=0,y=0,width=500,height=100,composer_slot=(20,60,460,88)))
        fonts = []
        class Recorder(QPainter):
            def drawText(self, *args):
                if '42.2' in str(args[-1]):
                    fonts.append((self.font().family(), self.font().weight()))
                return super().drawText(*args)
        for skin in SKINS:
            w.set_skin(skin)
            image = QImage(*w.composer_strip.size, QImage.Format_RGB32)
            with Recorder(image) as painter:
                w._paint_composer_strip(painter, *w.composer_strip.size,
                                        dict(composer=('42.2 tok/s','',False),lowest_quota=None))
        from PySide6.QtGui import QFont
        self.assertEqual(fonts, [('Segoe UI', QFont.Normal)] * len(SKINS))

    def test_grouped_theme_menu_changes_skin_in_both_languages(self):
        w = self.w
        for language, title, name, key in [('zh','外观主题','霓虹战术 · 打磨中','cyber'), ('en','Theme','Steam Age','industrial')]:
            w.set_language(language)
            def pick():
                menu = self.app.activePopupWidget()
                parent = next(a.menu() for a in menu.actions() if a.text()==title)
                sub = next(a.menu() for a in parent.actions() if a.text()==w.ui('UI 界面主题'))
                choice = next(a for a in sub.actions() if a.text()==name)
                choice.trigger()
                menu.close()
            QTimer.singleShot(0, pick)
            w._show_context_menu(w.geometry().center())
            self.assertEqual(w.skin, key)

    def test_hover_tracks_completed_rounds_and_clears_at_other_controls(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['turn']['sparkline'] = [
            dict(valid=True, rate=38, number=1, duration_ms=1000, output_tokens=38),
            dict(valid=False, rate=None, number=2),
            dict(valid=True, rate=0, number=3, duration_ms=1000, output_tokens=0)]
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            for action in ('trend-0', 'trend-1', 'trend-2', 'model-watch'):
                self.mouse(QEvent.MouseMove, self.hit(action))
                self.assertEqual(w._hover_target, action)
                self.assertFalse(w.grab().isNull())

    def test_all_themes_connect_across_missing_turns_without_extra_readings(self):
        from PySide6.QtCore import QRectF
        from skins import SKINS
        w = self.w

        def render(rates):
            samples = [dict(valid=v is not None, rate=v, number=i+11) for i, v in enumerate(rates)]
            image = QImage(320, 84, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            w._hit_regions.clear()
            with QPainter(image) as p:
                p.setRenderHint(QPainter.Antialiasing)
                w._paint_trend(p, QRectF(image.rect()), samples, w._active_theme(), show_latest=True)
            return image

        for skin in SKINS:
            with self.subTest(skin=skin):
                w.set_skin(skin)
                w._hover_target = None
                empty = render([None] * 10)
                # 两个缺口，含连续两轮缺测，最后一轮也中断。平直曲线应穿过每个缺口。
                rates = [51, 51, None, 51, 51, None, None, 51, 51, None]
                image = render(rates)
                hits = {key: (box, tip) for box, key, tip in w._hit_regions}
                self.assertEqual(len(hits), len(rates))
                for i in (2, 5, 6):
                    box, tip = hits[f'trend-{i}']
                    self.assertIn(f'#{i+11}', tip)
                    self.assertIn('记录不完整', tip)
                    self.assertNotIn('tok/s', tip)
                    x = round(box.center().x())
                    # 平直读数落在 y=50..56，避开赛博主题上下两条参考线。
                    self.assertNotEqual(image.copy(x-3, 47, 6, 11), empty.copy(x-3, 47, 6, 11))
                self.assertIn('51.0 tok/s', hits['trend-3'][1])
                self.assertIn('记录不完整', hits['trend-9'][1])

    def test_trend_effect_follows_last_valid_point_across_interruptions(self):
        from PySide6.QtCore import QRectF
        from skins import SKINS
        w = self.w

        def render(rates):
            samples = [dict(valid=rate is not None, rate=rate) for rate in rates]
            image = QImage(320, 84, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            w._hit_regions.clear()
            with QPainter(image) as p:
                p.setRenderHint(QPainter.Antialiasing)
                w._paint_trend(p, QRectF(image.rect()), samples, w._active_theme(), show_latest=True)
            return image

        for skin in SKINS:
            with self.subTest(skin=skin):
                w.set_skin(skin)
                w._hover_target = None
                interrupted = render([0, 54, 26, None, None])
                self.assertIn('记录不完整', w._hit_regions[-1][2])
                resumed = render([0, 54, 26, None, 32])
                # 保持首段和纵轴范围相同，避开网格线。恢复后第三轮应卸下末点特效。
                self.assertNotEqual(interrupted.copy(146, 44, 26, 14), resumed.copy(146, 44, 26, 14))
                self.assertIn('32.0 tok/s', w._hit_regions[-1][2])

    def test_ten_speed_points_without_average_column(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['turn'].update(speed_numeric=39, speed_value='39.0')
        snap['turn']['sparkline'] = [
            dict(valid=True, rate=30+i, number=10+i, duration_ms=1000, output_tokens=30+i)
            for i in range(10)]
        drawn = []
        class Recorder:
            def drawText(self, *args):
                drawn.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            with record_painters(Recorder):
                w.grab()
            self.assertIn('近 10 轮', drawn)
            self.assertIn('峰值 39.0', drawn)
            for i in range(10):
                self.mouse(QEvent.MouseMove, self.hit(f'trend-{i}'))
                tip = next(tip for _, action, tip in w._hit_regions if action == f'trend-{i}')
                self.assertIn(f'#{10+i}', tip)
                self.assertIn(f'{30+i}.0 tok/s', tip)
                self.assertIn('输出', tip)
                drawn.clear()
                with record_painters(Recorder):
                    w.grab()
                self.assertTrue(any(f'近 10 轮    #{10+i}' in x for x in drawn))
                self.assertFalse(any('均速' in x for x in drawn))
                self.assertIn('缓存命中', drawn)
                self.assertIn('已完成', drawn)
                self.assertNotIn('19.5', drawn)  # 半峰值不是实际读数
                self.assertEqual(f'{30+i}.0' in drawn, i != 9)
                self.assertFalse(any('tok/s' in x for x in drawn))
            w.display_options['full'] = ['speed']
            w.draw()
            drawn.clear()
            with record_painters(Recorder):
                w.grab()
            self.assertIn('39.0', drawn)
            self.assertFalse(any('tok/s' in x for x in drawn))

    def test_standard_speed_does_not_hide_unusual_multipliers(self):
        w = self.w
        snap = w.hud_snapshot()
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            for tier, included, payg, show in (
                ('standard', '1', None, False), ('standard', '1', '1', False),
                ('standard', None, None, False), ('standard', '1', '2', True),
                ('fast', '1', '1', True), ('ultrafast', '3', None, True), ('mixed', None, None, True),
            ):
                snap['cost']['speed_mode'] = dict(tier=tier, included=included, payg=payg)
                w.draw()
                w.grab()
                self.assertEqual(any(k == 'speed-mode' for _, k, _ in w._hit_regions), show, tier)

    def test_panel_background_blocks_text_when_blur_is_unavailable(self):
        w = self.w
        with patch('hud_qt.apply_acrylic', return_value=False):
            w.set_view_mode('expanded')
            self.finish_animation()
            for skin in ('transparent', 'obsidian', 'frosted'):
                w.set_skin(skin)
                self.assertEqual(w._active_theme()['surface_alpha'], 255, skin)
            w.set_view_mode('floating')
            self.finish_animation()
            w.set_skin('transparent')
            self.assertLess(w._active_theme()['surface_alpha'], 255)

    def test_switch_reserves_loaded_sections_without_reusing_old_readings(self):
        w = self.w
        w._init_demo_data()
        w.cost['note'] = '本地费率'
        w.set_view_mode('expanded')
        self.finish_animation()
        w.draw()
        ready = w.geometry()
        self.assertGreater(w._expanded_parts(w._paint_snapshot)[0].trend.height, 0)
        w.loading = True
        w.confirmed_thread = None
        w.draw()
        w.grab()
        self.assertEqual(w.geometry(), ready)
        self.assertEqual(w._paint_snapshot['turn']['sparkline'], [])
        self.assertIsNone(w._paint_snapshot['turn']['speed_numeric'])
        self.assertIsNone(w._paint_snapshot['context_window'])
        self.assertNotIn('cost-note', [action for _, action, _ in w._hit_regions])
        w.error = 'FileNotFoundError'
        w.draw()
        self.assertTrue(w._paint_snapshot['feedback']['visible'])
        self.assertEqual(w._expanded_parts(w._paint_snapshot)[0].trend.height, 0)

    def test_cost_cache_follows_each_tail_and_invalidates_on_new_usage(self):
        from telemetry import SessionTelemetry
        w = self.w
        first, second = (SessionTelemetry(Path(name), name) for name in ('first','second'))
        with patch('runtime.estimate', side_effect=[{'turn':'a'}, {'turn':'b'}, {'turn':'c'}]) as estimate:
            for tail, value in [(first,'a'), (second,'b'), (first,'a')]:
                w.sync_costs(tail)
                self.assertEqual(w.cost['turn'], value)
            first.price_revision += 1
            w.sync_costs(first)
            self.assertEqual(w.cost['turn'], 'c')
            self.assertEqual(estimate.call_count, 3)

    def test_curve_color_changes_pixels_and_persists_across_modes(self):
        from PySide6.QtGui import QColor
        w=self.w
        w._init_demo_data()
        w.set_skin('forest')
        w.set_view_mode('expanded')
        self.finish_animation()
        w.show_display_options()
        dialog=w.display_dialog
        QTest.mouseClick(dialog.tabs.button(1), Qt.LeftButton)
        def contains(hex_color):
            rect=w._expanded_parts(w._paint_snapshot)[0].trend
            image=w.grab().toImage()
            scale=w.render_scale*image.devicePixelRatio()
            return any(image.pixelColor(x,y).name()==hex_color
                       for y in range(int(rect.top*scale),int(rect.bottom*scale))
                       for x in range(image.width()))
        self.assertTrue(contains('#6ef087'))
        self.assertNotIn('trend_color', w.display_options)
        self.assertEqual(dialog.color_buttons['trend_color'].toolTip(), w._active_theme()['green'].upper())
        self.choose_swatch(dialog, 'trend_color', '#399cff')
        self.assertTrue(contains('#399cff'))
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#08befa')):
            self.choose_swatch(dialog, 'trend_color', 'custom')
        self.assertTrue(contains('#08befa'))
        w.set_view_mode('auto')
        self.finish_animation()
        w._trigger_action('expand-pill')
        self.finish_animation()
        self.assertFalse(w.pin)
        self.assertEqual(read_preferences(w.preferences_path)['display']['trend_color'],'#08befa')
        self.choose_swatch(dialog, 'trend_color', 'theme')
        self.assertEqual(read_preferences(w.preferences_path)['display']['trend_color'],'theme')
        self.assertTrue(contains(w._active_theme()['accent'].lower()))
        self.choose_swatch(dialog, 'trend_color', '')
        self.assertNotIn('trend_color', read_preferences(w.preferences_path)['display'])
        self.assertTrue(contains('#6ef087'))
        self.choose_swatch(dialog, 'trend_color', '#26bd76')
        self.assertTrue(contains('#26bd76'))
        dialog.reset()
        self.assertFalse(dialog.buttons['full', 'trend'].isChecked())
        QTest.mouseClick(dialog.buttons['full', 'trend'], Qt.LeftButton)
        self.assertTrue(contains('#6ef087'))
        self.assertNotIn('trend_color', w.display_options)
        self.assertEqual(dialog.color_buttons['trend_color'].toolTip(), w._active_theme()['green'].upper())

    def choose_swatch(self, dialog, key, color):
        QTest.mouseClick(dialog.color_buttons[key], Qt.LeftButton)
        self.app.processEvents()
        menu = dialog.color_menu
        self.assertTrue(menu.isVisible())
        action = next(a for a in menu.actions() if a.data() == color)
        QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        self.assertFalse(menu.isVisible())

    def test_wrench_colors_and_rate_mode_are_independent_and_persisted(self):
        from PySide6.QtGui import QColor
        w=self.w
        self.expand()
        w.show_display_options()
        dialog=w.display_dialog
        QTest.mouseClick(dialog.tabs.button(1), Qt.LeftButton)
        self.assertNotIn('wrench_color', w.display_options)
        self.assertEqual(dialog.color_buttons['wrench_color'].toolTip(), w._active_theme()['green'].upper())
        self.assertTrue(dialog.rate_buttons['model'].isChecked())
        w.performance=dict(kind='completed_turn',turn_id='tt',tokens_per_second=20,
                           model_tokens_per_second=50,output_tokens=200)
        QTest.mouseClick(dialog.rate_buttons['total'],Qt.LeftButton)
        self.assertEqual(w.rate,20)
        self.choose_swatch(dialog, 'wrench_color', '#399cff')
        self.assertNotIn('trend_color', w.display_options)
        self.assertEqual(dialog.color_buttons['trend_color'].toolTip(), w._active_theme()['green'].upper())
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#fa21bc')):
            self.choose_swatch(dialog, 'wrench_color', 'custom')
        saved=read_preferences(w.preferences_path)['display']
        self.assertEqual((saved['wrench_color'],saved['rate_mode']),('#fa21bc','total'))
        QTest.mouseClick(dialog.rate_buttons['model'],Qt.LeftButton)
        self.assertEqual(w.rate,50)
        self.assertEqual(w.performance['tokens_per_second'],20)
        dialog.reset()
        self.assertNotIn('wrench_color', w.display_options)
        self.assertEqual(dialog.color_buttons['wrench_color'].toolTip(), w._active_theme()['green'].upper())
        self.assertTrue(dialog.rate_buttons['model'].isChecked())

    def test_first_token_across_views_and_one_point_per_turn(self):
        from telemetry import SessionTelemetry
        from composer import ComposerStrip
        from datetime import datetime, timezone
        w = self.w
        w.set_skin('obsidian')
        w.loading = w.follow = False
        w.thread = w.load_target = 'one'
        tail = SessionTelemetry(Path('unused'),'one')
        base = time.time()-7.4
        def send(kind,payload,seconds):
            tail.consume(dict(type=kind,payload=payload,timestamp=datetime.fromtimestamp(
                base+seconds,timezone.utc).isoformat()))
        send('event_msg',dict(type='task_started',turn_id='first'),0)
        w.accept_tail(tail)
        for mode in ('expanded','floating','auto'):
            w.set_view_mode(mode)
            w.panel_open=False
            if mode=='auto':
                w.composer_strip=ComposerStrip.fit(dict(x=0,y=0,width=500,height=100,composer_slot=(20,60,174,88)))
            w.draw()
            self.finish_animation()
            w.grab()
            turn=w._paint_snapshot['turn']
            self.assertTrue(turn['first_wait'])
            self.assertTrue(turn['wait_text'].endswith('s'))
            self.assertFalse(turn['sparkline'])
            self.assertTrue(w._activity_timer.isActive())
            self.assertIsNotNone(w._activity_box)
            if mode=='auto':
                self.assertEqual(w._paint_snapshot['composer'][0],turn['wait_text'])
            if mode=='expanded':
                self.assertGreater(w._expanded_parts(w._paint_snapshot)[0].trend.height,0)
                with patch('qt_painters.time.monotonic',return_value=1.8):
                    dim = w.grab().toImage()
                with patch('qt_painters.time.monotonic',return_value=2.7):
                    bright = w.grab().toImage()
                self.assertNotEqual(dim,bright)
                self.assertEqual(w._paint_snapshot['turn']['wait_text'],turn['wait_text'])
        w.composer_strip=None
        w.set_view_mode('expanded')
        self.finish_animation()
        for i in (1,2):
            send('token_usage_record',dict(thread_id='one',turn_id='first',response_id=str(i),
                 usage=dict(input_tokens=30,output_tokens=100,total_tokens=130)), i+1)
            tail.turns['first'].elapsed_anchor = (i+1,time.monotonic())
            w.sync_performance()
            w.draw()
            w.grab()
            turn=w._paint_snapshot['turn']
            self.assertFalse(turn['first_wait'])
            self.assertFalse(w._activity_timer.isActive())
            self.assertEqual(len(turn['sparkline']),1)
            self.assertEqual(turn['sparkline'][0]['output_tokens'],100*i)
            self.assertTrue(turn['sparkline'][0]['provisional'])
            self.assertEqual(turn['completed_turns'],0)
            self.assertIsNotNone(self.hit('trend-0'))
            self.assertFalse(any(k in ('trend-1','chart-live','chart-history') for _,k,_ in w._hit_regions))
        send('event_msg',dict(type='task_complete',turn_id='first',duration_ms=3200),3.2)
        w.sync_performance()
        turn=w.hud_snapshot()['turn']
        self.assertEqual(turn['completed_turns'],1)
        self.assertEqual(len(turn['sparkline']),1)
        self.assertFalse(turn['sparkline'][0].get('provisional'))
        self.assertEqual(turn['sparkline'][0]['rate'],62.5)
        send('event_msg',dict(type='task_started',turn_id='second'),4)
        w.sync_performance()
        self.assertEqual(w.hud_snapshot()['turn']['sparkline'],turn['sparkline'])
        send('token_usage_record',dict(thread_id='one',turn_id='second',response_id='3',
             usage=dict(input_tokens=30,output_tokens=120,total_tokens=150)),5)
        w.sync_performance()
        points=w.hud_snapshot()['turn']['sparkline']
        self.assertEqual([pt['number'] for pt in points],[1,2])
        self.assertEqual(points[0], turn['sparkline'][0])
        self.assertTrue(points[1]['provisional'])
        w.loading=True
        self.assertFalse(w.hud_snapshot()['turn']['first_wait'])

    def test_marker_colors_persist_and_reset(self):
        from PySide6.QtGui import QColor
        w=self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        self.finish_animation()
        w.show_display_options()
        d=w.display_dialog
        QTest.mouseClick(d.tabs.button(1), Qt.LeftButton)
        self.assertNotIn('ring_color', w.display_options)
        self.assertEqual(d.color_buttons['ring_color'].toolTip(), w._active_theme()['green'].upper())
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#aabbcc')):
            self.choose_swatch(d, 'ring_color', 'custom')
        saved=read_preferences(w.preferences_path)['display']
        self.assertEqual(saved['ring_color'],'#aabbcc')
        self.assertNotIn('wrench_color', w.display_options)
        self.assertEqual(d.color_buttons['wrench_color'].toolTip(), w._active_theme()['green'].upper())
        self.assertNotIn('trend_color', w.display_options)
        self.assertEqual(d.color_buttons['trend_color'].toolTip(), w._active_theme()['green'].upper())
        d.reset()
        self.assertNotIn('ring_color', w.display_options)
        self.assertEqual(d.color_buttons['ring_color'].toolTip(), w._active_theme()['green'].upper())

    def test_reply_growth_animates_only_this_turn_without_changing_speed(self):
        from composer import ComposerStrip
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        w.follow = True
        w.confirmed_thread = w.thread
        w.performance.update(turn_id='t', output_tokens=1697, model_tokens_per_second=50.26,
                             sample_age_ms=6000, tokens_per_second=7.27)
        w.select_rate()
        frame = dict(hwnd=101, reply_size=[12, 80])
        w._observe_reply(frame)
        self.assertEqual(w.hud_snapshot()['turn']['output_state'], 'hold')
        for i, mode in enumerate(('expanded', 'floating', 'auto')):
            w.set_view_mode(mode)
            w.panel_open = False
            if mode == 'auto':
                w.composer_strip = ComposerStrip.fit(dict(x=0,y=0,width=500,height=100,composer_slot=(20,60,174,88)))
            frame['reply_size'][1] += 10
            w._observe_reply(frame)
            w.draw()
            self.finish_animation()
            w.grab()
            self.assertEqual(w._paint_snapshot['header']['status_label'], '渲染中')
            self.assertEqual(w._paint_snapshot['turn']['speed_value'], '~50.3')
            self.assertIsNotNone(w._activity_box)
            self.assertTrue(w._activity_timer.isActive())
            with patch('qt_painters.time.monotonic', return_value=10.9):
                image = w.grab().toImage()
            with patch('qt_painters.time.monotonic', return_value=11.65):
                self.assertNotEqual(image, w.grab().toImage())
        with patch('runtime.time.monotonic',return_value=w._reply_until+.1):
            w._observe_reply(frame)
            self.assertEqual(w.hud_snapshot()['turn']['output_state'], 'hold')
        w._observe_reply(dict(hwnd=101, reply_size=[19, 512]))
        self.assertEqual(w.hud_snapshot()['turn']['output_state'], 'hold')
        w.performance['timing'].update(tool_count=1, tool_names=['exec'], tool_elapsed_ms=250)
        w._observe_reply(dict(hwnd=101, reply_size=[19, 615]))
        self.assertFalse(w._watch_output)
        self.assertEqual(w.hud_snapshot()['header']['status_label'], '工具执行中')
        w.performance['timing']['tool_count'] = 0
        w._observe_reply(dict(hwnd=101, reply_size=[19, 709]))
        w._observe_reply(dict(hwnd=101, reply_size=[19, 742]))
        w.set_language('en')
        self.assertEqual(w.hud_snapshot()['header']['status_label'], 'Rendering')
        w.confirmed_thread = 'another'
        w._observe_reply(frame)
        self.assertFalse(w._watch_output)
        self.assertEqual(w.hud_snapshot()['turn']['output_state'], 'hold')
        w.tail.active = False
        w.performance.update(kind='completed_turn', model_tokens_per_second=49.93)
        w.select_rate()
        self.assertFalse(w.hud_snapshot()['turn']['output_state'])
        self.assertEqual(w.hud_snapshot()['turn']['speed_value'], '49.9')

    def test_output_color_and_help_follow_settings_and_language(self):
        from qt_controls import HelpDot
        from PySide6.QtWidgets import QToolTip
        w = self.w
        w.show_display_options()
        d = w.display_dialog
        QTest.mouseClick(d.tabs.button(1), Qt.LeftButton)
        self.assertNotIn('render_color', w.display_options)
        self.assertEqual(d.color_buttons['render_color'].toolTip(), w._active_theme()['green'].upper())
        self.choose_swatch(d, 'render_color', '#399cff')
        self.assertEqual(read_preferences(w.preferences_path)['display']['render_color'], '#399cff')
        self.assertNotIn('wrench_color', w.display_options)
        self.assertEqual(d.color_buttons['wrench_color'].toolTip(), w._active_theme()['green'].upper())
        d.reset()
        self.assertNotIn('render_color', w.display_options)
        self.assertEqual(d.color_buttons['render_color'].toolTip(), w._active_theme()['green'].upper())
        QTest.mouseClick(d.tabs.button(0), Qt.LeftButton)
        help_dot = next(b for b in d.findChildren(HelpDot) if '600' in b.toolTip())
        self.assertIn('模型均速', help_dot.toolTip())
        w.set_language('en')
        self.assertNotRegex(help_dot.toolTip(), '[一-龥]')
        help_dot.setFocus()
        with patch.object(QToolTip, 'showText') as show:
            QTest.keyClick(help_dot, Qt.Key_Space)
            QTest.keyClick(help_dot, Qt.Key_Return)
            QTest.mouseClick(help_dot, Qt.LeftButton)
            self.assertEqual(show.call_count, 3)
            self.assertIn('600', show.call_args.args[1])

    def test_no_new_output_holds_the_display_until_real_completion(self):
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        self.expand()
        w.performance.update(turn_id='thinking', output_tokens=676, tokens_per_second=6.6,
                             model_tokens_per_second=14.551, sample_age_ms=55000)
        w.select_rate()
        w.draw()
        w.grab()
        snap = w._paint_snapshot
        self.assertEqual(snap['header']['status_label'],'等待用量')
        self.assertEqual(snap['turn']['speed_value'],'~14.6')
        self.assertTrue(any('距上次输出记录' in tip for _,_,tip in w._hit_regions))
        w.set_language('en')
        self.assertEqual(w.hud_snapshot()['header']['status_label'],'Awaiting usage')
        w.tail.active = False
        w.performance = dict(kind='completed_turn',turn_id='thinking',output_tokens=2887,
                             model_tokens_per_second=29.196,tokens_per_second=27.89,duration_ms=103530)
        w.select_rate()
        self.assertEqual(w.hud_snapshot()['turn']['speed_value'],'29.2')

    def test_dragon_expressions_follow_wait_time_and_actual_outcomes(self):
        from hud_model import dragon_expression
        for ms, expected in [(0,'listen'),(2999,'listen'),(3000,'think'),(9999,'think'),
                             (10000,'puzzle'),(29999,'puzzle'),(30000,'sleepy'),(120000,'sleepy')]:
            self.assertEqual(dragon_expression(True,ms,'waiting',None,100),expected)
        for status in ('error','timeout'):
            self.assertEqual(dragon_expression(False,None,status,None,100),'surprise')
        self.assertEqual(dragon_expression(False,None,'calibrated',99,100),'cheer')
        self.assertEqual(dragon_expression(False,None,'calibrated',97,100),'')
        self.assertEqual(dragon_expression(False,None,'tool',99,100),'')
        self.assertEqual(dragon_expression(False,None,'running',99,100),'')

    def test_wait_styles_motion_and_persisted_dragon_palette(self):
        from PySide6.QtGui import QColor
        w = self.w
        w.set_skin('obsidian')
        w._init_demo_data()
        w._apply_demo_state('running')
        w.rate = None
        w.performance.update(kind='unavailable', output_tokens=0)
        w.performance['timing'].update(ttft_ms=None,elapsed_ms=7400)
        self.expand()
        w.show_display_options()
        dialog = w.display_dialog
        self.assertTrue(dialog.wait_buttons['dragon'].isChecked())
        w.grab()
        self.assertTrue(w._activity_timer.isActive())
        self.assertEqual(w._activity_timer.interval(),160)
        QTest.mouseClick(dialog.dragon_motion,Qt.LeftButton)
        w.grab()
        self.assertFalse(w._activity_timer.isActive())
        self.assertIsNone(w._activity_box)
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#3b1799')):
            QTest.mouseClick(dialog.dragon_ink,Qt.LeftButton)
        for style in ('timer','ring','dragon'):
            QTest.mouseClick(dialog.wait_buttons[style],Qt.LeftButton)
            w.grab()
            self.assertEqual(w._activity_box is not None,style=='ring')
            self.assertEqual(w._paint_snapshot['turn']['wait_text'],'7.4s')
        saved=read_preferences(w.preferences_path)['display']
        self.assertEqual(saved['dragon_ink'],'#3b1799')
        self.assertFalse(saved['dragon_motion'])
        QTest.mouseClick(dialog.wait_buttons['timer'],Qt.LeftButton)
        self.assertEqual(read_preferences(w.preferences_path)['display']['wait_style'],'timer')
        dialog.reset()
        self.assertTrue(dialog.wait_buttons['dragon'].isChecked())
        self.assertTrue(dialog.dragon_motion.isChecked())

    def test_speed_marker_shares_one_slot_without_moving_digits(self):
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        w.rate = 63.9
        w.set_skin('transparent')
        for mode in ('expanded', 'floating'):
            w.set_view_mode(mode)
            w.panel_open = False
            self.finish_animation()
            readings = []
            for tool in (False, True):
                w.performance['timing'].update(tool_wait=tool, tool_count=int(tool),
                                               tool_names=['exec'],tool_elapsed_ms=500)
                w.draw()
                calls = []
                class Recorder:
                    def drawText(self, *args):
                        if args[-1] in ('63.9', '63.9 tok/s', 'tok/s', '~63.9', '~63.9 tok/s'):
                            calls.append((args[-1],args[0].left(),self.font().pixelSize()))
                        return super().drawText(*args)
                with record_painters(Recorder):
                    w.grab()
                self.assertTrue(calls)
                readings.append(calls)
                if tool:
                    self.assertLessEqual(w._activity_box.right(),calls[0][1])
                    if mode == 'expanded':
                        self.assertEqual(calls[0][1]-w._activity_box.left(), 18)
                        self.assertEqual(w._activity_box.width(), 15)
            self.assertEqual(*readings)

    def test_speed_heading_and_status_keep_their_columns_across_updates(self):
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        for lang in ('zh', 'en'):
            w.set_language(lang)
            w.set_view_mode('expanded')
            self.finish_animation()
            frames = []
            for status, count, latency in [('生成中',0,3500),('等待用量',0,100000),
                                           ('工具执行中 ×12',12,900),('已校准',0,4000)]:
                snap = w.hud_snapshot()
                snap['header']['status_label'] = w.ui(status)
                snap['turn']['tool_active'] = bool(count)
                snap['turn']['timing'].update(ttft_ms=latency,tool_count=count,approximate=True,
                                              tool_names=['exec'],tool_elapsed_ms=500)
                snap['cost']['speed_mode'] = dict(tier='fast', included='',payg='2') if count else None
                calls = []
                class Capture:
                    def drawText(self, *args):
                        if args[-1].startswith(w.ui(status)):
                            calls.append(args[0].getRect())
                        return super().drawText(*args)
                with patch.object(w,'hud_snapshot',return_value=snap), record_painters(Capture):
                    w.draw()
                    w.grab()
                self.assertTrue(calls, status)
                boxes = {action: rect.getRect() for rect,action,_ in w._hit_regions
                         if action in ('speed-mode','latency','rate-info')}
                # 未知速度档不显示标签，其余列不受标签有无影响。
                self.assertEqual(set(boxes), {'latency','rate-info'} | ({'speed-mode'} if count else set()))
                boxes.pop('speed-mode', None)
                frames.append((calls[-1],boxes))
            self.assertTrue(all(frame == frames[0] for frame in frames),frames)
    def test_wrench_repaints_only_its_box_and_stops_on_resume(self):
        w = self.w
        w.set_skin('obsidian')
        w._init_demo_data()
        w._apply_demo_state('running')
        w.performance.update(output_tokens=200,tokens_per_second=20,model_tokens_per_second=50)
        timing=w.performance['timing']
        timing.update(tool_count=2, tool_names=['exec'], tool_elapsed_ms=6000, tool_wait=True,
                      elapsed_ms=10000, model_ms=4000, tool_ms=6000)
        w.select_rate()
        for view in ('expanded','floating'):
            w.set_view_mode(view)
            w.panel_open=False
            w.draw()
            self.finish_animation()
            w.grab()
            self.assertTrue(w._activity_timer.isActive())
            self.assertIn('×2',w._paint_snapshot['header']['status_label'])
            self.assertEqual(w._paint_snapshot['turn']['speed_value'],'50.0')
            self.assertTrue(any('20.00 tok/s' in tip and '50.00 tok/s' in tip
                                for _,_,tip in w._hit_regions))
            with patch.object(w,'update') as repaint:
                w._on_activity_tick()
                box,=repaint.call_args.args
                self.assertLessEqual(box.width(),22*w.render_scale)
        timing.update(tool_count=0, tool_wait=False)
        w.draw()
        w.grab()
        self.assertFalse(w._activity_timer.isActive())
        self.assertIsNone(w._activity_box)

    def test_cosmos_countdown_marker_follows_edges_and_face_is_transparent(self):
        from PySide6.QtCore import QRectF
        import skin_cosmos
        from skins import hud_theme
        for ticks in (5, 7):
            vertices = skin_cosmos.dial_vertices(ticks)
            box = QRectF(0,0,380,560 if ticks == 5 else 380)
            for elapsed in [i/2 for i in range(2*ticks+1)] + [None]:
                image = QImage(box.size().toSize(),QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                pct = None if elapsed is None else 100 * (1 - elapsed / ticks)
                with QPainter(image) as p:
                    skin_cosmos.polar_dial(p,box,pct,ticks,'',hud_theme('cosmos'))
                self.assertEqual(image.pixelColor(box.center().toPoint()).alpha(),0)
                if elapsed is None or elapsed == ticks:
                    self.assertTrue(all(image.pixelColor((box.center()+v*10).toPoint()).red()<200 for v in vertices))
                    continue
                i = int(elapsed)
                a, b = vertices[i], vertices[(i+1)%ticks]
                pos = box.center() + (a + (b-a)*(elapsed-i))*10
                self.assertEqual(image.pixelColor(pos.toPoint()).name(),'#ffffff')

    def test_quota_clocks_drain_from_top_or_left_of_twelve(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        import skin_art, skin_ocean, skin_cosmos
        from skins import SKINS, hud_theme
        for key in SKINS:
            theme = hud_theme(key)
            for ticks in (5,7):
                with self.subTest(key=key, ticks=ticks):
                    image = QImage(320,320,QImage.Format_RGB32)
                    image.fill(QColor(theme['surface']))
                    with QPainter(image) as p:
                        p.scale(6,6)
                        box = QRectF(7,7,38,38)
                        if key == 'cosmos':
                            skin_cosmos.polar_dial(p,box,75,ticks,'',theme)
                        elif key == 'ocean':
                            skin_ocean.tide(p,box,75,'',theme,ticks)
                        else:
                            skin_art.dial(p,box,75,ticks,theme)
                    if key=='industrial':
                        from skin_industrial import LEVEL
                        # 剩余 75% 时上方空出四分之一，读数槽不被刻度柱覆盖。
                        liquid = [y for y in range(320) if image.pixelColor(66,y) == QColor(LEVEL)]
                        self.assertAlmostEqual(len(liquid), (30*.75-.85)*6, delta=2)
                        self.assertAlmostEqual(max(liquid), 41*6-1, delta=1)
                        self.assertFalse(any(image.pixelColor(156,y)==QColor(LEVEL) for y in range(320)))
                        continue
                    if key == 'cosmos':
                        # 75% 时从顶星到左上角的一条边已暗，右上方最后一条边仍亮。
                        points = skin_cosmos.dial_vertices(ticks)
                        def edge_color(index):
                            scale = 38/56 if ticks == 5 else 1
                            pos = (box.center() + (points[0]+points[index])*(.5*scale))*6
                            return image.pixelColor(pos.toPoint())
                        self.assertEqual(edge_color(-1), QColor(theme['quota_ring']))
                        self.assertLess(edge_color(1).lightness(), edge_color(-1).lightness()/2)
                        continue
                    green = QColor(theme.get('tide_ring', theme['green']))
                    def green_pixels(start):
                        return sum(image.pixelColor(x,y)==green for x in range(start,start+55)
                                   for y in range(33,89))
                    self.assertLess(green_pixels(64), 10)
                    self.assertGreater(green_pixels(193), 100)

    def test_margin_motion_scoped_to_activity_and_user_choice(self):
        w=self.w
        w._init_demo_data()
        w.set_skin('cyber')
        w._apply_demo_state('running')
        w._toast_until=0
        w._toast_text=''
        with patch('hud_qt.motion_allowed',return_value=True):
            w.draw()
            self.finish_animation()
            w.grab()
            self.assertTrue(w._margin_motion)
            self.assertTrue(w._pulse_timer.isActive())
            self.assertFalse(w._pulse_region().contains(w.rect().center()))
            w.repaint()
            with patch.object(w,'_paint_expanded',wraps=w._paint_expanded) as paint:
                w.repaint(w._pulse_region())
                paint.assert_not_called()
            w.show_display_options()
            d=w.display_dialog
            QTest.mouseClick(d.tabs.button(1),Qt.LeftButton)
            self.assertTrue(d.margin_motion.isVisible())
            QTest.mouseClick(d.margin_motion,Qt.LeftButton)
            self.assertFalse(w._margin_motion)
            self.assertFalse(read_preferences(w.preferences_path)['display']['margin_motion'])
            QTest.mouseClick(d.margin_motion,Qt.LeftButton)
            d.accept()
            w._apply_demo_state('calibrated')
            w.draw()
            self.assertFalse(w._margin_motion)
        with patch('hud_qt.motion_allowed',return_value=False):
            w._apply_demo_state('running')
            w.draw()
            self.assertFalse(w._margin_motion)

    def test_clock_gap_tracks_elapsed_fraction_inside_one_visible_segment(self):
        import math
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from hud_model import GREEN, GREEN_LIGHT, reset_percent, reset_clock_text
        w = self.w
        w.set_skin('obsidian')
        theme = w._active_theme()
        now = 1700000000
        for ticks, seconds, elapsed in [(7,86400,4*3600), (7,86400,5*3600), (5,3600,600)]:
            def remaining_pixels(spent):
                reset = now + ticks*seconds - spent
                img = QImage(800,800,QImage.Format_ARGB32_Premultiplied)
                img.fill(QColor(theme['surface']))
                painter = QPainter(img)
                painter.scale(16,16)
                try:
                    w._paint_reset_clock(painter, QRectF(6,6,38,38),
                                         reset_percent(reset,ticks*seconds/60,now),
                                         reset_clock_text(reset,now), theme,ticks)
                finally:
                    painter.end()
                arc = [-math.tau*i/(ticks*1800) for i in range(1800)]
                return sum(img.pixelColor(round(400+304*math.sin(a)),round(400-304*math.cos(a))).name()
                           == (GREEN if theme['dark'] else GREEN_LIGHT) for a in arc)
            full = remaining_pixels(0)
            self.assertGreater(full, 1400)
            self.assertAlmostEqual(1 - remaining_pixels(elapsed)/full, elapsed/seconds, delta=.012)

    def test_extreme_quota_labels_fit_and_hover_uses_unrounded_band(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFontMetricsF
        w = self.w
        w.loading = False
        now = time.time()
        w.windows = [
            dict(window_minutes=300, remaining_percent=19.985, resets_at=now+9000),
            dict(window_minutes=10080, remaining_percent=80.01, resets_at=now+302400),
        ]
        snap = w.hud_snapshot()
        drawn = {}
        class Measure:
            def drawText(self, *args):
                if isinstance(args[0], QRectF) and isinstance(args[-1], str):
                    drawn[args[-1]] = (args[0], QFontMetricsF(self.font()).horizontalAdvance(args[-1]))
                return super().drawText(*args)
        with patch.object(w, 'hud_snapshot', return_value=snap), record_painters(Measure):
            self.expand()
            w.grab()
            for index, (label, remaining, threshold) in enumerate([
                    ('最好有重置卡！', '余 19.985%', '<−30'), ('速蹬！', '余 80.01%', '>+30')]):
                badge, text_width = drawn[label]
                self.assertLessEqual(text_width, badge.width())
                reset, width = next(value for key, value in drawn.items()
                                    if key.endswith(('后重置', '后')) and abs(value[0].center().y()-badge.center().y()) < 2)
                self.assertLessEqual(width, reset.width())
                self.assertLess(badge.right(), reset.left())
                right, amount_width = drawn[remaining.removeprefix('余 ')]
                self.assertIn('余', drawn)
                self.assertLess(reset.right(), right.right()-amount_width-drawn['余'][1])
                self.mouse(QEvent.MouseMove, self.hit(f'quota-{index}'))
                self.assertIn(threshold, w._tooltip._text)

    def test_multiline_probe_tooltip_is_readable_at_screen_edges(self):
        from PySide6.QtCore import QRect, QRectF
        from PySide6.QtGui import QFontMetricsF
        from auto_probe import Probe, Turn, TARGET
        w = self.w
        w._init_demo_data()
        probe = Probe(Turn(w.thread, 'turn', 1, False, 'high'), '手动三次',
                      attempts=1, finished_at=time.time(), manual=True)
        probe.ranked(dict(used=3, ranked=[(TARGET, .9785), ('other', .0195), ('third', .002)]))
        w.auto_probe.history.append(probe)
        self.expand()
        text = next(tip for _, key, tip in w._hit_regions if key=='model-probe' and '95.9' in tip)
        self.assertIn('第一名比第二名高 95.9 个百分点', text)
        self.assertEqual(text.splitlines()[0].count(TARGET), 1)
        bubble = w._tooltip
        screen = SimpleNamespace(availableGeometry=lambda: QRect(-4900, -2400, 480, 320))
        area = screen.availableGeometry()
        with patch('qt_dialogs.QApplication.screenAt', return_value=screen):
            for pos in (area.topLeft(), area.bottomRight()):
                bubble.show_tip(text, pos, w._active_theme())
                self.app.processEvents()
                self.assertEqual(bubble._text, text)
                self.assertTrue(area.contains(bubble.geometry()), bubble.geometry())
                self.assertLessEqual(bubble.width(), 360)
                metrics = QFontMetricsF(bubble.font())
                self.assertGreaterEqual(bubble.height(), metrics.height()*4)
                rendered = metrics.boundingRect(QRectF(0, 0, bubble.width()-20, 10000), bubble._flags, text)
                self.assertLessEqual(rendered.height(), bubble.height()-14)
            bubble.show_tip('long-model-id'*300, area.center(), w._active_theme())
            self.assertTrue(bubble._text.endswith('…'))
            self.assertTrue(area.contains(bubble.geometry()))
            bubble.show_tip('检查更新', area.center(), w._active_theme())
            self.assertLess(bubble.width(), 120)
            self.assertLess(bubble.height(), 40)

    def test_small_screen_dialogs_scroll_with_persistent_buttons(self):
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.auto_probe.demo = w.auto_probe.guard.demo = True
        screen = SimpleNamespace(availableGeometry=lambda: QRect(-4900, -2400, 680, 280))
        with patch.object(w, 'screen', return_value=screen):
            for open_dialog, name in [(w.show_quota_guard,'guard_dialog'), (w.show_display_options,'display_dialog')]:
                open_dialog()
                dialog = getattr(w, name)
                if name == 'display_dialog':
                    for i in (1, 0, 2):
                        QTest.mouseClick(dialog.tabs.button(i), Qt.LeftButton)
                        self.assertEqual(dialog.pages.currentIndex(), i)
                self.app.processEvents()
                self.assertTrue(screen.availableGeometry().contains(dialog.frameGeometry()), dialog.frameGeometry())
                scroll = dialog.scroll
                bar = scroll.verticalScrollBar()
                self.assertTrue(bar.isVisible())
                self.assertEqual(bar.value(), 0)
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                button = dialog.save_button if name=='guard_dialog' else dialog.findChild(QPushButton,'done')
                fixed = button.mapToGlobal(QPoint())
                self.assertTrue(dialog.rect().contains(button.geometry()))
                self.assertGreaterEqual(button.geometry().top(), scroll.geometry().bottom())
                viewport = scroll.viewport()
                point = viewport.mapTo(dialog, viewport.rect().center())
                QTest.wheelEvent(dialog.windowHandle(), point, QPoint(0,-120))
                self.app.processEvents()
                self.assertGreater(bar.value(), 0)
                for _ in range(10):
                    QTest.wheelEvent(dialog.windowHandle(), point, QPoint(0,-120))
                self.app.processEvents()
                self.assertEqual(bar.value(), bar.maximum())
                self.assertEqual(button.mapToGlobal(QPoint()), fixed)
                last = dialog.status if name=='guard_dialog' else dialog.fields['severe']
                self.assertTrue(viewport.rect().contains(last.mapTo(viewport, last.rect().bottomRight())))
                QTest.mouseClick(button, Qt.LeftButton)
                self.assertFalse(dialog.isVisible())
                open_dialog()
                self.app.processEvents()
                self.assertEqual(bar.value(), 0)
                dialog.reject()
        self.assertIsNone(w.auto_probe.task)

    def test_guard_shield_choices_persist_without_starting_a_request(self):
        w = self.w
        w.meter.home.mkdir(exist_ok=True, parents=True)
        (w.meter.home/'auth.json').touch()
        w.auto_probe.reset_login()
        due = int(time.time()) + 1800
        w.windows = [dict(window_minutes=300, remaining_percent=90, resets_at=due)]
        w.draw()
        self.finish_animation()
        point = self.hit('quota-guard')
        self.mouse(QEvent.MouseButtonPress, point)
        self.mouse(QEvent.MouseButtonRelease, point)
        dialog = w.guard_dialog
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.buttons[300,'off'].isChecked())
        self.assertTrue(dialog.buttons[10080,'off'].isChecked())
        self.assertEqual(dialog.intervals.checkedId(), 30)
        self.assertFalse(dialog.intervals.button(15).isEnabled())
        QTest.mouseClick(dialog.buttons[300,'hello'], Qt.LeftButton)
        self.assertTrue(dialog.intervals.button(15).isEnabled())
        QTest.mouseClick(dialog.intervals.button(15), Qt.LeftButton)
        QTest.mouseClick(dialog.buttons[10080,'probe'], Qt.LeftButton)
        QTest.mouseClick(dialog.save_button, Qt.LeftButton)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(w.auto_probe.guard.modes,{300:'hello',10080:'probe'})
        self.assertEqual(w.auto_probe.guard.due,{300:due})
        self.assertIsNone(w.auto_probe.task)
        w.show_quota_guard()
        self.assertTrue(dialog.buttons[10080,'probe'].isChecked())
        self.assertEqual(dialog.intervals.checkedId(), 15)
        QTest.mouseClick(dialog.buttons[300,'off'], Qt.LeftButton)
        dialog.reject()
        self.assertEqual(w.auto_probe.guard.modes[300],'hello')

    def test_guard_limits_only_its_stdio_workers(self):
        from hud_qt import GuardPoller
        import os
        import json
        import subprocess

        poller = GuardPoller()
        with patch.dict(os.environ, TOKIO_WORKER_THREADS='12'), patch('hud_qt.subprocess.Popen') as factory, \
                patch('hud_qt.threading.Thread') as reader:
            proc = factory.return_value
            proc.stdin.write.side_effect = len
            poller._start(self.w.meter.home, 'codex.exe', 100)
            env = factory.call_args.kwargs['env']
            self.assertEqual(env['TOKIO_WORKER_THREADS'], '1')
            self.assertEqual(env['CODEX_HOME'], str(self.w.meter.home))
            self.assertEqual(os.environ['TOKIO_WORKER_THREADS'], '12')
            command = factory.call_args.args[0]
            self.assertEqual(command[:5], ['codex.exe', 'app-server', '--listen', 'stdio://', '--log-dir'])
            logs = Path(command[5])
            self.assertTrue(logs.is_dir())
            self.assertEqual(len(command), 6)
            (logs/'logs_fixture.sqlite').touch()
            if os.name == 'nt':
                self.assertEqual(factory.call_args.kwargs['creationflags'], subprocess.DETACHED_PROCESS)
            reader.return_value.start.assert_called_once()
            self.assertEqual(json.loads(proc.stdin.write.call_args.args[0])['method'], 'initialize')
            proc.stdin.flush.assert_called_once()
            old = poller._replies
            poller.close()
            self.assertFalse(logs.exists())
            old.put((105, b'{}'))
            self.assertTrue(poller._replies.empty())
            reader.return_value.start.side_effect = RuntimeError()
            with self.assertRaises(OSError):
                poller._start(self.w.meter.home, 'codex.exe', 106)
            self.assertIsNone(poller.process)
            proc.stdout.close.assert_called_once()

    def test_guard_log_option_falls_back_only_during_handshake(self):
        from types import SimpleNamespace
        from hud_qt import GuardPoller
        from accounts import auth_signature
        home = self.w.meter.home
        home.mkdir(exist_ok=True, parents=True)
        (home/'auth.json').touch()
        auto = SimpleNamespace(home=home, login=auth_signature(home), demo=False,
                               guard=SimpleNamespace(enabled=True, interval=30))
        poller = GuardPoller()
        with patch('hud_qt.subprocess.Popen') as factory, patch('hud_qt.threading.Thread'), \
                patch('hud_qt.time.time', return_value=101):
            proc = factory.return_value
            proc.stdin.write.side_effect = len
            proc.poll.return_value = 2
            poller._start(home, 'codex.exe', 100)
            logs = Path(factory.call_args.args[0][-1])
            self.assertIsNone(poller.poll(auto))
            self.assertFalse(logs.exists())
            self.assertEqual(poller.next_read, 101)
            poller._start(home, 'codex.exe', 101)
            self.assertEqual(factory.call_args.args[0], ['codex.exe','app-server','--listen','stdio://'])
            self.assertIsNone(poller.poll(auto))
            self.assertEqual(poller.next_read, 161)
            self.assertEqual(proc.stdin.write.call_count, 2)

            with patch('accounts.tempfile.TemporaryDirectory', side_effect=OSError):
                fresh = GuardPoller()
                fresh._start(home, 'codex.exe', 101)
                self.assertNotIn('--log-dir', factory.call_args.args[0])
                fresh.close()

    def test_guard_reader_needs_a_complete_line_and_reports_eof(self):
        import io
        from hud_qt import GuardPoller
        poller = GuardPoller()
        stream = io.BytesIO(b'{"id":1}\r\n{"id":2}\n{"id":3}')
        with patch('hud_qt.time.time', side_effect=[101, 103]):
            poller._listen(stream, poller._replies)
        self.assertTrue(stream.closed)
        self.assertEqual(poller._replies.get_nowait(), (101, b'{"id":1}\r\n'))
        self.assertEqual(poller._replies.get_nowait(), (103, b'{"id":2}\n'))
        with self.assertRaises(OSError):
            poller._receive(105)

    def test_guard_deadline_uses_complete_reply_arrival_before_the_next_tick(self):
        import json
        from types import SimpleNamespace
        from hud_qt import GuardPoller
        from accounts import auth_signature
        home = self.w.meter.home
        home.mkdir(exist_ok=True, parents=True)
        (home/'auth.json').touch()
        auto = SimpleNamespace(home=home, login=auth_signature(home), demo=False,
                               guard=SimpleNamespace(enabled=True, interval=30))
        raw = dict(limitId='codex', primary=dict(windowDurationMins=300,usedPercent=40,resetsAt=2000))
        reply = json.dumps(dict(id=2, result=dict(rateLimits=raw))).encode()+b'\n'
        for case in ('complete', 'late', 'wrong-id', 'empty', 'exited', 'broken-pipe', 'changed-login'):
            with self.subTest(case=case), patch('hud_qt.subprocess.Popen') as factory, \
                    patch('hud_qt.threading.Thread'), \
                    patch('hud_qt.time.time', return_value=100) as clock:
                poller = GuardPoller()
                proc = factory.return_value
                proc.stdin.write.side_effect = len
                proc.poll.return_value = None
                poller._start(home, 'codex.exe', 100)
                poller.guard = auto.guard
                poller._replies.put((100, b'{"id":1,"result":{}}\n'))
                self.assertIsNone(poller.poll(auto))
                self.assertEqual(poller.request, 2)
                if case in ('complete', 'changed-login', 'exited'):
                    poller._replies.put((114.99, reply))
                elif case == 'wrong-id':
                    poller._replies.put((114.99, b'{"id":999,"result":{}}\n'))
                clock.return_value = 115.01
                if case in ('wrong-id', 'late'):
                    poller._replies.put((115.01, reply))
                elif case == 'changed-login':
                    (home/'auth.json').write_text('changed')
                elif case == 'exited':
                    proc.poll.return_value = 1
                elif case == 'broken-pipe':
                    poller._replies.put(None)
                    proc.stdin.close.side_effect = BrokenPipeError()
                result = poller.poll(auto)
                if case == 'complete':
                    self.assertEqual(result,(raw,100))
                    self.assertIs(poller.process,proc)
                    self.assertEqual(poller.next_read,130)
                    self.assertFalse(poller.error)
                    poller.close()
                else:
                    self.assertIsNone(result)
                    self.assertIsNone(poller.process)
                    if case != 'changed-login':
                        self.assertTrue(poller.error)
                        self.assertAlmostEqual(poller.next_read,175.01)

    def test_guard_timeout_after_a_good_read_recovers_at_next_regular_slot_only_once(self):
        import json
        from types import SimpleNamespace
        from accounts import auth_signature, POLL_SECONDS
        from hud_qt import GuardPoller
        home = self.w.meter.home
        home.mkdir(exist_ok=True, parents=True)
        (home/'auth.json').touch()
        raw = dict(limitId='codex', primary=dict(windowDurationMins=300, usedPercent=32, resetsAt=5000))
        for interval in POLL_SECONDS:
            for cause in ('timeout', 'late_reply', 'rpc_error', 'invalid_reply'):
                with self.subTest(interval=interval, cause=cause), patch('hud_qt.subprocess.Popen') as popen, \
                        patch('hud_qt.threading.Thread'), patch('hud_qt.time.time', return_value=100) as clock:
                    auto = SimpleNamespace(home=home, login=auth_signature(home), demo=False,
                                           guard=SimpleNamespace(enabled=True, interval=interval))
                    poller = GuardPoller()
                    proc = popen.return_value
                    proc.poll.return_value = None
                    proc.stdin.write.side_effect = len
                    def connect(now):
                        poller._start(home, 'codex.exe', now)
                        poller._replies.put((now, b'{"id":1,"result":{}}\n'))
                        self.assertIsNone(poller.poll(auto))
                    connect(100)
                    poller._replies.put((101, json.dumps(dict(id=2, result=dict(rateLimits=raw))).encode()))
                    clock.return_value = 101
                    self.assertEqual(poller.poll(auto), (raw, 100))
                    sent = 100 + interval
                    clock.return_value = sent
                    self.assertIsNone(poller.poll(auto))
                    old = poller._replies
                    if cause == 'late_reply':
                        old.put((sent+15.5, json.dumps(dict(id=3, result=dict(rateLimits=raw))).encode()))
                    elif cause == 'rpc_error':
                        old.put((sent+2, b'{"id":3,"error":{"message":"private-marker"}}'))
                    elif cause == 'invalid_reply':
                        old.put((sent+2, b'private-marker'))
                    clock.return_value = now = sent+16
                    self.assertIsNone(poller.poll(auto))
                    self.assertIsNone(poller.process)
                    self.assertEqual(poller.last_failure['reason'], cause)
                    self.assertNotIn('private-marker', json.dumps(poller.last_failure))
                    if cause in ('timeout', 'late_reply'):
                        self.assertEqual(poller.next_read, max(now, sent+interval))
                    else:
                        self.assertEqual(poller.next_read, now+max(60, interval))
                    clock.return_value = retry = poller.next_read
                    old.put((retry, b'{"id":2,"result":{}}'))
                    connect(retry)
                    clock.return_value = retry+16
                    self.assertIsNone(poller.poll(auto))
                    self.assertEqual(poller.next_read, retry+16+max(60, interval))
                    self.assertEqual(poller.last_failure['reason'], 'timeout')
                    poller.close()
                    self.assertIsNone(poller.last_failure)

    def test_guard_poll_reuses_connection_and_ignores_stale_reply(self):
        from unittest.mock import Mock
        import json
        from hud_qt import GuardPoller
        auto = self.w.auto_probe
        auto.home.mkdir(parents=True, exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        auto.configure_guard({300:'hello',10080:'off'}, [],interval=15)
        poller = GuardPoller()
        proc = Mock()
        poller.process, poller.guard = proc,auto.guard
        proc.poll.return_value = None
        proc.stdin.write.side_effect = len
        poller.request, poller.sent = 1, 100
        def send(**args):
            poller._replies.put((clock.return_value, json.dumps(args).encode()))
        raw = dict(limitId='codex', primary=dict(windowDurationMins=300, resetsAt=17000, usedPercent=40))
        with patch('hud_qt.time.time',return_value=101) as clock:
            send(id=1,result={})
            self.assertIsNone(poller.poll(auto))
            self.assertEqual(json.loads(proc.stdin.write.call_args.args[0])['method'],'account/rateLimits/read')
            send(id=2,result=dict(rateLimitsByLimitId=dict(codex=raw)))
            self.assertEqual(poller.poll(auto),(raw,101))
            clock.return_value = 115
            poller.poll(auto)
            self.assertEqual(proc.stdin.write.call_count,2)
            clock.return_value = 116
            poller.poll(auto)
            self.assertEqual(proc.stdin.write.call_count,3)
            clock.return_value = 117
            send(method='account/rateLimits/updated',params=dict(rateLimits=raw))
            send(id=3,result=dict(rateLimits=raw))
            self.assertEqual(poller.poll(auto),(raw,117))
            auto.configure_guard({300:'off',10080:'off'},[])
            self.assertIsNone(poller.poll(auto))
            self.assertIsNone(poller.process)
            proc.stdin.close.assert_called_once()

    def test_subscription_snapshot_reaches_guard_before_timer_without_chat(self):
        w = self.w
        w.meter.home.mkdir(exist_ok=True,parents=True)
        (w.meter.home/'auth.json').touch()
        w.account_boundary.poll(time.time())
        w.auto_probe.reset_login()
        w.auto_probe.configure(False, False)
        now = time.time()+1
        old = dict(window_minutes=300, resets_at=now+600, remaining_percent=30, observed_at=now-1)
        w.auto_probe.configure_guard({300:'hello',10080:'off'},[old])
        w.app_active = False
        raw = dict(limitId='codex', planType='plus',
                   primary=dict(windowDurationMins=300,usedPercent=0,resetsAt=now+17999))
        with patch.object(w.guard_poller,'poll',return_value=(raw,now)), \
                patch('auto_probe.guard_subscription',return_value=True), patch('auto_probe.Detection') as start:
            w._on_tick()
            w.auto_probe.guard_check.result(timeout=2)
            w._on_tick()
            self.assertTrue(w.quota_caption.startswith('订阅快照'))
            self.assertEqual(w.windows[0]['remaining_percent'],100)
            self.assertEqual(start.call_count,1)
            self.assertEqual(start.call_args.kwargs['guard_action'],'hello')
            start.return_value.private_profile = None

    def test_guard_new_snapshot_applies_without_active_chat_and_rearms(self):
        w = self.w
        w.meter.home.mkdir(exist_ok=True,parents=True)
        (w.meter.home/'auth.json').touch()
        w.account_boundary.poll(time.time())
        w.auto_probe.reset_login()
        w.auto_probe.configure(False,False)
        w.auto_probe.configure_guard({300:'hello',10080:'off'}, [])
        now = time.time() + .1
        w.auto_probe.guard_events = [(dict(plan_type='plus',primary=dict(
            window_minutes=300, used_percent=7, resets_at=now+17995)), now)]
        w.app_active = False
        with patch.object(w,'request_quota_refresh') as refresh:
            w._on_tick()
        refresh.assert_called_once_with(manual=False)
        self.assertEqual(w.windows[0]['remaining_percent'],93)
        self.assertEqual(w.auto_probe.guard.due,{300:now+17995})
        self.assertTrue(w.windows[1]['pending'])

    def test_quota_clock_hover_reports_elapsed_seconds_in_the_correct_units(self):
        w = self.w
        w.loading = False
        now = 1700000000
        w.windows = [
            dict(window_minutes=300, remaining_percent=60, resets_at=now+5*3600-3661),
            dict(window_minutes=10080, remaining_percent=74, resets_at=now+7*86400-27292),
        ]
        with patch('hud_model.time.time', return_value=now):
            snap = w.hud_snapshot()
        self.assertEqual(snap['quotas'][1]['clock_text'], '6d16h')
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            for i, expected in enumerate(('1 小时 1 分 1 秒', '7 小时 34 分 52 秒')):
                self.mouse(QEvent.MouseMove, self.hit(f'clock-{i}'))
                self.assertIn('本周期已过 ' + expected, w._tooltip._text)

    def test_plus_dual_clocks_are_independent_and_clear_on_pro(self):
        w = self.w
        w.set_skin('obsidian')
        now = time.time()
        w.loading = False
        w.account_boundary.not_before = now - 60
        week = dict(window_minutes=10080, used_percent=12, resets_at=now+5*86400)
        short = dict(window_minutes=300, used_percent=77, resets_at=now+7200)

        def refresh(plan, at):
            raw = dict(plan_type=plan, primary=week)
            if plan == 'plus':
                raw['secondary'] = short
            w.tail = SimpleNamespace(rate_limits=raw, rate_limits_at=at)
            w.refresh_official()
            w.tail = None

        refresh('plus', now-2)
        self.expand()
        self.assertLess(self.hit('clock-0').y(), self.hit('clock-1').y())
        lines = []
        class ClockPainter:
            def drawLine(self, *args):
                if len(args) == 2 and isinstance(args[0], QPointF):
                    lines.append(args)
                super().drawLine(*args)

        with record_painters(ClockPainter):
            w.grab()
        regions = {key: rect for rect, key, _ in w._hit_regions}
        for i, count in enumerate((5, 7)):
            bar = regions[f'quota-{i}']
            cuts = sorted(a.x() for a, b in lines if bar.contains(a) and bar.contains(b) and a.x() == b.x())
            edges = [bar.left(), *cuts, bar.right()]
            self.assertEqual(len(edges) - 1, count)
            for left, right in zip(edges, edges[1:]):
                self.assertAlmostEqual(right - left, bar.width() / count)
            clock = regions[f'clock-{i}']
            center = clock.center()
            # Count only strokes crossing the ring, excluding the alarm bells.
            radius2 = (clock.width()/2)**2
            def distance2(point):
                return QPointF.dotProduct(point-center, point-center)
            self.assertEqual(sum(distance2(a) < radius2 < distance2(b) for a, b in lines), count)
        for action, expected in [('clock-0','5 小时额度'), ('quota-0','余 23%'),
                                 ('clock-1','7 天额度'), ('quota-1','余 88%')]:
            self.mouse(QEvent.MouseMove, self.hit(action))
            self.assertIn(expected, w._tooltip._text)
            if action.startswith('quota-'):
                self.assertIn('时间余', w._tooltip._text)
                self.assertIn('个百分点', w._tooltip._text)
        refresh('pro', now-1)
        w.draw()
        w.repaint()
        self.assertEqual([q['window_minutes'] for q in w.hud_snapshot()['quotas']], [10080])
        self.assertNotIn('clock-1', [key for _,key,_ in w._hit_regions])

    def test_plus_manual_refresh_reads_another_thread_after_reset(self):
        import json
        from datetime import datetime, timezone
        w = self.w
        now = int(time.time())
        w.loading = False
        w.meter.home.mkdir(exist_ok=True)
        (w.meter.home/'auth.json').touch()
        from accounts import AccountBoundary
        w.account_boundary = AccountBoundary(w.meter.home)
        w.account_boundary.not_before = now-200
        week = dict(window_minutes=10080,used_percent=15,resets_at=now+500000)
        old = dict(window_minutes=300,used_percent=95,resets_at=now-50)
        w.tail = SimpleNamespace(rate_limits=dict(plan_type='plus',primary=old,secondary=week), rate_limits_at=now-60)
        w.refresh_official()
        w.tail = None
        self.assertTrue(w.windows[0]['pending'])
        folder = w.meter.home/'sessions'
        folder.mkdir(exist_ok=True)
        def event(at, window):
            return json.dumps(dict(type='event_msg',timestamp=datetime.fromtimestamp(at,timezone.utc).isoformat(),
                              payload=dict(type='token_count',rate_limits=dict(plan_type='plus',primary=window))))+'\n'
        (folder/'other.jsonl').write_text(event(now-20,dict(old,used_percent=3,resets_at=now+17200)) +
                                         event(now-10,week)+'{bad}\n', encoding='utf8')
        def refresh_from_menu():
            menu = self.app.activePopupWidget()
            next(a for a in menu.actions() if a.text() == '刷新对话与额度').trigger()
            menu.close()

        QTimer.singleShot(0, refresh_from_menu)
        w._show_context_menu(w.geometry().center())
        for _ in range(100):
            QTest.qWait(15)
            w.pump_queue()
            if not w.official_busy:
                break
        self.assertFalse(w.official_busy)
        w.refresh_official()
        self.assertEqual([row['remaining_percent'] for row in w.windows], [97,85])
        self.assertEqual(w.windows[0]['resets_at'], now+17200)
        self.assertIn('已更新', w._toast_text)

    def test_missing_session_log_can_load_local_account_quota_without_chat_values(self):
        from accounts import AccountBoundary
        w = self.w
        w.meter.home.mkdir(exist_ok=True)
        (w.meter.home/'auth.json').touch()
        w.account_boundary = AccountBoundary(w.meter.home)
        w.loading = True
        w.error = '日志读取失败 · FileNotFoundError'
        w.rate, w.total = 77, 2000
        now = time.time()
        snapshot = dict(plan_type='plus',
                        primary=dict(window_minutes=300, used_percent=65, resets_at=now+10000),
                        secondary=dict(window_minutes=10080, used_percent=54, resets_at=now+420000))
        with patch('runtime.threading.Thread') as worker:
            w.tick_update()
            worker.assert_called_once()
            w._on_quota_scan(0, False, [(snapshot, now)])
            w.tick_update()
            worker.assert_called_once()
        w.grab()
        snap = w.hud_snapshot()
        self.assertEqual([q['remaining_percent'] for q in snap['quotas']], [35,46])
        self.assertEqual(snap['session']['total_text'], '—')
        self.assertIsNone(snap['context_window'])
        self.assertIn('quota-1', [key for _,key,_ in w._hit_regions])
        self.assertEqual(snap['composer'], ('读取中', '慢点用', True))
        self.assertIn('本机未找到',snap['feedback']['message'])

    def test_guard_dialog_open_during_identity_check_restores_saved_modes(self):
        from accounts import AccountBoundary
        w = self.w
        auto = w.auto_probe
        auto.home.mkdir(exist_ok=True,parents=True)
        (auto.home/'auth.json').touch()
        w.account_boundary = AccountBoundary(auto.home)
        auto.reset_login()
        auto.configure(False,False)
        self.assertTrue(auto.configure_guard({300:'hello',10080:'probe'},[],interval=120))
        auto.verify_account = True
        auto.reset_login()
        w.show_quota_guard()
        dialog = w.guard_dialog
        self.assertFalse(dialog.save_button.isEnabled())
        with patch('auto_probe.read_account_key',return_value='f'*64):
            auto.check_identity()
            auto.identity_check.result(timeout=3)
            auto.check_identity()
        dialog.refresh()
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertTrue(dialog.buttons[300,'hello'].isChecked())
        self.assertTrue(dialog.buttons[10080,'probe'].isChecked())
        self.assertEqual(dialog.intervals.checkedId(),120)
        dialog.reject()

    def test_quota_empty_refresh_does_not_enable_guard_or_probe(self):
        from skins import SKINS
        w = self.w
        w.set_view_mode('expanded')
        w.windows = []
        with patch.object(w, 'request_quota_refresh') as refresh, patch('auto_probe.Detection') as probe:
            for skin in SKINS:
                w.set_skin(skin)
                w.draw()
                self.finish_animation()
                point = self.hit('refresh-quota')
                self.mouse(QEvent.MouseButtonPress, point)
                self.mouse(QEvent.MouseButtonRelease, point)
                refresh.assert_called_once_with()
                refresh.reset_mock()
            self.assertFalse(w.auto_probe.guard.enabled)
            probe.assert_not_called()

    def test_pending_quota_scan_throttled_and_dropped_after_login_change(self):
        from accounts import AccountBoundary
        w = self.w
        w.meter.home.mkdir(exist_ok=True)
        auth = w.meter.home/'auth.json'
        auth.write_text('account1')
        w.account_boundary = AccountBoundary(w.meter.home)
        w.app_active = True
        now = time.time()
        week = dict(window_minutes=10080,used_percent=15,resets_at=now+500000)
        short = dict(window_minutes=300,used_percent=3,resets_at=now+17500)
        raw = dict(plan_type='plus', primary=week)
        w.refresh_official([(raw, now)])
        self.assertTrue(w.windows[0]['pending'])
        with patch('runtime.threading.Thread') as worker:
            w.tick_update()
            self.assertTrue(w.official_busy)
            w._on_quota_scan(0, True, [])
            self.assertIn('等待 Codex', w._toast_text)
            w.tick_update()
            worker.assert_called_once()
            self.assertIsNone(w.windows[0]['remaining_percent'])
            w.request_quota_refresh()
            self.assertEqual(worker.call_count, 2)
            late = [(dict(plan_type='plus',primary=short,secondary=week),now)]
            auth.write_text('another login')
            w._on_quota_scan(0, True, late)
            self.assertTrue(w.windows[0]['pending'])
            self.assertTrue(w.account_boundary.poll(time.time()))
            w.reset_account()
            w._on_quota_scan(0, False, late)
            self.assertEqual(w.windows, [])

    def test_brand_replaces_chat_and_model_names_in_both_headers(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['header'].update(model='hidden-model', chat_title='hidden-chat', full_title='hidden-chat' * 20)
        texts = []
        class TextPainter:
            def drawText(self, *args):
                texts.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)

        with patch.object(w, 'hud_snapshot', return_value=snap):
            w.set_view_mode('expanded')
            w._toast_text = ''  # 切换视图的提示会临时占用标题位置
            w._morph_anim.stop()
            w._sync_size_immediate(snap)
            texts.clear()
            with record_painters(TextPainter):
                w.grab()
            self.assertIn('Astra-Take-me-away', texts)
            self.assertNotIn('hidden-model', ''.join(texts))
            self.assertNotIn('hidden-chat', ''.join(texts))
    def test_view_notice_keeps_version_button_and_cost_rows_in_place(self):
        w = self.w
        self.expand()
        w._toast_text = ''
        def targets():
            w.grab()
            return {action: rect.getRect() for rect, action, _ in w._hit_regions
                    if action in ('version', 'cost-turn', 'cost-session')}
        before = targets()
        self.assertIn('version', before)
        self.assertIn('cost-turn', before)
        w._show_toast('视图：常驻完整面板')
        self.assertEqual(targets(), before)

    def test_pulse_avoids_remeasuring_expanded_card_and_preserves_hits(self):
        w = self.w
        w.set_skin('obsidian')
        self.expand()
        w._toast_text = ''
        with patch.object(w, '_cost_detail', wraps=w._cost_detail) as measure:
            w.draw()
            w.grab()
            w.grab()
            self.assertEqual(measure.call_count, 1)
        w.repaint()  # flush the full update scheduled by draw before requesting a small region
        regions = list(w._hit_regions)
        with patch.object(w, '_paint_expanded', wraps=w._paint_expanded) as paint, \
                patch.object(w, '_draw_status_dot', wraps=w._draw_status_dot) as dot:
            w.repaint(w._pulse_rect())
            dot.assert_called_once()
            paint.assert_not_called()
        self.assertEqual(w._hit_regions, regions)
        w._ui_hide()
        self.assertFalse(w._appear_timer.isActive())
        w.show_overlay()
        self.assertTrue(w._appear_timer.isActive())

    def test_small_card_pulse_preserves_hits_and_skips_full_repaint(self):
        w = self.w
        w.set_skin('obsidian')
        w.set_view_mode('floating')
        self.finish_animation()
        w._toast_text = ''
        w.draw()
        w.repaint()
        regions = list(w._hit_regions)
        self.assertTrue(regions)
        with patch.object(w, '_paint_pill', wraps=w._paint_pill) as paint, \
                patch.object(w, '_draw_status_dot', wraps=w._draw_status_dot) as dot:
            w.repaint(w._pulse_rect())
            dot.assert_called_once()
            paint.assert_not_called()
        self.assertEqual(w._hit_regions, regions)
    def test_passive_duplicate_frame_skips_layout_but_manual_draw_does_not(self):
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        self.finish_animation()
        w._toast_text = ''
        w.windows = []
        w.draw()
        with patch.object(w, '_sync_size_immediate', wraps=w._sync_size_immediate) as layout:
            w._ui_draw()
            layout.assert_not_called()
            w.draw()
            layout.assert_called_once()
            w.quota_caption = '新快照'
            w._ui_draw()
            self.assertEqual(layout.call_count, 2)

    def test_model_lamp_distinguishes_match_conflict_and_no_data(self):
        w = self.w
        for skin in ('obsidian', 'frosted'):
            w.set_skin(skin)
            theme = w._active_theme()
            def bulb(state):
                bitmap = QImage(24, 24, QImage.Format_ARGB32)
                bitmap.fill(Qt.transparent)
                painter = QPainter(bitmap)
                try:
                    w._paint_match_lamp(painter, QPointF(12, 12), state, theme)
                finally:
                    painter.end()
                return bitmap.pixelColor(12, 9)
            green, red, yellow = bulb('match'), bulb('mismatch'), bulb('retry')
            self.assertGreater(green.green(), green.red())
            self.assertGreater(red.red(), red.green())
            self.assertGreater(min(yellow.red(), yellow.green()), yellow.blue())
            for state in ('idle', 'aligned', 'waiting', 'empty', 'partial'):
                self.assertEqual(bulb(state).alpha(), 0)

    def test_compaction_dot_hit_priority_and_inline_toggle(self):
        w = self.w
        w.loading = False
        w.performance.update(context_window=dict(used=153, limit=1000, free=847, percent=15.3), compactions=12)
        self.expand()
        pos = self.hit('context-compaction')
        rects = {key: rect for rect, key, _ in w._hit_regions}
        dot = rects['context-compaction']
        self.assertEqual((dot.width(), dot.height()), (18, 18))
        self.assertTrue(rects['context-window'].contains(dot))
        self.assertLess(dot.bottom(), rects['context-bar-used'].top())
        for offset, target in ((-11, 'context-window'), (0, 'context-compaction'), (11, 'context-window')):
            self.mouse(QEvent.MouseMove, pos + QPoint(round(offset*w.render_scale), 0))
            self.assertEqual(w._hover_target, target)
            self.assertEqual(w._tooltip._text.startswith('压缩12次'), offset == 0)
        self.mouse(QEvent.MouseMove, self.hit('context-bar-used'))
        self.assertIn('153 Token', w._tooltip._text)
        for expanded in (True, False):
            point = self.hit('context-compaction')
            self.mouse(QEvent.MouseMove, point)
            self.mouse(QEvent.MouseButtonPress, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            w.repaint()
            self.assertEqual(w.context_open, expanded)
            self.assertEqual(next(r for r, k, _ in w._hit_regions if k == 'context-compaction'), dot)
            self.mouse(QEvent.MouseMove, self.hit('context-compaction'))
            self.assertTrue(w._tooltip.isVisible())
            self.assertEqual(w._tooltip._text, '压缩12次：建议新开对话')

    def test_compaction_refresh_leaves_other_controls_unchanged(self):
        w = self.w
        w.loading = False
        w.placement = OverlayPlacement([80, 80])  # 向下展开，指针保持在原位。
        w.performance.update(context_window=dict(used=153, limit=1000, free=847, percent=15.3), compactions=2)
        self.expand()
        with patch.object(w.desktop_colors, 'foreground', return_value=w.host['hwnd']):
            self.mouse(QEvent.MouseMove, self.hit('cost-turn'))
            with self.subTest(action='cost-turn'), patch.object(w, '_hit_test', wraps=w._hit_test) as hit:
                w._update_appearance()
                hit.assert_not_called()
            for action in ('context-window', 'context-bar-used', 'context-compaction'):
                with self.subTest(action=action):
                    point = (self.hit('context-compaction') - QPoint(round(25*w.render_scale), 0)
                             if action == 'context-window' else self.hit(action))
                    self.mouse(QEvent.MouseMove, point)
                    self.mouse(QEvent.MouseButtonPress, point)
                    self.mouse(QEvent.MouseButtonRelease, point)
                    w.repaint()
                    w._update_appearance()
                    self.assertEqual(w._hover_target, action)
                    self.assertEqual(w._tooltip.isVisible(), action == 'context-compaction')

    def test_compaction_hover_refreshes_after_language_loading_and_hidden_module(self):
        w = self.w
        w.loading = False
        ctx = dict(used=153, limit=1000, free=847, percent=15.3)
        w.performance.update(context_window=ctx, compactions=10, timing=dict(elapsed_ms=1000))
        self.expand()
        self.mouse(QEvent.MouseMove, self.hit('context-compaction'))
        self.assertEqual(w._tooltip._text, '压缩10次：紧张')

        def refresh(expected=None):
            w.draw()
            w.repaint()
            with patch.object(w.desktop_colors, 'foreground', return_value=w.host['hwnd']):
                w._update_appearance()
            self.assertEqual(any(k == 'context-compaction' for _, k, _ in w._hit_regions), expected is not None)
            if expected:
                self.assertTrue(w._tooltip.isVisible())
                self.assertEqual(w._tooltip._text, expected)
            else:
                self.assertNotEqual(w._hover_target, 'context-compaction')
                self.assertFalse(w._tooltip.isVisible() and w._tooltip._text.startswith('压缩'))

        w.performance['compactions'] = 11
        refresh('压缩11次：建议新开对话')
        w.set_language('en')
        refresh('11 compactions: Consider starting a new chat')
        w.set_language('zh')
        w.performance['compactions'] = 4
        refresh('压缩4次：正常使用')
        w.loading = True
        refresh()
        self.assertFalse(w._tooltip.isVisible())
        w.loading = False
        w.performance['compactions'] = 0
        refresh('压缩0次：正常使用')
        w.performance.update(context_window=None, compactions=1)
        refresh()
        w.performance['context_window'] = ctx
        refresh('压缩1次：正常使用')
        for bad in (None, -1, 1.5, False, '2'):
            w.performance['compactions'] = bad
            refresh()
        w.performance['compactions'] = 12
        refresh('压缩12次：建议新开对话')
        w.display_options['full'] = ['context']
        refresh()
        self.assertFalse(w._tooltip.isVisible())
        w.display_options['full'] = []
        refresh('压缩12次：建议新开对话')

    def test_compaction_dot_and_usage_warning_fit_narrow_card_independently(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFontMetricsF
        w = self.w
        snap = w.hud_snapshot()
        image = QImage(264, 65, QImage.Format_RGB32)
        labels = {}

        class Measure(QPainter):
            def drawText(self, rect, flags, text):
                labels[text] = (rect, QFontMetricsF(self.font()).horizontalAdvance(text), self.pen().color().name())
                return super().drawText(rect, flags, text)

        for language, skin in (('zh', 'forest'), ('en', 'frosted')):
            w.set_language(language)
            w.set_skin(skin)
            theme = w._active_theme()
            last_x = None
            for pct, count in ((94.9, 0), (95, 0), (100, 0), (15.3, 12), (15.3, 6), (15.3, None)):
                limit = 999_990_000_000
                used = round(limit*pct/100)
                snap.update(context_window=dict(used=used, limit=limit, free=limit-used, percent=pct), compactions=count)
                w._hit_regions.clear()
                labels.clear()
                with Measure(image) as painter:
                    w._paint_context(painter, QRectF(0, 0, 264, 65), snap, theme, None, None)
                percent, length, ink = labels[f'{pct:.1f}%']
                if last_x is not None:
                    self.assertEqual(percent.left(), last_x)
                last_x = percent.left()
                if count is None:
                    self.assertFalse(any(k == 'context-compaction' for _, k, _ in w._hit_regions))
                    self.assertTrue(any(w.ui('压缩记录待更新') in k for k in labels))
                    continue
                dot = next(r for r, k, _ in w._hit_regions if k == 'context-compaction')
                pixel = image.pixelColor(dot.center().toPoint())
                if count:
                    self.assertEqual(pixel.name(), theme[{6:'warn',12:'danger'}[count]])
                else:
                    self.assertNotEqual(pixel.name(), theme['muted'])
                self.assertTrue(any(k == 'context-count' and f'{count}' in tip for _, k, tip in w._hit_regions))
                title, length, _ = labels[w.ui('上下文窗口')]
                self.assertLess(title.left()+length, dot.left())
                self.assertGreater(percent.left(), dot.right())
                self.assertLessEqual(labels[f'{pct:.1f}%'][1], percent.width())
                self.assertEqual(ink, theme['danger'] if pct >= 95 else theme['fg'])
                amount, length, _ = next(v for k, v in labels.items() if k.endswith(' / 999.99B'))
                self.assertLessEqual(length, amount.width())
                self.assertGreater(amount.left(), percent.right())
                self.assertTrue(any(w.ui(f'压缩 {count} 次') in k for k in labels))

    def test_compaction_dot_uses_deduplicated_session_telemetry(self):
        from telemetry import SessionTelemetry
        from hud_fixtures import obj, snap
        w = self.w
        w.loading = False
        tail = SessionTelemetry(Path(self.folder.name), 'synthetic')
        w.thread = tail.session
        for at in (1, 1, 2, 2):
            tail.consume(obj('compacted', {}, at))
        w.accept_tail(tail)
        self.assertIsNone(w.hud_snapshot()['compactions'])
        event = snap(s=3)
        event['payload']['info']['model_context_window'] = 1000
        tail.consume(event)
        w.sync_performance()
        self.assertEqual(w.hud_snapshot()['compactions'], 2)
        self.expand()
        self.mouse(QEvent.MouseMove, self.hit('context-compaction'))
        self.assertEqual(w._tooltip._text, '压缩2次：正常使用')

    def test_compaction_editor_updates_dot_and_preserves_limits_on_restart(self):
        w = self.w
        w.loading = False
        w.performance.update(context_window=dict(used=153, limit=1000, free=847, percent=15.3), compactions=6)
        self.expand()
        w.show_display_options()
        dialog = w.display_dialog
        self.app.processEvents()
        QTest.mouseClick(dialog.tabs.button(2), Qt.LeftButton)
        normal, tight = dialog.compaction_boxes
        self.assertEqual((normal.value(), tight.value()), (5, 10))
        def enter(box, n):
            box.setFocus()
            box.selectAll()
            QTest.keyClicks(box, str(n))
            QTest.keyClick(box, Qt.Key_Tab)
            w.repaint()
            return next(tip for _, k, tip in w._hit_regions if k == 'context-compaction')
        self.assertEqual(enter(normal, 12), '压缩6次：正常使用')
        self.assertEqual(tight.value(), 13)
        self.assertEqual(enter(tight, 5), '压缩6次：建议新开对话')
        self.assertEqual(normal.value(), 4)
        self.assertEqual(enter(tight, 8), '压缩6次：紧张')
        w.set_language('en')
        self.assertEqual([label.text() for _,_,label in dialog.compaction_ranges],
                         ['Normal 0–4', 'Tight 5–8', 'New chat ≥9'])
        dialog.close()
        new = QtHUDWindow(home=w.meter.home, data=w.meter.data, start_services=False)
        try:
            self.assertEqual(new.display_options['compaction_limits'], [4, 8])
        finally:
            new.close()
            new.meter.db.close()
        dialog.reset()
        self.assertEqual((normal.value(), tight.value()), (5, 10))
        self.assertNotIn('compaction_limits', read_preferences(w.preferences_path)['display'])

    def test_context_categories_without_hover_expansion(self):
        from skins import SKINS
        w = self.w
        w._init_demo_data()
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=8100, limit=10000, free=1900, percent=81)
        snap['context_mix'] = dict(counts=dict(exchange=6000, tools=2100), overflow=False)
        w.set_hover_opens_panel(False)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            w.set_view_mode('expanded')
            self.finish_animation()
            for skin in SKINS:
                w.set_skin(skin)
                self.finish_animation()
                self.mouse(QEvent.MouseMove, self.hit('context-bar-exchange'))
                self.assertTrue(w._tooltip.isVisible(), skin)
                self.assertIn('工具交互', w._tooltip._text)
                self.assertIn('60.00%', w._tooltip._text)
                self.mouse(QEvent.MouseMove, self.hit('context-share'))
                self.assertIn('系统工具', w._tooltip._text)
                self.mouse(QEvent.MouseMove, self.hit('quota-0'))
                self.assertFalse(w._tooltip.isVisible(), skin)

    def test_hover_over_ranked_segments_on_both_sides_of_expansion(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=8100, limit=10000, free=1900, percent=81)
        counts = dict(system=700, tools=1000, other=300, messages=100, exchange=6000)
        snap['context_mix'] = dict(counts=counts, overflow=False)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            for expanded in (False, True):
                self.assertEqual(w.context_open, expanded)
                for key, name, value in (('exchange','工具交互',6000), ('tools','系统工具',1000),
                                         ('system','系统提示',700), ('rest','其余 2 项合计',400),
                                         ('free','剩余空间',1900)):
                    self.mouse(QEvent.MouseMove, self.hit('context-bar-'+key))
                    self.assertTrue(w._tooltip.isVisible())
                    tip = w._tooltip._text
                    self.assertIn(name, tip)
                    self.assertIn(f'{value:,} Token', tip)
                    self.assertIn(f'{value/100:.2f}%', tip)
                if expanded:
                    self.mouse(QEvent.MouseMove, self.hit('context-part-messages'))
                    self.assertIn('100 Token', w._tooltip._text)
                    self.assertIn('1.00%', w._tooltip._text)
                point = self.hit('context-bar-exchange')
                self.mouse(QEvent.MouseButtonPress, point)
                self.mouse(QEvent.MouseButtonRelease, point)
                w.repaint()
            self.assertFalse(w.context_open)

    def test_green_usage_in_dark_and_light_themes_does_not_follow_custom_curve(self):
        from PySide6.QtCore import QRectF
        from hud_model import context_rows
        w = self.w
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=8770, limit=10000, free=1230, percent=87.7)
        w.display_options['trend_color'] = '#9972ff'
        for skin, green in [('forest','#6ef087'),('frosted','#087d50')]:
            w.set_skin(skin)
            theme = w._active_theme()
            for mix in (None,dict(counts=dict(messages=7000,system=1000,tools=770),overflow=False)):
                snap['context_mix'] = mix
                rows = context_rows(snap,theme['dark'],theme)
                if rows:
                    self.assertEqual(rows[0][2],green)
                    self.assertEqual(len(set(r[2] for r in rows)),4)
                img = QImage(320,70,QImage.Format_RGB32)
                img.fill(0)
                class Measure(QPainter):
                    def drawText(self, *args):
                        if args[-1] in ('87.7%', '95.0%'):
                            self.percent_color = self.pen().color().name()
                        return super().drawText(*args)
                for percent, ink in ((87.7, 'fg'), (95.0, 'danger')):
                    snap['context_window'].update(percent=percent, used=round(percent*100),
                                                  free=10000-round(percent*100))
                    with Measure(img) as painter:
                        w._paint_context(painter,QRectF(0,0,320,65),snap,theme,None,None)
                    self.assertEqual(painter.percent_color, theme[ink])
                    self.assertEqual(img.pixelColor(26,27).name(), green)

    def test_collapsed_log_keeps_counting_until_context_is_shown(self):
        import json
        from hud_fixtures import amount, obj, raw, snap, start
        from telemetry import SessionTelemetry
        w = self.w
        self.use_pill()
        path = Path(self.folder.name) / 'log.jsonl'
        w.sessions = [dict(id='s1', name='test', files=[str(path)])]

        def append(*events):
            with path.open('a', encoding='utf8') as stream:
                for event in events:
                    if event['payload'].get('type') == 'token_count':
                        event['payload']['info']['model_context_window'] = 2000
                    stream.write(json.dumps(event) + '\n')

        def drain():
            w.log_pool.submit(lambda: None).result(timeout=10)
            w.pump_queue()

        append(start(), obj('response_item', dict(type='message', role='user',
               content=[dict(type='input_text', text='first question')]), 1), raw(), snap())
        with patch('context_mix.local_encoder', side_effect=AssertionError('hidden tokenization')):
            w.bind('s1', manual=True)
            drain()
            self.assertIsNone(w.error)
            self.assertEqual(w.total, 120)
            self.assertIsNone(w.tail._mix_jobs)
            append(raw('r2', s=3), snap(amount(i=230), s=4))
            w.poll_logs_once()
            drain()
            self.assertEqual(w.total, 250)
            w.set_view_mode('floating')
            w.display_options['full'] = ['context']
            self.expand()
            drain()
            self.assertIsNone(w.error)
            self.assertIsNone(w.tail.context_mix.snapshot)
        self.collapse()
        w.display_options['full'] = []
        self.expand()
        drain()
        reference = SessionTelemetry(path, 's1').poll()
        self.assertIsNotNone(reference.context_mix.snapshot)
        self.assertEqual(w.performance['context_mix'], reference.context_mix.snapshot)
        self.assertEqual(w.tail.totals, reference.totals)
        self.assertEqual(w.tail.offsets, reference.offsets)
        self.assertFalse(w.hud_snapshot()['mix_pending'])

    def test_context_overflow_hover_shows_scaled_and_original_counts(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=55722, limit=258400, free=202678, percent=21.56)
        snap['context_mix'] = dict(counts=dict(exchange=30000, system=20000, tools=10000), overflow=True)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            point = self.hit('context-bar-exchange')
            self.mouse(QEvent.MouseMove, point)
            for text in ('工具交互', '27,861 Token', '10.78%', '按快照比例折算'):
                self.assertIn(text, w._tooltip._text)
            self.mouse(QEvent.MouseButtonPress, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            self.mouse(QEvent.MouseMove, self.hit('context-part-exchange'))
            self.assertIn('原估 30,000 Token', w._tooltip._text)
            self.assertIn('27,861 Token', w._tooltip._text)
            self.mouse(QEvent.MouseMove, self.hit('context-bar-free'))
            self.assertIn('202,678 Token', w._tooltip._text)
            self.assertNotIn('折算', w._tooltip._text)

    def test_context_opens_inline_without_overlapping_costs(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=550, limit=1000, free=450, percent=55, cached=450, fresh=90, output=10)
        snap['context_mix'] = dict(counts=dict(system=100, tools=50, messages=400), overflow=False)
        snap['turn']['timing'] = dict(elapsed_ms=3200, tool_ms=2000, model_ms=1200, ttft_ms=300)
        snap['cost']['speed_mode'] = dict(tier='fast', included='2', payg='2')
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            height = w.logical_height
            for expanded in (True, False):
                pos = self.hit('context-window')
                self.mouse(QEvent.MouseButtonPress, pos)
                self.mouse(QEvent.MouseButtonRelease, pos)
                w.repaint()
                self.assertEqual(w.context_open, expanded)
                self.assertEqual(w.logical_height > height, expanded)
                rects = {key: rect for rect, key, _ in w._hit_regions}
                self.assertLess(rects['context-window'].bottom(), rects['cost-turn'].top())
                self.assertEqual('context-part-system' in rects, expanded)
                if expanded:
                    self.assertLess(rects['context-part-tools'].top(), rects['context-part-free'].top())
                    self.assertTrue(rects['context-window'].contains(rects['context-part-free']))

    def test_hover_updates_without_moving_when_token_counts_change(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['context_window'] = dict(used=8000, limit=10000, free=2000, percent=80)
        counts = dict(messages=6000, system=2000)
        snap['context_mix'] = dict(counts=counts, overflow=False)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            self.mouse(QEvent.MouseMove, self.hit('context-bar-messages'))
            self.assertIn('6,000 Token', w._tooltip._text)
            counts.update(messages=5500, system=2500)
            w.repaint()
            with patch.object(w.desktop_colors, 'foreground', return_value=w.host['hwnd']):
                w._update_appearance()
                self.assertIn('5,500 Token', w._tooltip._text)
                self.assertIn('55.00%', w._tooltip._text)
                counts.update(messages=1400, system=6600)
                w.repaint()
                w._update_appearance()
                self.assertIn('系统提示', w._tooltip._text)
                self.assertIn('66.00%', w._tooltip._text)

    def test_fresh_expanded_panel_uses_fixed_skin_and_live_theme_changes(self):
        w = self.w
        self.assertEqual((w.view_mode, w._display_state, w.skin), ('expanded','expanded','ocean'))
        w._set_hover(False, force=True)
        w._commit_hover_collapse()
        self.finish_animation()
        self.assertEqual(w._display_state, 'expanded')
        self.assertTrue(any(key == 'collapse' and tip == '收起到小浮窗' for _,key,tip in w._hit_regions))
        w.show_settings()
        self.assertEqual(w.settings_dialog.theme.currentData(), 'ocean')
        w.show_model_watch()
        from skins import hud_theme
        for name in ('frosted','obsidian','ocean'):
            theme = hud_theme(name)
            w.set_skin(name)
            self.assertEqual(w._active_theme()['bg'], theme['bg'])
            self.assertEqual(w._watch_dialog.palette_data['surface'], theme['surface'])
            self.assertIn(theme['surface'], w.settings_dialog.styleSheet())
        w.set_skin('forest')
        self.assertEqual(w._active_theme()['bg'], '#0f2618')
        self.assertEqual(read_preferences(w.preferences_path)['skin'], 'forest')
        self.assertEqual(w.settings_dialog.theme.currentData(), 'forest')
        w.set_skin('system')
        self.assertEqual(read_preferences(w.preferences_path)['skin'], 'forest')
        w._trigger_action('collapse')
        self.finish_animation()
        self.assertEqual(w._display_state, 'pill')
        w.set_view_mode('expanded')
        self.finish_animation()
        self.assertEqual(read_preferences(w.preferences_path)['view_mode'], 'expanded')

    def test_about_plugin_opens_repository_from_settings_only_on_click(self):
        from PySide6.QtCore import QUrl
        w = self.w
        for opens in (True, False):
            with patch('qt_dialogs.QDesktopServices.openUrl', return_value=opens) as browser, \
                    patch.object(w, '_show_toast') as toast:
                w.show_settings()
                browser.assert_not_called()
                QTest.mouseClick(w.settings_dialog.about, Qt.LeftButton)
                browser.assert_called_once_with(QUrl('https://github.com/zhaotingding/Astra_Take_me_away'))
                if opens:
                    toast.assert_not_called()
                else:
                    toast.assert_called_once()

    def test_ocean_cost_fits_one_row_and_preserves_separate_targets(self):
        w = self.w
        w._init_demo_data()
        w.set_skin('ocean')
        for language in ('zh', 'en'):
            w.set_language(language)
            w.cost.update(turn='$19.11',session='$1,779.49')
            w.draw()
            self.finish_animation()
            w.grab()
            layout = w._expanded_parts(w._paint_snapshot)[0]
            self.assertEqual(layout.cost_title, layout.amounts)
            self.assertEqual(layout.cost_title.top, layout.quotas.bottom + 2)
            rects = {key:rect for rect,key,_ in w._hit_regions}
            for key in ('anttrail', 'cost-turn', 'cost-session'):
                self.assertEqual(rects[key].top(),layout.cost_title.top)
                self.assertEqual(w._hit_test(rects[key].center())[0],key)
            self.assertLess(rects['cost-turn'].right(), rects['cost-session'].left())
            self.assertLess(rects['cost-session'].right(), rects['anttrail'].left())
            w.cost.update(session='$1,234,567.89')
            w.draw()
            self.finish_animation()
            w.grab()
            longer = w._expanded_parts(w._paint_snapshot)[0]
            self.assertEqual(longer.height, layout.height)
            self.assertEqual(longer.amounts, layout.amounts)
            rects = {key:rect for rect,key,_ in w._hit_regions}
            self.assertLess(rects['cost-session'].right(), rects['anttrail'].left())
            self.assertEqual(layout.quotas, longer.quotas)
        w.set_skin('forest')
        w.cost.update(turn='$15.68',session='$394.03')
        w.draw()
        self.finish_animation()
        unchanged = w._expanded_parts(w._paint_snapshot)[0]
        self.assertEqual(unchanged.cost_title.bottom, unchanged.amounts.top)

    def test_theme_scenery_survives_hidden_cost_and_height_limit(self):
        import skin_industrial as steam
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        w.set_scale(1.25)
        with patch('skin_scene.motion_allowed', return_value=False):
            for skin in ('ocean', 'forest', 'cosmos', 'industrial'):
                w.set_skin(skin)
                for without_quota in (False, True):
                    hidden = ['quota'] if without_quota else []
                    for hide, limit in ((False, 0), (True, 0), (False, 5 if without_quota else 6)):
                        with self.subTest(skin=skin, hidden=hidden, hide=hide, limit=limit):
                            w.display_options.update(full=hidden + (['cost'] if hide else []), limit=limit)
                            with patch.object(steam, 'steel_texture', wraps=steam.steel_texture) as textures:
                                w.draw()
                                self.finish_animation()
                                w.grab()
                            layout = w._expanded_parts(w._paint_snapshot)[0]
                            keys = [key for _, key, _ in w._hit_regions]
                            cost_shown = not (hide or limit)
                            self.assertEqual('cost-turn' in keys, cost_shown)
                            self.assertEqual(keys.count('anttrail'), 1)
                            if cost_shown:
                                normal_height = layout.height
                            else:
                                self.assertLess(layout.height, normal_height)
                            if skin == 'industrial':
                                self.assertEqual(
                                    any(c.args == ('steam-nameplate.jpg',) for c in textures.call_args_list),
                                    cost_shown,
                                )
                            elif skin == 'ocean':
                                _, panel_h, *_, stops = w._scene.backdrop[0]
                                if cost_shown:
                                    self.assertGreaterEqual(panel_h - stops[-1], 31)
                                else:
                                    self.assertEqual(stops[-1], panel_h)
                            elif skin == 'forest':
                                _, panel_h, *_, stops = w._scene.backdrop[0]
                                if cost_shown:
                                    self.assertLess(stops[0], panel_h)
                                else:
                                    self.assertEqual(stops[0], panel_h)

    def test_anttrail_survives_hidden_cost_and_height_limit_in_every_theme(self):
        from skins import SKINS
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        for skin in SKINS:
            w.set_skin(skin)
            for hidden, limit in ((['cost'], 0), ([], 2)):
                with self.subTest(skin=skin, hidden=hidden, limit=limit):
                    w.display_options.update(full=hidden, limit=limit)
                    w.draw()
                    self.finish_animation()
                    w.grab()
                    rects = {key: rect for rect, key, _ in w._hit_regions}
                    self.assertNotIn('cost-turn', rects)
                    self.assertNotIn('cost-session', rects)
                    self.assertIn('anttrail', rects)
                    ant = rects['anttrail']
                    self.assertEqual(w._hit_test(ant.center())[0], 'anttrail')
                    self.assertFalse(ant.intersects(rects['resize-bottom']))
                    self.assertFalse(ant.intersects(rects['resize-se']))
                    self.assertGreaterEqual(ant.top(), w._expanded_parts(w._paint_snapshot)[0].feedback.bottom)

    def test_anttrail_previews_locally_and_only_opens_the_explicit_link(self):
        self.use_pill()
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QMenu
        w = self.w
        w._show_anttrail()
        self.assertFalse(w._menu_open)
        self.expand()
        height = w.logical_height
        rects = {action: rect for rect, action, _ in w._hit_regions}
        self.assertGreater(rects['anttrail'].left(), rects['cost-session'].right())
        self.assertFalse(rects['anttrail'].intersects(rects['cost-session']))
        self.assertLessEqual(rects['anttrail'].width(), 36)
        self.mouse(QEvent.MouseMove, self.hit('anttrail'))
        self.assertIn('AntTrail · 蚁径', w._tooltip._text)
        with patch('qt_dialogs.QDesktopServices.openUrl', return_value=True) as browser:
            from PySide6.QtWidgets import QToolTip
            for action in ('dismiss','body','github'):
                point = self.hit('anttrail')
                self.mouse(QEvent.MouseButtonPress, point)
                self.mouse(QEvent.MouseButtonRelease, point)
                self.app.processEvents()
                menu = self.app.activePopupWidget()
                self.assertIsInstance(menu, QMenu)
                self.assertEqual(len(menu.actions()),1)
                label = menu.actions()[0].defaultWidget()
                intro = label.text()
                self.assertIn('AntTrail', intro)
                self.assertIn('让智能体在工作中积累经验，让经验跨越对话、模型与智能体，成为项目持续演化的知识。', intro)
                self.assertNotIn('https://',intro)
                self.assertIn("alt='GitHub'",intro)
                browser.assert_not_called()
                if action == 'dismiss':
                    QTest.keyClick(menu, Qt.Key_Escape)
                    browser.assert_not_called()
                elif action == 'body':
                    QTest.mouseClick(label,Qt.LeftButton,pos=QPoint(24,label.height()-14))
                    browser.assert_not_called()
                    if w._menu_open:
                        QTest.keyClick(menu,Qt.Key_Escape)
                else:
                    # Locate the actual inline image after wrapping, independent of system font metrics.
                    targets=[]
                    label.linkHovered.connect(targets.append)
                    for x in range(10,label.width()-8,4):
                        pt=QPoint(x,label.height()-14)
                        self.app.sendEvent(label,QMouseEvent(QEvent.MouseMove,QPointF(pt),
                            QPointF(label.mapToGlobal(pt)),Qt.NoButton,Qt.NoButton,Qt.NoModifier))
                        if targets and targets[-1]:
                            break
                    self.assertEqual(targets,['anttrail'])
                    self.assertEqual(QToolTip.text(),'https://github.com/zhaotingding/anttrail')
                    browser.assert_not_called()
                    QTest.mouseClick(label,Qt.LeftButton,pos=pt)
                    browser.assert_called_once_with(QUrl('https://github.com/zhaotingding/anttrail'))
                self.app.processEvents()
                self.assertFalse(w._menu_open)
                self.assertIsNone(w.cost_scope)
                self.assertEqual(w.logical_height, height)

    def test_cost_summary_stays_fixed_and_explicit_collapse_restores_height(self):
        from skins import SKINS
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        for skin in SKINS:
            w.set_skin(skin)
            for language in ('zh', 'en'):
                with self.subTest(skin=skin, language=language):
                    w.set_language(language)
                    w.cost.update(turn='$7.64', session='$186.08', note='')
                    w.draw()
                    self.finish_animation()
                    height = w.logical_height
                    original = {k:r for r,k,_ in w._hit_regions if k in ('cost-turn','cost-session','anttrail')}
                    w.cost.update(turn='—', session='$45.36（部分）', note='用量记录不完整')
                    w.draw()
                    w.grab()
                    rects = {k:r for r,k,_ in w._hit_regions}
                    self.assertEqual(w.logical_height, height)
                    self.assertNotIn('cost-note', rects)
                    self.assertNotIn('cost-collapse', rects)
                    self.assertEqual(original, {k:rects[k] for k in original})
                    self.assertIn('部分' if language=='zh' else 'partial',
                                  next(t for _,k,t in w._hit_regions if k=='cost-session'))
                    for scope in ('turn', 'session'):
                        w._trigger_action('cost-'+scope)
                        w.grab()
                        self.assertGreater(w.logical_height, height)
                        self.assertIn('cost-note', {k for _, k, _ in w._hit_regions})
                        point = self.hit('cost-collapse')
                        self.mouse(QEvent.MouseButtonPress, point)
                        self.mouse(QEvent.MouseButtonRelease, point)
                        self.assertIsNone(w.cost_scope)
                        self.assertEqual(w.logical_height, height)

    def test_amount_click_toggles_and_switches_scopes_and_survives_a_live_refresh(self):
        w = self.w
        w.set_hover_opens_panel(False)
        snap = w.hud_snapshot()
        def detail(count):
            return dict(categories=[dict(tokens=count, amount='$2.00') for _ in range(3)], speeds=[], efforts=[])
        snap['cost'] = dict(turn='$6.00', session='$12.00', note='', currency='USD',
                            breakdown=dict(turn=detail(100), session=detail(200)))
        def basis_count():
            labels = []
            class CostPainter:
                def drawText(self, *args):
                    labels.extend(x for x in args if isinstance(x, str))
                    return super().drawText(*args)
            with record_painters(CostPainter):
                w.grab()
            return labels.count('按 Codex 企业公开价估算 · 非实际账单')

        def click(action):
            point = self.hit(action)
            self.mouse(QEvent.MouseButtonPress, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            w.repaint()
        with patch.object(w, 'hud_snapshot', return_value=snap):
            w._trigger_action('expand-pill')
            self.finish_animation()
            collapsed = w.logical_height
            self.assertEqual(basis_count(), 0)
            self.assertEqual(collapsed, w._detail_layout(snap, w.logical_width).detail_top + 10)
            click('cost-turn')
            self.assertEqual(w.cost_scope, 'turn')
            self.assertEqual(basis_count(), 1)
            self.assertGreater(w.logical_height, collapsed)
            click('cost-session')
            self.assertEqual(w.cost_scope, 'session')
            self.assertEqual(basis_count(), 1)
            snap['cost']['breakdown']['session']['categories'][1]['tokens'] = 123456789
            w.draw()
            w.repaint()
            table = w._cost_detail(snap['cost'], w.logical_width)
            self.assertEqual(table.rows[2][0], ('缓存命中', '123,456,789', '$2.00'))
            layout = w._detail_layout(snap, w.logical_width)
            self.assertEqual(layout.basis_top - layout.detail_top, table.height)
            self.assertLess(layout.basis_top, w.logical_height)
            point = self.hit('cost-session')
            self.mouse(QEvent.MouseButtonDblClick, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            self.assertIsNone(w.cost_scope)
            self.assertEqual(w.logical_height, collapsed)
            self.assertEqual(basis_count(), 0)

    def test_click_through_session_to_an_older_round_and_back(self):
        w = self.w
        w.set_hover_opens_panel(False)
        w.loading = False
        snap = w.hud_snapshot()
        cats = [dict(tokens=17, amount='$1.23') for _ in range(3)]
        detail = dict(categories=cats, speeds=[], efforts=[])
        rows = [dict(id=f'turn-{n}',number=n,amount='$3.69',question=f'用户问题 {n}',categories=cats,
                     speeds=[('fast','2')],efforts=['max']) for n in range(1,6)]
        w.cost = snap['cost'] = dict(turn='$3.69',session='$18.45',currency='USD',note='',
                                     breakdown=dict(turn=detail,session=detail),rounds=rows)
        def click(key):
            where = self.hit(key)
            self.mouse(QEvent.MouseButtonPress, where)
            self.mouse(QEvent.MouseButtonRelease, where)
            w.repaint()
        with patch.object(w, 'hud_snapshot', return_value=snap):
            w._trigger_action('expand-pill')
            self.finish_animation()
            click('cost-session')
            click('cost-round-open')
            click('cost-round-older')
            click('cost-round-pick-turn-1')
            w.draw()
            sheet = w._cost_detail(w.cost,w.logical_width)
            self.assertEqual(w.round_browser.selected, 'turn-1')
            self.assertIn('用户问题 1', [c.text for c in sheet.round_cells])
            self.assertEqual([row[0][2] for row in sheet.rows[1:]], ['$1.23']*3)
            click('cost-round-list')
            click('cost-round-newer')
            click('cost-round-summary')
            self.assertFalse(w.round_browser.opened)
            self.assertEqual(w.cost_scope, 'session')

    def test_hover_polling_and_dynamic_content_always_return_to_same_pill(self):
        self.use_pill()
        w = self.w
        for offset in ([2029, 879], [1240, 650], [20, 25], None):
            with self.subTest(offset=offset):
                w.placement = OverlayPlacement(offset)
                self.collapse()
                w.position(w.host)
                pill = w.geometry()
                self.expand()
                self.assert_stable(w.geometry())
                w.error = 'PermissionError'
                w.draw()
                self.assert_stable(w.geometry())
                self.collapse()
                self.assert_stable(pill)
                w.error = None

    def test_current_request_click_during_poll_then_advance_to_next_turn(self):
        from telemetry import SessionTelemetry
        from hud_fixtures import state, usage
        w = self.w
        w.set_hover_opens_panel(False)
        w.loading = False
        w.thread = w.confirmed_thread = w.load_target = 'chat'
        w.price_catalog.state = state()
        tail = SessionTelemetry('unused', w.thread)
        def record(kind, second, **payload):
            tail.consume(dict(type=kind, timestamp=f'2026-11-27T12:00:{second:02}Z', payload=payload))
        def click(action):
            point = self.hit(action)
            self.mouse(QEvent.MouseButtonPress, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            w.repaint()
        def labels():
            return [c.text for c in w._cost_detail(w.cost, w.logical_width).round_cells]
        record('event_msg', 0, type='task_started', turn_id='one')
        record('turn_context', 1, turn_id='one', model='gpt-a', effort='max', service_tier='priority')
        record('token_usage_record', 2, turn_id='one', response_id='first', usage=usage())
        w.accept_tail(tail)
        w._trigger_action('expand-pill')
        self.finish_animation()
        click('cost-turn')
        with w.read_locks['chat']:
            click('cost-round-requests-open-one')
            self.assertIn('正在读取请求明细…', labels())
        w.sync_performance()
        w.draw()
        self.assertIn('gpt-a · 思考 Max · 快速档 ×2', labels())
        self.assertNotIn('rounds', w.build_status_payload()['estimated_cost_usd'])
        record('event_msg', 3, type='task_started', turn_id='two')
        w.q.put(('polled', (w.epoch, tail)))
        w.pump_queue()
        self.assertIsNone(w.round_browser.request_turn)
        self.assertIn('等待记录', labels())
        click('cost-round-requests-open-two')
        self.assertIn('等待本轮请求用量落盘。', labels())

    def test_dragging_title_previews_drop_and_survives_release_polling_and_restart(self):
        w = self.w
        self.expand()
        press = self.hit('drag-title')
        with patch.object(w, 'choose') as choose:
            self.mouse(QEvent.MouseButtonPress, press)
            self.mouse(QEvent.MouseMove, press+QPoint(2, 1))
            self.assertEqual(w._display_state, 'expanded')
            drop = press+QPoint(-290, -145)
            self.mouse(QEvent.MouseMove, drop)
            preview = w.geometry()
            self.assertEqual(w._display_state, 'pill')
            self.assertTrue(preview.contains(drop))
            self.mouse(QEvent.MouseButtonRelease, drop)
            self.assert_stable(preview)
            w._commit_hover_expand()
            self.assertEqual(w._display_state, 'pill')
            choose.assert_not_called()
        self.collapse()
        self.expand()
        self.collapse()
        self.assert_stable(preview)
        prefs = read_preferences(w.preferences_path)
        restored = OverlayPlacement(prefs['position'], prefs['position_size'])
        size = (preview.width(), preview.height())
        self.assertEqual(restored.anchored_position(w.host, *size, size), (preview.x(), preview.y()))
        moved = dict(w.host, x=w.host['x']+15)
        w.position(moved)
        self.assertEqual(w.pos(), preview.topLeft()+QPoint(15, 0))

    def test_release_activates_the_original_button_once_and_drag_away_cancels_it(self):
        w = self.w
        self.expand()
        pos = self.hit('theme')
        old = w.skin
        self.mouse(QEvent.MouseButtonPress, pos)
        self.assertEqual(w.skin, old)
        self.mouse(QEvent.MouseMove, pos+QPoint(50, 35))
        self.mouse(QEvent.MouseButtonRelease, pos)
        self.assertEqual(w.skin, old)
        self.mouse(QEvent.MouseButtonPress, pos)
        self.mouse(QEvent.MouseButtonRelease, pos+QPoint(1, 0))
        self.assertNotEqual(w.skin, old)
        with patch.object(w, 'choose') as choose:
            pos = self.hit('drag-title')
            self.mouse(QEvent.MouseButtonPress, pos)
            choose.assert_not_called()
            self.mouse(QEvent.MouseButtonRelease, pos)
            choose.assert_not_called()
            w._trigger_action('choose')
            choose.assert_called_once()

    def test_drag_during_expansion_and_locked_drag(self):
        self.use_pill()
        w = self.w
        w.set_hover_opens_panel(True)
        w.hover = True
        w._commit_hover_expand()
        w._morph_anim.setCurrentTime(75)
        w.repaint()
        press = w.mapToGlobal(QPoint(32, w.geometry().height()//2))
        self.mouse(QEvent.MouseButtonPress, press)
        held = w.geometry()
        w.position(w.host)
        self.assertEqual(w.geometry(), held)
        drop = press+QPoint(-150, 90)
        self.mouse(QEvent.MouseButtonRelease, drop)  # Last motion may be coalesced.
        self.assertEqual(w._display_state, 'pill')
        self.assertTrue(w.geometry().contains(drop))
        self.assert_stable(w.geometry())
        w.pin = True
        held = w.geometry()
        press = held.center()
        self.mouse(QEvent.MouseButtonPress, press)
        self.mouse(QEvent.MouseMove, press+QPoint(-80, 40))
        self.mouse(QEvent.MouseButtonRelease, press+QPoint(-80, 40))
        self.assert_stable(held)

    def test_single_click_is_default_and_open_panel_survives_pointer_exit(self):
        self.use_pill()
        w = self.w
        self.assertFalse(w.hover_opens_panel)
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.assertFalse(w._expand_timer.isActive())
        self.assertEqual(w._display_state, 'pill')
        pos = w.geometry().center()
        self.mouse(QEvent.MouseButtonPress, pos)
        self.mouse(QEvent.MouseButtonRelease, pos)
        self.finish_animation()
        self.collapse()  # Just a pointer exit and its timer.
        self.assertTrue(w.panel_open)
        pos = self.hit('collapse')
        self.mouse(QEvent.MouseButtonPress, pos)
        self.mouse(QEvent.MouseButtonRelease, pos)
        self.finish_animation()
        self.assertEqual(w._display_state, 'pill')

    def test_ambiguous_choices_first_with_distinct_suffixes(self):
        w = self.w
        a, b = '10000000-0000-7000-8000-000012345678', '10000000-0000-7000-8000-000087654321'
        w.sessions = [dict(id='other', name='对话甲'), dict(id=a, name='同一标题'), dict(id=b, name='同一标题')]
        w.follow = True
        w.ambiguous_ids = {a, b}
        with patch.object(w, 'bind') as bind:
            w.choose()
            picker = w.selector
            self.assertIn('同名候选', picker._list.item(0).text())
            self.assertIn('12345678', picker._list.item(0).text())
            self.assertIn('87654321', picker._list.item(1).text())
            self.assertIn('对话甲', picker._list.item(2).text())
            point = picker._list.visualItemRect(picker._list.item(1)).center()
            QTest.mouseClick(picker._list.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.app.processEvents()
            bind.assert_called_once_with(b, manual=True)

    def test_picker_searches_end_of_packed_title_and_old_alias(self):
        from routing import PackedTitle
        w = self.w
        name = '一二三' * 500 + '末尾目标'
        alias = 'ABC' * 500 + 'Straße'
        w.sessions = [dict(id='a', name=PackedTitle(name), aliases=[PackedTitle(alias)]),
                      dict(id='b', name='其他会话')]
        w.choose()
        for query in ['末尾目标', 'STRASSE']:
            w.selector._search.setText(query)
            self.assertEqual(w.selector._list.count(), 1)
            self.assertTrue(w.selector._list.item(0).text().startswith(name+'\n'))
        w._ui_close_selector()

    def test_selecting_a_chat_finishes_after_mouse_release_then_disposes_the_picker(self):
        w = self.w
        w.sessions = [dict(id='chat-a', name='对话甲'), dict(id='chat-b', name='对话乙')]
        with patch.object(w, 'bind') as bind:
            w.choose()
            picker = w.selector
            self.assertIs(picker.parentWidget(), w)
            picker._search.setText('对话乙')
            point = picker._list.visualItemRect(picker._list.item(0)).center()
            during_click = []
            picker._list.itemClicked.connect(lambda _: during_click.append((w.selector is picker, bind.called)))
            QTest.mouseClick(picker._list.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.app.processEvents()
            self.assertEqual(during_click, [(True, False)])
            bind.assert_called_once_with('chat-b', manual=True)
            self.assertIsNone(w.selector)
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertFalse(isValid(picker))
            w.choose()
            # Cancelling a queued choice must not bind a chat after closing the window.
            w.selector._pick_item(w.selector._list.item(0))
            w._ui_close_selector()
            self.app.processEvents()
            bind.assert_called_once()
        with patch.object(w, 'enable_follow') as follow:
            w.choose()
            QTest.mouseClick(w.selector._follow_btn, Qt.LeftButton)
            self.app.processEvents()
            follow.assert_called_once()
            self.assertIsNone(w.selector)

    def test_language_changes_in_place_preserve_chats_inputs_and_preferences(self):
        from auto_probe import Probe, Turn, TARGET
        from skins import write_preferences
        w = self.w
        w._init_demo_data()
        w.set_language('zh')
        w.display_options['phrases']['normal'] = '正常用额度'
        w.windows[0]['remaining_percent'] = 45
        w.sessions[0]['name'] = '额度守护'
        row = Probe(Turn(w.thread, 't6', 1, False, 'high'), '手动三次', TARGET,
                    attempts=1, finished_at=time.time(), winner=TARGET, used=3, confidence=.99)
        w.auto_probe.history.append(row)
        w.show_model_watch(probe=True)
        panel = w._watch_dialog
        panel.inputs[0].setPlainText('17 8 33')
        panel.bank_inputs[0].setPlainText('42 31 98')
        w.show_quota_guard()
        guard = w.guard_dialog
        QTest.mouseClick(guard.buttons[300, 'hello'], Qt.LeftButton)
        w.show_display_options()
        w.show_settings()
        settings = w.settings_dialog
        settings.language_box.setFocus()
        QTest.keyClick(settings.language_box, Qt.Key_End)
        self.app.processEvents()
        self.assertEqual(w.language, 'en')
        self.assertEqual(settings.refresh.text(), 'Check for updates')
        self.assertEqual(guard.save_button.text(), 'Save')
        self.assertTrue(guard.buttons[300, 'hello'].isChecked())
        self.assertEqual(w.display_dialog.fields['normal'].text(), '正常用额度')
        self.assertEqual(w.display_dialog.fields['surplus'].text(), 'Plenty')
        self.assertEqual(panel.config_tab.text(), 'Probe settings')
        self.assertEqual(panel.probe_records.headerItem().text(2), 'Trigger')
        self.assertEqual(panel.probe_records.topLevelItem(0).text(1), '额度守护')
        self.assertEqual(panel.probe_records.topLevelItem(0).text(2), 'Manual')
        self.assertEqual(w.hud_snapshot()['quotas'][0]['pace_label'], '正常用额度')
        self.assertEqual(w.hud_snapshot()['header']['status_label'], 'Calibrated')
        self.assertIn('Probe 3', panel.run_btn.text())
        self.assertEqual(read_preferences(w.preferences_path)['language'], 'en')
        write_preferences(w.preferences_path, 'forest', False, False)
        restored = QtHUDWindow(home=w.meter.home, data=w.meter.data, start_services=False)
        try:
            self.assertEqual(restored.language, 'en')
            self.assertEqual(restored.ui('设置'), 'Settings')
        finally:
            restored.close()
            restored.meter.db.close()
            restored.deleteLater()
        settings.language_box.setFocus()
        QTest.keyClick(settings.language_box, Qt.Key_Up)
        self.app.processEvents()
        self.assertEqual(w.language, 'zh')
        self.assertEqual(settings.language_box.currentData(), 'zh')
        self.assertEqual(panel.config_tab.text(), '抽检设置')
        self.assertEqual(panel.inputs[0].toPlainText(), '17 8 33')
        self.assertEqual(panel.bank_inputs[0].toPlainText(), '42 31 98')
        self.assertEqual(guard.save_button.text(), '保存设置')
        self.assertEqual(row.reason, '手动三次')
        self.assertIsNone(panel.task)
        self.assertIsNone(w.auto_probe.task)
        self.assertFalse(w.auto_probe.guard.enabled)
        w.set_language('system')
        self.assertNotIn('language', read_preferences(w.preferences_path))

    def test_language_system_defaults_and_english_costs_preserve_user_text(self):
        from ui_language import Language
        from round_history import round_layout, RoundBrowser
        for name, english in [('zh_CN',False), ('zh_TW',False), ('en_US',True), ('de_DE',True)]:
            with patch('ui_language.QLocale.system', return_value=QLocale(name)):
                self.assertEqual(Language('system').en, english)
        ui = Language('en')
        browser = RoundBrowser()
        browser.opened = True
        rows = [dict(id='t', number=1, amount='$0.30', question='打开额度守护', efforts=['high'], speeds=[])]
        cells, _ = round_layout(rows, 1, browser, 280, lambda text, width: 16, ui=ui)
        self.assertIn('打开额度守护', [cell.text for cell in cells])
        self.assertIn('Turn 1', [cell.text for cell in cells])
        self.assertEqual(ui('5 小时额度'), '5h limit')
        self.assertEqual(ui('1天5小时后重置'), '1d 5h left')
        self.assertIn('No model calls', ui('检测页加载超时，已重试一次，未请求模型。'))

    def test_gear_and_right_click_share_picker_lock_and_update_actions(self):
        import release
        w = self.w
        menus = []
        def run_menu(label, gear=False):
            def select():
                menu = self.app.activePopupWidget()
                menus.append([a.text() for a in menu.actions()])
                action = next((a for a in menu.actions() if a.text().startswith(label)), None)
                if action:
                    QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                menu.close()
            QTimer.singleShot(0, select)
            if gear:
                pos = self.hit('settings')
                self.mouse(QEvent.MouseButtonPress, pos)
                self.mouse(QEvent.MouseButtonRelease, pos)
            else:
                QTest.mouseClick(w, Qt.RightButton, pos=QPoint(40, 20))
            self.assertTrue(any(text.startswith(label) for text in menus[-1]))
        self.assertFalse({'chat', 'pin'} & {k for _, k, _ in w._hit_regions})
        with patch.object(w, 'choose') as choose:
            run_menu('切换或跟随对话', gear=True)
            choose.assert_called_once()
        run_menu('显示设置…')
        self.assertEqual(menus[0], menus[1])
        self.assertEqual(menus[0], [
            '模型指纹…', '额度守护…', '',
            '显示设置…', '外观主题', '视图', '',
            '切换或跟随对话…', '刷新对话与额度', '',
            '设置与更新 · v' + release.VERSION, '关于本插件', '加入内测', '', '退出 Astra'])
        toggle = w.display_dialog.pin_toggle
        self.assertFalse(toggle.isChecked())
        QTest.mouseClick(toggle, Qt.LeftButton)
        self.assertTrue(w.pin)
        self.assertTrue(read_preferences(w.preferences_path)['pin'])
        w.display_dialog.accept()
        run_menu('显示设置…', gear=True)
        self.assertTrue(toggle.isChecked())
        QTest.mouseClick(toggle, Qt.LeftButton)
        w.display_dialog.accept()
        self.assertFalse(read_preferences(w.preferences_path)['pin'])
        with patch.object(w,'retry_read') as reload_chat, patch.object(w,'request_quota_refresh') as refresh:
            run_menu('刷新对话与额度')
            reload_chat.assert_called_once_with()
            refresh.assert_called_once_with()
        with patch.object(w,'_open_homepage') as about:
            run_menu('关于本插件')
            about.assert_called_once_with()
        with patch('updates.check', side_effect=OSError('offline')) as check:
            run_menu('设置与更新')
            QTest.qWait(80)
            check.assert_called_once()
            self.assertIn('检查失败', w.settings_dialog.status.text())
            self.assertTrue(w.settings_dialog.refresh.isEnabled())

    def test_collapse_does_not_reopen_under_stationary_pointer(self):
        w = self.w
        w.set_hover_opens_panel(True)
        w._set_hover(True, force=True)
        w._trigger_action('collapse')
        self.finish_animation()
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.assertFalse(w.panel_open)
        self.assertEqual(w._display_state, 'pill')
        w._set_hover(False, force=True)
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.assertEqual(w._display_state, 'expanded')

    def test_color_reads_do_not_block_or_overwrite_newer_input(self):
        import threading
        w=self.w
        w.view_mode='auto'
        w.composer_strip=True
        w.visible=False
        gate=threading.Event()
        started=threading.Event()
        threads=[]
        def sample(points,allowed):
            threads.append(threading.get_ident())
            started.set()
            gate.wait(3)
            return ['#171717' if points[0][0]==1 else '#EEEEEE']*6
        def request(x):
            w._request_tint('composer',{'composer':[(x,0)]},{101},w.host)
        with patch.object(w.desktop_colors,'sample',side_effect=sample):
            try:
                request(1)
                self.assertTrue(started.wait(1))
                self.assertNotEqual(threads[0],threading.get_ident())
                request(1)
                request(2)
            finally:
                gate.set()
            w._tint_pool.submit(lambda:None).result(timeout=3)
            w.pump_queue()
            self.assertEqual(w.composer_background,'#eeeeee')
            request(2)
            self.assertEqual(len(threads),2)
            self.assertFalse(w._tint_jobs)

    def test_transparent_panel_samples_its_own_position_instead_of_input(self):
        w = self.w
        def finish_color():
            w._tint_pool.submit(lambda:None).result(timeout=3)
            w.pump_queue()
        w.host['composer_slot'] = (-3280, w.host['y']+880, -2810, w.host['y']+908)
        w.set_skin('transparent')
        w.set_view_mode('auto')
        w.composer_background = '#565656'
        self.finish_animation()
        self.assertEqual(w._active_theme()['surface'], '#565656')
        with patch.object(w.desktop_colors, 'sample', return_value=['#181818']*6) as sample:
            point = w.geometry().center()
            self.mouse(QEvent.MouseButtonPress, point)
            self.mouse(QEvent.MouseButtonRelease, point)
            finish_color()
            self.assertEqual(w._active_theme()['surface'], '#181818')
            self.assertEqual(w._display_state, 'expanded')
            self.assertTrue(sample.called)
            self.assertTrue(all(x > point.x() for x, _ in sample.call_args.args[0]))
            sample.return_value = ['#fafafa'] * 6
            w.color_sample_at = 0
            w._update_appearance()
            finish_color()
            self.assertEqual(w._active_theme()['surface'], '#fafafa')
            sample.return_value = []
            w.color_sample_at = 0
            w._update_appearance()
            finish_color()
            self.assertEqual(w._active_theme()['surface'], '#fafafa')
            w._trigger_action('collapse')
            self.assertEqual(w._active_theme()['surface'], '#565656')
            sample.return_value = ['#181818']*6
            w._set_hover(False, force=True)
            self.expand()
            finish_color()
            self.assertEqual(w._display_state, 'expanded')
            opened = w._active_theme()
            self.assertEqual(opened['surface'], '#181818')
            w.set_view_mode('expanded')
            self.finish_animation()
            self.assertEqual(w._active_theme(), opened)

    def test_drag_or_resize_panel_keeps_input_mode_and_reopens_at_drop(self):
        w = self.w
        w.host['composer_slot'] = (-3280, w.host['y']+880, -2810, w.host['y']+908)
        for action in ('drag-title', 'resize-se'):
            w.set_view_mode('auto')
            self.assertIsNotNone(w.composer_strip)
            strip = w.geometry()
            w._trigger_action('expand-pill')
            self.finish_animation()
            before = w.geometry()
            start = self.hit(action)
            end = start + (QPoint(-100, -75) if action=='drag-title' else QPoint(45, 60))
            self.mouse(QEvent.MouseButtonPress, start)
            self.mouse(QEvent.MouseMove, end)
            self.mouse(QEvent.MouseButtonRelease, end)
            self.assertIsNotNone(w.composer_strip)
            self.assertEqual(w._display_state, 'expanded')
            self.assertEqual(read_preferences(w.preferences_path)['view_mode'], 'auto')
            if action == 'drag-title':
                self.assertEqual(w.pos(), before.topLeft()+end-start)
            else:
                self.assertGreater(w.geometry().width(), before.width())
            w.refresh_composer_strip()
            moved = w.geometry()
            self.assert_stable(moved)
            pos = self.hit('collapse')
            self.mouse(QEvent.MouseButtonPress, pos)
            self.mouse(QEvent.MouseButtonRelease, pos)
            self.assertEqual(w.geometry(), strip)
            QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
            self.assertEqual(w.geometry(), moved)
            w.set_view_mode('expanded')
            self.finish_animation()
            self.assertEqual(w.geometry(), moved)

    def test_right_click_full_view_and_header_collapse_at_saved_position(self):
        w = self.w
        w.host['composer_slot'] = (-3280, w.host['y']+880, -2810, w.host['y']+908)
        w.set_view_mode('auto')
        strip = w.geometry()
        def click_header():
            pos = self.hit('collapse')
            self.mouse(QEvent.MouseButtonPress, pos)
            self.mouse(QEvent.MouseButtonRelease, pos)
            self.finish_animation()
            self.assertEqual(w.geometry(), strip)
            self.assertEqual(read_preferences(w.preferences_path)['view_mode'], 'auto')
        view_labels = []
        def select_full():
            menu = QApplication.activePopupWidget()
            views = next(a.menu() for a in menu.actions() if a.text() == '视图')
            for action in views.actions():
                if action.isSeparator():
                    break
                view_labels.append(action.text())
                if action.text() == '常驻完整面板':
                    action.trigger()
            menu.close()
        QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
        expanded = w.geometry()
        click_header()
        QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
        QTimer.singleShot(0, select_full)
        QTest.mouseClick(w, Qt.RightButton, pos=QPoint(40, 20))
        self.finish_animation()
        self.assertEqual(view_labels, ['输入栏统计条', '独立悬浮胶囊', '常驻完整面板'])
        self.assertEqual(w.view_mode, 'expanded')
        self.assertEqual(w.geometry(), expanded)
        click_header()

    def test_x_collapses_without_stopping_and_exit_is_only_in_menu(self):
        w = self.w
        w.host['composer_slot'] = (-3280, w.host['y']+880, -2810, w.host['y']+908)
        w.set_view_mode('expanded')
        self.finish_animation()
        toolbar = [k for _,k,_ in w._hit_regions if k in ('theme','settings','close','collapse')]
        self.assertEqual(toolbar, ['theme','settings','collapse'])
        pos = self.hit('collapse')
        self.mouse(QEvent.MouseButtonPress, pos)
        self.mouse(QEvent.MouseButtonRelease, pos)
        self.finish_animation()
        self.assertFalse(w.closed)
        self.assertTrue(w.isVisible())
        self.assertEqual(w.view_mode, 'auto')
        self.assertEqual(w._display_state, 'pill')
        QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
        self.finish_animation()
        self.assertEqual(w._display_state, 'expanded')
        def quit_from_menu():
            menu = self.app.activePopupWidget()
            action = next((a for a in menu.actions() if a.text() == '退出 Astra'), None)
            if action:
                QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            menu.close()
        with patch.object(w, 'close') as close, patch.object(w, '_confirm_exit') as confirm:
            QTimer.singleShot(0, quit_from_menu)
            QTest.mouseClick(w, Qt.RightButton, pos=QPoint(40,20))
            confirm.assert_called_once_with()
            close.assert_not_called()

    def test_exit_confirmation_requires_explicit_acceptance(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        for lang in ('zh', 'en'):
            w.set_language(lang)
            for choice in ('escape', 'cancel', 'return', 'close', 'quit'):
                with self.subTest(lang=lang, choice=choice), patch.object(w, 'close') as close:
                    observed = []
                    def pick():
                        dialog = self.app.activeModalWidget()
                        try:
                            buttons = dialog.findChildren(QPushButton)
                            quit_button = next(b for b in buttons if b.objectName() == 'quit')
                            cancel = next(b for b in buttons if b.isDefault())
                            observed.append((cancel.text(), quit_button.text()))
                            if choice == 'close':
                                dialog.close()
                            elif choice in ('escape', 'return'):
                                QTest.keyClick(dialog, Qt.Key_Escape if choice == 'escape' else Qt.Key_Return)
                            else:
                                QTest.mouseClick(quit_button if choice == 'quit' else cancel, Qt.LeftButton)
                        finally:
                            if dialog and dialog.isVisible():
                                dialog.reject()
                    QTimer.singleShot(0, pick)
                    w._confirm_exit()
                    self.assertEqual(observed, [(w.ui('取消'), w.ui('退出 Astra'))])
                    if choice == 'quit':
                        close.assert_called_once_with(manual=True)
                    else:
                        close.assert_not_called()

    def test_menu_icons_and_groups_follow_the_active_theme(self):
        from skins import SKINS
        w = self.w
        themes = set()
        for skin in SKINS:
            w.set_skin(skin)
            for lang in ('zh', 'en'):
                w.set_language(lang)
                w.beta_updates = lang == 'en'
                menu = w._build_context_menu()
                try:
                    actions = [a for a in menu.actions() if not a.isSeparator()]
                    self.assertEqual(len(actions), 11)
                    self.assertEqual(actions[0].text(), w.ui('模型指纹…'))
                    self.assertEqual(actions[-2].text(), w.ui('已加入内测' if w.beta_updates else '加入内测'))
                    if lang == 'en':
                        self.assertTrue(all(not any('一' <= ch <= '龥' for ch in a.text()) for a in actions), [a.text() for a in actions])
                    pixels = []
                    for action in actions:
                        self.assertFalse(action.icon().isNull(), (skin, action.text()))
                        img = action.icon().pixmap(20,20).toImage()
                        self.assertTrue(any(img.pixelColor(x,y).alpha() for x in range(img.width())
                                            for y in range(img.height())), (skin, action.text()))
                        pixels.append(bytes(img.constBits()))
                    themes.add(tuple(pixels))
                finally:
                    menu.deleteLater()
        self.assertEqual(len(themes), len(SKINS))

    def test_top_left_resizes_on_first_move_and_keeps_opposite_corner(self):
        w = self.w
        w.set_view_mode('expanded')
        self.finish_animation()
        for scale in (.75, 1.25, 2):
            w.set_scale(scale)
            self.finish_animation()
            w._set_hover(False, force=True)
            w.repaint()
            # 指针刚进窗时，首个 move 可能在悬停重绘之前到达。
            start = w.mapToGlobal(QPoint(round(5*w.render_scale), round(13*w.render_scale)))
            self.mouse(QEvent.MouseMove, start)
            self.assertEqual(w.cursor().shape(), Qt.SizeFDiagCursor)
            self.assertEqual(w._hover_target, 'resize-nw')
            self.mouse(QEvent.MouseMove, self.hit('resize-top'))
            self.assertEqual(w.cursor().shape(), Qt.SizeVerCursor)
        w.set_scale(1.25)
        self.finish_animation()
        before = w.geometry()
        start = self.hit('resize-nw')
        self.mouse(QEvent.MouseMove, start)
        self.mouse(QEvent.MouseButtonPress, start)
        end = start + QPoint(36, 48)
        self.mouse(QEvent.MouseMove, end)
        self.mouse(QEvent.MouseButtonRelease, end)
        self.assertLess(w.geometry().width(), before.width())
        self.assertEqual(w.geometry().bottomRight(), before.bottomRight())
        self.mouse(QEvent.MouseMove, self.hit('resize-nw'))
        self.assertEqual(w.cursor().shape(), Qt.SizeFDiagCursor)
        w.toggle_pin()
        w.repaint()
        self.assertFalse(any(k.startswith('resize-') for _,k,_ in w._hit_regions))
        w.toggle_pin()
    def test_vertical_edges_snap_without_zoom_or_losing_hidden_modules(self):
        w = self.w
        w._init_demo_data()
        w.draw()
        self.finish_animation()
        steps = w._height_steps()
        self.assertEqual(set(steps.values()), set(range(7)))
        before = w.geometry()
        initial = w.scale
        start = self.hit('resize-top')
        core = next(h for h, n in steps.items() if n == 3)
        end = start + QPoint(0, before.height()-round(core*w.render_scale))
        for event, pt in [(QEvent.MouseButtonPress, start), (QEvent.MouseMove, end),
                          (QEvent.MouseButtonRelease, end)]:
            self.mouse(event, pt)
        self.assertEqual(w.logical_height, core)
        self.assertEqual(w.geometry().bottom(), before.bottom())
        self.assertEqual(w.geometry().width(), before.width())
        self.assertEqual(w.scale, initial)
        self.assertEqual(read_preferences(w.preferences_path)['display']['limit'], 3)
        self.assert_stable(w.geometry())
        w.repaint()
        actions = {k for _, k, _ in w._hit_regions}
        self.assertTrue({'model-watch','rate-info','quota-0','quota-1'} <= actions)
        self.assertFalse(actions & {'time-stats','cost-turn','context-window','trend-0'})
        w.display_options['full'] = ['timing']
        w.draw()
        start = self.hit('resize-bottom')
        end = start + QPoint(0, 600)
        self.mouse(QEvent.MouseButtonPress, start)
        self.mouse(QEvent.MouseMove, end)
        self.mouse(QEvent.MouseButtonRelease, end)
        self.assertEqual(w.display_options['limit'], 0)
        self.assertEqual(w.display_options['full'], ['timing'])
        w.repaint()
        actions = {k for _, k, _ in w._hit_regions}
        self.assertTrue({'cost-turn','context-window','quota-0'} <= actions)
        self.assertNotIn('time-stats', actions)
        w.toggle_pin()
        w.repaint()
        self.assertFalse(any(k.startswith('resize-') for _,k,_ in w._hit_regions))

    def test_all_eight_resize_handles_cursors_anchors_hover_visuals_and_release_recovery(self):
        from PySide6.QtGui import QImage, QPainter, QRegion
        from PySide6.QtWidgets import QWidget
        from types import SimpleNamespace

        w = self.w
        w.set_skin('ocean')
        w._init_demo_data()
        w.set_view_mode('expanded')
        w.draw()
        self.finish_animation()
        w.repaint()

        # 1. All 8 resize edges/corners exist and map to exact cursors without overlapping × or anttrail.
        expected_cursors = {
            'resize-top': Qt.SizeVerCursor,
            'resize-bottom': Qt.SizeVerCursor,
            'resize-w': Qt.SizeHorCursor,
            'resize-e': Qt.SizeHorCursor,
            'resize-nw': Qt.SizeFDiagCursor,
            'resize-se': Qt.SizeFDiagCursor,
            'resize-ne': Qt.SizeBDiagCursor,
            'resize-sw': Qt.SizeBDiagCursor,
        }
        collapse_rect = next(r for r, k, _ in w._hit_regions if k == 'collapse')
        for r, k, _ in w._hit_regions:
            if k == 'resize-ne':
                self.assertFalse(r.intersects(collapse_rect))
        for action, cursor_shape in expected_cursors.items():
            with self.subTest(cursor_action=action):
                self.mouse(QEvent.MouseMove, self.hit(action))
                self.assertEqual(w._hover_target, action)
                self.assertEqual(w.cursor().shape(), cursor_shape)

        # 2. Outermost rounded corner pixels have alpha >= 1 so Windows never clicks through.
        im = QImage(QWidget.width(w), QWidget.height(w), QImage.Format_ARGB32_Premultiplied)
        im.fill(Qt.transparent)
        ev = SimpleNamespace(region=lambda: QRegion(im.rect()), rect=lambda: im.rect())
        with QPainter(im) as p:
            w._paint_frame(p, ev)
        for cx, cy in ((0, 0), (im.width() - 1, 0), (0, im.height() - 1), (im.width() - 1, im.height() - 1)):
            self.assertGreaterEqual(im.pixelColor(cx, cy).alpha(), 1, (cx, cy))

        # 3. Ocean top/bottom grip visibly changes on hover and animates only while hovered.
        w._hover_target = None
        w._resize_hover_phase = 0.0
        idle_im = w.grab().toImage()
        with patch('hud_qt.motion_allowed', return_value=True):
            self.mouse(QEvent.MouseMove, self.hit('resize-bottom'))
            self.assertTrue(w._resize_anim_timer.isActive())
            w._on_resize_hover_tick()
            hover_im = w.grab().toImage()
            self.assertNotEqual(hover_im, idle_im)
            self.mouse(QEvent.MouseMove, self.hit('drag-title'))
            self.assertFalse(w._resize_anim_timer.isActive())
            self.assertEqual(w.cursor().shape(), Qt.OpenHandCursor)

        # 4. Left/right/SW/NE drag scaling keeps opposite anchor fixed (position inside host with room to expand).
        host_x = w.host['x'] + 120
        host_y = w.host['y'] + 120
        cases = [
            ('resize-w', QPoint(-40, 0), lambda a, b: (a.width() > b.width(), a.right() == b.right(), a.top() == b.top())),
            ('resize-e', QPoint(40, 0), lambda a, b: (a.width() > b.width(), a.left() == b.left(), a.top() == b.top())),
            ('resize-sw', QPoint(-36, 48), lambda a, b: (a.width() > b.width(), a.right() == b.right(), a.top() == b.top())),
            ('resize-ne', QPoint(36, -48), lambda a, b: (a.width() > b.width(), a.left() == b.left(), a.bottom() == b.bottom())),
        ]
        for action, delta, check in cases:
            with self.subTest(scale_action=action):
                w.set_scale(1.0)
                self.finish_animation()
                w.move(host_x, host_y)
                w.repaint()
                before = w.geometry()
                start = self.hit(action)
                self.mouse(QEvent.MouseMove, start)
                self.mouse(QEvent.MouseButtonPress, start)
                self.mouse(QEvent.MouseMove, start + delta)
                self.mouse(QEvent.MouseButtonRelease, start + delta)
                self.assertTrue(all(check(w.geometry(), before)), (action, before, w.geometry()))

        # 5. Releasing a drag or vertical resize restores cursor accurately instead of sticking on ArrowCursor.
        w.set_scale(1.0)
        self.finish_animation()
        w.move(host_x, host_y)
        w.repaint()
        title_pt = self.hit('drag-title')
        self.mouse(QEvent.MouseButtonPress, title_pt)
        self.mouse(QEvent.MouseMove, title_pt + QPoint(-30, -24))
        self.mouse(QEvent.MouseButtonRelease, title_pt + QPoint(-30, -24))
        self.assertEqual(w.cursor().shape(), Qt.OpenHandCursor)

        # Vertical resize release refreshes _hit_regions synchronously.
        start = self.hit('resize-bottom')
        self.mouse(QEvent.MouseButtonPress, start)
        self.mouse(QEvent.MouseMove, start + QPoint(0, -140))
        self.mouse(QEvent.MouseButtonRelease, start + QPoint(0, -140))
        self.assertTrue(w._toast_text)
        self.mouse(QEvent.MouseMove, self.hit('resize-bottom'))
        self.assertEqual(w.cursor().shape(), Qt.SizeVerCursor)

    def test_module_editor_updates_views_and_survives_restart(self):
        w = self.w
        w._init_demo_data()
        w.draw()
        self.finish_animation()
        def open_editor():
            menu = QApplication.activePopupWidget()
            next(a for a in menu.actions() if a.text() == '显示设置…').trigger()
            menu.close()
        QTimer.singleShot(0, open_editor)
        w._show_context_menu(w.geometry().center())
        d = w.display_dialog
        self.assertTrue(d.isVisible())
        for key in [('full','speed'),('full','cost'),('mini','speed')]:
            QTest.mouseClick(d.buttons[key], Qt.LeftButton)
        w.repaint()
        actions = {k for _,k,_ in w._hit_regions}
        self.assertIn('time-stats', actions)
        self.assertNotIn('rate-info', actions)
        self.assertNotIn('cost-turn', actions)
        for i, field in enumerate(d.fields.values()):
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, f'level{i}')
        QTest.keyClick(d, Qt.Key_Escape)
        self.assertFalse(d.isVisible())
        self.assertEqual(w.hud_snapshot()['composer'][1], 'level1')
        w.set_view_mode('floating')
        self.finish_animation()
        self.assertEqual(w._display_state, 'pill')
        self.assertFalse(any(group == 'card' for group, _ in d.buttons))
        w.set_skin('frosted')
        saved = read_preferences(w.preferences_path)['display']
        self.assertEqual(saved['mini'], ['speed'])
        self.assertEqual(saved['full'], ['speed','cost'])
        self.assertEqual(len(saved['phrases']), 5)
        new = QtHUDWindow(home=w.meter.home, data=w.meter.data, start_services=False)
        try:
            self.assertEqual(new.display_options, saved)
        finally:
            new.close()
            new.meter.db.close()
        d.reset()
        self.assertFalse(w.display_options['phrases'])
        self.assertEqual(w.hud_snapshot()['composer'][1], '可以猛用')

    def test_custom_mini_text_does_not_cover_update_or_show_disabled_items(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFontMetricsF
        w = self.w
        w.loading = False
        w.rate = 42.2
        w.windows = [dict(window_minutes=300, remaining_percent=30, resets_at=time.time()+9000)]
        w.display_options['phrases']['critical'] = '这条提示比较长需要注意哦'
        w.update_available = dict(version='2.0.0')
        texts = {}
        class Capture:
            def drawText(self, *args):
                box = args[0]
                x = box.left() if isinstance(box, QRectF) else box.x()
                texts[args[-1]] = x + QFontMetricsF(self.font()).horizontalAdvance(args[-1])
                return super().drawText(*args)
        with record_painters(Capture), patch.object(w, '_small_probe_badge', return_value=('模型一致','likely_match')):
            for mode, width in [('auto',400),('auto',155),('floating',0)]:
                w.host['composer_slot'] = (-3280, w.host['y']+880, -3280+width, w.host['y']+908)
                w.set_view_mode(mode)
                self.finish_animation()
                for hidden in (['fingerprint'], ['speed'], ['pace'], ['fingerprint','speed'], ['speed','pace']):
                    w.display_options['mini'] = hidden
                    texts.clear()
                    w.draw()
                    w.grab()
                    update = next(r for r,k,_ in w._hit_regions if k == 'update-notice')
                    self.assertNotIn('模型一致', texts)
                    lamps = [rect for rect,_,tip in w._hit_regions if tip == '模型一致']
                    self.assertEqual(len(lamps), int('fingerprint' not in hidden))
                    self.assertEqual(any('42.2' in t for t in texts), 'speed' not in hidden)
                    if 'pace' in hidden:
                        self.assertFalse(any('这条' in t for t in texts))
                    elif width != 155 or 'speed' in hidden:
                        self.assertTrue(any(t.startswith('这条') for t in texts), texts)
                    edges = [*texts.values(), *(r.right() for r in lamps)]
                    self.assertLessEqual(max(edges), update.left()+1, texts)

    def test_hover_switch_controls_tips_and_only_closes_temporary_panel(self):
        w = self.w
        w._init_demo_data()
        w.set_view_mode('expanded')
        self.finish_animation()
        self.mouse(QEvent.MouseMove, self.hit('quota-0'))
        self.assertFalse(w._tooltip.isVisible())
        w.set_hover_opens_panel(True)
        self.mouse(QEvent.MouseMove, self.hit('quota-0'))
        self.assertTrue(w._tooltip.isVisible())
        w.set_hover_opens_panel(False)
        self.assertFalse(w._tooltip.isVisible())
        self.assertEqual(w._display_state, 'expanded')
        self.expand()
        self.assertFalse(w.composer_clicked)
        w.set_hover_opens_panel(False)
        self.finish_animation()
        self.assertEqual(w._display_state, 'pill')
        w._trigger_action('expand-pill')
        self.finish_animation()
        w.set_hover_opens_panel(True)
        w.set_hover_opens_panel(False)
        self.assertTrue(w.panel_open)
        self.assertEqual(w._display_state, 'expanded')

    def test_rechecking_context_releases_height_limit_and_restores_hits(self):
        w = self.w
        w._init_demo_data()
        w.display_options.update(full=['context'], limit=5)
        w.draw()
        self.finish_animation()
        self.assertNotIn('context-window', {key for _, key, _ in w._hit_regions})
        w.show_display_options()
        dialog = w.display_dialog
        self.assertNotIn(('card', 'speed'), dialog.buttons)
        QTest.mouseClick(dialog.buttons['mini', 'pace'], Qt.LeftButton)
        self.assertEqual(w.display_options['limit'], 5)
        QTest.mouseClick(dialog.buttons['full', 'context'], Qt.LeftButton)
        self.finish_animation()
        self.assertEqual(read_preferences(w.preferences_path)['display']['limit'], 0)
        self.assertFalse(dialog.limit.isEnabled())
        self.assertTrue({'context-window', 'cost-turn'} <= {key for _, key, _ in w._hit_regions})
        self.assertTrue(w._needs_context_mix())
        dialog.accept()

    def test_settings_menu_enables_and_persists_hover(self):
        self.use_pill()
        w = self.w
        def change_setting():
            menu = QApplication.activePopupWidget()
            next(a for a in menu.actions() if a.text() == '显示设置…').trigger()
            menu.close()
        QTimer.singleShot(0, change_setting)
        w._show_context_menu(w.geometry().center())
        QTest.mouseClick(w.display_dialog.hover_toggle, Qt.LeftButton)
        w.display_dialog.accept()
        self.assertTrue(read_preferences(w.preferences_path)['hover_opens_panel'])
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.finish_animation()
        self.assertTrue(w.panel_open)
        self.collapse()
        self.assertFalse(w.panel_open)

    def test_context_menu_does_not_expand_a_pill_or_change_its_drop(self):
        self.use_pill()
        w = self.w
        pill = w.geometry()
        observed = []
        def dismiss():
            w._commit_hover_expand()
            w.position(w.host)
            w.draw()
            observed.append((w._display_state, w.geometry()))
            QApplication.activePopupWidget().close()
        QTimer.singleShot(0, dismiss)
        w._show_context_menu(pill.center())
        self.assertEqual(observed, [('pill', pill)])
        self.assert_stable(pill)
