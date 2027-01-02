"""Unit tests for the redesigned HUD view model, telemetry grouping, and Qt HUD."""
import ctypes
from ctypes import wintypes
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hud_model import (
    anchored_morph_position,
    build_hud_snapshot,
    clean_model_name,
    compact_tokens,
    compaction_status,
    display_options,
    cost_detail_layout,
    cycle_view_mode,
    format_duration_ms,
    format_reset_countdown,
    hud_dimensions,
    detail_layout,
    quota_alert_level,
    quota_color,
    quota_gap,
    reset_percent,
    reset_clock_text,
    short_duration,
    recent_turn_history,
    trend_bounds,
)
from telemetry import SessionTelemetry
from hud_fixtures import amount, end, obj, raw, snap, start

HAS_PYSIDE6 = importlib.util.find_spec('PySide6') is not None


class HUDModelTests(unittest.TestCase):
    def test_compaction_status_uses_actual_nonnegative_integer_count(self):
        for count, level, tip in (
            (0, 'muted', '压缩0次：正常使用'), (1, 'muted', '压缩1次：正常使用'),
            (5, 'muted', '压缩5次：正常使用'), (6, 'warn', '压缩6次：紧张'),
            (10, 'warn', '压缩10次：紧张'), (11, 'danger', '压缩11次：建议新开对话'),
            (12, 'danger', '压缩12次：建议新开对话'), (123456, 'danger', '压缩123456次：建议新开对话'),
        ):
            with self.subTest(count=count):
                self.assertEqual(compaction_status(count), (level, tip))
        for value in (None, False, True, -1, 0.0, 2.5, float('nan'), '3', []):
            with self.subTest(value=value):
                self.assertIsNone(compaction_status(value))

    def test_compaction_limits_validate_both_boundaries(self):
        for bad in (None, [], [3], [False, 4], [1, '3'], [-1, 2], [3, 3], [6, 2], [0, 1000]):
            opts = display_options(dict(compaction_limits=bad, rate_mode='total'))
            self.assertNotIn('compaction_limits', opts)
            self.assertEqual(opts['rate_mode'], 'total')
        limits = display_options(dict(compaction_limits=[0, 1]))['compaction_limits']
        self.assertEqual([compaction_status(n, limits)[0] for n in (0, 1, 2)], ['muted', 'warn', 'danger'])

    def test_compactions_wait_for_both_snapshot_and_count(self):
        perf = dict(context_window=dict(used=300, limit=1000, free=700, percent=30))
        self.assertIsNone(build_hud_snapshot(performance=perf)['compactions'])
        perf['compactions'] = False
        self.assertIsNone(build_hud_snapshot(performance=perf)['compactions'])
        perf['compactions'] = 0
        self.assertEqual(build_hud_snapshot(performance=perf)['compactions'], 0)
        perf['compactions'] = 4
        self.assertIsNone(build_hud_snapshot(performance=perf, loading=True)['compactions'])
        perf['context_window'] = None
        self.assertIsNone(build_hud_snapshot(performance=perf)['compactions'])

    @unittest.skipUnless(HAS_PYSIDE6, 'Qt language catalog requires PySide6')
    def test_compaction_english_singular_plural_and_advice(self):
        from ui_language import english
        for count, text in ((0, '0 compactions: Continue as usual'), (1, '1 compaction: Continue as usual'),
                            (6, '6 compactions: Getting tight'), (11, '11 compactions: Consider starting a new chat'),
                            (123456, '123456 compactions: Consider starting a new chat')):
            self.assertEqual(english(compaction_status(count)[1]), text)

    def test_formatting_helpers_keep_unknown_distinct_from_zero(self):
        self.assertEqual(compact_tokens(None), '—')
        self.assertEqual(compact_tokens(0), '0')
        self.assertEqual(compact_tokens(4220), '4.2K')
        self.assertEqual(compact_tokens(1_298_000), '1.30M')
        self.assertEqual(format_duration_ms(None), '—')
        self.assertEqual(format_duration_ms(0), '—')
        self.assertEqual(format_duration_ms(18400), '18.4s')
        self.assertEqual(format_duration_ms(12400, provisional=True), '~12.4s')
        self.assertEqual(format_duration_ms(84000), '1m 24s')
        self.assertEqual(short_duration(653000), '10m 53s')
        self.assertEqual(short_duration(3900000), '1h 05m')
        self.assertEqual(short_duration(250), '250ms')
        self.assertEqual(format_reset_countdown(None), '')
        self.assertEqual(format_reset_countdown(1000, now=1000), '待刷新')
        self.assertEqual(format_reset_countdown(1000 + 7500, now=1000), '2小时05分后重置')
        self.assertEqual(format_reset_countdown(1000 + 90000, now=1000), '1天1小时后重置')
        self.assertEqual(clean_model_name('未知模型'), '')
        self.assertEqual(clean_model_name('gpt-5.4'), 'gpt-5.4')

    def test_quota_alert_levels(self):
        for rem, left, level in [(60, 49.99, 'surplus'), (60, 50, 'normal'), (60, 60, 'normal'),
                                 (60, 70, 'normal'), (60, 70.01, 'critical'), (18, 5, 'surplus'),
                                 (80, 95, 'critical'), (0, 10, 'normal'), (100, 100, 'normal')]:
            with self.subTest(rem=rem, left=left):
                self.assertEqual(quota_alert_level(quota_gap(rem, left)), level)
        for bad in (None, True, float('nan'), -1, 101):
            self.assertIsNone(quota_gap(bad, 50))
            self.assertIsNone(quota_gap(50, bad))
        self.assertEqual(quota_alert_level(quota_gap(80, 0)), 'unknown')

    def test_five_quota_bands_use_percentage_points_before_rounding(self):
        now = 1_700_000_000
        for minutes in (300, 10080):
            for rem, label in [(80.01, '速蹬！'), (80, '可以猛用'), (60.01, '可以猛用'),
                               (60, '正常用'), (40, '正常用'), (39.99, '慢点用'),
                               (20, '慢点用'), (19.99, '最好有重置卡！')]:
                with self.subTest(minutes=minutes, rem=rem):
                    window = dict(window_minutes=minutes, remaining_percent=rem, resets_at=now+minutes*30)
                    snap = build_hud_snapshot(windows=[window], now_wall=now)
                    self.assertEqual(snap['quotas'][0]['pace_label'], label)
                    self.assertEqual(snap['pill_secondary']['tone'] == 'danger', rem < 40)

    def test_quota_colors_keep_each_band_distinct(self):
        for dark in (True, False):
            for gap in (-40, -10.01, -10, 0, 10, 10.01, 40):
                color = quota_color(gap, dark)
                r,g,b = bytes.fromhex(color[1:])
                if gap < -10:
                    self.assertGreater(r, max(g, b))
                elif gap > 10:
                    self.assertGreater(g, max(r, b))
                else:
                    self.assertEqual(color, '#c9cdd3' if dark else '#4b525b')
            self.assertEqual(len({quota_color(g, dark) for g in (-31, -30, -15, 0, 15, 30, 31, None)}), 8)

    def test_quota_bar_colors_distinguish_both_extremes(self):
        deep_green, light_green, neutral, pink, red = (
            bytes.fromhex(quota_color(gap)[1:]) for gap in (40, 20, 0, -20, -40))
        self.assertLess(sum(deep_green), sum(light_green))
        self.assertLessEqual(max(neutral) - min(neutral), 10)
        self.assertGreater(pink[1], red[1])
        self.assertGreater(pink[2], red[2])
        self.assertGreater(red[0], 240)

    def test_quota_pace_tracks_time_and_prioritizes_tightest_window(self):
        now = 1_700_000_000
        windows = [dict(window_minutes=300, remaining_percent=25, resets_at=now+1800),
                   dict(window_minutes=10080, remaining_percent=60, resets_at=now+483840)]
        snap = build_hud_snapshot(windows=windows, now_wall=now)
        self.assertEqual([q['pace_label'] for q in snap['quotas']], ['可以猛用', '慢点用'])
        self.assertEqual(snap['lowest_quota']['pace_gap'], -20)
        self.assertEqual(snap['pill_secondary']['tone'], 'danger')
        later = build_hud_snapshot(windows=windows[1:], now_wall=now+60480)
        self.assertEqual(later['quotas'][0]['pace_label'], '正常用')
        self.assertEqual(later['quotas'][0]['remaining_percent'], 60)
        missing = build_hud_snapshot(windows=[dict(window_minutes=300, remaining_percent=95)])
        self.assertEqual(missing['quotas'][0]['pace_label'], '')
        self.assertIsNone(missing['quotas'][0]['pace_gap'])

    def test_reset_ring_is_independent_of_remaining_allowance(self):
        now = 1_700_000_000
        windows = [dict(window_minutes=7*1440, resets_at=now+3.5*86400, remaining_percent=88),
                   dict(window_minutes=300, resets_at=now+3600, remaining_percent=4)]
        quotas = build_hud_snapshot(windows=windows, now_wall=now)['quotas']
        self.assertEqual([q['time_left_percent'] for q in quotas], [50, 20])
        self.assertEqual([q['remaining_percent'] for q in quotas], [88, 4])
        self.assertIsNone(reset_percent(None, 300, now))
        self.assertIsNone(reset_percent(now+5, 0, now))
        self.assertEqual(reset_percent(now-1, 300, now), 0)
        self.assertEqual(reset_percent(now+310*60, 300, now), 100)
        self.assertEqual(reset_clock_text(now+141*3600, now), '5d21h')
        self.assertEqual(reset_clock_text(now+9900, now), '2h45m')
        self.assertEqual(reset_clock_text(now+125, now), '2m5s')
        self.assertEqual(reset_clock_text(None, now), '—')

    def test_grouped_snapshot_separates_current_turn_from_session_totals(self):
        t = SessionTelemetry(Path('unused'), 's1')
        t.consume(obj('turn_context', dict(model='gpt-5.4'), 0))
        t.consume(start('t1', 0))
        t.consume(raw('r1', 't1', 's1', 2, amount(i=5000, o=1000, c=4000, r=400)))
        t.consume(snap(amount(i=5000, o=1000, c=4000, r=400), 3))
        t.consume(end('t1', 20000, 20))
        t.consume(start('t2', 21))
        t.consume(raw('r2', 't2', 's1', 23, amount(i=12000, o=4200, c=9600, r=1800)))
        t.consume(snap(amount(i=1_256_000, o=42_000, c=1_000_000, r=18_000), 24))
        t.consume(end('t2', 100000, 55))

        perf = t.performance()
        snapshot = build_hud_snapshot(
            thread='s1',
            sessions=[dict(id='s1', name='重新设计统计插件 UI')],
            follow=True,
            loading=False,
            tail=t,
            rate=perf['tokens_per_second'],
            performance=perf,
            total=t.totals['total_tokens'],
            windows=[
                dict(window_minutes=300, remaining_percent=22, resets_at=2000 + 8100),
                dict(window_minutes=10080, remaining_percent=81, resets_at=2000 + 270000),
            ],
            now_wall=2000,
            now_mono=50,
        )

        # Header
        self.assertEqual(snapshot['header']['chat_title'], '重新设计统计插件 UI')
        self.assertEqual(snapshot['header']['model'], 'gpt-5.4')
        self.assertEqual(snapshot['header']['status_code'], 'calibrated')
        self.assertFalse(snapshot['header']['pulse'])

        # Group 1: Current turn ONLY (never mixed with session totals)
        self.assertEqual(snapshot['turn']['output_text'], '4.2K')
        self.assertEqual(snapshot['turn']['input_text'], '12.0K')
        self.assertEqual(snapshot['turn']['reasoning_badge'], '1.8K (43%)')
        self.assertEqual(snapshot['turn']['duration_text'], '1m 40s')
        self.assertEqual(snapshot['turn']['completed_turns'], 2)
        self.assertEqual(len(snapshot['turn']['sparkline']), 2)
        self.assertTrue(all(pt['valid'] for pt in snapshot['turn']['sparkline']))
        self.assertTrue(all('cache_percent' not in p for p in snapshot['turn']['sparkline']))

        # Group 2: Session cumulative totals
        self.assertEqual(snapshot['session']['total_text'], '1.30M')
        self.assertEqual(snapshot['session']['input_text'], '1.26M')
        self.assertEqual(snapshot['session']['output_text'], '42.0K')
        self.assertEqual(snapshot['session']['cached_text'], '1.00M')
        self.assertEqual(snapshot['session']['cache_hit_text'], '79.6%')
        def summary(scope):
            sheet = cost_detail_layout(snapshot['cost'], scope, 312, lambda text, space: 14)
            return [cell.text for cell in sheet.round_cells]
        self.assertEqual(summary(None), [])
        self.assertEqual(summary('turn'), ['本轮输入 12.0K  ·  本轮输出 4.2K  ·  推理输出 1.8K (43%)'])
        self.assertEqual(summary('session'), ['总计 1.30M  ·  总输入 1.26M  ·  总输出 42.0K'])

        # Group 3: Account quotas with reset countdown & alert levels
        self.assertEqual(snapshot['quotas'][0]['alert_level'], 'critical')
        self.assertIn('小时', snapshot['quotas'][0]['reset_text'])
        self.assertEqual(snapshot['quotas'][1]['alert_level'], 'abundant')
        self.assertEqual(snapshot['pill_secondary']['tone'], 'danger')
        self.assertIn('22%', snapshot['pill_secondary']['text'])

    def test_failed_turn_is_never_fabricated_in_sparkline(self):
        t = SessionTelemetry(Path('unused'), 's1')
        t.consume(start('t1', 0))
        t.consume(raw('r1', 't1', 's1', 1, amount(o=100)))
        t.consume(end('t1', 10000, 10))
        t.consume(start('t2', 11))
        t.consume(raw('r2', 't2', 's1', 12, amount(o=50)))
        t.consume(end('t2', 5000, 16, error={'message': 'aborted'}))
        points, count = recent_turn_history(t)
        self.assertEqual(count, 2)
        self.assertTrue(points[0]['valid'])
        self.assertFalse(points[1]['valid'])
        self.assertIsNone(points[1]['rate'])

    def test_trend_keeps_ten_rounds_even_when_cache_is_absent(self):
        t = SessionTelemetry(Path('unused'), 's1')
        for i in range(12):
            a = amount(i=100, o=20, c=0)
            if i == 8:
                del a['cached_input_tokens']
            for event in (start(str(i), i*3), raw(f'r{i}', str(i), 's1', i*3+1, a),
                          end(str(i), 2000, i*3+2)):
                t.consume(event)
        points, count = recent_turn_history(t)
        self.assertEqual(count, 12)
        self.assertEqual([pt['number'] for pt in points], list(range(3, 13)))
        self.assertEqual([p['rate'] for p in points], [10.0] * 10)
        self.assertEqual(build_hud_snapshot(tail=t)['turn']['sparkline'], points)

    def test_current_point_replaces_itself_without_displacing_extra_completed_turns(self):
        t = SessionTelemetry('unused','s1')
        for i in range(10):
            for event in (start(str(i),i*3), raw('r'+str(i),str(i),'s1',i*3+1,amount(o=20)),
                          end(str(i),2000,i*3+2)):
                t.consume(event)
        t.consume(start('current',30))
        t.consume(raw('active','current','s1',32,amount(o=100)))
        for seconds in (3,20,300):
            perf=t.performance(now=t.turns['current'].start+seconds)
            snap=build_hud_snapshot(tail=t,thread='s1',performance=perf,
                                    rate=perf['tokens_per_second'],rate_mode='total')['turn']
            self.assertEqual(snap['completed_turns'],10)
            self.assertEqual([x['number'] for x in snap['sparkline']], list(range(2,12)))
            self.assertEqual(snap['sparkline'][-1]['rate'],50)
            self.assertEqual(recent_turn_history(t)[0][0]['number'],1)
        t.consume(end('current',10000,40))
        points,count=recent_turn_history(t)
        self.assertEqual(count,11)
        self.assertEqual([x['number'] for x in points],list(range(2,12)))
        self.assertEqual(points[-1]['rate'],10)

    def test_trend_cache_invalidates_on_late_usage_conflict(self):
        from unittest.mock import patch
        from turn_stats import turn_metrics
        t = SessionTelemetry('unused','s1')
        for event in (start(), raw(), end()):
            t.consume(event)
        with patch.object(t, 'completed_performance', wraps=t.completed_performance) as perf:
            points, _ = recent_turn_history(t)
            points[0]['rate'] = 999
            self.assertEqual(recent_turn_history(t)[0][0]['rate'], 2)
            self.assertEqual(perf.call_count, 1)
            self.assertEqual(turn_metrics(t)['average_count'], 1)
            t.consume(end(ms=20000))
            self.assertIsNone(recent_turn_history(t)[0][0]['rate'])
            self.assertEqual(perf.call_count, 2)
            self.assertEqual(turn_metrics(t)['average_count'], 0)

    def test_feedback_banner_assigns_direct_click_actions(self):
        err = build_hud_snapshot(error='日志读取失败 · PermissionError', loading=True, now_mono=100)
        self.assertTrue(err['feedback']['visible'])
        self.assertEqual(err['feedback']['action'], 'retry')
        self.assertEqual(err['pill_secondary']['action'], 'retry')

        timeout = build_hud_snapshot(loading=True, loading_since=10, now_mono=30)
        self.assertTrue(timeout['feedback']['visible'])
        self.assertEqual(timeout['feedback']['level'], 'timeout')
        self.assertEqual(timeout['feedback']['action'], 'choose')

        dup = build_hud_snapshot(loading=True, loading_since=28, route_status='同名对话待识别 · 右键可手动固定', now_mono=30)
        self.assertTrue(dup['feedback']['visible'])
        self.assertEqual(dup['feedback']['action'], 'choose')
        unresolved = build_hud_snapshot(loading=True, loading_since=5, route_status='同名对话待识别 · 右键可手动固定', now_mono=30)
        self.assertEqual(unresolved['feedback']['message'], '同名对话待识别')
        self.assertEqual(unresolved['header']['status_label'], '待选对话')

    def test_anchored_morph_expands_inward_in_all_quadrants_and_negative_monitors(self):
        # Bottom-right dock: expands upward and leftward, right/bottom edges stay pinned!
        bounds = (0, 0, 1920, 1040)
        x, y = anchored_morph_position(1640, 960, 248, 42, 344, 340, bounds)
        self.assertEqual((x + 344, y + 340), (1640 + 248, 960 + 42))

        # Top-left dock: expands downward and rightward, top/left edges stay pinned!
        x, y = anchored_morph_position(30, 50, 248, 42, 344, 340, bounds)
        self.assertEqual((x, y), (30, 50))

        # Negative secondary monitor bottom-right
        neg = (-1920, 0, 0, 1040)
        x, y = anchored_morph_position(-280, 960, 248, 42, 344, 340, neg)
        self.assertEqual((x + 344, y + 340), (-32, 1002))
        self.assertGreaterEqual(x, -1920)
        self.assertLessEqual(x + 344, 0)

    def test_trend_uses_compact_height_and_damped_scale(self):
        with_chart = detail_layout(2, False, True)
        without = detail_layout(2, False, False)
        self.assertEqual(with_chart.height - without.height, 67)
        self.assertEqual(with_chart.trend.height, 62)
        for rates in ((0,), (42.0,), (49.9, 50.1), (38, 50), (0, 100), (3, 4)):
            low, high = trend_bounds(rates)
            self.assertGreaterEqual(low, 0)
            self.assertLessEqual(low, min(rates))
            self.assertGreaterEqual(high, max(rates))
            self.assertGreaterEqual(high - low, 10)
        low, high = trend_bounds((49.9, 50.1))
        self.assertLess(38 * .2 / (high - low), 1)
        low, high = trend_bounds((38, 50))
        self.assertGreater(38 * 12 / (high - low), 28)
        low, high = trend_bounds((42.0,))
        self.assertEqual((low + high) / 2, 42.0)

    def test_quota_layout_reflows_without_moving_speed_or_trend(self):
        # 以 Qt 绘制和命中区域共用的布局验证，覆盖无快照、一行、双周期及用户隐藏额度。
        empty, single, double = [detail_layout(n, False, True) for n in (0, 1, 2)]
        hidden = detail_layout(2, False, True, hidden={'quota'})
        self.assertGreater(empty.quotas.height, 0)
        self.assertLess(empty.quotas.height, single.quotas.height)
        self.assertEqual(double.quotas.height, 2 * single.quotas.height)
        self.assertEqual(hidden.quotas.height, 0)
        self.assertEqual(hidden.quota_title.height, 0)
        for layout in (empty, single, double, hidden):
            self.assertEqual((layout.speed, layout.trend), (double.speed, double.trend))
            self.assertGreaterEqual(layout.cost_title.top, layout.quotas.bottom)
        self.assertLess(hidden.height, empty.height)

    def test_view_mode_cycle_and_dimensions(self):
        self.assertEqual(cycle_view_mode('auto'), 'floating')
        self.assertEqual(cycle_view_mode('floating'), 'expanded')
        self.assertEqual(cycle_view_mode('compact'), 'expanded')
        self.assertEqual(cycle_view_mode('expanded'), 'auto')
        self.assertEqual(hud_dimensions('pill', 2, False), (264, 42))
        self.assertGreater(hud_dimensions('expanded', 2, True, True)[1], hud_dimensions('expanded', 0, False, False)[1])


