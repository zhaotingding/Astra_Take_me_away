"""Contrast, host settings and opt-in palette controls for global scenes."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from global_cosmos import paint_sky, sample_sky
from global_ocean import render_ocean
from global_view import PALETTES, sample_regions, sample_surface, surface_matches, surface_style, theme_code
from hud_model import display_options
from hud_qt import QtHUDWindow
from skins import read_preferences


class SceneAdaptationTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_inactive_visible_host_keeps_only_static_background(self):
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
            try:
                for scene,style in [('ocean','light'),('cosmos','black')]:
                    w.set_global_view(scene)
                    w._scene_host = 1
                    w._scene_style = style
                    w.capture_diagnostic = {'state':'connected'}
                    w.host = dict(hwnd=1,pid=2)
                    view = w.global_view
                    bounds = dict(x=0,y=0,width=960,height=610)
                    with patch('hud_qt.client_frame',side_effect=[bounds,None]), \
                            patch.object(view,'isVisible',return_value=True), \
                            patch.object(view,'pause_motion') as pause, \
                            patch.object(view,'follow') as follow, patch.object(view,'suspend') as suspend:
                        w._ui_hide()
                        pause.assert_called_once()
                        follow.assert_called_once()
                        suspend.assert_not_called()
                        w._ui_hide()
                        suspend.assert_called_once()
            finally:
                w.close()
                w.meter.db.close()

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_brief_capture_loss_and_single_bad_sample_do_not_hide_scene(self):
        for scene, color, wrong in [('cosmos','#000003','#777777'),('ocean','#D5F7FC','#000003')]:
            with self.subTest(scene=scene),tempfile.TemporaryDirectory() as folder:
                w=QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
                try:
                    w.set_global_view(scene)
                    bounds=dict(x=0,y=0,width=1000,height=600)
                    w.host=dict(hwnd=1,pid=2)
                    w.visible=w.app_active=True
                    view=w.global_view
                    def sample(value):
                        w._theme_check_at=float('inf')
                        w._surface_task=Future()
                        w._surface_task.set_result(value)
                        w._sync_global_view()
                    with patch('hud_qt.client_frame',return_value=bounds), patch.object(view,'sync'), \
                            patch.object(view,'isVisible',return_value=True), patch.object(view,'follow'), \
                            patch.object(view,'suspend') as suspend:
                        w._scene_host=1
                        sample(color)
                        host=w.host
                        w.host=None
                        w.capture_diagnostic={'state':'uia'}
                        w._park_scene()
                        suspend.assert_not_called()
                        self.assertTrue(w._scene_grace.isActive())
                        w.host=host
                        w.capture_diagnostic={'state':'connected'}
                        sample(wrong)
                        self.assertFalse(w._scene_grace.isActive())
                        self.assertLess(w._theme_check_at,float('inf'))
                        sample(color)
                        sample(wrong)
                        suspend.assert_not_called()
                        sample(wrong)
                        suspend.assert_called_once()
                finally:
                    w.close()
                    w.meter.db.close()

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_stable_scenes_stop_desktop_reads_then_recheck_on_change(self):
        for scene, color in [('cosmos','#000003'),('ocean','#D5F7FC')]:
            with self.subTest(scene=scene),tempfile.TemporaryDirectory() as folder:
                w=QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
                try:
                    w.set_global_view(scene)
                    w.host=dict(hwnd=1,x=0,y=0,width=1000,height=610)
                    f=Future()
                    f.set_result(color)
                    pool=w.global_view.sampler if scene=='cosmos' else w.log_pool
                    with patch.object(pool,'submit',return_value=f) as submit:
                        w._check_scene_background(w.host)
                        w._check_scene_background(w.host)
                        self.assertTrue(w._scene_ready())
                        self.assertEqual(w._theme_check_at,float('inf'))
                        w._check_scene_background(w.host)
                        self.assertEqual(submit.call_count,1)
                        w.meter.home.mkdir(exist_ok=True)
                        (w.meter.home/'config.toml').write_text('[desktop]')
                        w._scene_config_at=0
                        w._check_scene_background(w.host)
                        self.assertLess(w._theme_check_at,float('inf'))
                        w._theme_check_at=0
                        w._check_scene_background(w.host)
                        self.assertEqual(submit.call_count,2)
                        w.scene_restart.checking=True
                        w._check_scene_background(w.host)
                        self.assertNotEqual(w._theme_check_at,float('inf'))
                finally:
                    w.close()
                    w.meter.db.close()
                    w.deleteLater()
                    self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_quality_persists_for_both_themes_without_disabling_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            w=QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
            try:
                for scene in ('ocean','cosmos'):
                    w.set_global_view(scene)
                    for option,expected in [('节能','eco'),('高画质','quality'),('平衡（默认）','balanced')]:
                        menu=w._build_context_menu()
                        def sub(m,title):
                            return next(a.menu() for a in m.actions() if a.text()==w.ui(title))
                        m=sub(sub(sub(menu,'外观主题'),'Codex 全局主题'),'性能模式')
                        self.assertEqual(sum(a.isChecked() for a in m.actions()),1)
                        next(a for a in m.actions() if a.text()==w.ui(option)).trigger()
                        prefs=read_preferences(w.preferences_path)['display']
                        self.assertEqual(prefs.get('scene_quality','balanced'),expected)
                        self.assertTrue(prefs.get('global_motion',True))
                        menu.deleteLater()
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_sky_equalizes_native_edges_without_compounding_or_dimming_uniform_background(self):
        # 内测机深灰底、透明材质实测值、纯黑底、收起侧栏与浅色模式。
        for w,h,left,top,body,side,bar in (
                (1914,1018,410,44,'#181818','#1C1C1E','#1B1C1F'),
                (1914,1018,410,44,'#18191D','#17181C','#17181C'),
                (1280,720,246,34,'#000003','#11100F','#101012'),
                (960,610,0,36,'#181818','#181818','#1C1C1E'),
                (1120,800,0,0,'#000003','#000003','#000003'),
                (960,610,216,36,'#FFFFFF','#EEEEEE','#EEEEEE')):
            bounds = dict(x=-w,y=30,width=w,height=h)
            def pixels(pts,allowed,*,require_foreground,with_positions=False):
                colors = [(x,y,image.pixelColor(x+w,y-30).name()) for x,y in pts]
                return colors if with_positions else [c for _,_,c in colors]
            desktop = SimpleNamespace(sample=pixels)
            def render(balance=None):
                image = QImage(w,h,QImage.Format_RGB32)
                image.fill(QColor(body))
                with QPainter(image) as p:
                    p.fillRect(0,0,left,h,QColor(side))
                    p.fillRect(0,0,w,top,QColor(bar))
                layer = QImage(w,h,QImage.Format_ARGB32_Premultiplied)
                layer.fill(Qt.transparent)
                with QPainter(layer) as p:
                    paint_sky(p,w,h,timestamp=1798563975,balance=balance)
                with QPainter(image) as p:
                    p.drawImage(0,0,layer)
                return image,layer
            with self.subTest(size=(w,h)):
                image,layer = render()
                native,balance = sample_sky(desktop,1,bounds,layer)
                if body == '#FFFFFF':
                    self.assertIsNone(balance)
                    continue
                if not left and not top:
                    self.assertIsNone(balance)
                else:
                    self.assertIsNotNone(balance)
                    self.assertAlmostEqual(balance[0]*w,left,delta=12)
                    self.assertAlmostEqual(balance[1]*h,top,delta=6)
                    # 白字在校色层下仍需保持足够亮度，左上角不能重复叠色。
                    from global_cosmos import _balance_sky
                    text = QImage(w,h,QImage.Format_RGB32)
                    text.fill(Qt.white)
                    with QPainter(text) as p:
                        _balance_sky(p,w,h,balance)
                    for px,py in ((2,2),(2,h//2),(w//2,2),(w//2,h//2)):
                        self.assertGreaterEqual(min(text.pixelColor(px,py).getRgb()[:3]),219)
                for _ in range(3):
                    image,layer = render(balance)
                    visible = sample_regions(desktop,1,bounds,None)
                    for channel in ('red','green','blue'):
                        values = [getattr(QColor(v),channel)() for v in visible.values()]
                        self.assertLessEqual(max(values)-min(values),2,visible)
                    _,balance = sample_sky(desktop,1,bounds,layer,balance)

    def test_sky_reuses_verified_edges_and_does_not_lose_them_to_occlusion(self):
        bounds = dict(x=0,y=0,width=1200,height=750)
        calls = []
        def pixels(points,allowed,*,require_foreground,with_positions):
            calls.append(len(points))
            if blocked and len(points)==5:
                return []
            return [(x,y,'#1C1C1E' if x<width or y<42 else '#181818') for x,y in points]
        desktop = SimpleNamespace(sample=pixels)
        width,blocked = 250,False
        _,first = sample_sky(desktop,1,bounds,None)
        self.assertIsNotNone(first)
        initial = sum(calls)
        calls.clear()
        _,fixed = sample_sky(desktop,1,bounds,None,first)
        self.assertEqual(fixed,first)
        self.assertLess(sum(calls),initial)
        blocked=True
        self.assertEqual(sample_sky(desktop,1,bounds,None,fixed)[1],first)
        width,blocked = 330,False
        _,moved = sample_sky(desktop,1,bounds,None,fixed)
        self.assertAlmostEqual(moved[0]*1200,width,delta=3)

    def test_one_level_edge_moves_with_sidebar_and_toolbar(self):
        bounds = dict(x=0,y=0,width=1914,height=1018)
        def sample(points,allowed,*,require_foreground,with_positions):
            return [(x,y,'#17181C' if x<left or y<top else '#18191D') for x,y in points]
        desktop = SimpleNamespace(sample=sample)
        previous = None
        for left,top in [(410,44),(530,70),(300,39)]:
            _,previous = sample_sky(desktop,1,bounds,None,previous)
            self.assertAlmostEqual(previous[0]*1914,left,delta=3)
            self.assertAlmostEqual(previous[1]*1018,top,delta=3)

    def test_sky_ignores_occlusion_and_non_panel_colors(self):
        bounds = dict(x=0,y=0,width=1100,height=700)
        for edge in (None,'#FFFFFF','#AD2038','#101010'):
            def pixels(points,allowed,*,require_foreground,with_positions):
                return [(x,y,edge if x<240 else '#181818') for x,y in points if edge or x>=240]
            _,balance=sample_sky(SimpleNamespace(sample=pixels),1,bounds,None)
            self.assertIsNone(balance)

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_sky_balance_refreshes_static_chart_and_resets_on_resize(self):
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home',data=Path(folder)/'data',start_services=False)
            try:
                w.set_global_view('cosmos')
                w.host = dict(hwnd=1,x=0,y=0,width=1200,height=800)
                sky=w.global_view
                def pixels(points,allowed,*,require_foreground,with_positions):
                    return [(x,y,'#1C1C1E' if x<260 or y<45 else '#181818') for x,y in points]
                with patch.object(w.desktop_colors,'sample',side_effect=pixels):
                    w._check_scene_background(w.host)
                    w._surface_task.result(timeout=5)
                    w._check_scene_background(w.host)
                    self.assertIsNotNone(sky.balance)
                    sky.resize(1200,800)
                    sky._sync_chart((39,116),False,False,False)
                    sky.pending.result(timeout=5)
                    sky._sync_chart((39,116),False,False,False)
                    self.assertEqual(sky.chart_key[-1],sky.balance)
                    w._check_scene_background(dict(w.host,width=880))
                    self.assertIsNone(sky.balance)
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_lossless_background_first_frame_repaint_sampling_and_resize(self):
        from global_view import _SceneImage, _render_scene
        from global_cosmos import BEIJING, _render_chart
        w,h = 1603, 913
        sky,counts = _render_scene(_render_chart,w,h,1798740000,BEIJING,True,False,'black')
        self.assertTrue(counts)
        for layer in (sky, _render_scene(render_ocean,w,h), _render_scene(render_ocean,w,h,True)):
            self.assertIsInstance(layer,_SceneImage)
            reference = layer._image
            self.assertEqual(layer.size(), reference.size())
            self.assertLess(sum(map(len,layer._parts)),reference.sizeInBytes())
            def draw(scale, resize, packed):
                image = QImage(w*2,h*2,QImage.Format_ARGB32_Premultiplied)
                image.fill(Qt.transparent)
                with QPainter(image) as p:
                    p.scale(scale,scale)
                    rect = reference.rect().adjusted(0,0,-100,-75) if resize else reference.rect()
                    if packed:
                        layer.paint(p,rect)
                    elif resize:
                        p.drawImage(rect,reference)
                    else:
                        p.drawImage(0,0,reference)
                return image
            expected = draw(1,False,False)
            self.assertEqual(draw(1,False,True),expected)
            self.assertIsNone(layer._image)
            self.assertEqual(draw(1,False,True),expected)
            for x,y in [(0,0),(w-1,h-1),*((i*37%w,i*19%h) for i in range(140))]:
                self.assertEqual(layer.pixelColor(x,y), reference.pixelColor(x,y))
            self.assertLessEqual(len(layer._colors),128)
            self.assertEqual(draw(1.25,False,True), draw(1.25,False,False))
            self.assertEqual(draw(1,True,True), draw(1,True,False))
            old = layer._image
            self.assertIsNotNone(old)
            self.assertEqual(draw(1,True,True), draw(1,True,False))
            self.assertIs(layer._image,old)
            self.assertEqual(draw(1,False,True),expected)
            self.assertIsNone(layer._image)

    def test_small_background_stays_unpacked(self):
        from global_view import _render_scene
        self.assertIsInstance(_render_scene(render_ocean,720,540), QImage)

    def test_region_samples_account_for_sky_glow_and_ocean_highlights(self):
        width,height = 960,610
        bounds = dict(x=-1000,y=10,width=width,height=height)
        def pixels(points,allowed,*,require_foreground,with_positions=False):
            result = []
            for x,y in points:
                color = image.pixelColor(x-bounds['x'],y-bounds['y']).name()
                result.append((x,y,color) if with_positions else color)
            return result
        for scene,wrong in [('cosmos','#181818'),('ocean','#FFFFFF')]:
            if scene == 'ocean':
                layer = render_ocean(width,height)
            else:
                layer = QImage(width,height,QImage.Format_ARGB32_Premultiplied)
                layer.fill(Qt.transparent)
                with QPainter(layer) as p:
                    paint_sky(p,width,height,timestamp=1798563975)
            for bad_edges in (False,True):
                image = QImage(width,height,QImage.Format_RGB32)
                image.fill(QColor(PALETTES[scene]['surface']))
                with QPainter(image) as p:
                    if bad_edges:
                        p.fillRect(0,0,width,40,QColor(wrong))
                        p.fillRect(0,0,160,height,QColor(wrong))
                    p.drawImage(0,0,layer)
                colors = sample_regions(SimpleNamespace(sample=pixels),1,bounds,layer,native_body=True)
                self.assertEqual({k for k,v in colors.items() if not surface_matches(scene,v)},
                                 {'左侧','顶部'} if bad_edges else set())

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_default_independence_restart_and_explicit_off(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for ui, scene, next_ui, next_scene in (
                    ('ocean','ocean','forest','cosmos'),
                    ('forest','cosmos','industrial','off'),
                    ('industrial','off','ocean','ocean')):
                w = QtHUDWindow(home=root/'home',data=root/'data',start_services=False)
                try:
                    self.assertEqual((w.skin,w.global_theme),(ui,scene))
                    self.assertEqual(bool(w.global_view),scene!='off')
                    layer = w.global_view
                    w.set_skin(next_ui)
                    self.assertIs(w.global_view,layer)
                    w.set_global_view(next_scene)
                    self.assertEqual(w.skin,next_ui)
                    self.assertEqual(w.global_theme,next_scene)
                finally:
                    w.close()
                    w.meter.db.close()
                    w.deleteLater()
                    self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_surface_ranges_and_hysteresis(self):
        for color, expected in (('#000003','black'),('#181818','gray'),('#787878','mid'),
                                ('#d5f7fc','light'),('#ffffff','light')):
            self.assertEqual(surface_style(color), expected)
        self.assertEqual(surface_style('#919191','light'), 'light')
        self.assertEqual(surface_style('#989898','mid'), 'mid')

    def test_recommended_colors_match_before_and_after_real_scene_compositing(self):
        for width,height in ((480,320),(1920,1032)):
            for scene,wrong in (('cosmos',('#101010','#000036')),('ocean',('#FFFFFF','#F6F6F6','#E6E6E6'))):
                for color in (PALETTES[scene]['surface'], *wrong):
                    with self.subTest(width=width,scene=scene,color=color):
                        image = QImage(width,height,QImage.Format_RGB32)
                        image.fill(QColor(color))
                        self.assertEqual(surface_matches(scene,color),color not in wrong)
                        layer = None
                        with QPainter(image) as p:
                            if scene == 'cosmos':
                                paint_sky(p,width,height,timestamp=1798563975,style=surface_style(color))
                            else:
                                layer = render_ocean(width,height)
                                p.drawImage(0,0,layer)
                        calls = []
                        def sample(points,allowed,*,require_foreground,with_positions=False):
                            calls.append(len(points))
                            values = [(x,y,image.pixelColor(x,y).name()) for x,y in points]
                            return values if with_positions else [c for _,_,c in values]
                        measured = sample_surface(SimpleNamespace(sample=sample),1,
                                                  dict(x=0,y=0,width=width,height=height),layer)
                        self.assertEqual(calls,[7])
                        self.assertEqual(surface_matches(scene,measured),color not in wrong,measured)

    @unittest.skipUnless(os.name=='nt','Windows global themes')
    def test_wrong_colour_waits_then_starts_without_reselecting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root/'home',data=root/'data',start_services=False)
            try:
                frame = dict(x=0,y=0,width=1100,height=740)
                w.host = dict(frame,hwnd=1)
                w.visible = w.app_active = True
                w.set_skin('forest')
                for scene,wrong,matched in (('cosmos','#D5F7FC','#000003'),('ocean','#000003','#D5F7FC')):
                    w.set_global_view(scene)
                    w._scene_host = 1
                    def sample(color):
                        w._surface_task = Future()
                        w._surface_task.set_result(color)
                        w._theme_check_at = float('inf')
                        w._sync_global_view()
                    with patch('hud_qt.client_frame',return_value=frame), \
                            patch.object(w.global_view,'sync') as show, \
                            patch.object(w.global_view,'suspend') as pause, \
                            patch.object(w,'_show_scene_palette') as hint:
                        sample(wrong)
                        sample(wrong)
                        self.assertFalse(w._scene_ready())
                        hint.assert_not_called()
                        self.assertTrue(pause.called)
                        show.assert_not_called()
                        sample(matched)
                        self.assertTrue(w._scene_ready())
                        self.assertEqual(w.skin,'forest')
                        show.assert_called_once()
                        self.assertEqual(w.global_theme,scene)
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_scenes_are_distinct_without_changing_the_underlying_surface(self):
        def sky(style, color):
            image = QImage(960,600,QImage.Format_RGB32)
            image.fill(QColor(color))
            with QPainter(image) as p:
                paint_sky(p,960,600,timestamp=1798551000,style=style)
            return image

        def dots(image, threshold, sign):
            crop = image.copy(288,144,390,240)
            return sum((v-threshold)*sign>0 for v in bytes(crop.constBits())[1::4])

        pale = sky('light','#ffffff')
        self.assertGreater(dots(pale,230,-1),dots(sky('black','#ffffff'),230,-1)+100)
        self.assertLess(dots(pale,230,-1),390*240*.12)
        dark = sky('gray','#181818')
        self.assertGreater(dots(dark,46,1),dots(sky('black','#181818'),46,1))
        day, night = (render_ocean(960,600,night=n) for n in (False, True))
        self.assertNotEqual(day, night)
        self.assertGreater(night.pixelColor(475,42).blue(),day.pixelColor(475,42).blue())
        for image in (day,night):
            self.assertLess(image.pixelColor(480,290).alpha(),image.pixelColor(480,500).alpha())
            self.assertLessEqual(image.pixelColor(480,500).alpha(),50)

    def test_theme_codes_are_separate_and_contain_only_preset_data(self):
        self.assertNotIn('sync_codex_theme',display_options({'sync_codex_theme':True}))
        for skin,variant in (('cosmos','dark'),('ocean','light')):
            prefix, raw = theme_code(skin).split(':',1)
            self.assertEqual(prefix,'codex-theme-v1')
            token = json.loads(raw)
            self.assertEqual(token['variant'],variant)
            self.assertEqual(token['codeThemeId'],'codex')
            for key in ('ink','surface','accent'):
                self.assertEqual(token['theme'][key],PALETTES[skin][key])
            self.assertEqual(token['theme']['fonts'],{'ui':None,'code':None})
            self.assertEqual(theme_code(skin),prefix+':'+raw)

    @unittest.skipUnless(os.name=='nt','Windows preview menu')
    def test_global_theme_menu_applies_host_palette_and_copies_only_on_click(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            config = w.meter.home/'config.toml'
            config.parent.mkdir(exist_ok=True)
            source = b'[desktop]\r\nappearanceTheme = "light" # user choice\r\n'
            config.write_bytes(source)

            def click(label):
                menu = w._build_context_menu()
                parent = next(a.menu() for a in menu.actions() if a.text()==w.ui('外观主题'))
                view = next(a.menu() for a in parent.actions() if a.text()==w.ui('Codex 全局主题'))
                action = next(a for a in view.actions() if a.text()==w.ui(label))
                view.popup(w.geometry().center())
                self.app.processEvents()
                QTest.mouseClick(view,Qt.LeftButton,pos=view.actionGeometry(action).center())
                view.close()
                menu.deleteLater()

            try:
                w.set_skin('forest')
                w.display_options['sync_codex_theme'] = True
                with patch.object(QApplication,'clipboard') as clipboard, patch('qt_dialogs.QDesktopServices.openUrl') as open_url:
                    for skin, label in (('cosmos','星空典藏'),('ocean','海洋世界')):
                        clipboard.reset_mock()
                        open_url.reset_mock()
                        click(label)
                        self.assertEqual(w.global_theme,skin)
                        self.assertEqual(w.skin,'forest')
                        click('全局主题配色…')
                        dialog = w.palette_dialog
                        self.assertTrue(dialog.isVisible())
                        self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(),0)
                        def press(text):
                            button = next(b for b in dialog.findChildren(QPushButton) if b.text()==w.ui(text))
                            QTest.mouseClick(button, Qt.LeftButton)
                        clipboard.assert_not_called()
                        open_url.assert_not_called()
                        press(PALETTES[skin]['surface'])
                        clipboard.return_value.setText.assert_called_once_with(PALETTES[skin]['surface'])
                        clipboard.reset_mock()
                        press('复制主题代码')
                        clipboard.return_value.setText.assert_called_once_with(theme_code(skin))
                        press('打开 Codex 设置…')
                        self.assertEqual(open_url.call_args.args[0].toString(),'codex://settings')
                        self.assertIn(PALETTES[skin]['surface'].encode(),config.read_bytes())
                        self.assertIn(b'# user choice',config.read_bytes())
                    click('关闭')
                    self.assertIn(source,config.read_bytes())
                    self.assertNotIn(b'surface =',config.read_bytes())
                    self.assertIsNone(w.global_view)
                    self.assertEqual(w.skin,'forest')
                self.assertIsNone(w.palette_dialog)
                config.unlink()
                w.set_global_view('ocean')
                w.set_global_view('cosmos')
                self.assertFalse(config.exists())
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def test_background_sampling_is_throttled_and_discards_stale_results(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.set_global_view('cosmos')
                w.host = dict(hwnd=1,x=0,y=0,width=1200,height=800)
                first,second = Future(),Future()
                first.set_running_or_notify_cancel()
                with patch.object(w.global_view.sampler,'submit',side_effect=[first,second]) as submit, \
                        patch.object(w,'_show_scene_palette') as hint:
                    w._check_scene_background(w.host)
                    w.host = dict(w.host,hwnd=2)
                    w._check_scene_background(w.host)
                    first.set_result('#000003')
                    second.set_result('#ffffff')
                    for _ in range(5):
                        w._check_scene_background(w.host)
                    self.assertEqual(submit.call_count,2)
                    self.assertEqual(w._scene_style,'light')
                    hint.assert_not_called()
            finally:
                w.close()
                w.meter.db.close()
                w.deleteLater()
                self.app.sendPostedEvents(None,QEvent.DeferredDelete)
