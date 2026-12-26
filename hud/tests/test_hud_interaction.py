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

    def test_ten_speed_points_without_average_column(self):
        w = self.w
        snap = w.hud_snapshot()
        snap['turn']['sparkline'] = [
            dict(valid=True, rate=30+i, number=10+i, duration_ms=1000, output_tokens=30+i)
            for i in range(10)]
        drawn = []
        class Recorder(QPainter):
            def drawText(self, *args):
                drawn.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)
        with patch.object(w, 'hud_snapshot', return_value=snap):
            self.expand()
            for i in range(10):
                self.mouse(QEvent.MouseMove, self.hit(f'trend-{i}'))
                drawn.clear()
                with patch('hud_qt.QPainter', Recorder):
                    w.grab()
                self.assertTrue(any(f'近 10 轮    #{10+i}' in x for x in drawn))
                self.assertFalse(any('均速' in x for x in drawn))
                self.assertIn('缓存命中', drawn)
                self.assertIn('已完成', drawn)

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
        def contains(hex_color):
            rect=w._expanded_parts(w._paint_snapshot)[0].trend
            image=w.grab().toImage()
            scale=w.render_scale*image.devicePixelRatio()
            return any(image.pixelColor(x,y).name()==hex_color
                       for y in range(int(rect.top*scale),int(rect.bottom*scale))
                       for x in range(image.width()))
        self.assertTrue(contains('#26bd76'))
        self.assertTrue(dialog.swatches['#26bd76'].isChecked())
        QTest.mouseClick(dialog.swatches['#399cff'],Qt.LeftButton)
        self.assertTrue(contains('#399cff'))
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#08befa')):
            QTest.mouseClick(dialog.custom_color,Qt.LeftButton)
        self.assertTrue(contains('#08befa'))
        w.set_view_mode('auto')
        self.finish_animation()
        w._trigger_action('expand-pill')
        self.finish_animation()
        self.assertFalse(w.pin)
        self.assertEqual(read_preferences(w.preferences_path)['display']['trend_color'],'#08befa')
        QTest.mouseClick(dialog.swatches[''],Qt.LeftButton)
        self.assertEqual(read_preferences(w.preferences_path)['display']['trend_color'],'theme')
        self.assertTrue(contains(w._active_theme()['accent'].lower()))
        dialog.reset()
        self.assertTrue(contains('#26bd76'))
        self.assertTrue(dialog.swatches['#26bd76'].isChecked())

    def test_wrench_colors_and_rate_mode_are_independent_and_persisted(self):
        from PySide6.QtGui import QColor
        w=self.w
        self.expand()
        w.show_display_options()
        dialog=w.display_dialog
        self.assertTrue(dialog.wrench_swatches['#26bd76'].isChecked())
        self.assertTrue(dialog.rate_buttons['model'].isChecked())
        w.performance=dict(kind='completed_turn',turn_id='tt',tokens_per_second=20,
                           model_tokens_per_second=50,output_tokens=200)
        QTest.mouseClick(dialog.rate_buttons['total'],Qt.LeftButton)
        self.assertEqual(w.rate,20)
        QTest.mouseClick(dialog.wrench_swatches['#399cff'],Qt.LeftButton)
        self.assertTrue(dialog.swatches['#26bd76'].isChecked())
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#fa21bc')):
            QTest.mouseClick(dialog.wrench_custom,Qt.LeftButton)
        saved=read_preferences(w.preferences_path)['display']
        self.assertEqual((saved['wrench_color'],saved['rate_mode']),('#fa21bc','total'))
        QTest.mouseClick(dialog.rate_buttons['model'],Qt.LeftButton)
        self.assertEqual(w.rate,50)
        self.assertEqual(w.performance['tokens_per_second'],20)
        dialog.reset()
        self.assertTrue(dialog.wrench_swatches['#26bd76'].isChecked())
        self.assertTrue(dialog.rate_buttons['model'].isChecked())

    def test_first_token_across_views_and_one_point_per_turn(self):
        from telemetry import SessionTelemetry
        from composer import ComposerStrip
        from datetime import datetime, timezone
        w = self.w
        w.loading = w.follow = False
        w.thread = w.load_target = 'one'
        tail = SessionTelemetry(Path('unused'),'one')
        base = time.time()-7.4
        def send(kind,payload,seconds):
            tail.consume(dict(type=kind,payload=payload,timestamp=datetime.fromtimestamp(
                base+seconds,timezone.utc).isoformat()))
        send('event_msg',dict(type='task_started',turn_id='first'),0)
        w.accept_tail(tail)
        for mode in ('expanded','compact','floating','auto'):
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
        self.assertTrue(d.ring_swatches['#26bd76'].isChecked())
        with patch('qt_dialogs.QColorDialog.getColor',return_value=QColor('#aabbcc')):
            QTest.mouseClick(d.ring_custom,Qt.LeftButton)
        saved=read_preferences(w.preferences_path)['display']
        self.assertEqual(saved['ring_color'],'#aabbcc')
        self.assertTrue(d.wrench_swatches['#26bd76'].isChecked())
        self.assertTrue(d.swatches['#26bd76'].isChecked())
        d.reset()
        self.assertTrue(d.ring_swatches['#26bd76'].isChecked())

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
        for mode in ('expanded', 'compact', 'floating'):
            w.set_view_mode(mode)
            w.panel_open = False
            self.finish_animation()
            readings = []
            for tool in (False, True):
                w.performance['timing'].update(tool_wait=tool, tool_count=int(tool),
                                               tool_names=['exec'],tool_elapsed_ms=500)
                w.draw()
                calls = []
                class Recorder(QPainter):
                    def drawText(self, *args):
                        if args[-1] in ('63.9', '63.9 tok/s', 'tok/s', '~63.9', '~63.9 tok/s'):
                            calls.append((args[-1],args[0].left(),self.font().pixelSize()))
                        return super().drawText(*args)
                with patch('hud_qt.QPainter', Recorder):
                    w.grab()
                self.assertTrue(calls)
                readings.append(calls)
                if tool:
                    self.assertLessEqual(w._activity_box.right(),calls[0][1])
            self.assertEqual(*readings)

    def test_speed_heading_and_status_keep_their_columns_across_updates(self):
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        for lang in ('zh', 'en'):
            w.set_language(lang)
            for mode in ('expanded', 'compact'):
                w.set_view_mode(mode)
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
                    class Capture(QPainter):
                        def drawText(self, *args):
                            if args[-1].startswith(w.ui(status)):
                                calls.append(args[0].getRect())
                            return super().drawText(*args)
                    with patch.object(w,'hud_snapshot',return_value=snap), patch('hud_qt.QPainter', Capture):
                        w.draw()
                        w.grab()
                    self.assertTrue(calls, status)
                    boxes = {action: rect.getRect() for rect,action,_ in w._hit_regions
                             if action in ('speed-mode','latency','rate-info')}
                    if mode == 'expanded':
                        self.assertEqual(set(boxes),{'speed-mode','latency','rate-info'})
                    frames.append((calls[-1],boxes))
                self.assertTrue(all(frame == frames[0] for frame in frames),frames)

    def test_wrench_repaints_only_its_box_and_stops_on_resume(self):
        w = self.w
        w._init_demo_data()
        w._apply_demo_state('running')
        w.performance.update(output_tokens=200,tokens_per_second=20,model_tokens_per_second=50)
        timing=w.performance['timing']
        timing.update(tool_count=2, tool_names=['exec'], tool_elapsed_ms=6000, tool_wait=True,
                      elapsed_ms=10000, model_ms=4000, tool_ms=6000)
        w.select_rate()
        for view in ('expanded','compact','floating'):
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

    def test_clock_gap_tracks_elapsed_fraction_inside_one_visible_segment(self):
        import math
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from hud_model import GREEN, GREEN_LIGHT, reset_percent, reset_clock_text
        w = self.w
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
        class Measure(QPainter):
            def drawText(self, *args):
                if isinstance(args[0], QRectF) and isinstance(args[-1], str):
                    drawn[args[-1]] = (args[0], QFontMetricsF(self.font()).horizontalAdvance(args[-1]))
                return super().drawText(*args)
        with patch.object(w, 'hud_snapshot', return_value=snap), patch('hud_qt.QPainter', Measure):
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
                right, amount_width = drawn[remaining]
                self.assertLess(reset.right(), right.right()-amount_width)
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
        screen = SimpleNamespace(availableGeometry=lambda: QRect(-4900, -2400, 680, 392))
        with patch.object(w, 'screen', return_value=screen):
            for open_dialog, name in [(w.show_quota_guard,'guard_dialog'), (w.show_display_options,'display_dialog')]:
                open_dialog()
                dialog = getattr(w, name)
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
        QTest.mouseClick(dialog.intervals.button(15), Qt.LeftButton)
        QTest.mouseClick(dialog.buttons[300,'hello'], Qt.LeftButton)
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
        lines = []
        proc.canReadLine.side_effect = lambda: bool(lines)
        proc.readLine.side_effect = lambda: lines.pop(0)
        proc.write.side_effect = len
        poller.request, poller.sent = 1, 100
        def send(**args):
            lines.append(json.dumps(args).encode())
        raw = dict(limitId='codex', primary=dict(windowDurationMins=300, resetsAt=17000, usedPercent=40))
        with patch('hud_qt.time.time',return_value=101) as clock:
            send(id=1,result={})
            self.assertIsNone(poller.poll(auto))
            self.assertEqual(json.loads(proc.write.call_args.args[0])['method'],'account/rateLimits/read')
            send(id=2,result=dict(rateLimitsByLimitId=dict(codex=raw)))
            self.assertEqual(poller.poll(auto),(raw,101))
            clock.return_value = 115
            poller.poll(auto)
            self.assertEqual(proc.write.call_count,2)
            clock.return_value = 116
            poller.poll(auto)
            self.assertEqual(proc.write.call_count,3)
            clock.return_value = 117
            send(method='account/rateLimits/updated',params=dict(rateLimits=raw))
            send(id=3,result=dict(rateLimits=raw))
            self.assertEqual(poller.poll(auto),(raw,117))
            auto.configure_guard({300:'off',10080:'off'},[])
            self.assertIsNone(poller.poll(auto))
            self.assertIsNone(poller.process)
            proc.closeWriteChannel.assert_called_once()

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
        class ClockPainter(QPainter):
            def drawLine(self, *args):
                if len(args) == 2 and isinstance(args[0], QPointF):
                    lines.append(args)
                super().drawLine(*args)

        with patch('hud_qt.QPainter', ClockPainter):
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
            next(a for a in menu.actions() if a.text() == '刷新额度快照').trigger()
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
        class TextPainter(QPainter):
            def drawText(self, *args):
                texts.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)

        with patch.object(w, 'hud_snapshot', return_value=snap):
            for mode in ('expanded', 'compact'):
                w.set_view_mode(mode)
                w._morph_anim.stop()
                w._sync_size_immediate(snap)
                texts.clear()
                with patch('hud_qt.QPainter', TextPainter):
                    w.grab()
                self.assertIn('Astra-Take-me-away', texts)
                self.assertNotIn('hidden-model', ''.join(texts))
                self.assertNotIn('hidden-chat', ''.join(texts))

    def test_pulse_avoids_remeasuring_expanded_card_and_preserves_hits(self):
        w = self.w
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
        for mode, painter in [('compact', '_paint_compact'), ('floating', '_paint_pill')]:
            w.set_view_mode(mode)
            self.finish_animation()
            w._toast_text = ''
            w.draw()
            w.repaint()
            regions = list(w._hit_regions)
            self.assertTrue(regions)
            with patch.object(w, painter, wraps=getattr(w, painter)) as paint, \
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
        for skin, green in [('forest','#26bd76'),('frosted','#087d50')]:
            w.set_skin(skin)
            theme = w._active_theme()
            for mix in (None,dict(counts=dict(messages=7000,system=1000,tools=770),overflow=False)):
                snap['context_mix'] = mix
                rows = context_rows(snap,theme['dark'])
                if rows:
                    self.assertEqual(rows[0][2],green)
                    self.assertEqual(len(set(r[2] for r in rows)),4)
                img = QImage(320,70,QImage.Format_RGB32)
                img.fill(0)
                class Measure(QPainter):
                    def drawText(self, *args):
                        if args[-1] == '87.7%':
                            self.percent_color = self.pen().color().name()
                        return super().drawText(*args)
                with Measure(img) as painter:
                    w._paint_context(painter,QRectF(0,0,320,65),snap,theme,None,None)
                self.assertEqual(painter.percent_color,green)
                self.assertEqual(img.pixelColor(26,30).name(),green)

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

    def test_fresh_expanded_panel_follows_system_until_manually_overridden(self):
        w = self.w
        self.assertEqual((w.view_mode, w._display_state, w.skin), ('expanded','expanded','system'))
        w._set_hover(False, force=True)
        w._commit_hover_collapse()
        self.finish_animation()
        self.assertEqual(w._display_state, 'expanded')
        self.assertTrue(any(key == 'collapse' and '取消固定' in tip for _,key,tip in w._hit_regions))
        w.show_settings()
        self.assertEqual(w.settings_dialog.theme.currentData(), 'system')
        w.show_model_watch()
        for scheme, color in ((Qt.ColorScheme.Light,'#ffffff'),(Qt.ColorScheme.Dark,'#000000')):
            w._system_scheme_changed(scheme)
            self.assertEqual(w._active_theme()['bg'], color)
            self.assertEqual(w._watch_dialog.palette_data['surface'], color)
            self.assertIn(color, w.settings_dialog.styleSheet())
        w.set_skin('forest')
        w._system_scheme_changed(Qt.ColorScheme.Light)
        self.assertEqual(w._active_theme()['bg'], '#1b3128')
        self.assertEqual(read_preferences(w.preferences_path)['skin'], 'forest')
        self.assertEqual(w.settings_dialog.theme.currentData(), 'forest')
        w.set_skin('system')
        w._system_scheme_changed(Qt.ColorScheme.Dark)
        self.assertEqual(read_preferences(w.preferences_path)['skin'], 'system')
        w.toggle_pin_view()
        self.finish_animation()
        self.assertEqual(w._display_state, 'pill')
        w.toggle_pin_view()
        self.finish_animation()
        self.assertEqual(read_preferences(w.preferences_path)['view_mode'], 'expanded')

    def test_about_plugin_opens_repository_below_version_only_on_click(self):
        from PySide6.QtCore import QUrl
        w = self.w
        for opens in (True, False):
            actions = []
            def choose_about():
                menu = self.app.activePopupWidget()
                try:
                    actions.extend(a.text() for a in menu.actions())
                    action = next((a for a in menu.actions() if a.text() == '关于本插件'), None)
                    if action:
                        QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                finally:
                    menu.close()
            with patch('qt_dialogs.QDesktopServices.openUrl', return_value=opens) as browser, \
                    patch.object(w, '_show_toast') as toast:
                QTimer.singleShot(0, choose_about)
                w._show_context_menu(w.geometry().center())
                version = next(i for i, label in enumerate(actions) if label.startswith('检查更新'))
                self.assertEqual(actions[version+1], '关于本插件')
                browser.assert_called_once_with(QUrl('https://github.com/zhaotingding/Astra_Take_me_away'))
                if opens:
                    toast.assert_not_called()
                else:
                    toast.assert_called_once()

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
        self.assertLess(rects['anttrail'].bottom(), rects['cost-session'].top())
        self.assertLessEqual(rects['anttrail'].width(), 36)
        self.mouse(QEvent.MouseMove, self.hit('anttrail'))
        self.assertIn('AntTrail · 蚁径', w._tooltip._text)
        with patch('qt_dialogs.QDesktopServices.openUrl', return_value=True) as browser:
            for dismiss in (True, False):
                point = self.hit('anttrail')
                self.mouse(QEvent.MouseButtonPress, point)
                self.mouse(QEvent.MouseButtonRelease, point)
                self.app.processEvents()
                menu = self.app.activePopupWidget()
                self.assertIsInstance(menu, QMenu)
                intro = menu.actions()[0].defaultWidget().text()
                self.assertIn('AntTrail', intro)
                self.assertIn('Skill', intro)
                self.assertIn('自动加载', intro)
                browser.assert_not_called()
                if dismiss:
                    QTest.keyClick(menu, Qt.Key_Escape)
                    browser.assert_not_called()
                else:
                    link = menu.actions()[-1]
                    QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(link).center())
                    browser.assert_called_once_with(QUrl('https://github.com/zhaotingding/anttrail'))
                self.app.processEvents()
                self.assertFalse(w._menu_open)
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
            class CostPainter(QPainter):
                def drawText(self, *args):
                    labels.extend(x for x in args if isinstance(x, str))
                    return super().drawText(*args)
            with patch('hud_qt.QPainter', CostPainter):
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
            self.assertEqual(collapsed, w._detail_layout(snap, w.logical_width).detail_top + 14)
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
        from test_costs import state, usage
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
        self.assertEqual(w.hud_snapshot()['header']['status_label'], 'Final')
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
        seen = []
        def select_chinese():
            menu = QApplication.activePopupWidget()
            seen.extend(a.text() for a in menu.actions())
            for action in menu.actions():
                if action.text() == 'Language / 语言':
                    action.menu().actions()[1].trigger()
                    break
            menu.close()
        QTimer.singleShot(0, select_chinese)
        w._show_context_menu(w.geometry().center())
        self.assertIn('Panel settings', seen)
        self.assertEqual(w.language, 'zh')
        self.assertEqual(settings.language_box.currentData(), 'zh')
        self.assertEqual(panel.config_tab.text(), '指纹配置')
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
        run_menu('锁定位置')
        self.assertEqual(menus[0], menus[1])
        self.assertTrue(w.pin)
        run_menu('解锁位置', gear=True)
        self.assertFalse(read_preferences(w.preferences_path)['pin'])
        with patch('updates.check', side_effect=OSError('offline')) as check:
            run_menu('检查更新')
            QTest.qWait(80)
            check.assert_called_once()
            self.assertIn('检查失败', w.settings_dialog.status.text())
            self.assertTrue(w.settings_dialog.refresh.isEnabled())

    def test_unpin_does_not_reopen_under_stationary_pointer(self):
        w = self.w
        w.set_hover_opens_panel(True)
        w._set_hover(True, force=True)
        w.toggle_pin_view()
        self.finish_animation()
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.assertFalse(w.panel_open)
        self.assertEqual(w._display_state, 'pill')
        w._set_hover(False, force=True)
        w._set_hover(True, force=True)
        w._commit_hover_expand()
        self.assertEqual(w._display_state, 'expanded')

    def test_transparent_panel_samples_its_own_position_instead_of_input(self):
        w = self.w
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
            self.assertEqual(w._active_theme()['surface'], '#181818')
            self.assertEqual(w._display_state, 'expanded')
            self.assertTrue(sample.called)
            self.assertTrue(all(x > point.x() for x, _ in sample.call_args.args[0]))
            sample.return_value = ['#fafafa'] * 6
            w.color_sample_at = 0
            w._update_appearance()
            self.assertEqual(w._active_theme()['surface'], '#fafafa')
            sample.return_value = []
            w.color_sample_at = 0
            w._update_appearance()
            self.assertEqual(w._active_theme()['surface'], '#fafafa')
            w._trigger_action('collapse')
            self.assertEqual(w._active_theme()['surface'], '#565656')
            sample.return_value = ['#181818']*6
            w._set_hover(False, force=True)
            self.expand()
            self.assertEqual(w._display_state, 'expanded')
            opened = w._active_theme()
            self.assertEqual(opened['surface'], '#181818')
            w.toggle_pin_view()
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

    def test_right_click_pins_and_header_only_collapses_at_saved_position(self):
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
        def select_pin():
            menu = QApplication.activePopupWidget()
            action = next(a for a in menu.actions() if a.text() == '固定完整面板')
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            menu.close()
        QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
        expanded = w.geometry()
        click_header()
        QTest.mouseClick(w, Qt.LeftButton, pos=w.rect().center())
        QTimer.singleShot(0, select_pin)
        QTest.mouseClick(w, Qt.RightButton, pos=QPoint(40, 20))
        self.finish_animation()
        self.assertEqual(w.view_mode, 'expanded')
        self.assertEqual(w.geometry(), expanded)
        click_header()

    def test_x_collapses_without_stopping_and_exit_is_only_in_menu(self):
        w = self.w
        w.host['composer_slot'] = (-3280, w.host['y']+880, -2810, w.host['y']+908)
        for mode in ('expanded', 'compact'):
            w.set_view_mode(mode)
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
            action = next((a for a in menu.actions() if a.text() == '彻底退出插件'), None)
            if action:
                QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            menu.close()
        with patch.object(w, 'close') as close:
            QTimer.singleShot(0, quit_from_menu)
            QTest.mouseClick(w, Qt.RightButton, pos=QPoint(40,20))
            close.assert_called_once_with(manual=True)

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
        self.assertTrue({'model-watch','speed-mode','quota-0','quota-1'} <= actions)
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

    def test_module_editor_updates_views_and_survives_restart(self):
        w = self.w
        w._init_demo_data()
        w.draw()
        self.finish_animation()
        def open_editor():
            menu = QApplication.activePopupWidget()
            panel = next(a.menu() for a in menu.actions() if a.text() == '面板设置')
            panel.actions()[-1].trigger()
            menu.close()
        QTimer.singleShot(0, open_editor)
        w._show_context_menu(w.geometry().center())
        d = w.display_dialog
        self.assertTrue(d.isVisible())
        for key in [('full','speed'),('full','cost'),('mini','speed'),('card','rounds'),('card','quota')]:
            QTest.mouseClick(d.buttons[key], Qt.LeftButton)
        w.repaint()
        actions = {k for _,k,_ in w._hit_regions}
        self.assertIn('time-stats', actions)
        self.assertNotIn('speed-mode', actions)
        self.assertNotIn('cost-turn', actions)
        for i, field in enumerate(d.fields.values()):
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, f'level{i}')
        QTest.keyClick(d, Qt.Key_Escape)
        self.assertFalse(d.isVisible())
        self.assertEqual(w.hud_snapshot()['composer'][1], 'level1')
        w.set_view_mode('compact')
        self.finish_animation()
        self.assertEqual(w.logical_height, 86)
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
        class Capture(QPainter):
            def drawText(self, *args):
                box = args[0]
                x = box.left() if isinstance(box, QRectF) else box.x()
                texts[args[-1]] = x + QFontMetricsF(self.font()).horizontalAdvance(args[-1])
                return super().drawText(*args)
        with patch('hud_qt.QPainter', Capture), patch.object(w, '_small_probe_badge', return_value=('模型一致','#99edb7',False)):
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
                    self.assertEqual('模型一致' in texts, 'fingerprint' not in hidden)
                    self.assertEqual(any('42.2' in t for t in texts), 'speed' not in hidden)
                    if 'pace' in hidden:
                        self.assertFalse(any('这条' in t for t in texts))
                    elif width != 155 or 'speed' in hidden:
                        self.assertTrue(any(t.startswith('这条') for t in texts), texts)
                    self.assertLessEqual(max(texts.values()), update.left()+1, texts)

    def test_settings_menu_enables_and_persists_hover(self):
        self.use_pill()
        w = self.w
        def change_setting():
            menu = QApplication.activePopupWidget()
            settings = next(action.menu() for action in menu.actions() if action.text() == '面板设置')
            settings.actions()[0].trigger()
            menu.close()
        QTimer.singleShot(0, change_setting)
        w._show_context_menu(w.geometry().center())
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
