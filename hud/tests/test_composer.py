import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from composer import ComposerStrip, composer_inks, free_composer_slot, pace_ink
from placement import OverlayPlacement
from skins import write_preferences


def controls(left=260, right=700, top=730, height=28):
    return [{'role': 'permission', 'bounds': [left-82, top, left, top+height]},
            {'role': 'model', 'bounds': [right, top, right+120, top+height]}]


class ComposerLayoutTests(unittest.TestCase):
    def test_foreground_overlap_uses_screen_bounds_and_excludes_own_windows(self):
        from transparent import DesktopColors
        from types import SimpleNamespace
        rects = {11: (-25, 80, 100, 110), 12: (-220, 60, -24, 81)}
        def rect(hwnd, ptr):
            r = ptr._obj
            r.left, r.top, r.right, r.bottom = rects[hwnd]
            return True
        colors = DesktopColors()
        colors.available = True
        colors.u = SimpleNamespace(GetForegroundWindow=lambda: 12, GetWindowRect=rect,
                                   GetWindowThreadProcessId=lambda hwnd, pid: None)
        self.assertTrue(colors.foreground_covers(10, 11))  # 只有一个像素相交
        self.assertFalse(colors.foreground_covers(12, 11))
        rects[12] = (-220, 60, -25, 81)
        self.assertFalse(colors.foreground_covers(10, 11))
        rects[12] = rects[11]
        colors.u.GetWindowThreadProcessId = lambda hwnd, pid: setattr(pid._obj, 'value', os.getpid())
        self.assertFalse(colors.foreground_covers(10, 11))

    def test_transient_popup_and_tray_menu_cover_expanded_overlay(self):
        from transparent import DesktopColors
        from types import SimpleNamespace
        rects = {11: (1524, 500, 1920, 1032), 12: (1660, 860, 1880, 1028)}
        state = {'cls': '#32768', 'style': 0x80000000, 'ex': 0x00000008, 'owner': 0, 'pid': 77036}
        def rect(hwnd, ptr):
            r = ptr._obj
            r.left, r.top, r.right, r.bottom = rects[hwnd]
            return True
        def get_cls(hwnd, buf, size):
            buf.value = state['cls']
            return len(state['cls'])
        colors = DesktopColors()
        colors.available = True
        colors.u = SimpleNamespace(
            GetForegroundWindow=lambda: 12,
            GetWindowRect=rect,
            GetWindowThreadProcessId=lambda hwnd, pid: setattr(pid._obj, 'value', state['pid']),
            GetClassNameW=get_cls,
            GetWindowLongPtrW=lambda hwnd, idx: state['style'] if idx == -16 else state['ex'],
            GetWindow=lambda hwnd, cmd: state['owner'],
        )
        # Win32 托盘右键菜单 (#32768) 重叠时必须让位
        self.assertTrue(colors.foreground_popup_covers(10, 11))
        # Electron 无边框右键弹窗 (Chrome_WidgetWin_1 + WS_POPUP) 重叠时也必须让位
        state.update(cls='Chrome_WidgetWin_1', style=0x80000000, ex=0x00000080)
        self.assertTrue(colors.foreground_popup_covers(10, 11))
        # 普通外部应用窗口（如浏览器/VS Code）不按瞬态菜单处理
        state.update(cls='Chrome_WidgetWin_1', style=0x15070000, ex=0x00240100, owner=0)
        self.assertFalse(colors.foreground_popup_covers(10, 11))
        # 插件自己的菜单绝不触发自我隐藏
        state.update(cls='#32768', pid=os.getpid())
        self.assertFalse(colors.foreground_popup_covers(10, 11))

    def test_strip_ink_matches_the_sampled_dark_toolbar_and_adapts_to_light(self):
        self.assertEqual(composer_inks('#2e2e2e'), ('#fcfcfc', '#949494'))
        self.assertEqual(composer_inks('#ffffff')[0], '#0d0d0d')

    def test_occupied_buttons_split_the_slot_and_an_ambiguous_pair_is_rejected(self):
        row = controls()
        blocked = [{'role': 'occupied', 'bounds': [300, 731, 425, 755]},
                   {'role': 'occupied', 'bounds': [390, 735, 460, 760]},
                   {'role': 'occupied', 'bounds': [470, 680, 600, 720]}]
        self.assertEqual(free_composer_slot(row+blocked), (460, 730, 700, 758))
        self.assertIsNone(free_composer_slot(row+[{'role': 'occupied', 'bounds': [258, 731, 704, 754]}]))
        self.assertIsNone(free_composer_slot(row+row))
        self.assertIsNone(free_composer_slot(row[:1]))
        self.assertIsNone(free_composer_slot([row[0], controls(top=768)[1]]))

    def test_fractional_zoom_and_offsets_fit_both_readouts_or_hide(self):
        for factor in (.8, 1, 1.25, 1.5, 2):
            for gap, expected in [(460, ComposerStrip.wide), (150, ComposerStrip.narrow), (49, None)]:
                with self.subTest(factor=factor, gap=gap):
                    slot = tuple(round(n*factor) for n in (-900, 720, -900+gap, 748))
                    frame = dict(x=-2400, y=-200, width=3000, height=2050, work=[-2400,-200,600,1850], composer_slot=slot)
                    strip = ComposerStrip.fit(frame)
                    if expected is None:
                        self.assertIsNone(strip)
                        continue
                    self.assertEqual(strip.logical_width, expected)
                    w, h = strip.size
                    self.assertTrue(slot[0] < strip.x < strip.x+w < slot[2])
                    self.assertTrue(slot[1] <= strip.y < strip.y+h <= slot[3])
                    _, y = strip.panel_position(350, 450)
                    self.assertEqual(y+450, slot[1])
                    self.assertTrue(strip.contains_anchor(strip.x+1, strip.row_top))

    def test_native_context_ring_can_turn_a_marginal_gap_into_speed_only(self):
        row = controls(100, 333)
        frame = dict(x=0, y=0, width=800, height=800, work=[0,0,800,800])
        frame['composer_slot'] = free_composer_slot(row)
        self.assertEqual(ComposerStrip.fit(frame).logical_width, ComposerStrip.wide)
        row.append({'role': 'occupied', 'bounds': [307, 735, 328, 756]})
        frame['composer_slot'] = free_composer_slot(row)
        strip = ComposerStrip.fit(frame)
        self.assertEqual(strip.logical_width, ComposerStrip.narrow)
        self.assertLess(strip.x + strip.size[0], 307)