@unittest.skipUnless(HAS_PYSIDE6, 'PySide6 not installed')
class QtHUDSmokeTests(unittest.TestCase):
    def test_wrapped_detail_content_and_feedback_fit_the_painted_card(self):
        from PySide6.QtGui import QFontMetricsF
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow, WRAPPED_TEXT
        from PySide6.QtCore import QRectF

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
            try:
                w.view_mode = 'expanded'
                w.display_options['full'] = []  # 本例需要费用、额度和速度曲线同时参与排版。
                w.cost_scope = 'session'  # 长说明在展开明细时完整展示。
                w.sessions = [dict(id='chat', name='核对统计刷新过程中的状态栏以及费用估算完整显示的情况')]
                w.thread = 'chat'
                snap = w.hud_snapshot()
                note = '更新失败，沿用缓存 · 128 条待定价 · 用量记录不完整 · 未记速度按标准档' * 3
                snap['cost'] = dict(turn='$119.29', session='$123,456,789.99（部分）', currency='USD', note=note)
                quota = build_hud_snapshot(windows=[dict(window_minutes=10080, remaining_percent=72,
                                                         resets_at=302500)], now_wall=100)['quotas'][0]
                for count in (0, 1, 2):
                    for spark in ([], [dict(valid=True, rate=42)]*3):
                        for feedback in (False, True):
                            snap['quotas'] = [quota]*count
                            snap['turn']['sparkline'] = spark
                            snap['feedback'].update(visible=feedback, level='warning', action='retry', action_label='重读', message='正在重读')
                            w._sync_size_immediate(snap)
                            w.grab()
                            regions = {action: rect for rect, action, _ in w._hit_regions}
                            note_rect = regions['cost-note']
                            text_height = QFontMetricsF(w._font(9.5)).boundingRect(
                                QRectF(0, 0, note_rect.width(), 10000), WRAPPED_TEXT, note).height()
                            self.assertGreater(text_height, 14)
                            self.assertGreaterEqual(note_rect.height(), text_height)
                            last = regions['retry'] if feedback else note_rect
                            if feedback:
                                self.assertGreater(last.top(), note_rect.bottom())
                            self.assertGreaterEqual(w.logical_height-last.bottom(), 12)
                            title = snap['header']['full_title']
                            self.assertNotIn('…', title)
                            brand = regions['drag-title']
                            self.assertGreaterEqual(brand.width(), QFontMetricsF(w._font(11, bold=True)).horizontalAdvance('Astra-Take-me-away'))
                            self.assertLess(brand.right(), regions['version'].left())
                            self.assertEqual(brand.top(), regions['version'].top())
                            self.assertEqual(regions['model-watch'].top() - brand.bottom(), 5)
            finally:
                w.close()
                w.meter.db.close()

    def test_native_host_and_legacy_offsets_on_mixed_dpi_monitors(self):
        from PySide6.QtCore import QRect
        from hud_qt import _qt_host_frame
        from placement import OverlayPlacement

        screens = [
            SimpleNamespace(geometry=lambda: QRect(0, 0, 2048, 1152), devicePixelRatio=lambda: 1.25),
            SimpleNamespace(geometry=lambda: QRect(-1920, 0, 1920, 1080), devicePixelRatio=lambda: 1.0),
        ]
        frame = dict(x=0, y=0, width=2560, height=1380, work=[0, 0, 2560, 1380])
        logical = _qt_host_frame(frame, screens)
        placement = OverlayPlacement([1966, 589])
        self.assertEqual(logical['work'], [0, 0, 2048, 1104])
        self.assertEqual(placement.position(logical, 358, 57), (1573, 471))
        self.assertEqual(placement.move(logical, 1000, 600, 358, 57), (1000, 600))
        self.assertEqual(placement.current_offset(logical), [1250, 750])
        negative = dict(x=-1920, y=0, width=1920, height=1040, work=[-1920, 0, 0, 1040])
        self.assertEqual(_qt_host_frame(negative, screens), dict(negative, device_pixel_ratio=1))
        scaled_left = SimpleNamespace(geometry=lambda: QRect(-1920, 0, 1280, 720), devicePixelRatio=lambda: 1.5)
        self.assertEqual(_qt_host_frame(negative, [screens[0], scaled_left])['work'], [-1920, 0, -640, 693])

    def test_window_manager_close_stops_runtime(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from hud_qt import QtHUDWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            window = QtHUDWindow(home=path/'home', data=path/'data', start_services=False)
            try:
                window.show_overlay()
                app.processEvents()
                QWidget.close(window)  # window manager bypasses the Python close() method
                self.assertTrue(window.closed)
                self.assertTrue(window.capture_stop.is_set())
                self.assertEqual(window.exit_code, 0)
            finally:
                window.close()
                window.meter.db.close()

    def test_qt_hud_renders_all_states_and_keeps_win32_noactivate_toolwindow(self):
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            w = QtHUDWindow(home=p / 'home', data=p / 'data', start_services=False)
            try:
                w.host = dict(hwnd=101, x=-4000, y=100, width=1800, height=1100, work=[-4000, 100, -2200, 1200])
                w.sessions = [dict(id='s1', name='重构统计浮窗 UI')]
                w.thread = 's1'
                w.loading = False
                w.app_active = True
                w.tail = SimpleNamespace(
                    active=False,
                    model='gpt-5.4',
                    observed_output=4220,
                    reasoning=1800,
                    read_warning=None,
                    totals={'input_tokens': 1_256_000, 'output_tokens': 42_000, 'cached_input_tokens': 1_000_000, 'total_tokens': 1_298_000},
                    turn_usage=lambda: {'input_tokens': 38500, 'output_tokens': 4220, 'reasoning_output_tokens': 1800},
                    turns={},
                    completed_performance=lambda _: {},
                )
                w.rate = 42.2
                w.performance = {'kind': 'completed_turn', 'duration_ms': 18400}
                w.recent = {'tokens_per_second': 36.8}
                w.total = 1_298_000
                w.windows = [dict(window_minutes=300, remaining_percent=68, resets_at=9999999999)]
                w.show_overlay()
                app.processEvents()

                # Verify Win32 non-intrusive overlay style flags (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, no APPWINDOW)
                if os.name == 'nt':
                    user32 = ctypes.WinDLL('user32', use_last_error=True)
                    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                    exstyle = user32.GetWindowLongPtrW(int(w.winId()), -20)
                    self.assertTrue(exstyle & 0x80)
                    self.assertTrue(exstyle & 0x08000000)
                    self.assertFalse(exstyle & 0x40000)

                for skin in ('obsidian', 'frosted', 'transparent', 'cream', 'forest'):
                    w.set_skin(skin)
                    for mode in ('auto', 'floating', 'expanded'):
                        w.set_view_mode(mode)
                        w._morph_anim.stop()
                        w._sync_size_immediate()
                        pix = w.grab()
                        self.assertFalse(pix.isNull())
                        self.assertGreater(pix.width(), 100)
                        self.assertGreater(pix.height(), 30)
            finally:
                w.meter.db.close()
                w.close()


if __name__ == '__main__':
    unittest.main()
