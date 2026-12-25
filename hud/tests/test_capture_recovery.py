"""Collector recovery without desktop reads or subprocess launches."""
import io
import os
import json
from pathlib import Path
import queue
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from widget import Widget


class CaptureRecoveryTests(unittest.TestCase):
    def test_background_title_only_frame_cannot_activate_or_change_route(self):
        w = self.widget()
        w.accept_frames = Widget.accept_frames.__get__(w)
        w._confirm_background_target = Mock()
        w._route_frame = Mock()
        w.desktop_colors = Mock()
        w.desktop_colors.is_uncovered.return_value = True
        w._ui_hide = Mock()
        frame = dict(is_codex=True, hwnd=99, pid=123, lightweight=True,
                     x=0, y=0, width=1200, height=900, document_title='Existing')
        data = dict(targets=1, frames=[frame], foreground_pid=4, foreground_hwnd=42)
        w.accept_frames(data)
        w._confirm_background_target.assert_called_once_with([frame], data)
        w._route_frame.assert_not_called()
        w._ui_hide.assert_called_once()

    def widget(self):
        w=Widget.__new__(Widget)
        w.composer_clicked=False
        w.q=queue.Queue();w.closed=False;w.capture=None
        w.capture_stop=Mock();w.capture_stop.is_set.return_value=False
        w.stalled_capture=None
        w.capture_wake=Mock()
        w.capture_wake.wait.return_value=False
        self.stop_after(w, 1)
        w.root=Mock();w.draw=Mock();w.accept_frames=Mock()
        w.drag_end=Mock()
        return w

    def stop_after(self, w, attempts):
        def wait(delay):
            if w.capture_wake.wait.call_count >= attempts:
                w.capture_stop.is_set.return_value = True
            return False
        w.capture_wake.wait.side_effect = wait

    def test_frozen_launch_uses_only_packaged_collector(self):
        from runtime import capture_command
        with patch.object(sys, 'platform', 'win32'), patch.object(sys, 'frozen', True, create=True):
            backend, command = capture_command()
        self.assertEqual(backend, 'bundled')
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertEqual(Path(command[0]).name, 'AstraCapture.exe')
        self.assertEqual(command[1:], [str(os.getpid())])

    def test_policy_denial_and_crash_are_distinct_and_do_not_retain_output(self):
        for text, state in [('Private prompt SecurityError: PSSecurityException\n'
                             'FullyQualifiedErrorId : UnauthorizedAccess\n', 'script_blocked'),
                            ('Private prompt UnauthorizedAccess\n', 'exited')]:
            w=self.widget()
            child=Mock(stdout=io.StringIO(text), returncode=1)
            child.poll.return_value=1
            with patch.object(sys, 'platform', 'win32'), patch('widget.subprocess.Popen',return_value=child) as launch:
                w.capture_loop()
            self.assertNotIn('-ExecutionPolicy', launch.call_args.args[0])
            kind, failure = w.q.get_nowait()
            self.assertEqual(kind, 'capture_lost')
            w.on_capture_lost(failure)
            self.assertEqual(w.capture_diagnostic['state'], state)
            self.assertEqual(w.capture_diagnostic['exit_code'], 1)
            self.assertNotIn('Private prompt', json.dumps(w.capture_diagnostic))
            self.assertFalse(w.visible)

    def test_denied_and_missing_components_do_not_fall_back_to_a_script(self):
        for error, state in [(PermissionError('private path'), 'blocked'),
                             (FileNotFoundError('private path'), 'missing')]:
            w = self.widget()
            with patch.object(sys, 'platform', 'win32'), patch.object(sys, 'frozen', True, create=True), \
                    patch('widget.subprocess.Popen',side_effect=error) as launch:
                w.capture_loop()
            launch.assert_called_once()
            _, failure = w.q.get_nowait()
            self.assertEqual((failure['backend'],failure['state']), ('bundled',state))
            self.assertNotIn('private path',json.dumps(failure))

    def test_launch_failures_retry_with_capped_interruptible_backoff(self):
        w=self.widget();self.stop_after(w, 6)
        with patch('widget.subprocess.Popen',side_effect=OSError('launch failed')) as launch:
            w.capture_loop()
        self.assertEqual(launch.call_count,6)
        self.assertEqual([c.args[0] for c in w.capture_wake.wait.call_args_list],[1,2,4,8,10,10])
        self.assertTrue(all(w.q.get_nowait()[0]=='capture_lost' for _ in range(6)))

    def test_exited_collector_restarts_then_closes_its_pipe(self):
        w=self.widget();self.stop_after(w, 2)
        frame={'frames':[],'targets':0}
        first=Mock(stdout=io.StringIO(''));first.poll.return_value=0
        second=Mock(stdout=io.StringIO(json.dumps(frame)+'\n'));second.poll.return_value=0
        with patch('widget.subprocess.Popen',side_effect=[first,second]) as launch:w.capture_loop()
        self.assertEqual(launch.call_count,2)
        self.assertTrue(first.stdout.closed);self.assertTrue(second.stdout.closed)
        self.assertIsNone(w.capture)
        self.assertEqual([w.q.get_nowait()[0] for _ in range(3)],['capture_lost','frames','capture_lost'])

    def test_pipe_failure_terminates_only_owned_process(self):
        w=self.widget()
        pipe=Mock();pipe.__iter__=Mock(side_effect=UnicodeError('decode'))
        child=Mock(stdout=pipe);child.poll.return_value=None
        with patch('widget.subprocess.Popen',return_value=child):w.capture_loop()
        child.terminate.assert_called_once();child.wait.assert_called_once_with(timeout=1)
        pipe.close.assert_called_once()

    def test_stuck_capture_is_recycled_but_live_or_exited_capture_is_untouched(self):
        w = self.widget()
        proc = w.capture = Mock()
        proc.poll.return_value = None
        w.capture_heartbeat = 10
        with patch('runtime.time.monotonic',return_value=24):
            w.recover_stalled_capture()
        proc.terminate.assert_not_called()
        with patch('runtime.time.monotonic',return_value=26):
            w.recover_stalled_capture()
            proc.poll.return_value = 0
            w.recover_stalled_capture()
        proc.terminate.assert_called_once()

    def test_stop_during_backoff_does_not_launch_again(self):
        w=self.widget()
        with patch('widget.subprocess.Popen',side_effect=OSError()) as launch:w.capture_loop()
        launch.assert_called_once()

    def test_capture_loss_hides_old_view_without_discarding_counts(self):
        w=self.widget();w.tail=object();tail=w.tail;w.total=345;w.rate=12
        w.loading=False;w.visible=True;w.app_active=True;w.confirmed_thread='old'
        w.on_capture_lost('reconnecting')
        self.assertTrue(w.loading);self.assertFalse(w.visible);self.assertFalse(w.app_active)
        self.assertIsNone(w.confirmed_thread);self.assertIs(w.tail,tail);self.assertEqual(w.total,345)
        w.root.withdraw.assert_called_once()

    def test_loss_discards_queued_old_frame_but_accepts_new_frame_after_loss(self):
        w=self.widget();w.on_capture_lost=Mock()
        w.q.put(('frames',{'old':True}));w.q.put(('capture_lost','lost'));w.pump()
        w.accept_frames.assert_not_called();w.on_capture_lost.assert_called_once_with('lost')
        w.q.put(('capture_lost','lost'));w.q.put(('frames',{'new':True}));w.pump()
        w.accept_frames.assert_called_once_with({'new':True})

    def test_manual_binding_recovers_display_after_fresh_foreground_frame(self):
        w=self.widget();w.accept_frames=Widget.accept_frames.__get__(w)
        w.host={'hwnd':99};w.follow=False;w.loading=True;w.tail=object();w.error=None
        w.position=Mock();w.visible=False;w.show_overlay=Mock()
        w.accept_frames({'frames':[{'is_codex':True,'hwnd':99,'pid':123}],
                         'foreground_hwnd':99,'foreground_pid':123})
        self.assertFalse(w.loading);self.assertTrue(w.app_active);w.show_overlay.assert_called_once()


if __name__=='__main__':unittest.main()