class ComposerWindowTests(unittest.TestCase):
    def close_qt_window(self, app, window):
        from PySide6.QtCore import QEvent
        # These fixtures share QApplication with the later native menu tests.
        window.close()
        window.meter.db.close()
        window.deleteLater()
        app.sendPostedEvents(window, QEvent.DeferredDelete)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_inline_updates_paint_only_when_visible_text_changes_and_do_not_pulse(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_preferences(root/'data/ui-settings.json', 'obsidian', True, False, view_mode='auto')
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.follow = False
                w.loading = False
                w.accept_frames(self.frame(440))
                app.processEvents()
                snap = w.hud_snapshot()
                snap['header']['pulse'] = True
                with patch.object(w, 'hud_snapshot', return_value=snap), patch.object(w, 'update') as repaint:
                    w.draw()
                    repaint.reset_mock()
                    for _ in range(5):
                        w.draw()
                    repaint.assert_not_called()
                    self.assertFalse(w._pulse_timer.isActive())
                    snap['composer'] = ('37.9 tok/s', '', False)
                    w.draw()
                    repaint.assert_called_once()
            finally:
                self.close_qt_window(app, w)

    def frame(self, gap):
        frame = dict(hwnd=77, pid=22, is_codex=True, x=-4400, y=0, width=1100, height=800,
                     work=[-4400,0,-3300,800], composer_controls=controls(-4140,-4140+gap))
        return dict(targets=1, foreground_pid=22, foreground_hwnd=77, frames=[frame])

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_native_strip_keeps_toolbar_surface_and_distinct_pace_text_on_both_themes(self):
        from types import SimpleNamespace
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        strip = ComposerStrip.fit(dict(x=0, y=0, width=500, height=100, composer_slot=(20,60,460,88)))
        snap = dict(composer=('38.6 tok/s', '正常用', False), lowest_quota=dict(pace_gap=0))
        for bg in ('#2e2e2e', '#fafafa'):
            sample = QImage(*strip.size, QImage.Format_RGB32)
            sample.fill(QColor(bg))
            p = QPainter(sample)
            p.setRenderHint(QPainter.Antialiasing)
            try:
                view = SimpleNamespace(composer_strip=strip, composer_background=bg, update_available=None,
                                       _spinning_rate=lambda snap: False,
                                       _small_probe_badge=lambda: None, _active_theme=lambda: dict(dark=bg=='#2e2e2e',digit_style='sans'),
                                       _font=QtHUDWindow._font)
                QtHUDWindow._paint_composer_strip(view, p, *strip.size, snap)
            finally:
                p.end()
            ink = {sample.pixelColor(x,y).name() for x in range(sample.width()) for y in range(sample.height())}
            primary, _ = composer_inks(bg)
            self.assertTrue({primary, pace_ink(bg, snap['lowest_quota'])}.issubset(ink))
            self.assertTrue(all(sample.pixelColor(x,y).name() == bg
                                for x in range(55) for y in range(sample.height())))
            self.assertTrue(all(sample.pixelColor(x,0).name() == bg for x in range(sample.width())))
            self.assertTrue(all(sample.pixelColor(0,y).name() == bg for y in range(sample.height())))

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_wide_strip_shows_model_first_then_astra_font_speed_and_quota(self):
        from PySide6.QtGui import QImage, QPainter, QFontMetricsF
        from PySide6.QtWidgets import QApplication
        from hud_model import build_hud_snapshot
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
            try:
                w.set_view_mode('auto')
                w.follow = w.loading = False
                w.accept_frames(self.frame(440))
                sample = QImage(*w.composer_strip.size, QImage.Format_RGB32)
                texts = {}
                class Measure(QPainter):
                    def drawText(self, *args):
                        texts[args[-1]] = (args[0], self.font())
                        return super().drawText(*args)
                with patch.object(w, '_small_probe_badge', return_value=('模型不一致','mismatch')):
                    for remaining, hint in [(95,'速蹬！'),(70,'可以猛用'),(50,'正常用'),
                                            (30,'慢点用'),(15,'最好有重置卡！')]:
                        snap = build_hud_snapshot(windows=[
                            dict(window_minutes=300, remaining_percent=99, resets_at=1900),
                            dict(window_minutes=10080, remaining_percent=remaining, resets_at=302500)
                        ], now_wall=100, total=802410000)
                        snap['turn']['speed_value'] = '28.8'
                        snap['composer'] = w.composer_readout(snap)
                        texts.clear()
                        with Measure(sample) as painter:
                            w._paint_composer_strip(painter, *w.composer_strip.size, snap)
                        self.assertEqual(set(texts), {'28.8 tok/s', hint})
                        pos, font = texts['28.8 tok/s']
                        self.assertEqual(font.family(), 'Segoe UI')
                        self.assertEqual(font.weight(), 400)
                        self.assertEqual(font.pixelSize(), 15)
                        box, hint_font = texts[hint]
                        self.assertEqual(hint_font.weight(), 400)
                        self.assertAlmostEqual(box.x() - pos.x() - QFontMetricsF(font).horizontalAdvance('28.8 tok/s'), 4)
                        lamp = next(r for r,k,tip in w._hit_regions if tip=='模型不一致')
                        self.assertAlmostEqual(pos.x() - lamp.right(), 4)
                        self.assertLessEqual(box.x()+QFontMetricsF(hint_font).horizontalAdvance(hint), w.composer_strip.logical_width)
                        for point, face, value in ((pos, font, '28.8 tok/s'), (box, hint_font, hint)):
                            center = point.y() + QFontMetricsF(face).tightBoundingRect(value).center().y()
                            self.assertAlmostEqual(center, lamp.center().y(), delta=0.5)
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_tool_and_estimate_share_one_strip_position(self):
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            w=QtHUDWindow(home=root/'home',data=root/'data',start_services=False)
            try:
                w.set_view_mode('auto')
                w.follow=w.loading=False
                for gap in (440,155):
                    w.accept_frames(self.frame(gap))
                    strip=w.composer_strip
                    coords=[]
                    class Capture(QPainter):
                        def drawText(self,*args):
                            if '63.9' in args[-1]:
                                coords.append((args[0].x(), self.font().pixelSize(),args[-1]))
                            return super().drawText(*args)
                    for tool in (False,True):
                        speed='63.9' if tool else '~63.9'
                        snap=dict(turn=dict(speed_value=speed,provisional=True,tool_active=tool,
                                            timing=dict(tool_names=[],tool_count=1,tool_elapsed_ms=600)),
                                  composer=(speed+' tok/s','正常用',False),lowest_quota=dict(pace_gap=0))
                        image=QImage(*strip.size,QImage.Format_RGB32)
                        with Capture(image) as p:
                            w._paint_composer_strip(p,*strip.size,snap)
                    self.assertEqual(len(coords),2)
                    self.assertEqual(*coords)
                    self.assertLessEqual(w._activity_box.right(),coords[0][0])
            finally:
                self.close_qt_window(app,w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_small_probe_draws_theme_lamps_without_verdict_text(self):
        from types import SimpleNamespace
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        from transparent import contrast
        from composer import probe_ink
        from skins import SKINS

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
            try:
                blank = QImage(120, 28, QImage.Format_ARGB32_Premultiplied)
                blank.fill(0)
                for bg in ('#363636', '#fafafa', '#808080'):
                    colors = {probe_ink(bg,s) for s in ('match','likely_match','mismatch','likely_mismatch','retry')}
                    self.assertEqual(len(colors), 5)
                    self.assertTrue(all(contrast(c,bg) >= 4.5 for c in colors))
                for skin in SKINS:
                    w.set_skin(skin)
                    for inline in (True, False):
                        frames = set()
                        for state in ('match', 'likely_match', 'mismatch', 'likely_mismatch', 'uncertain', 'retry'):
                            with patch.object(w, '_latest_probe', return_value=SimpleNamespace(lamp=state)):
                                badge = w._small_probe_badge()
                            image = blank.copy()
                            w._hit_regions.clear()
                            with QPainter(image) as p:
                                w._paint_small_probe(p, badge, 1, 14, inline=inline)
                            self.assertNotEqual(image, blank)
                            self.assertEqual(w._hit_regions[-1][1:], ('expand-pill',badge[0]))
                            self.assertEqual(image.copy(32,0,88,28), blank.copy(32,0,88,28))
                            frames.add(bytes(image.constBits()))
                        self.assertGreaterEqual(len(frames), 5, skin)
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_small_fingerprint_labels_fit_and_repaint_when_only_grade_changes(self):
        from auto_probe import Probe, Turn
        from astra_watch import TARGET
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter, QFontMetricsF
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(thread='a', home=root/'home', data=root/'data', start_services=False)
            try:
                w.set_view_mode('auto')
                w.follow = False
                w.loading = False
                probe = Probe(Turn('a','t',1,False,'high'), '每日首轮', attempts=1, finished_at=2)
                w.auto_probe.history.append(probe)
                from telemetry import SessionTelemetry
                tail = SessionTelemetry(Path('unused'),'a')
                tail.consume(dict(type='event_msg',payload=dict(type='task_started',turn_id='t')))
                tail.consume(dict(type='turn_context',payload=dict(turn_id='t',model=TARGET,effort='high')))
                w.accept_tail(tail)
                for gap in (440, 155):
                    w.accept_frames(self.frame(gap))
                    strip = w.composer_strip
                    texts = {}
                    class Capture(QPainter):
                        def drawText(self, *args):
                            fm = QFontMetricsF(self.font())
                            rect = args[0]
                            x = rect.left() if isinstance(rect, QRectF) else rect.x()
                            texts[args[-1]] = (x, x+fm.horizontalAdvance(args[-1]))
                            return super().drawText(*args)
                    for winner, confidence, label, state in (
                            (TARGET, .99, '模型一致', 'match'), (TARGET, .80, '模型一致', 'likely_match'),
                            ('other', .99, '模型不一致', 'mismatch'), ('other', .80, '疑似不一致', 'likely_mismatch'),
                            ('other', .54, '模型存疑', 'uncertain')):
                        probe.ranked(dict(used=3, ranked=[(winner,confidence), ('next',1-confidence)]))
                        probe.reason, probe.bank_score = '每日首轮', None
                        if winner == 'other' and confidence == .99:
                            from auto_probe import REVIEW
                            from dubias_local import target_stats
                            probe.reason, probe.initial_signal = REVIEW, 'mismatch'
                            probe.target_stats = target_stats(TARGET,[('other',99),(TARGET,1)],89)
                            probe.bank_score = dict(model='other',percent=99,uncertain=False,
                                target_stats=target_stats(TARGET,[('other',99),(TARGET,1)],83))
                        with patch.object(w,'update') as repaint:
                            w.draw()
                            self.assertTrue(repaint.called)
                        if w.ui.en:
                            label = {'模型一致': 'Match', '模型不一致': 'Mismatch', '疑似不一致': 'Possible diff', '模型存疑': 'Uncertain'}[label]
                        self.assertEqual(w._small_probe_badge(), (label, state))
                        texts.clear()
                        sample = QImage(*strip.size, QImage.Format_RGB32)
                        sample.fill(0)
                        with Capture(sample) as p:
                            w._paint_composer_strip(p, *strip.size, dict(composer=('~22.8 tok/s','慢点用',False),
                                                                       lowest_quota=dict(pace_gap=-15)))
                        self.assertEqual('慢点用' in texts, gap==440)
                        self.assertFalse(any('累计' in t for t in texts))
                        self.assertIn('~22.8 tok/s', texts)
                        self.assertNotIn(label, texts)
                        lamp = next(r for r,k,tip in reversed(w._hit_regions) if tip==label)
                        self.assertLess(lamp.right(), texts['~22.8 tok/s'][0])
                        regions = sorted(texts.values())
                        self.assertTrue(all(a[1] <= b[0] for a,b in zip(regions, regions[1:])))
                        self.assertLessEqual(regions[-1][1], strip.logical_width)
                w.thread = 'other'
                self.assertIsNone(w._small_probe_badge())
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_switch_and_reconnect_animate_only_the_fixed_ellipsis_pixels(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            write_preferences(Path(folder)/'data/ui-settings.json', 'obsidian', True, False, view_mode='auto')
            w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
            # Render in memory without opening another native tool window.
            w.visible = True
            def pixels():
                img = QImage(w.width, w.height, QImage.Format_ARGB32_Premultiplied)
                img.fill(Qt.transparent)
                w.render(img)
                return img
            try:
                for gap in (440, 155):
                    w.follow = True
                    w.thread = w.load_target = w.confirmed_thread = 'a'
                    w.sessions = [dict(id='a', name='甲'), dict(id='b', name='乙')]
                    w.loading = False
                    w.rate, w.total = 38.6, 1_240_000
                    w.ipc = dict(connected=True, ids=['a'])
                    frame = self.frame(gap)
                    frame['frames'][0]['headers'] = ['甲']
                    w.accept_frames(frame)
                    app.processEvents()
                    before = pixels()
                    box = w.geometry()
                    strip = w.composer_strip
                    first_dot = int((strip.dots_x-1)*strip.scale)
                    def body(img):
                        return img.copy(0, 0, first_dot, w.height)
                    with patch('runtime.time.monotonic',return_value=100):
                        w.accept_ipc(dict(connected=False, ids=[]))
                        with patch.object(w, 'update') as repaint:
                            w.draw()
                            repaint.assert_called_once()
                            self.assertGreaterEqual(repaint.call_args.args[0].left(), first_dot)
                    self.assertEqual(w._paint_snapshot['composer'], ('38.6 tok/s', '', True))
                    full = pixels()
                    self.assertEqual(body(before), body(full))
                    self.assertNotEqual(before, full)
                    images = []
                    for moment, dots in ((100.34, '.'), (100.68, '..')):
                        with patch('runtime.time.monotonic',return_value=moment), patch.object(w, 'update') as repaint:
                            w._update_appearance()
                            repaint.assert_called_once()
                            self.assertGreaterEqual(repaint.call_args.args[0].left(), first_dot)
                        self.assertEqual(w.composer_dots, dots)
                        images.append(pixels())
                    self.assertNotEqual(images[0], images[1])
                    self.assertTrue(all(body(img) == body(before) for img in images))
                    frame['frames'][0]['headers'] = ['乙']
                    w.accept_frames(frame)
                    self.assertEqual(w._paint_snapshot['composer'], ('Loading' if w.ui.en else '读取中', '', True))
                    self.assertEqual(w.composer_dots, '...')
                    self.assertNotEqual(body(pixels()), body(before))
                    self.assertEqual(w.geometry(), box)
                    self.assertFalse(w._pulse_timer.isActive())
                    w.proposed = None
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_screen_mapping_translates_the_row_with_the_host_on_a_scaled_left_monitor(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QRect
        from hud_qt import _qt_host_frame
        screen = SimpleNamespace(geometry=lambda: QRect(-1920, 0, 1280, 720), devicePixelRatio=lambda: 1.5)
        frame = dict(x=-1920, y=0, width=1920, height=1080, work=[-1920,0,0,1080],
                     composer_slot=(-1470, 990, -1020, 1032))
        mapped = _qt_host_frame(frame, [screen])
        self.assertEqual(mapped['composer_slot'], (-1620, 660, -1320, 688))
        strip = ComposerStrip.fit(mapped)
        self.assertEqual(strip.size, (212, 24))
        self.assertEqual((strip.x, strip.y), (-1536, 662))

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_manual_open_and_close_survive_focus_loss_minimize_and_restart(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from PySide6.QtTest import QTest
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root/'data/ui-settings.json'
            path.parent.mkdir()
            path.write_text('{"view_mode":"auto","minimal":true,"pin":false}')
            for initial in ('expanded', 'pill', 'expanded'):
                w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
                try:
                    w.follow = w.loading = False
                    active = self.frame(440)
                    w.accept_frames(active)
                    w.grab()
                    self.assertEqual(w._display_state, initial)
                    action = 'collapse' if initial == 'expanded' else 'expand-pill'
                    rect = next(r for r,k,_ in w._hit_regions if k == action)
                    QTest.mouseClick(w, Qt.LeftButton, pos=(rect.center()*w.render_scale).toPoint())
                    expected = 'pill' if initial == 'expanded' else 'expanded'
                    self.assertEqual(w._display_state, expected)
                    rect = w.geometry()
                    saved = path.read_bytes()
                    bg = dict(active, foreground_pid=9999, foreground_hwnd=9999)
                    minimized = dict(targets=1, minimized=1, frames=[])
                    with patch.object(w.desktop_colors, 'is_uncovered', return_value=False):
                        for away in (bg, minimized, bg):
                            w.accept_frames(away)
                            self.assertFalse(w.visible)
                            w.accept_frames(active)
                            w.grab()
                            self.assertTrue(w.visible)
                            self.assertEqual(w.view_mode, 'auto')
                            self.assertEqual((w._display_state, w.geometry()), (expected, rect))
                            self.assertEqual(path.read_bytes(), saved)
                finally:
                    self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_hover_preview_does_not_become_a_saved_click_when_switching_apps(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        from skins import read_preferences
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.follow = w.loading = False
                w.set_view_mode('auto')
                w.set_hover_opens_panel(True)
                w.accept_frames(self.frame(440))
                w.hover = True
                w._commit_hover_expand()
                self.assertTrue(w.panel_open)
                w.save_preferences()
                self.assertFalse(read_preferences(w.preferences_path)['panel_open'])
                w.accept_frames(dict(targets=1, minimized=1, frames=[]))
                w.accept_frames(self.frame(440))
                self.assertEqual(w._display_state, 'pill')
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_click_reuses_pinned_bounds_without_pinning_and_collapses_back_to_input(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from PySide6.QtTest import QTest
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
            try:
                w.follow = w.loading = False
                for gap, hover, offset in ((440, False, None), (155, True, [30, 45])):
                    w.placement = OverlayPlacement(offset)
                    w.set_view_mode('expanded')
                    w.accept_frames(self.frame(gap))
                    w._sync_size_immediate()
                    pinned = w.geometry()
                    w.set_view_mode('auto')
                    w.set_hover_opens_panel(hover)
                    w.accept_frames(self.frame(gap))
                    w.grab()
                    strip = w.geometry()
                    QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
                    w.grab()
                    self.assertEqual(w.view_mode, 'auto')
                    self.assertEqual(w._display_state, 'expanded')
                    self.assertEqual(w.geometry(), pinned)
                    if offset is None:
                        self.assertGreater(w.geometry().left(), strip.right())
                    expanded = w.geometry()
                    w._set_hover(False, force=True)
                    w._commit_hover_collapse()
                    w.accept_frames(self.frame(gap))
                    self.assertEqual(w.geometry(), expanded)
                    rect = next(r for r,k,_ in w._hit_regions if k == 'collapse')
                    QTest.mouseClick(w, Qt.LeftButton, pos=(rect.center()*w.render_scale).toPoint())
                    self.assertEqual(w.geometry(), strip)
                    self.assertEqual(w.placement.current_offset(w.host), offset)
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_qt_changes_width_hides_recovers_and_restores_the_manual_float(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_preferences(root/'data/ui-settings.json', 'obsidian', True, False, view_mode='auto')
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.follow = False
                w.placement = OverlayPlacement([30, 45])
                w.set_hover_opens_panel(True)
                for gap, width in [(440, 212), (155, 106)]:
                    w.accept_frames(self.frame(gap))
                    self.assertTrue(w.visible)
                    self.assertEqual(w.geometry().width(), width)
                    strip = w.geometry()
                    w.hover = True
                    w._commit_hover_expand()
                    self.assertLess(w.geometry().bottom(), strip.top())
                    with patch('hud_qt.QCursor') as cursor:
                        cursor.pos.return_value = strip.center()
                        self.assertTrue(w._pointer_inside())
                    w.hover = False
                    w._commit_hover_collapse()
                    self.assertEqual(w.geometry(), strip)
                w.accept_frames(self.frame(55))
                self.assertFalse(w.visible)
                w.accept_frames(self.frame(440))
                self.assertTrue(w.visible)
                w.set_view_mode('floating')
                w._sync_size_immediate()
                self.assertIsNone(w.composer_strip)
                self.assertEqual(w.x(), -4370)
                self.assertEqual(w.y(), 45)
                app.processEvents()
            finally:
                self.close_qt_window(app, w)

    @unittest.skipUnless(os.name == 'nt', 'Windows Tk window')
    def test_tk_displays_pace_only_in_the_wide_strip_and_opens_from_its_click_target(self):
        from tk_hud import Widget
        with tempfile.TemporaryDirectory() as folder, patch.object(Widget, 'start_background_services', return_value=False):
            root = Path(folder)
            write_preferences(root/'data/ui-settings.json', 'obsidian', True, False, view_mode='auto')
            w = Widget(home=root/'home', data=root/'data')
            # 与 self.frame() 使用同一个模拟前台，真实窗口遮挡由专门的用例验证。
            self.enterContext(patch.object(w.desktop_colors, 'foreground', return_value=77))
            try:
                w.follow = False
                w.loading = False
                def painted():
                    return [w.canvas.itemcget(item, 'text') for item in w.canvas.find_all()
                            if w.canvas.type(item) == 'text' and w.canvas.itemcget(item,'text')]
                w.windows = [dict(window_minutes=300, remaining_percent=50, resets_at=time.time()+9000)]
                w.accept_frames(self.frame(440))
                self.assertIn('正常用', painted())
                w.accept_frames(self.frame(155))
                self.assertEqual(painted(), ['-- tok/s'])
                before = w.canvas.find_all()
                snap = w.hud_snapshot()
                snap['composer'] = ('41.2 tok/s', '正常用', False)
                w._draw_composer_strip(w.composer_strip, snap)
                self.assertEqual(before, w.canvas.find_all())
                self.assertEqual(painted(), ['41.2 tok/s'])
                w.hover = True
                w.draw()
                self.assertEqual(painted(), ['-- tok/s'])
                w.loading = True
                with patch('runtime.time.monotonic',return_value=100):
                    w.draw()
                self.assertEqual(painted(), ['读取中', '...'])
                with patch('runtime.time.monotonic',return_value=100.35), patch.object(w.canvas,'itemconfigure',wraps=w.canvas.itemconfigure) as repaint:
                    w.update_composer_dots(True)
                    repaint.assert_called_once_with('composer-dots', text='.')
                self.assertEqual(painted(), ['读取中', '.'])
                self.assertEqual(w.canvas.find_all(), before)
                w.loading = False
                w.draw()
                self.assertTrue(all('button-expand' in w.canvas.gettags(i) for i in w.canvas.find_all()))
                w.button_actions['expand']()
                self.assertIn('对话累计', painted())
                w.hover = False
                w.draw()
                self.assertIn('费用估算', painted())
                w.button_actions['collapse']()
                w.accept_frames(self.frame(440))
                self.assertIn('正常用', painted())
                snap = w.hud_snapshot()
                note = '更新失败，沿用缓存 · 128 条待定价 · 用量记录不完整 · 未记速度按标准档' * 3
                snap['cost'] = dict(turn='$37.28', session='$123,456,789.99（部分）', currency='USD', note=note)
                with patch.object(w, 'hud_snapshot', return_value=snap):
                    w.set_panel_open(True)
                    closed_height = w.logical_height
                    self.assertNotIn(note, painted())
                    w.button_actions['cost-session']()
                    self.assertIn('收起明细 ▴', painted())
                    for scale in (.75, 1, 1.5):
                        w.set_scale(scale)
                        item = next(i for i in w.canvas.find_all()
                                    if w.canvas.type(i) == 'text' and w.canvas.itemcget(i,'text') == note)
                        box = w.canvas.bbox(item)
                        self.assertLessEqual(box[2], w.width)
                        self.assertLessEqual(box[3], w.height-round(8*w.render_scale))
                    w.button_actions['cost-collapse']()
                    self.assertIsNone(w.cost_scope)
                    self.assertEqual(w.logical_height, closed_height)
                    self.assertNotIn(note, painted())
                w.accept_frames(self.frame(55))
                self.assertFalse(w.visible)
            finally:
                w.close()
                w.meter.db.close()

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_click_collapse_immediately_keeps_pill_until_input_slot_returns(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from PySide6.QtTest import QTest
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        for mode in ('expanded', 'auto', 'floating'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                w = QtHUDWindow(home=Path(folder)/'home', data=Path(folder)/'data', start_services=False)
                try:
                    w.resident = True
                    w.follow = w.loading = False
                    w.set_view_mode(mode)
                    w.panel_open = w.composer_clicked = mode != 'expanded'
                    missing = self.frame(440)
                    missing['frames'][0]['composer_controls'] = []
                    with patch.object(w.desktop_colors, 'foreground_covers', return_value=False) as covered:
                        w.accept_frames(missing)
                        w._sync_size_immediate()
                        w.grab()
                        target = next(r for r,k,_ in w._hit_regions if k=='collapse')
                        QTest.mouseClick(w, Qt.LeftButton, pos=(target.center()*w.render_scale).toPoint())
                        self.assertEqual(w._display_state, 'pill')
                        self.assertEqual(w.geometry().height(), round(42*w.render_scale))
                        self.assertTrue(w.isVisible())
                        self.assertEqual(w._composer_wake.is_set(), mode != 'floating')
                        saved = w.preferences_path.read_bytes()
                        for frame in (missing, self.frame(55), missing):
                            w.accept_frames(frame)
                            self.assertTrue(w.isVisible())
                            self.assertIsNone(w.composer_strip)
                        covered.return_value = True
                        w.accept_frames(missing)
                        self.assertFalse(w.isVisible())
                        covered.return_value = False
                        w.accept_frames(missing)
                        self.assertTrue(w.isVisible())
                        w.accept_frames(self.frame(440))
                        if mode == 'floating':
                            self.assertIsNone(w.composer_strip)
                        else:
                            self.assertEqual(w.geometry().width(), 212)
                            self.assertEqual(w.geometry().height(), 24)
                        self.assertEqual(w.preferences_path.read_bytes(), saved)
                finally:
                    self.close_qt_window(app, w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_resident_reattaches_to_reopened_host_even_without_composer(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            prefs = root/'data/ui-settings.json'
            write_preferences(prefs, 'obsidian', True, False, view_mode='auto', panel_open=True)
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            self.enterContext(patch.object(w.desktop_colors, 'foreground', return_value=77))
            w.resident = True
            try:
                w.accept_frames(self.frame(440))
                old = w.geometry()
                w.confirmed_thread = 'old'
                w.views['stale'] = 'old'
                saved = prefs.read_bytes()
                for now in (10, 16):
                    with patch('runtime.time.monotonic',return_value=now):
                        w.accept_frames(dict(frames=[],targets=0))
                    self.assertFalse(w.isVisible())
                    self.assertFalse(w.closed)
                    self.assertIsNone(w.host)
                    self.assertIsNone(w.confirmed_thread)
                self.assertFalse(w.views)
                new = self.frame(440)
                new['foreground_pid'] = new['frames'][0]['pid'] = 888
                new['frames'][0]['composer_controls'] = []
                w.accept_frames(new)
                self.assertTrue(w.isVisible())
                self.assertEqual(w._display_state, 'expanded')
                self.assertIsNone(w.composer_strip)
                self.assertEqual(w.geometry(), old)
                self.assertEqual(prefs.read_bytes(),saved)
                w._trigger_action('collapse')
                w.accept_frames(dict(frames=[],targets=0))
                saved = prefs.read_bytes()
                with patch('runtime.time.monotonic',return_value=22):
                    w.accept_frames(new)
                self.assertFalse(w.visible)
                with patch('runtime.time.monotonic',return_value=28):
                    w.accept_frames(new)
                self.assertTrue(w.visible)
                self.assertEqual(w._display_state, 'pill')
                self.assertFalse(w.composer_strip)
                new['frames'][0]['composer_controls'] = self.frame(440)['frames'][0]['composer_controls']
                w.accept_frames(new)
                self.assertIsNotNone(w.composer_strip)
                self.assertEqual(w.geometry().width(),w.composer_strip.size[0])
                self.assertEqual(prefs.read_bytes(),saved)
                # Electron 快速重启，两个采集帧间没有出现空窗口且句柄被复用。
                w.views['stale'] = 'old'
                new['foreground_pid'] = new['frames'][0]['pid'] = 999
                new['frames'][0]['composer_controls'] = []
                w.accept_frames(new)
                self.assertFalse(w.views)
                self.assertIsNone(w.composer_strip)
            finally:
                self.close_qt_window(app,w)

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Qt HUD requires PySide6')
    def test_transient_uia_miss_and_uncovered_background_codex_keep_strip_visible(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_preferences(root/'data/ui-settings.json', 'obsidian', True, False, view_mode='auto')
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.follow = False
                good = self.frame(440)
                with patch('runtime.time.monotonic', return_value=100.0):
                    w.accept_frames(good)
                self.assertTrue(w.visible)
                self.assertIsNotNone(w.composer_strip)

                # 5 秒内同一窗口偶发 UIA 读空时保持显示不闪烁
                missed = self.frame(440)
                missed['frames'][0]['composer_controls'] = []
                with patch('runtime.time.monotonic', return_value=103.0):
                    w.accept_frames(missed)
                self.assertTrue(w.visible)
                self.assertIsNotNone(w.composer_strip)

                # 前台窗口只盖住统计条边缘，中心探测仍会命中置顶条本身。
                with patch.object(w.desktop_colors, 'is_uncovered', return_value=True), \
                        patch.object(w.desktop_colors, 'foreground_covers', return_value=True) as covered:
                    w._update_appearance()
                    self.assertFalse(w.visible)
                    w.accept_frames(good)  # 切换前的滞后帧
                    self.assertFalse(w.visible)
                    w.accept_frames(dict(good, foreground_hwnd=99999, foreground_pid=88888, failures=['uia']))
                    self.assertFalse(w.visible)
                    covered.return_value = False
                    with patch('runtime.time.monotonic', return_value=100.0):
                        w.accept_frames(good)
                    self.assertTrue(w.visible)
                    self.assertEqual(w.view_mode, 'auto')

                # 超过 5 秒仍持续读不到锚点时再收起
                with patch('runtime.time.monotonic', return_value=106.0):
                    w.accept_frames(missed)
                self.assertFalse(w.visible)

                # 恢复后，在多屏场景下 Codex 失焦但未被遮挡时保持显示；被遮挡时隐藏
                with patch('runtime.time.monotonic', return_value=110.0):
                    w.accept_frames(good)
                self.assertTrue(w.visible)
                bg = self.frame(440)
                bg['foreground_hwnd'] = 99999
                bg['foreground_pid'] = 88888
                with patch.object(w.desktop_colors, 'is_uncovered', return_value=True), patch('runtime.time.monotonic', return_value=111.0):
                    w.accept_frames(bg)
                self.assertTrue(w.visible)
                with patch.object(w.desktop_colors, 'is_uncovered', return_value=False), patch('runtime.time.monotonic', return_value=112.0):
                    w.accept_frames(bg)
                self.assertFalse(w.visible)

                # Codex 重启换了新窗口句柄时，即便浮窗已可见也要重申置顶
                with patch('runtime.time.monotonic', return_value=115.0):
                    w.accept_frames(good)
                self.assertTrue(w.visible)
                restarted = self.frame(440)
                restarted['foreground_hwnd'] = 88
                restarted['frames'][0]['hwnd'] = 88
                with patch.object(w, '_ui_show', wraps=w._ui_show) as reshow, patch('runtime.time.monotonic', return_value=116.0):
                    w.accept_frames(restarted)
                reshow.assert_called_once()
            finally:
                self.close_qt_window(app, w)
