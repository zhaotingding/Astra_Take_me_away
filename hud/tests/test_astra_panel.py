"""在隔离的窗口和数据目录验证指纹入口、重连、工具窗口和快捷方式。"""
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QLocale, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra_watch import TARGET
from hud_qt import QtHUDWindow
from hud_fixtures import record_painters
from telemetry import SessionTelemetry
from widget_control import SHOW_PANEL, WidgetRequests
from release_fixtures import NEXT_MINOR, NEXT_PATCH, SignedChannel


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        # Existing label and menu assertions exercise the Chinese UI on every host.
        with patch('ui_language.QLocale.system', return_value=QLocale('zh_CN')):
            self.win = QtHUDWindow(thread='local', home=root/'home', data=root/'data', start_services=False)
        self.addCleanup(self.win.meter.db.close)
        self.addCleanup(self.dispose)
        self.win.app_active = True
        self.win.loading = False
        self.win.view_mode = 'expanded'
        self.win.show_overlay()
        self.win._morph_anim.setCurrentTime(self.win._morph_anim.duration())
        self.app.processEvents()

    def dispose(self):
        self.win.close()
        self.win.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def load_turn(self, model=TARGET, provider=''):
        tail = SessionTelemetry(Path('unused'), self.win.thread)
        tail.consume(dict(type='event_msg',payload=dict(type='task_started', turn_id='current')))
        tail.consume(dict(type='turn_context',payload=dict(model=model,effort='high',turn_id='current',
                                                           model_provider=provider)))
        self.win.accept_tail(tail)
        self.win.model_watch[1]['provider'] = provider

    def click_region(self, name):
        self.win.draw()
        self.win.repaint()
        rect = next(r for r, key, _ in self.win._hit_regions if key == name)
        at = (rect.center() * self.win.render_scale).toPoint()
        QTest.mouseClick(self.win, Qt.LeftButton, pos=at)
        self.app.processEvents()

    def test_demo_can_open_modelbank_from_both_fingerprint_entries(self):
        w = self.win
        w._demo_mode = True
        w._init_demo_data()
        for probe in (False, True):
            with self.subTest(probe=probe):
                w.show_model_watch(probe=probe)
                panel = w._watch_dialog
                self.assertIs(panel.stack.currentWidget(), panel.digital if probe else panel.config_scroll)
                if not probe:
                    QTest.mouseClick(panel.probe_tab, Qt.LeftButton)
                QTest.mouseClick(panel.bank_choice, Qt.LeftButton)
                self.assertTrue(panel.bank_open.isVisible())
                self.assertFalse(panel.bank_run.isEnabled())
                self.assertIsNone(panel.task)
                panel.reject()

    def test_summary_is_single_line_and_empty_pages_do_not_repeat_the_count(self):
        from auto_probe import Probe, Turn
        from PySide6.QtCore import QPoint
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        self.assertTrue(panel.probe_empty.isVisible())
        self.assertFalse(panel.probe_status.isVisible())
        QTest.mouseClick(panel.bank_choice, Qt.LeftButton)
        self.assertTrue(panel.bank_empty.isVisible())
        self.assertFalse(panel.bank_count.isVisible())
        QTest.mouseClick(panel.config_tab, Qt.LeftButton)
        row = Probe(Turn('local','current',1,False,'high'), '每日首轮', 'gpt-6.3-astra',
                    attempts=1, finished_at=2, winner='gpt-6.3-astra', used=3, confidence=.99)
        self.win.auto_probe.history.append(row)
        panel.refresh()
        self.app.processEvents()
        summary = panel.auto_status
        self.assertFalse(summary.wordWrap())
        self.assertIn('一致', summary.text())
        self.assertIn(summary.text(), summary.toolTip())
        self.assertGreater(summary.width(), summary.fontMetrics().horizontalAdvance(summary.text()))
        self.assertLess(summary.geometry().right(), panel.history_link.geometry().left())
        QTest.mouseClick(panel.audit_toggle, Qt.LeftButton, pos=panel.audit_toggle.rect().topRight()+QPoint(-8,10))
        self.assertTrue(panel.live_section.isVisible())

    def test_two_tabs_with_inline_audit_and_history_without_sampling(self):
        from auto_probe import Probe, Turn
        w = self.win
        w.auto_probe.history.append(Probe(Turn('local','t',1,False,'high'), 'ModelBank 原题',
                                          status='已停止', finished_at=3, manual=True))
        self.click_region('model-probe')
        p = w._watch_dialog
        with patch('astra_panel.Detection') as dubias, patch('astra_panel.ModelBankRun') as bank:
            self.assertEqual(p.stack.count(), 2)
            self.assertEqual([p.probe_tab.text(),p.config_tab.text()], ['数字指纹','抽检设置'])
            self.assertTrue(p.dubias_choice.isChecked() and p.dubias_open.isVisible())
            self.assertTrue(p.run_btn.isVisible() and not p.bank_run.isVisible())
            QTest.mouseClick(p.bank_choice, Qt.LeftButton)
            self.assertTrue(p.bank_choice.isChecked() and p.bank_open.isVisible())
            self.assertTrue(p.bank_run.isVisible() and not p.run_btn.isVisible())
            QTest.mouseClick(p.config_tab, Qt.LeftButton)
            QTest.qWait(40)
            self.assertFalse(p.bank_choice.isVisible())
            self.assertTrue(p.history_link.isVisible())
            self.assertIn('ModelBank', p.auto_status.text())
            self.assertFalse(p.live_section.isVisible())
            self.assertTrue(p.audit_toggle.isVisible())
            height = p.height()
            QTest.mouseClick(p.audit_toggle, Qt.LeftButton)
            QTest.qWait(50)
            self.assertEqual(p.height(), height)
            self.assertIs(p.stack.currentWidget(), p.config_scroll)
            self.assertTrue(p.live_section.isVisible())
            self.assertTrue(p.config_scroll.viewport().rect().contains(
                p.title.mapTo(p.config_scroll.viewport(),p.title.rect().center())))
            QTest.mouseClick(p.audit_toggle, Qt.LeftButton)
            QTest.qWait(30)
            self.assertFalse(p.live_section.isVisible())
            self.assertEqual(p.config_scroll.verticalScrollBar().value(), 0)
            QTest.mouseClick(p.probe_tab, Qt.LeftButton)
            self.assertTrue(p.bank_choice.isChecked())
            QTest.mouseClick(p.dubias_choice, Qt.LeftButton)
            self.assertTrue(p.run_btn.isVisible())
            QTest.mouseClick(p.config_tab, Qt.LeftButton)
            QTest.mouseClick(p.history_link, Qt.LeftButton)
            self.assertTrue(p.grade_hint.isVisible())
            table = p.probe_records
            QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualItemRect(table.topLevelItem(0)).center())
            self.assertTrue(p.bank_choice.isChecked() and p.bank_open.isVisible())
            self.assertIs(p.bank_source, w.auto_probe.history[0])
            dubias.assert_not_called()
            bank.assert_not_called()

    def test_cosmos_samples_and_primary_button_keep_solid_backgrounds(self):
        self.win.set_skin('cosmos')
        self.load_turn()
        self.win.show_model_watch(probe=True)
        panel = self.win._watch_dialog
        self.app.processEvents()

        def background(widget):
            image = widget.grab().toImage()
            return image.pixelColor(image.width() // 2, image.height() // 6).name()

        self.assertTrue(panel.run_btn.isEnabled())
        self.assertEqual(background(panel.run_btn), '#b7d7ff')
        for edit in panel.inputs:
            self.assertEqual(background(edit), '#0b1326')
        self.win._demo_mode = True
        panel.refresh()
        self.assertFalse(panel.run_btn.isEnabled())
        self.assertEqual(background(panel.run_btn), '#263957')

    def test_integrated_button_and_reconnect(self):
        t = SessionTelemetry(Path('unused'), 'local')
        t.consume(dict(type='event_msg', payload=dict(type='task_started', turn_id='t')))
        t.consume(dict(type='turn_context', payload=dict(model=TARGET, effort='max', turn_id='t')))
        t.consume(dict(type='token_usage_record', payload=dict(model=TARGET, response_id='a',
                       turn_id='t', usage=dict(input_tokens=10, output_tokens=2))))
        self.win.accept_tail(t)
        self.click_region('model-watch')
        tip = next(tip for _, key, tip in self.win._hit_regions if key == 'model-watch')
        self.assertIn(TARGET, tip)
        self.assertIn('Max', tip)
        self.assertIn('取自当时设置', tip)
        panel = self.win._watch_dialog
        self.assertTrue(panel.isVisible())
        QTest.mouseClick(panel.audit_toggle, Qt.LeftButton)
        self.assertEqual(panel.table.topLevelItemCount(), 1)
        self.win.loading = True
        self.win.draw()
        self.win.repaint()
        tip = next(tip for _, key, tip in self.win._hit_regions if key == 'model-watch')
        self.assertNotIn(TARGET, tip)
        panel.refresh()
        self.assertEqual(panel.table.topLevelItemCount(), 0)
        self.win.loading = False
        panel.refresh()
        self.assertEqual(panel.table.topLevelItemCount(), 1)
        QTest.mouseClick(panel.close_btn, Qt.LeftButton)
        with patch('astra_panel.Detection') as run:
            self.click_region('model-probe')
            self.assertIs(panel.stack.currentWidget(), panel.digital)
            QTest.mouseClick(panel.score_btn, Qt.LeftButton)
            self.assertEqual(panel.result_title.text(), '未开始')
            run.assert_not_called()

    def test_shortcut_reuses_window_without_changing_chat(self):
        with patch('widget_control.runtime_dir', return_value=self.win.meter.data):
            requests = WidgetRequests(self.win.meter.home)
        requests.folder.mkdir(parents=True)
        request = requests.folder/'test.request'
        request.write_text(SHOW_PANEL, encoding='ascii')
        requests.receive(self.fail, self.win.show_centered_panel)
        self.app.processEvents()
        self.assertEqual(len(list(requests.folder.glob('*.ack'))), 1)
        panel = self.win._watch_dialog
        self.assertEqual(panel.windowType(), Qt.Tool)
        if sys.platform == 'win32':
            style = ctypes.WinDLL('user32').GetWindowLongPtrW
            style.argtypes = [wintypes.HWND, ctypes.c_int]
            style.restype = ctypes.c_ssize_t
            flags = style(int(panel.winId()), -20)
            self.assertTrue(flags & 0x80)  # WS_EX_TOOLWINDOW
            self.assertFalse(flags & 0x40000)  # WS_EX_APPWINDOW
        panel.showMinimized()
        self.app.processEvents()
        self.win.show_centered_panel()
        self.app.processEvents()
        self.assertIs(self.win._watch_dialog, panel)
        self.assertFalse(panel.isMinimized())
        self.win._ui_hide()
        self.assertTrue(panel.isVisible())
        self.assertEqual(self.win.thread, 'local')
        self.assertEqual(panel.stack.currentIndex(), 0)
        self.assertIsNone(panel.task)

    def test_live_reference_keeps_high_and_manual_probe_defaults_to_medium(self):
        t = SessionTelemetry(Path('unused'), 'local')
        t.consume(dict(type='event_msg', payload=dict(type='task_started', turn_id='t')))
        t.consume(dict(type='turn_context', payload=dict(model=TARGET, effort='high', turn_id='t')))
        t.consume(dict(type='token_usage_record', payload=dict(model=TARGET, response_id='a',
                       turn_id='t', usage=dict(input_tokens=10, output_tokens=2))))
        self.win.accept_tail(t)
        self.click_region('model-watch')
        panel = self.win._watch_dialog
        self.assertEqual(panel.identity.text(), '独立抽测  ·  中')
        QTest.mouseClick(panel.audit_toggle, Qt.LeftButton)
        self.assertEqual(panel.title.text(), '设置相符')
        self.assertIn('High', panel.audit_effort.text())
        self.assertEqual(panel.identity.text(), '独立抽测  ·  中')
        self.assertEqual(panel.table.topLevelItem(0).text(2), 'High*')
        QTest.mouseClick(panel.probe_tab, Qt.LeftButton)
        self.assertIn('Medium', panel.identity.text())
        with patch('astra_panel.Detection') as run:
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            run.assert_called_once_with(effort='medium', home=self.win.meter.home, provider='', target=TARGET)
            self.assertIn('并发采集 3 组', panel.result_msg.text())
            panel.cancel()
        QTest.mouseClick(panel.config_tab, Qt.LeftButton)
        self.assertTrue(panel.live_section.isVisible())
        self.assertIn('High', panel.audit_effort.text())
        self.assertEqual(panel.identity.text(), '独立抽测  ·  中')
        self.assertNotIn('Max', panel.message.text())

    def test_effort_selector_controls_both_libraries_without_changing_the_chat(self):
        w = self.win
        auto = w.auto_probe
        auto.home.mkdir(parents=True, exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        auto.configure(False, False)
        self.load_turn()
        self.click_region('model-watch')
        panel = w._watch_dialog
        choice = panel.effort_choice
        self.assertEqual(choice.currentData(), 'medium')
        with patch('astra_panel.Detection') as dubias, patch('astra_panel.ModelBankRun') as bank:
            QTest.keyClick(choice, Qt.Key_Up)
            self.assertEqual(auto.effort_mode, 'low')
            w.set_language('en')
            self.assertEqual(choice.currentText(), 'Low')
            self.assertEqual(choice.itemText(0), 'Follow chat')
            w.set_language('zh')
            self.assertIn('低', choice.currentText())
            dubias.assert_not_called()
            bank.assert_not_called()
            self.assertFalse(auto.enabled)
            QTest.mouseClick(panel.probe_tab, Qt.LeftButton)
            self.assertIn('Low', panel.run_btn.text())
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            self.assertEqual(dubias.call_args.kwargs['effort'], 'low')
            self.assertEqual(panel.pending_probe.source.effort, 'low')
            panel.cancel()
            QTest.mouseClick(panel.bank_choice, Qt.LeftButton)
            self.assertIn('Low', panel.bank_run.text())
            bank.return_value.phase = '取题'
            QTest.mouseClick(panel.bank_run, Qt.LeftButton)
            self.assertEqual(bank.call_args.kwargs['effort'], 'low')
            panel.cancel()
            QTest.mouseClick(panel.config_tab, Qt.LeftButton)
            QTest.keyClick(choice, Qt.Key_Home)
            self.assertEqual(auto.effort_mode, 'follow')
            QTest.mouseClick(panel.probe_tab, Qt.LeftButton)
            self.assertIn('High', panel.run_btn.text())
            self.assertEqual(w.model_watch[1]['probe_effort'], 'high')

    def test_custom_provider_follows_current_turn_and_explains_unsupported_model(self):
        import json
        from dubias_local import ProbeError
        path = self.win.meter.home.parent/'rollout.jsonl'
        events = [
            ('session_meta', dict(id='local', model_provider='custom')),
            ('event_msg', dict(type='task_started',turn_id='t')),
            ('turn_context', dict(model=TARGET, effort='high', turn_id='t')),
        ]
        path.write_text(''.join(json.dumps(dict(type=k, payload=v))+'\n' for k,v in events))
        self.win.accept_tail(SessionTelemetry(path, 'local').poll())
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        self.assertIn('custom', panel.identity.text())
        with patch('astra_panel.Detection') as run:
            task = run.return_value
            task.manual = task.used_compat = False
            task.cli_version = '0.179.0'
            task.start = 1
            task.effort = 'medium'
            task.proc.poll.return_value = 0
            task.read.side_effect = ProbeError('模型不可用', 'model_not_found')
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            run.assert_called_once_with(effort='medium',home=self.win.meter.home,provider='custom', target=TARGET)
            panel.poll_probe()
            self.assertIn('模型不可用',panel.result_title.text())
            self.assertIn('model_not_found',panel.result_msg.text())
            row = panel.probe_records.topLevelItem(0)
            self.assertIn('线路 custom',row.toolTip(4))
            self.assertNotEqual(row.text(7),'可重试')

    def test_target_editor_tracks_turns_and_manual_review_uses_original_model(self):
        import time
        win = self.win
        auto = win.auto_probe
        auto.home.mkdir(parents=True,exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        auto.configure(False, False)
        t = SessionTelemetry(auto.home/'unused', 'local')
        t.consume(dict(type='event_msg',payload=dict(type='task_started', turn_id='t')))
        t.consume(dict(type='turn_context',payload=dict(model='Vendor/Alpha', effort='high',turn_id='t')))
        win.accept_tail(t)
        self.click_region('model-probe')
        panel = win._watch_dialog
        self.assertIn('Vendor/Alpha', panel.identity.text())
        QTest.mouseClick(panel.config_tab,Qt.LeftButton)
        self.assertIn('额外消耗',panel.request_hint.toolTip())
        self.assertTrue(panel.review_toggle.isChecked())
        QTest.mouseClick(panel.review_toggle,Qt.LeftButton)
        self.assertFalse(auto.review_enabled)
        QTest.mouseClick(panel.review_toggle,Qt.LeftButton)
        panel.model_input.setText('vendor/Beta-2')
        QTest.mouseClick(panel.model_apply,Qt.LeftButton)
        self.assertEqual(auto.override,'vendor/Beta-2')
        with patch('astra_panel.Detection') as run, patch('auto_probe.ModelBankRun') as bank:
            QTest.mouseClick(panel.probe_tab,Qt.LeftButton)
            self.assertIn('vendor/Beta-2',panel.identity.text())
            task = run.return_value
            task.start,task.effort = time.monotonic(),'medium'
            task.manual=task.used_compat=False
            task.proc.poll.return_value=0
            task.read.return_value=dict(used=3,counts=[300]*3,bank=84,ranked=[('other',.98),('test',.02)])
            QTest.mouseClick(panel.run_btn,Qt.LeftButton)
            self.assertEqual(run.call_args.kwargs['target'],'vendor/Beta-2')
            panel.poll_probe()
            self.assertIsNone(win._latest_probe())
            QTest.mouseClick(panel.config_tab,Qt.LeftButton)
            QTest.mouseClick(panel.model_follow,Qt.LeftButton)
            panel.effort_choice.setCurrentIndex(panel.effort_choice.findData('low'))
            self.assertFalse(auto.override)
            self.assertIn('Vendor/Alpha',panel.model_status.text())
            bank.return_value.phase='取题'
            auto.tick()
            self.assertEqual(bank.call_args.kwargs['target'],'vendor/Beta-2')
            self.assertEqual(bank.call_args.kwargs['effort'],'medium')
            QTest.mouseClick(panel.review_toggle,Qt.LeftButton)
            self.assertIsNone(auto.running)
            bank.return_value.close.assert_called_once()
            t.consume(dict(type='turn_context',payload=dict(model='later',effort='high',turn_id='t')))
            win.accept_tail(t)
            panel.refresh()
            self.assertIn('later',panel.model_status.text())

    def test_manual_preflight_failure_visible_and_saved_without_request(self):
        import json
        self.load_turn(provider='custom')
        auto = self.win.auto_probe
        auto.home.mkdir(exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        config = auto.home/'config.toml'
        config.write_text('model_provider="custom"\n[model_providers.custom]\nbase_url=""\n')
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        with patch('astra_panel.visible_watch', return_value=dict(turn='t', probe_effort='medium', provider='custom', probe_model=TARGET)), \
                patch('dubias_local.native_codex', return_value='codex.exe'), patch('dubias_local.KillJob'), \
                patch('dubias_local.subprocess.Popen') as spawn:
            panel.refresh()
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            spawn.assert_not_called()
            self.assertIsNone(panel.pending_probe)
            self.assertEqual(len(auto.history), 1)
            record = auto.history[0]
            self.assertEqual((record.manual, record.attempts, record.status), (True, 0, '线路待核对'))
            self.assertIn('base_url 为空', record.detail)
            self.assertIn('0 次', record.detail)
            self.assertEqual(json.loads(auto.history_path.read_text(encoding='utf-8'))['records'][0]['attempts'], 0)
            self.assertEqual(panel.probe_records.topLevelItemCount(), 1)
            self.assertTrue(panel.route_hint.isVisible())
            self.assertIn('base_url 为空', panel.route_hint.text())
            self.assertTrue(panel.run_btn.isEnabled())
            config.write_text('model_provider="custom"\n[model_providers.custom]\nrequires_openai_auth=true\n')
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            self.assertEqual(spawn.call_count, 1)
            self.assertTrue(panel.route_hint.isHidden())
            panel.cancel()

    def test_manual_probe_adapts_to_link_denial_with_one_click(self):
        from PySide6.QtWidgets import QCheckBox
        win = self.win
        auto = win.auto_probe
        auto.home.mkdir(exist_ok=True)
        (auto.home/'auth.json').touch()
        (auto.home/'AGENTS.md').write_text('fixture')
        auto.reset_login()
        tail = SessionTelemetry(Path('unused'), 'local')
        tail.consume(dict(type='event_msg', payload=dict(type='task_started', turn_id='t')))
        tail.consume(dict(type='turn_context', payload=dict(model=TARGET, effort='high', turn_id='t')))
        win.accept_tail(tail)
        self.click_region('model-probe')
        panel = win._watch_dialog
        with patch('dubias_local.native_codex', return_value='codex.exe'), patch('dubias_local.KillJob'), \
                patch.object(Path, 'symlink_to', side_effect=PermissionError()), \
                patch('dubias_local.subprocess.Popen') as spawn:
            panel.refresh()
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            self.assertEqual(spawn.call_count, 1)
            self.assertTrue(panel.task.used_compat)
            self.assertFalse(panel.findChildren(QCheckBox))
            panel.cancel()
            self.assertIn('AGENTS.md', auto.history[0].detail)
            QTest.mouseClick(panel.config_tab, Qt.LeftButton)
            self.assertFalse(panel.findChildren(QCheckBox))
            self.assertEqual(spawn.call_count, 1)

    def test_dubias_link_and_bank_manual_samples_do_not_send_probes(self):
        import time
        from astra_panel import DUBIAS_URL
        self.click_region('model-probe')
        p = self.win._watch_dialog
        with patch('astra_panel.QDesktopServices.openUrl',return_value=True) as visit, \
                patch('astra_panel.QApplication.clipboard') as clipboard, patch('astra_panel.Detection') as start:
            QTest.qWait(40)
            self.assertTrue(p.dubias_open.isVisible())
            self.assertLess(p.dubias_open.mapTo(p.digital, p.dubias_open.rect().topRight()).x(),
                            p.digital.width())
            QTest.mouseClick(p.dubias_open, Qt.LeftButton)
            self.assertEqual(visit.call_args.args[0].toString(), DUBIAS_URL)
            QTest.mouseClick(p.bank_choice, Qt.LeftButton)
            self.assertFalse(p.bank_questions.isVisible())
            self.assertFalse(p.bank_confirm.isVisible())
            self.assertTrue(p.bank_paste.isVisible())
            digits = [' '.join([str(i)]*300) for i in (1,2,3)]
            for edit,value in zip(p.bank_inputs,digits):
                edit.setPlainText(value)
            self.assertTrue(p.bank_score.isEnabled())
            self.assertFalse(p.bank_copy.isEnabled())
            QTest.mouseClick(p.bank_copies[1],Qt.LeftButton)
            clipboard.return_value.setText.assert_called_once_with(digits[1])
            start.assert_not_called()
            task = start.return_value
            task.start = time.monotonic()
            task.manual = True
            task.proc.poll.return_value = 0
            task.read.return_value = dict(used=3,ranked=[(TARGET,.94),('other',.06)])
            QTest.mouseClick(p.bank_score, Qt.LeftButton)
            start.assert_called_once_with([dict(text=x,expected_count=300) for x in digits], target='')
            task.target = ''
            p.poll_probe()
            self.assertIn('94.0%',p.bank_summary.text())
            self.assertFalse(self.win.auto_probe.history)
            QTest.mouseClick(p.bank_clear, Qt.LeftButton)
            self.assertFalse(p.bank_score.isEnabled())
            self.assertFalse(any(e.toPlainText() for e in p.bank_inputs))
            self.assertFalse(any(e.toPlainText() for e in p.inputs))

    def test_comparison_uses_requested_model_not_top_score_and_clears_on_edit(self):
        import time
        from auto_probe import Probe, Turn, REVIEW
        from dubias_local import target_stats
        win = self.win
        wanted = 'gpt-6.2-sol'
        row = Probe(Turn('local','t',1,False,'high'), REVIEW, target=wanted, attempts=1,
                    finished_at=time.time(), review_of=time.time()-40, initial_signal='mismatch')
        local = target_stats(wanted, [('a',76.57),('b',23.1),('c',.2),('d',.1),(wanted,.0268)],89)
        web = target_stats(wanted, [('a',52.4),('b',46.7),('c',.8),(wanted,.1),('d',0)],83)
        row.ranked(dict(used=3,ranked=[('a',.7657),('b',.231)],target_stats=local))
        row.bank_score = dict(model='a',percent=52.4,uncertain=False,target_stats=web)
        win.auto_probe.history.append(row)
        self.click_region('model-probe')
        p=win._watch_dialog
        p.select_record(p.probe_records.topLevelItem(0),0)
        self.assertTrue(p.bank_compare.isVisible())
        def scores():
            return [[label.text() for label in fields[1:]] for fields in p.bank_compare.values]
        expected = [['#5 / 89','0.0268%','a','76.57%'],['#4 / 83','0.1%','a','52.4%']]
        self.assertEqual(scores(),expected)
        win.set_language('en')
        self.assertEqual(scores(),expected)
        row.bank_score['target_stats'] = target_stats(wanted, [('x',100)]*5,83)
        p.show_bank_record(row)
        self.assertEqual(scores()[1][:2],['Outside top 5','—'])
        p.clear_bank_inputs()
        self.assertTrue(p.bank_compare.isHidden())
        p.choose_library(False)
        p.show_samples(row,follow=False)
        self.assertEqual(p.dubias_compare.values[0][2].text(),'0.0268%')
        p.inputs[0].setPlainText('1 2 3')
        self.assertTrue(p.dubias_compare.isHidden())

    def test_original_row_tracks_only_its_own_review_without_mixing_scores(self):
        from auto_probe import Probe, Turn, REVIEW
        self.load_turn('sol')
        source = Turn('local','t',1,False,'high','openai','sol')
        original = Probe(source,'更新抽检',target='sol',finished_at=123,attempts=1)
        original.ranked(dict(used=3,ranked=[('sol',.54),('other',.46)]))
        auto = self.win.auto_probe
        auto.history.append(original)
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        review = Probe(source,REVIEW,target='sol',review_of=122)
        auto.queue.append(review)
        panel.show_samples(original,follow=False)
        row = panel.dubias_compare.values[1]
        self.assertEqual(row[1].text(),'此批未测')
        review.review_of = 123
        panel.refresh_comparison()
        self.assertEqual(row[1].text(),'排队中')
        auto.running = auto.queue.popleft()
        review.status = '正在并发抽测 3 组'
        panel.refresh_comparison()
        self.assertEqual(row[1].text(),'复核中')
        auto.running = None
        review.finished_at, review.status, review.used = 178, '复核失败', 2
        auto.history.appendleft(review)
        panel.refresh_comparison()
        self.assertEqual(row[1].text(),'复核失败')
        self.assertEqual(row[2].text(),'—')
        self.assertIn('2/3',row[3].text())
        self.assertEqual(row[4].text(),'—')
        self.assertEqual(panel.dubias_compare.values[0][4].text(),'54.00%')

    def test_review_keeps_library_scores_separate_and_raw_numbers_recoverable(self):
        from auto_probe import Probe, Turn, REVIEW
        from dubias_local import target_stats
        import time
        self.load_turn('sol')
        t = Turn('local','t',1,False,'low','openai','sol')
        p = Probe(t, REVIEW, target='sol', attempts=1, initial_signal='uncertain', review_of=time.time()-60)
        digits = ' '.join(str(i) for i in range(1,295))
        slots = [dict(text=digits, expected_count=295, raw='356 '+digits if i==0 else '', issue='') for i in range(3)]
        p.ranked(dict(used=3, ranked=[('sol',.99),('astra',.01)],samples=slots,
                      target_stats=target_stats('sol',[('sol',99),('astra',1)],89)))
        p.bank_score = dict(model='astra',percent=98.6,uncertain=False,
                            target_stats=target_stats('sol',[('astra',98.6),('sol',1.4)],83))
        p.bank_reply = dict(set='1-2-3',answers=[digits]*3)
        self.win.auto_probe.record(p)
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        state = self.win.build_status_payload()['fingerprint']
        self.assertEqual(state['signal'],'uncertain')
        self.assertIsNone(state['confidence'])
        self.assertEqual(state['dubias']['model'],'sol')
        self.assertEqual(state['modelbank']['model'],'astra')
        item = panel.probe_records.topLevelItem(0)
        self.assertEqual((item.text(4),item.text(6),item.text(7)),('astra','98.6%','双库冲突'))
        panel.select_record(item,0)
        self.app.processEvents()
        table = panel.bank_history
        self.assertGreaterEqual(table.viewport().height(),table.sizeHintForRow(0))
        self.assertIn('双库冲突',panel.bank_status.text())
        self.assertIn('双库冲突',panel.bank_summary.text())
        self.assertIn('Dubias · sol',panel.bank_summary.text())
        self.assertIn('Low',panel.bank_origin.text())
        self.assertTrue(panel.bank_raw.isVisible())
        self.assertEqual(panel.bank_inputs[0].toPlainText(),digits)
        QTest.mouseClick(panel.bank_raw,Qt.LeftButton)
        self.assertEqual(panel.bank_inputs[0].toPlainText(),'356 '+digits)
        self.assertEqual(panel.bank_payload()['answers'][0],digits)
        QTest.mouseClick(panel.bank_raw,Qt.LeftButton)
        self.assertEqual(panel.bank_inputs[0].toPlainText(),digits)
        self.win.set_language('en')
        self.assertIn('Libraries disagree',panel.bank_summary.text())
        self.load_turn('astra')
        self.assertIsNone(self.win._latest_probe())
        self.win.loading = True
        self.win.load_target = self.win.confirmed_thread = 'local'
        self.assertEqual(self.win.build_status_payload()['fingerprint']['signal'],'idle')

    def test_old_history_replays_only_locally_without_changing_it(self):
        import time
        self.load_turn('sol')
        from auto_probe import Probe, Turn
        win=self.win
        slots=[dict(text='1 2 3 '*100,expected_count=300,issue='',raw='') for _ in range(3)]
        p=Probe(Turn('local','t',1,False,'high'), '手动三次', target='sol', attempts=1,
                winner='astra',status='astra',confidence=.79,used=3,finished_at=time.time(),samples=slots)
        win.auto_probe.history.append(p)
        with patch('astra_panel.Detection') as detect, patch('astra_panel.ModelBankRun') as bank:
            task = detect.return_value
            task.start=time.monotonic()
            task.proc.poll.return_value=None
            self.click_region('model-probe')
            panel=win._watch_dialog
            panel.refresh()
            task.proc.poll.return_value=0
            task.read.return_value=dict(ranked=[('astra',.81)],target_stats=dict(rank=5,total=89,
                                        shown=89,percent=.021,shared=False))
            panel.refresh()
            panel.refresh()
            detect.assert_called_once_with([dict(text=s['text'],expected_count=300) for s in slots],target='sol')
            bank.assert_not_called()
            self.assertEqual(panel.dubias_compare.values[0][1].text(),'#5 / 89')
            self.assertEqual(panel.dubias_compare.values[1][2].text(),'—')
            self.assertEqual(p.confidence,.79)
            self.assertIsNone(p.target_stats)
            self.assertEqual(len(win.auto_probe.history),1)

    def test_modelbank_one_click_uses_one_batch_and_restores_both_results(self):
        import time
        from auto_probe import AutoProbe
        w=self.win
        auto=w.auto_probe
        auto.home.mkdir(exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        self.click_region('model-probe')
        p=w._watch_dialog
        with patch('astra_panel.visible_watch',return_value=dict(turn='t',probe_effort='high', probe_model=TARGET)), \
                patch('astra_panel.ModelBankRun') as launch, patch('astra_panel.Detection') as manual, \
                patch('astra_panel.QDesktopServices.openUrl') as visit, patch('astra_panel.QApplication.clipboard') as cb:
            QTest.mouseClick(p.bank_choice,Qt.LeftButton)
            self.assertTrue(p.bank_run.isEnabled() and p.bank_run.isVisible())
            launch.assert_not_called()
            task = launch.return_value
            task.manual = task.used_compat = task.native_url = False
            task.effort = 'medium'
            task.start = time.monotonic()
            task.started = True
            task.phase = '正在并发抽测 3 组'
            task.step.side_effect = [False,True]
            task.bank_reply = dict(set='123abcd-12345678-abcdef12', answers=['1 7 34 '*100]*3)
            task.bank_score = dict(model='example.web',percent=84.2,uncertain=False)
            task.read.return_value = dict(used=3,counts=[300]*3,bank=84,ranked=[(TARGET,.95),('other',.05)])
            QTest.mouseClick(p.bank_run,Qt.LeftButton)
            p.poll_probe()
            self.assertFalse(p.bank_run.isEnabled())
            self.assertIn('并发',p.bank_status.text())
            p.poll_probe()
            launch.assert_called_once_with(home=auto.home,provider='',effort='medium', target=TARGET)
            manual.assert_not_called()
            cb.assert_not_called()
            visit.assert_not_called()
            self.assertIn('example.web',p.bank_status.text())
            self.assertIn(TARGET,p.bank_summary.text())
            self.assertTrue(p.bank_run.isEnabled())
            self.assertFalse(p.bank_copy.isVisible())
            self.assertEqual(p.bank_history.topLevelItem(0).text(3),'84.2%')
            self.assertEqual(p.bank_history.topLevelItem(0).text(5),'95.0%')
            self.assertEqual(auto.history[0].winner,TARGET)
            restored=AutoProbe(auto.home,auto.path.parent)
            self.addCleanup(restored.close)
            self.assertEqual(restored.history[0].bank_score, task.bank_score)

    def test_modelbank_tab_requires_review_and_copies_only_the_matching_numeric_reply(self):
        import json
        import time
        from auto_probe import AutoProbe
        from dubias_local import MODEL_BANK_URL
        w = self.win
        auto = w.auto_probe
        auto.home.mkdir(exist_ok=True)
        (auto.home/'auth.json').touch()
        auto.reset_login()
        self.click_region('model-probe')
        panel = w._watch_dialog
        ident = 'a1b2c3d4-1234abcd-12345678'
        prompts = [f'Generate {n} integers between 1 and 355. Keep each choice independent and write only numbers separated with spaces.' for n in (310,320,330)]
        text = json.dumps(dict(set=ident,answers=['']*3))+json.dumps(dict(prompts=prompts))
        reply = dict(set=ident,answers=[' '.join([str(i)]*(300+10*i)) for i in (1,2,3)])
        with patch('astra_panel.visible_watch',return_value=dict(turn='t',probe_effort='high', probe_model=TARGET)), \
                patch('astra_panel.Detection') as start,patch('astra_panel.QDesktopServices.openUrl',return_value=True) as open_url, \
                patch('astra_panel.QApplication.clipboard') as clipboard:
            QTest.mouseClick(panel.bank_choice,Qt.LeftButton)
            QTest.mouseClick(panel.bank_open,Qt.LeftButton)
            self.assertEqual(open_url.call_args.args[0].toString(),MODEL_BANK_URL)
            clipboard.return_value.text.return_value = text
            QTest.mouseClick(panel.bank_paste,Qt.LeftButton)
            self.assertFalse(panel.bank_run.isEnabled())
            self.assertTrue(panel.bank_questions.isVisible())
            QTest.mouseClick(panel.bank_confirm,Qt.LeftButton)
            self.assertFalse(panel.bank_questions.isVisible())
            self.assertTrue(panel.bank_run.isEnabled())
            for edit, answer in zip(panel.bank_inputs,reply['answers']):
                edit.setPlainText(answer)
                self.assertFalse(panel.bank_run.isEnabled())
            self.assertTrue(panel.bank_copy.isVisible())
            QTest.mouseClick(panel.bank_copy, Qt.LeftButton)
            self.assertEqual(json.loads(clipboard.return_value.setText.call_args.args[0]),reply)
            clipboard.return_value.setText.reset_mock()
            QTest.mouseClick(panel.bank_clear, Qt.LeftButton)
            self.assertFalse(panel.bank_copy.isEnabled())
            self.assertTrue(panel.bank_run.isEnabled())
            panel.load_bank_task('malformed')
            self.assertFalse(panel.bank_run.isEnabled())
            panel.load_bank_task(text)
            self.assertFalse(panel.bank_confirm.isChecked())
            start.assert_not_called()
            task = start.return_value
            task.manual = task.used_compat = False
            task.start=time.monotonic()
            task.effort='medium'
            task.proc.poll.return_value=0
            task.bank_reply=reply
            task.read.return_value=dict(used=3,counts=[310,320,330],bank=84,ranked=[(TARGET,.85),('other',.15)])
            QTest.mouseClick(panel.bank_confirm,Qt.LeftButton)
            QTest.mouseClick(panel.bank_run,Qt.LeftButton)
            start.assert_called_once_with(effort='medium',home=auto.home,provider='',bank_task=text, target=TARGET)
            self.assertFalse(panel.bank_run.isEnabled())
            panel.poll_probe()
            clipboard.return_value.setText.assert_not_called()
            QTest.mouseClick(panel.bank_copy,Qt.LeftButton)
            self.assertEqual(json.loads(clipboard.return_value.setText.call_args.args[0]),reply)
            self.assertEqual(auto.history[0].reason,'ModelBank 原题')
            self.assertEqual([e.toPlainText() for e in panel.bank_inputs],reply['answers'])
            self.assertTrue(all(e.isReadOnly() for e in panel.bank_inputs))
            self.assertEqual(panel.bank_history.topLevelItemCount(),1)
            QTest.mouseClick(panel.bank_change,Qt.LeftButton)
            self.assertFalse(panel.bank_copy.isEnabled())
            self.assertFalse(panel.bank_text)
            item = panel.bank_history.topLevelItem(0)
            QTest.mouseClick(panel.bank_history.viewport(),Qt.LeftButton,
                             pos=panel.bank_history.visualItemRect(item).center())
            self.assertEqual(panel.bank_payload(),reply)
            self.assertTrue(panel.bank_copy.isVisible())
            stored = auto.history_path.read_text(encoding='utf8')
            self.assertNotIn('Generate',stored)
            self.assertNotIn('bank_reply',json.loads(stored)['records'][0])
            restarted=AutoProbe(auto.home,auto.path.parent)
            self.addCleanup(restarted.close)
            self.assertEqual(restarted.history[0].bank_reply,reply)

    def test_manual_batch_cannot_overlap_running_auto_batch(self):
        from auto_probe import Probe, Turn
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        auto = self.win.auto_probe
        auto.running = Probe(Turn('other','turn',1,True,'high'), '新对话', '抽测中', attempts=1)
        with patch('astra_panel.visible_watch', return_value=dict(probe_effort='high', turn='t', probe_model=TARGET)), \
                patch('astra_panel.Detection') as run:
            panel.refresh_effort()
            self.assertFalse(panel.run_btn.isEnabled())
            self.assertIn('自动抽检中', panel.run_btn.text())
            panel.run_probe(False)
            run.assert_not_called()
            self.assertTrue(panel.score_btn.isEnabled())
            auto.cancel()
            panel.refresh_effort()
            self.assertTrue(panel.run_btn.isEnabled())
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            run.assert_called_once_with(effort='medium', home=self.win.meter.home, provider='', target=TARGET)
            panel.cancel()

    def test_first_launch_auto_tab_and_disable(self):
        from auto_probe import AutoProbe
        win = self.win
        win.meter.home.mkdir(parents=True, exist_ok=True)
        (win.meter.home/'auth.json').touch()
        win.auto_probe.close()
        win.auto_probe = AutoProbe(win.meter.home, win.meter.data)
        self.click_region('model-watch')
        panel = win._watch_dialog
        QTest.mouseClick(panel.config_tab, Qt.LeftButton)
        self.assertEqual([b.isChecked() for b in panel.toggles], [True, True, True])
        self.assertEqual(panel.rate.value(), 20)
        self.assertIn('并发请求 3 次', panel.request_hint.toolTip())
        QTest.mouseClick(panel.all_off, Qt.LeftButton)
        restored = AutoProbe(win.meter.home, win.meter.data)
        self.addCleanup(restored.close)
        self.assertEqual(restored.mode, '关闭')

    def test_first_login_after_opening_hud_enables_all_defaults(self):
        win = self.win
        win.meter.home.mkdir(parents=True, exist_ok=True)
        self.assertEqual(win.auto_probe.mode, '关闭')
        self.assertFalse(win.auto_probe.path.exists())
        (win.meter.home/'auth.json').touch()
        with patch('auto_probe.Detection') as detect:
            win.auto_probe.reset_login()
            self.click_region('model-watch')
            panel = win._watch_dialog
            QTest.mouseClick(panel.config_tab, Qt.LeftButton)
            self.assertEqual([b.isChecked() for b in panel.toggles], [True, True, True])
            self.assertEqual(panel.rate.value(), 20)
            self.assertIn('并发请求 3 次', panel.request_hint.toolTip())
            self.assertIn('仅被拒的组换语言补测一次', panel.request_hint.toolTip())
            detect.assert_not_called()

    def test_auto_tab_after_login_change_is_independent_of_manual_probe(self):
        win = self.win
        win.meter.home.mkdir(parents=True, exist_ok=True)
        auth = win.meter.home/'auth.json'
        auth.touch()
        win.auto_probe.reset_login()
        self.assertEqual(win.auto_probe.mode, '每日首轮 + 新对话 + 20%')
        auth.write_text('different login')
        win.auto_probe.reset_login()
        self.click_region('model-watch')
        panel = win._watch_dialog
        with patch('auto_probe.Detection') as auto, patch('astra_panel.Detection') as manual:
            QTest.mouseClick(panel.config_tab, Qt.LeftButton)
            self.assertIs(panel.stack.currentWidget(), panel.config_scroll)
            self.assertEqual(win.auto_probe.mode, '关闭')
            daily, new, random = panel.toggles
            QTest.mouseClick(daily, Qt.LeftButton)
            self.assertEqual(win.auto_probe.mode, '每日首轮')
            self.assertTrue(panel.all_off.isEnabled())
            QTest.mouseClick(daily, Qt.LeftButton)
            for toggle, mode in zip((new, random), ('新对话', '新对话 + 20%')):
                QTest.mouseClick(toggle, Qt.LeftButton)
                self.assertEqual(win.auto_probe.mode, mode)
            QTest.mouseClick(new, Qt.LeftButton)
            self.assertEqual(win.auto_probe.mode, '随机 20%')
            panel.rate.selectAll()
            QTest.keyClicks(panel.rate, '37')
            QTest.keyClick(panel.rate, Qt.Key_Return)
            self.assertEqual(win.auto_probe.mode, '随机 37%')
            self.assertIn('并发请求 3 次', panel.request_hint.toolTip())
            QTest.mouseClick(panel.all_off, Qt.LeftButton)
            self.assertFalse(any(btn.isChecked() for btn in panel.toggles))
            self.assertFalse(win.auto_probe.enabled)
            auto.assert_not_called()
            manual.assert_not_called()

    def test_dubias_shows_same_history_and_keeps_manual_result_separate(self):
        from auto_probe import Probe, Turn
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        self.win.auto_probe.history.append(Probe(Turn('thread', 'id', 1, False, 'high'), '随机 37%', 'test-model'))
        panel.refresh()
        self.assertTrue(panel.probe_records.isVisible())
        self.assertEqual(panel.probe_records.topLevelItem(0).text(3), 'High')
        self.assertEqual(panel.probe_records.topLevelItem(0).text(4), 'test-model')
        QTest.mouseClick(panel.clear_btn, Qt.LeftButton)
        self.assertEqual(panel.probe_records.topLevelItemCount(), 1)
        QTest.mouseClick(panel.config_tab, Qt.LeftButton)
        self.assertIn('随机 37%', panel.auto_status.text())
        self.win.auto_probe.history.clear()
        QTest.mouseClick(panel.probe_tab, Qt.LeftButton)
        self.assertFalse(panel.probe_records.isVisible())

    def test_sample_view_follows_chat_preserves_edits_and_copies_by_slot(self):
        import time
        self.load_turn()
        from auto_probe import Probe, Turn
        win = self.win
        def record(ident):
            p = Probe(Turn('local', str(ident), time.time(), False, 'high'), '随机 20%', attempts=1)
            seq = ('7 8 ' * 49) + f'9 {ident}'
            slots = [dict(text=seq, expected_count=100, raw='358 ' + seq, issue=''),
                     dict(text='', expected_count=300, raw='', issue='服务端拒绝'),
                     dict(text=('3 2 ' * 50).strip(), expected_count=100, raw='', issue='')]
            p.ranked(dict(used=2, ranked=[(TARGET,None)], samples=slots))
            win.auto_probe.record(p)
            return p

        first = record(1)
        self.click_region('model-probe')
        panel = win._watch_dialog
        self.assertEqual([box.toPlainText() for box in panel.inputs], [s['text'] for s in first.samples])
        self.assertFalse(panel.copy_buttons[1].isEnabled())
        self.assertIn('拒绝', panel.inputs[1].placeholderText())
        with patch('astra_panel.QApplication.clipboard') as clip:
            QTest.mouseClick(panel.copy_buttons[2], Qt.LeftButton)
            clip.return_value.setText.assert_called_once_with(first.samples[2]['text'])
            QTest.mouseClick(panel.raw_btn, Qt.LeftButton)
            QTest.mouseClick(panel.copy_buttons[0], Qt.LeftButton)
            clip.return_value.setText.assert_called_with(first.samples[0]['raw'])
        next_probe = record(2)
        panel.refresh()
        self.assertEqual(panel.inputs[0].toPlainText(), next_probe.samples[0]['text'])
        QTest.mouseClick(panel.config_tab, Qt.LeftButton)
        QTest.mouseClick(panel.history_link, Qt.LeftButton)
        table = panel.probe_records
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualItemRect(table.topLevelItem(1)).center())
        self.assertIs(panel.stack.currentWidget(), panel.digital)
        self.assertIs(panel.sample_source, first)
        with patch('astra_panel.Detection') as run:
            task = run.return_value
            task.manual = True
            task.start = time.monotonic()
            task.proc.poll.return_value = 0
            task.read.return_value = dict(used=2, counts=[100,None,100], bank=84, ranked=[(TARGET,None)])
            QTest.mouseClick(panel.score_btn, Qt.LeftButton)
            run.assert_called_once_with([dict(text=s['text'], expected_count=s['expected_count'])
                                         for s in first.samples],target=TARGET)
            panel.poll_probe()
            self.assertIn('原批次', panel.result_title.text())
            self.assertEqual(len(win.auto_probe.history), 2)
        panel.inputs[0].setPlainText('9 ' * 100)
        record(3)
        panel.refresh()
        self.assertEqual(panel.inputs[0].toPlainText(), '9 ' * 100)
        QTest.mouseClick(panel.latest_btn, Qt.LeftButton)
        self.assertTrue(panel.inputs[0].toPlainText().endswith('9 3'))
        QTest.mouseClick(panel.clear_btn, Qt.LeftButton)
        panel.refresh()
        self.assertFalse(any(box.toPlainText() for box in panel.inputs))
        self.assertEqual(len(win.auto_probe.history), 3)
        QTest.mouseClick(panel.latest_btn, Qt.LeftButton)
        win.thread = 'other'
        panel.refresh()
        self.assertFalse(any(box.toPlainText() for box in panel.inputs))

    def test_install_probe_once_after_login_and_effort_then_normal_restart(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtGui import QPainter
        from auto_probe import Turn
        import time
        win = self.win
        marker = str(win.meter.home.parent/'install.ini')
        settings = QSettings(marker, QSettings.IniFormat)
        settings.setValue('PendingProbe', 'install')
        win.arm_install_probe(settings)
        watch = dict(turn='current', probe_effort='high', provider='custom', probe_model=TARGET)
        win._check_install_probe(watch, False)
        self.assertEqual(win.install_reason, '安装抽检')
        win.meter.home.mkdir(parents=True, exist_ok=True)
        (win.meter.home/'auth.json').touch()
        auto = win.auto_probe
        auto.reset_login()
        self.load_turn(provider='custom')
        win._check_install_probe({}, False)
        win._check_install_probe(watch, True)
        self.assertTrue(settings.contains('PendingProbe'))
        self.assertFalse(auto.queue)
        drawn = []
        class Capture:
            def drawText(self, *args):
                drawn.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)
        with patch('auto_probe.Detection') as detect, patch('auto_probe.ModelBankRun') as review, record_painters(Capture):
            review.return_value.phase = '正在从 ModelBank 获取三道原题'
            task = detect.return_value
            task.proc.poll.return_value = 0
            task.used_compat = False
            task.read.return_value = dict(used=3, ranked=[(TARGET, .995), ('other', .005)])
            win._check_install_probe(watch, False)
            self.assertFalse(QSettings(marker, QSettings.IniFormat).contains('PendingProbe'))
            auto.consider([Turn('local','current',time.time()+1,True,'high')])
            auto.tick()
            win.draw()
            win.grab()
            self.assertIn('安装抽检中', drawn)
            auto.tick()
            win.grab()
            self.assertIn('一致 · 相当可信', drawn)
            self.assertEqual(auto.latest('local').reason, '安装抽检')
            win.arm_install_probe(QSettings(marker, QSettings.IniFormat))
            win._check_install_probe(watch, False)
            auto.tick()
            detect.assert_called_once_with(home=auto.home, effort='medium', provider='custom', target=TARGET)
            # 同版本重装产生新标记，即使当前对话未改变也应再测。
            settings.setValue('PendingProbe', 'update')
            win.arm_install_probe(settings)
            auto.seen.clear()  # 安装器重启后的新进程
            task.read.return_value = dict(used=3, ranked=[('other', .79), (TARGET, .21)])
            win._check_install_probe(watch, False)
            auto.tick()
            auto.tick()
            win.grab()
            self.assertIn('疑似不一致', drawn)
            self.assertEqual(detect.call_count, 2)
            self.click_region('model-probe')
            row = win._watch_dialog.probe_records.topLevelItem(0)
            self.assertEqual((row.text(2), row.text(7)), ('更新抽检', '疑似不一致'))

    def test_disabled_probes_discard_install_event(self):
        from PySide6.QtCore import QSettings
        win = self.win
        win.meter.home.mkdir(parents=True, exist_ok=True)
        (win.meter.home/'auth.json').touch()
        win.auto_probe.reset_login()
        settings = QSettings(str(win.meter.home.parent/'install.ini'), QSettings.IniFormat)
        for before in (True, False):
            win.auto_probe.configure(not before, not before)
            settings.setValue('PendingProbe', 'update')
            win.arm_install_probe(settings)
            if not before:
                self.click_region('model-watch')
                panel = win._watch_dialog
                QTest.mouseClick(panel.config_tab, Qt.LeftButton)
                QTest.mouseClick(panel.all_off, Qt.LeftButton)
            self.assertFalse(settings.contains('PendingProbe'))
            win.auto_probe.configure(True, True)
            win._check_install_probe(dict(turn='t', probe_effort='high', probe_model=TARGET), False)
            self.assertFalse(win.auto_probe.queue)

    def test_capture_failure_retry_and_recovery_do_not_replace_update_status(self):
        from update_panel import Settings
        w = self.win
        dialog = w.settings_dialog = Settings(w)
        w.on_capture_lost(dict(state='script_blocked', backend='powershell', exit_code=1, at=123))
        dialog.present()
        dialog.finish(None, '')
        self.assertIn('已是最新', dialog.status.text())
        self.assertIn('PowerShell', dialog.capture_title.text())
        self.assertIn('退出码 1', dialog.capture_help.text())
        self.assertIn('浮窗', dialog.capture_help.text())
        self.assertTrue(dialog.retry.isVisible())
        QTest.mouseClick(dialog.retry, Qt.LeftButton)
        self.assertTrue(w.capture_wake.is_set())
        self.assertFalse(w.visible)
        for count, minimized, note in [(0,0,'等待 Codex'), (1,1,'最小化')]:
            w.accept_frames(dict(frames=[], targets=count, minimized=minimized))
            dialog.refresh_capture()
            self.assertIn(note, dialog.capture_title.text())
            self.assertFalse(dialog.retry.isVisible())
        w.follow = False
        frame = dict(is_codex=True, hwnd=123, pid=123, x=0, y=0, width=1280, height=960,
                     title='private', text='private', document_title='private')
        w.accept_frames(dict(frames=[frame], targets=1, foreground_hwnd=123))
        dialog.refresh_capture()
        self.assertTrue(w.visible)
        self.assertIn('已连接', dialog.capture_title.text())
        self.assertNotIn('private', str((w.capture_info, w.capture_diagnostic)))
        self.assertEqual(w.capture_diagnostic['last_failure']['state'], 'script_blocked')
        w.accept_frames(dict(frames=[], targets=1, failures=['private error text']))
        dialog.refresh_capture()
        self.assertFalse(w.visible)
        self.assertEqual(w.capture_diagnostic['state'], 'uia')
        self.assertNotIn('private', str(w.capture_diagnostic))
        self.assertTrue(dialog.retry.isVisible())
        self.assertFalse(w.auto_probe.running)
        self.assertFalse(w.auto_probe.guard.enabled)

    def test_background_settings_keep_update_state_and_build_controls_once(self):
        from update_panel import Settings
        w = self.win
        w.resident = True
        with patch('update_panel.QTimer.singleShot') as start:
            dialog = w.settings_dialog = Settings(w, defer_controls=True)
        self.assertTrue(dialog.timer.isActive())
        self.assertEqual(dialog.timer.interval(),30000)
        self.assertEqual(start.call_args.args[0],1800)
        with patch('updates.check', return_value=dict(version=NEXT_PATCH)) as check:
            dialog.check_if_due()
            for _ in range(100):
                if not dialog.working:
                    break
                QTest.qWait(10)
            self.assertFalse(dialog.working)
            check.assert_called_once()
        self.assertIn(NEXT_PATCH,dialog.status.text())
        self.assertFalse(dialog.isVisible())
        w.set_language('en')
        w.set_skin('industrial')
        dialog.sync_proxy()
        self.assertFalse(hasattr(dialog,'theme'))
        w.show_settings()
        self.app.processEvents()
        self.assertTrue(dialog.install.isVisible())
        self.assertIn(NEXT_PATCH,dialog.status.text())
        self.assertEqual(dialog.theme.currentData(),'industrial')
        self.assertEqual(dialog.language_box.currentData(),'en')
        widget = dialog.theme
        dialog.hide()
        w.show_settings()
        self.assertIs(dialog.theme,widget)

    def test_background_settings_materialize_before_beta_confirmation(self):
        from update_panel import Settings
        w = self.win
        dialog = w.settings_dialog = Settings(w, defer_controls=True)
        with patch('update_panel.QDialog.exec',return_value=0):
            dialog.confirm_beta()
        self.assertTrue(dialog.styleSheet())
        self.assertEqual(dialog.theme.currentData(),w.skin)
        self.assertFalse(dialog.isVisible())
        self.assertFalse(w.beta_updates)

    def test_deferred_settings_match_eager_geometry_and_status_after_background_check(self):
        from update_panel import Settings
        w = self.win
        w.resident = True
        for value, error in [(None,''), (dict(version=NEXT_PATCH,size=9000000),''), (None,'检查失败')]:
            snapshots = []
            for defer in (False,True):
                with patch('update_panel.QTimer.singleShot'):
                    dialog = Settings(w, defer_controls=defer)
                try:
                    dialog.timer.stop()
                    dialog.finish(value,error)
                    dialog.present()
                    self.app.processEvents()
                    snapshots.append((dialog.size(),dialog.status.text(),dialog.status.geometry(),
                                      dialog.install.isVisible(),dialog.theme.geometry(),
                                      dialog.language_box.geometry(),dialog.about.geometry()))
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.sendPostedEvents(None,QEvent.DeferredDelete)
            self.assertEqual(snapshots[0],snapshots[1])

    def test_resident_update_checks_survive_sleep_and_offline_without_popups(self):
        from update_panel import Settings, CHECK_SECONDS, RETRY_SECONDS
        win = self.win
        win.resident = True
        item = dict(version=NEXT_PATCH)
        self.assertEqual(CHECK_SECONDS, 10*60)
        self.assertEqual(RETRY_SECONDS, 2*60)
        with patch('update_panel.QTimer.singleShot') as once, \
                patch('updates.check', side_effect=[None, OSError('offline'), item, item,
                                                  OSError('offline'), dict(version=NEXT_MINOR), None]) as check:
            dialog = win.settings_dialog = Settings(win)
            self.assertTrue(dialog.timer.isActive())
            self.assertLessEqual(dialog.timer.interval(), 30000)
            self.assertLessEqual(once.call_args.args[0], 2000)
            def advance(now, calls):
                with patch('update_panel.time.time', return_value=now):
                    dialog.check_if_due()
                    dialog.check_if_due()
                    for _ in range(100):
                        if not dialog.working:
                            break
                        QTest.qWait(10)
                    self.assertFalse(dialog.working)
                    self.assertEqual(check.call_count, calls)
            advance(10000, 1)
            advance(10000+CHECK_SECONDS-1, 1)
            advance(10000+CHECK_SECONDS, 2)
            self.assertIsNone(win.update_available)
            self.assertFalse(dialog.isVisible())
            advance(10000+CHECK_SECONDS+RETRY_SECONDS, 3)
            self.assertEqual(win.update_available, item)
            self.assertFalse(dialog.isVisible())
            advance(20000, 4)  # 休眠后首次检查
            self.assertFalse(dialog.isVisible())
            advance(20000+CHECK_SECONDS, 5)
            self.assertEqual(win.update_available, item)
            self.assertIn('上次已验证的更新',dialog.status.text())
            advance(20000+CHECK_SECONDS+RETRY_SECONDS, 6)
            self.assertEqual(win.update_available['version'], NEXT_MINOR)
            self.assertFalse(dialog.isVisible())
            advance(30000, 7)
            self.assertIsNone(win.update_available)

    def test_probe_proxy_dialog_validates_and_persists_without_starting_probes(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton
        from auto_probe import AutoProbe
        from update_panel import Settings
        w = self.win
        w.meter.home.mkdir(exist_ok=True, parents=True)
        (w.meter.home/'auth.json').touch()
        auto = w.auto_probe
        auto.reset_login()
        dialog = w.settings_dialog = Settings(w)
        dialog.present()
        self.assertEqual(dialog.proxy.text(), '跟随 Codex 设置')
        before = auto.path.read_bytes()
        checked = []

        def edit():
            prompt = self.app.activeModalWidget()
            mode = prompt.findChild(QComboBox)
            value = prompt.findChild(QLineEdit)
            save = next(b for b in prompt.findChildren(QPushButton) if b.text()=='保存设置')
            mode.setCurrentIndex(mode.findData('custom'))
            value.setText('http://user:secret@localhost:7897')
            QTest.mouseClick(save, Qt.LeftButton)
            checked.append(prompt.isVisible() and auto.path.read_bytes() == before)
            value.setText('http://127.0.0.1:7897')
            QTest.mouseClick(save, Qt.LeftButton)

        with patch('auto_probe.Detection') as run:
            QTimer.singleShot(10, edit)
            QTest.mouseClick(dialog.proxy, Qt.LeftButton)
            self.assertEqual(checked, [True])
            self.assertEqual(dialog.proxy.text(), '自定义 HTTP 代理')
            w.set_language('en')
            self.assertEqual(dialog.proxy.text(), 'Custom HTTP proxy')
            restored = AutoProbe(auto.home, auto.path.parent)
            self.addCleanup(restored.close)
            self.assertEqual(restored.proxy, 'http://127.0.0.1:7897')
            run.assert_not_called()

    def test_beta_consent_persistence_and_late_results(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        from skins import read_preferences
        from update_panel import Settings
        w=self.win
        dialog=w.settings_dialog=Settings(w)
        dialog.present()
        self.assertFalse(w.beta_updates)
        self.assertEqual(dialog.beta.text(),'参加内测')
        def decide(text):
            def click():
                prompt=self.app.activeModalWidget()
                button=next((b for b in prompt.findChildren(QPushButton) if b.text()==text),None)
                if button:
                    QTest.mouseClick(button,Qt.LeftButton)
                else:
                    prompt.reject()
            QTimer.singleShot(25,click)
            QTest.mouseClick(dialog.beta,Qt.LeftButton)
        with patch('update_panel.Thread') as thread:
            decide('取消')
            self.assertFalse(w.beta_updates)
            thread.assert_not_called()
            decide('确认加入')
            self.assertTrue(w.beta_updates)
            self.assertEqual(dialog.beta.text(),'已加入内测')
            w.set_skin('forest')
            self.assertTrue(read_preferences(w.preferences_path)['beta_updates'])
            old_check=thread.call_args.kwargs['target']
            w.set_language('en')
            self.assertEqual(dialog.beta.text(),'Enrolled in beta')
            decide('Leave beta')
            self.assertFalse(w.beta_updates)
            self.assertFalse(read_preferences(w.preferences_path).get('beta_updates'))
            with patch('updates.check',return_value=dict(version=NEXT_MINOR+'-beta.1',channel='Beta')) as fetch:
                old_check()
                fetch.assert_called_once_with(beta=True,cache_dir=w.meter.data)
            self.assertIsNone(w.update_available)
            self.assertTrue(dialog.checking)
            with patch('updates.check',return_value=None) as fetch:
                thread.call_args.kwargs['target']()
                fetch.assert_called_once_with(beta=False,cache_dir=w.meter.data)
            self.assertFalse(dialog.working)
            self.assertEqual(dialog.status.text(),'Up to date')
            with patch('skins.write_json_atomic', side_effect=OSError('denied')):
                decide('Join beta')
                self.assertFalse(w.beta_updates)
                self.assertIn('Could not save',dialog.status.text())

    def test_exit_during_background_check_discards_late_result(self):
        from update_panel import Settings
        w = self.win
        dialog = w.settings_dialog = Settings(w)
        results = []
        dialog.result.connect(lambda item, error: results.append(item))
        with patch('update_panel.Thread') as thread, patch('updates.check',return_value=dict(version=NEXT_PATCH)):
            dialog.check()
            work = thread.call_args.kwargs['target']
            with patch.object(w, 'closed', True):
                work()
                dialog.finish(dict(version=NEXT_PATCH), '')
                self.assertFalse(results)
                self.assertIsNone(w.update_available)

    def test_hidden_update_survives_restore_and_mode_changes(self):
        from update_panel import Settings
        w = self.win
        w.settings_dialog = Settings(w)
        w._ui_hide()
        w.settings_dialog.finish(dict(version=NEXT_PATCH), '')
        self.assertFalse(w.isVisible())
        w.host = dict(hwnd=1, x=0, y=0, width=1100, height=850, work=[0,0,1100,850],
                      composer_slot=(200,740,640,768))
        w.show_overlay()
        for mode in ('expanded', 'auto', 'floating'):
            w.set_view_mode(mode)
            w._morph_anim.setCurrentTime(w._morph_anim.duration())
            self.app.processEvents()
            self.assertEqual([k for _,k,_ in w._hit_regions].count('update-notice'), 1, mode)
        self.assertFalse(w.settings_dialog.isVisible())

    def test_all_views_show_clickable_signed_update_without_installing(self):
        from io import BytesIO
        from update_panel import Settings
        from composer import ComposerStrip
        w = self.win
        w.settings_dialog = Settings(w)
        w.resident = True
        w.set_hover_opens_panel(True)
        # 对齐下面的模拟宿主句柄，避免真实桌面切窗隐藏待点击的统计条。
        manifest = SignedChannel(self).manifest()
        with patch.object(w.desktop_colors, 'foreground', return_value=1), \
                patch('updates.download') as download, patch('updates.urlopen', side_effect=lambda *a, **kw: BytesIO(manifest)) as check:
            cases = [('expanded', 0), ('floating', 0), ('auto', 440), ('auto', 155)]
            for mode, gap in cases:
                with self.subTest(mode=mode, gap=gap):
                    w.host = dict(hwnd=1, x=0,y=0,width=1100,height=850,work=[0,0,1100,850],
                                  composer_slot=(200,740,200+gap,768) if gap else None)
                    w.set_view_mode(mode)
                    w._sync_size_immediate()
                    w._morph_anim.setCurrentTime(w._morph_anim.duration())
                    self.app.processEvents()
                    self.assertNotIn('update-notice', [k for _,k,_ in w._hit_regions])
                    # 由后台定时检查触发，禁止用手工 draw/grab 掩盖漏刷。
                    w.settings_dialog.next_check = 0
                    w.settings_dialog.check_if_due()
                    for _ in range(100):
                        QTest.qWait(10)
                        if any(k == 'update-notice' for _, k, _ in w._hit_regions):
                            break
                    self.assertFalse(w.settings_dialog.isVisible())
                    rect = next(r for r,k,_ in w._hit_regions if k=='update-notice')
                    self.assertEqual(w._hit_test(rect.center())[0], 'update-notice')
                    self.assertLessEqual(rect.right(), w.logical_width)
                    if gap:
                        self.assertEqual(w.composer_strip.logical_width, ComposerStrip.wide if gap==440 else ComposerStrip.narrow)
                    w._update_pointer_target(rect.center())
                    w._commit_hover_expand()
                    self.assertFalse(w.panel_open)
                    QTest.mouseClick(w, Qt.LeftButton, pos=(rect.center()*w.render_scale).toPoint())
                    self.app.processEvents()
                    self.assertTrue(w.settings_dialog.install.isVisible())
                    self.assertIn(NEXT_PATCH, w.settings_dialog.status.text())
                    self.assertFalse(w.panel_open)
                    w.settings_dialog.hide()
                    w.settings_dialog.finish(None, '')
                    QTest.qWait(30)
                    self.assertNotIn('update-notice', [k for _,k,_ in w._hit_regions])
            download.assert_not_called()
            self.assertEqual(check.call_count, len(cases))

    def test_version_opens_settings_and_checks_again_after_minimize(self):
        with patch('updates.check', return_value=None) as check:
            for index in range(3):
                self.click_region('version')
                dialog = self.win.settings_dialog
                QTest.qWait(60)
                self.assertTrue(dialog.isVisible())
                self.assertFalse(dialog.isMinimized())
                self.assertTrue(dialog.screen().availableGeometry().contains(dialog.frameGeometry().center()))
                self.assertEqual(dialog.theme.currentData(), self.win.skin)
                self.assertFalse(dialog.timer.isActive())
                self.assertEqual(check.call_count, index+1)
                self.assertIn('已是最新', dialog.status.text())
                if index == 0:
                    dialog.showMinimized()
                elif index == 1:
                    dialog.hide()
                    dialog.move(-20000, -20000)

    def test_probe_origin_is_the_triggering_chat_including_cross_checks_and_renames(self):
        import time
        from auto_probe import Probe, Turn, REVIEW
        win = self.win
        win.sessions = [dict(id='thread-aaaaaaaa', name='对话-7(已过长)'),
                        dict(id='thread-bbbbbbbb', name='对话-7(已过长)')]
        now = time.time()
        for i, ident in enumerate(('thread-aaaaaaaa', 'thread-bbbbbbbb', 'lost-cccccccc')):
            probe = Probe(Turn(ident, 'turn', now-60, True, 'high'), REVIEW if i == 0 else '随机 20%',
                          target='gpt-6.2-sol', attempts=1, finished_at=now-i, review_of=now-40)
            probe.ranked(dict(used=3,ranked=[('gpt-6.2-astra',.79),('gpt-6.3-astra',.21)]))
            if i == 0:
                probe.bank_score = dict(model='gpt-6.2-astra',percent=92.8,uncertain=False)
            win.auto_probe.history.append(probe)
        self.click_region('model-probe')
        p = win._watch_dialog
        table = p.probe_records
        row = table.topLevelItem(0)
        self.assertIn('对话-7(已过长)',row.text(1))
        self.assertIn('aaaaaaaa',row.text(1))
        self.assertIn('bbbbbbbb',table.topLevelItem(1).text(1))
        self.assertEqual(table.topLevelItem(2).text(1),'#cccccccc')
        self.assertEqual(row.text(8),'gpt-6.2-sol')
        self.assertEqual(row.text(4),'gpt-6.2-astra')
        self.assertLess(table.header().visualIndex(8), table.header().visualIndex(4))
        p.select_record(p.probe_records.topLevelItem(1),0)
        self.assertIn('bbbbbbbb',p.sample_origin.text())
        p.select_record(p.probe_records.topLevelItem(0),0)
        self.assertIn('aaaaaaaa',p.bank_origin.text())
        self.assertIn('aaaaaaaa',p.bank_history.topLevelItem(0).text(6))
        self.assertEqual(p.bank_history.topLevelItem(0).text(7),'gpt-6.2-sol')
        win.sessions[0]['name'] = '对话 7 · 额度守护'
        win.set_language('en')
        p.refresh()
        self.assertIn('对话 7 · 额度守护',p.bank_origin.text())
        self.assertIn('Source chat',p.bank_origin.text())
        self.assertEqual(p.bank_history.topLevelItem(0).text(6),'对话 7 · 额度守护')
        p.clear_bank_inputs()
        self.assertTrue(p.bank_origin.isHidden())
        self.assertIsNone(p.task)

    def test_manual_probe_belongs_to_starting_conversation_in_history(self):
        import time
        t = SessionTelemetry(Path('unused'), 'local')
        t.consume(dict(type='event_msg', payload=dict(type='task_started', turn_id='t')))
        t.consume(dict(type='turn_context', payload=dict(model=TARGET, effort='high', turn_id='t')))
        self.win.accept_tail(t)
        self.click_region('model-probe')
        panel = self.win._watch_dialog
        self.assertEqual(self.win._probe_signal(), 'idle')
        with patch('astra_panel.Detection') as run:
            task = run.return_value
            task.manual = False
            task.start = time.monotonic()
            task.effort = 'medium'
            task.proc.poll.return_value = 0
            task.read.return_value = dict(used=3, counts=[300]*3, bank=84, ranked=[(TARGET,.85), ("other", .14)],
                                          replacement_note='拒绝后换题 · 第2组 de→fr 成功')
            QTest.mouseClick(panel.run_btn, Qt.LeftButton)
            self.win.thread = 'other'
            panel.poll_probe()
            self.assertEqual(self.win._probe_signal(), 'idle')
            self.win.thread = 'local'
            self.assertEqual(self.win._probe_signal(), 'match')
            self.assertIn('85.0%', panel.probe_records.topLevelItem(0).toolTip(4))
            self.assertIn('第2组 de→fr 成功', panel.result_msg.text())
            self.assertIn('第2组 de→fr 成功', panel.probe_records.topLevelItem(0).toolTip(4))
            panel.refresh()
            table = panel.probe_records
            self.assertEqual(table.topLevelItemCount(), 1)
            row = table.topLevelItem(0)
            self.assertEqual(row.text(2), '手动三次')
            self.assertEqual([row.text(i) for i in (5,6,7)], ['3/3','85.0%','一致 · 较为可信'])
            self.assertTrue(table.topLevelItem(0).font(0).bold())
            task.manual = True
            task.target = TARGET
            panel.inputs[0].setPlainText('1 2 3 ' * 50)
            QTest.mouseClick(panel.score_btn, Qt.LeftButton)
            panel.poll_probe()
            self.assertEqual(len(self.win.auto_probe.history), 1)
            self.assertEqual(run.call_count, 2)

    def test_legacy_results_are_history_only_in_hud_and_both_tabs(self):
        import time
        self.load_turn()
        from auto_probe import Probe, Turn, probe_time
        from PySide6.QtGui import QPainter
        win = self.win
        turn = Turn('local', 'old', time.time()-300, False, 'high')
        old = Probe(turn, '随机 20%', TARGET, attempts=1, finished_at=time.time()-60,
                    winner=TARGET, used=1, legacy=True)
        win.auto_probe.history.append(old)
        win.draw()
        drawn = []
        class Capture:
            def drawText(self, *args):
                drawn.extend(x for x in args if isinstance(x, str))
                return super().drawText(*args)
        with record_painters(Capture):
            win.grab()
        self.assertIn('暂无结果', drawn)
        self.assertNotIn('指纹存疑', drawn)
        self.assertNotIn('最近抽检 ' + probe_time(old.finished_at), drawn)
        state = win.build_status_payload()['fingerprint']
        self.assertEqual((state['signal'], state['last_at'], state['used']), ('idle', None, None))
        self.click_region('model-probe')
        panel = win._watch_dialog
        for tab in (panel.config_tab, panel.probe_tab):
            QTest.mouseClick(tab, Qt.LeftButton)
            table = panel.probe_records
            self.assertEqual(table.isVisible(), tab is panel.probe_tab)
            row = table.topLevelItem(0)
            self.assertEqual(row.text(5), '旧版 1 组')
            self.assertFalse(row.font(0).bold())
            self.assertNotIn('首行对应浮窗', panel.auto_status.toolTip())
        fresh = Probe(turn, '手动三次', attempts=1, manual=True, finished_at=time.time()-90)
        fresh.ranked(dict(used=3, ranked=[(TARGET,.94), ('other',.06)]))
        win.auto_probe.history.append(fresh)
        panel.refresh()
        self.assertEqual(win._probe_signal(), 'match')
        self.assertEqual(panel.probe_records.topLevelItem(0).text(5), '3/3')
        self.assertEqual(panel.probe_records.topLevelItem(1).text(5), '旧版 1 组')

    def test_missing_log_preserves_only_confirmed_history_and_never_enables_sampling(self):
        import time
        from auto_probe import Probe, Turn
        w = self.win
        p = Probe(Turn('local','t',1,True,'low'), '安装抽检', attempts=1, finished_at=time.time())
        p.ranked(dict(used=3, ranked=[(TARGET,.998),('other',.002)]))
        w.auto_probe.history.append(p)
        self.click_region('model-probe')
        panel = w._watch_dialog
        w.load_target = w.confirmed_thread = 'local'
        w.loading = True
        w.error = '日志读取失败 · FileNotFoundError'
        panel.refresh()
        self.assertIsNone(w._latest_probe())
        self.assertEqual(w._probe_signal(), 'idle')
        self.assertIsNone(w.build_status_payload()['fingerprint']['last_at'])
        self.assertEqual(panel.probe_records.topLevelItem(0).text(4), p.winner)
        self.assertFalse(panel.probe_records.topLevelItem(0).font(0).bold())
        self.assertIn('历史抽检', panel.probe_status.text())
        self.assertIn('本地日志', panel.route_hint.text())
        self.assertFalse(panel.run_btn.isEnabled())
        w.confirmed_thread = None
        panel.refresh()
        self.assertIsNone(w._latest_probe())
        self.assertIsNone(panel.sample_source)
        self.assertIn('待确认对话', panel.probe_status.text())
        self.assertEqual(panel.probe_records.topLevelItemCount(), 1)
        w.thread = w.load_target = w.confirmed_thread = 'another'
        panel.refresh()
        self.assertIsNone(w._latest_probe())
        self.assertIn('本对话暂无抽检', panel.probe_status.text())
        self.assertFalse(panel.probe_records.topLevelItem(0).font(0).bold())

    def test_timeout_is_only_pinned_for_its_own_turn(self):
        from auto_probe import Probe, Turn
        w = self.win
        self.load_turn()
        failed = Probe(Turn(w.thread, 'current', 1, False, 'high'), '随机 20%', '超时',
                       attempts=1, finished_at=2)
        w.auto_probe.history.append(failed)
        self.assertIs(w._latest_probe(), failed)
        failed.source.turn = 'previous'
        self.assertIsNone(w._latest_probe())
        self.click_region('model-probe')
        item = w._watch_dialog.probe_records.topLevelItem(0)
        self.assertEqual(item.text(4), '超时')
        self.assertFalse(item.font(0).bold())

    def test_history_and_summary_pin_hud_completion_across_threads_and_pending_jobs(self):
        import time
        from auto_probe import Probe, Turn, probe_time
        from PySide6.QtGui import QPainter
        win = self.win
        auto = win.auto_probe
        now = time.time()

        def completed(thread, at, manual):
            return Probe(Turn(thread, 'turn', at-120, False, 'high'), '手动三次' if manual else '随机 20%',
                         TARGET, attempts=1, finished_at=at, winner=TARGET, manual=manual)

        manual = completed('local', now-90, True)
        earlier = completed('local', now-180, False)
        other = completed('other', now-30, False)
        stopped = completed('local', now-20, False)
        stopped.status = '已停止'
        auto.history.extend([stopped, other, earlier, manual])
        auto.queue.append(Probe(Turn('local', 'queued', now-5, False, 'high'), '新对话'))
        self.click_region('model-probe')
        panel = win._watch_dialog
        for thread, expected in (('local', manual), ('other', other)):
            win.thread = thread
            self.load_turn()
            win.draw()
            drawn = []
            class Capture:
                def drawText(self, *args):
                    drawn.extend(x for x in args if isinstance(x, str))
                    return super().drawText(*args)
            with record_painters(Capture):
                win.grab()
            stamp = probe_time(expected.finished_at)
            self.assertIn('最近抽检 ' + stamp, drawn)
            for tab in (panel.config_tab, panel.probe_tab):
                QTest.mouseClick(tab, Qt.LeftButton)
                table = panel.probe_records
                self.assertIn(stamp, panel.auto_status.text())
                self.assertEqual(table.topLevelItemCount(), 5)
                self.assertEqual(table.topLevelItem(0).text(0), stamp)
                self.assertEqual(table.topLevelItem(0).text(2), expected.reason)
                self.assertEqual(table.topLevelItem(1).text(0), '—')
                self.assertTrue(table.topLevelItem(0).font(0).bold())
        win.thread = 'no-probes'
        panel.refresh()
        self.assertIsNone(win._latest_probe())
        self.assertFalse(panel.probe_records.topLevelItem(0).font(0).bold())
        self.assertIn('本对话暂无抽检', panel.auto_status.toolTip())
