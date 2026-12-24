import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skins import DEFAULT_SKIN, SKINS, hud_theme, motion_cells, read_preferences, write_preferences
from widget import Widget


class SkinTests(unittest.TestCase):
    def test_preferences_survive_restart_and_ignore_untrusted_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            write_preferences(p, 'forest', True, False, pin=True, view_mode='compact', hover_opens_panel=True)
            self.assertEqual(
                read_preferences(p),
                dict(skin='forest', minimal=True, compact=False, pin=True, position=None, scale=1.0, view_mode='compact', hover_opens_panel=True),
            )
            p.write_text(json.dumps(dict(skin='execute', minimal='false', compact=1, view_mode='bogus', token='ignored')))
            self.assertEqual(
                read_preferences(p),
                dict(skin=DEFAULT_SKIN, minimal=False, compact=False, pin=False, position=None, scale=1.0, view_mode='expanded', hover_opens_panel=False),
            )

    def test_display_preferences_survive_partial_updates_and_ignore_bad_input(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)/'ui-settings.json'
            write_preferences(p, 'forest', False, False)
            self.assertNotIn('display', read_preferences(p))
            options = dict(full=['trend','unknown'], mini=['speed','fingerprint','pace'],
                           card=['status'], limit=3, phrases=dict(normal='放开用', severe=' ', unknown='x'))
            write_preferences(p, 'forest', False, False, display=options)
            write_preferences(p, 'cream', False, False, scale=1.25)
            expected = dict(full=['trend'], mini=[], card=['status'], limit=3, phrases=dict(normal='放开用'))
            self.assertEqual(read_preferences(p)['display'], expected)

    def test_old_pin_unlocks_without_losing_layout_and_new_choice_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)/'ui-settings.json'
            p.write_text(json.dumps(dict(view_mode='auto',pin=True,scale=1.25,position=[610,125],
                                         display=dict(trend_color='invalid'))))
            old = read_preferences(p)
            self.assertFalse(old['pin'])
            self.assertTrue(old['panel_open'])
            self.assertEqual((old['position'],old['scale']), ([610,125],1.25))
            self.assertNotIn('trend_color',old['display'])
            write_preferences(p,'forest',True,False,pin=True,display=dict(trend_color='#ABCDEF'))
            saved = read_preferences(p)
            self.assertTrue(saved['pin'])
            self.assertEqual(saved['display']['trend_color'],'#abcdef')

    def test_first_launch_and_saved_choices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'ui-settings.json'
            prefs = read_preferences(path)
            self.assertEqual((prefs['view_mode'], prefs['skin']), ('expanded','system'))
            self.assertFalse(prefs['minimal'] or prefs['compact'] or prefs['pin'])
            for mode in ('auto','compact','expanded','floating'):
                write_preferences(path, 'transparent', mode in ('auto','floating'), mode=='compact', view_mode=mode)
                saved = read_preferences(path)
                self.assertEqual((saved['view_mode'], saved['skin']), (mode, 'transparent'))
            path.write_text('{"minimal":true}')
            self.assertEqual(read_preferences(path)['view_mode'], 'auto')

    def test_system_palettes_are_opaque_and_do_not_change_manual_themes(self):
        for dark, bg, fg in ((True,'#000000','#ffffff'),(False,'#ffffff','#000000')):
            with patch('skins.system_dark_mode', return_value=dark):
                theme = hud_theme('system')
                self.assertEqual((theme['bg'], theme['surface'], theme['fg']), (bg,bg,fg))
                self.assertTrue(theme['surface_alpha']==255 and not theme['acrylic'])
                self.assertEqual(hud_theme('obsidian')['bg'], '#141923')
                self.assertEqual(hud_theme('frosted')['bg'], '#f4f7fb')

    def test_all_modern_and_classic_skins_have_complete_tokens(self):
        for key in ('system', 'obsidian', 'frosted', 'transparent', 'cream', 'forest'):
            self.assertIn(key, SKINS)
            theme = hud_theme(key)
            for token in ('bg', 'surface', 'tile', 'border', 'fg', 'muted', 'faint', 'dim', 'accent', 'live', 'warn', 'danger'):
                self.assertIn(token, theme, (key, token))

    def test_scale_survives_restart_and_migrates_old_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            write_preferences(p, 'cream', False, False, True, [-700, 180], 1.37, view_mode='expanded')
            prefs = read_preferences(p)
            self.assertEqual(prefs['scale'], 1.37)
            self.assertEqual(prefs['position'], [-700, 180])
            self.assertEqual(prefs['view_mode'], 'expanded')
            p.write_text('{"skin":"forest","pin":false}')
            self.assertEqual(read_preferences(p)['scale'], 1.0)
            self.assertFalse(read_preferences(p)['pin'])
            self.assertEqual(read_preferences(p)['view_mode'], 'expanded')
            p.write_text('{"skin":"cream","minimal":false,"compact":true}')
            self.assertEqual(read_preferences(p)['view_mode'], 'compact')
            p.write_text('{"scale":true}')
            self.assertEqual(read_preferences(p)['scale'], 1.0)

    def test_lock_and_position_survive_restart_and_validate_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            write_preferences(p, 'cream', False, True, False, [-700, 180])
            prefs = read_preferences(p)
            self.assertFalse(prefs['pin'])
            self.assertEqual(prefs['position'], [-700, 180])
            p.write_text(json.dumps(dict(pin='false', position=[True, 1e99])))
            self.assertFalse(read_preferences(p)['pin'])
            self.assertIsNone(read_preferences(p)['position'])

    def test_broken_preferences_fall_back_without_preventing_startup(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            p.write_text('{broken')
            self.assertFalse(read_preferences(p)['minimal'])
            self.assertEqual(read_preferences(p)['view_mode'], 'expanded')

    def test_final_speed_stays_still_and_running_motion_does_not_change_rate(self):
        self.assertEqual(motion_cells(50, False, False, 0), motion_cells(50, False, False, 10))
        self.assertNotEqual(motion_cells(50, True, False, 0), motion_cells(50, True, False, 0.2))
        self.assertNotEqual(motion_cells(1, True, False, 1), motion_cells(100, True, False, 1))

    def test_loading_and_unknown_speed_never_require_a_fake_rate(self):
        for rate in (None, float('nan'), float('inf'), -1):
            cells = motion_cells(rate, True, False, 1)
            self.assertTrue(all(0 <= v <= 1 for v in cells))
        self.assertNotEqual(motion_cells(None, False, True, 0), motion_cells(None, False, True, 1))

    def test_modes_do_not_change_bound_chat_or_telemetry(self):
        w = Widget.__new__(Widget)
        w.minimal = False
        w.minimal_var = Mock()
        w.color_sample_at = 10
        w.thread = 'retained'
        w.tail = object()
        tail = w.tail
        w.rate = 31.8
        w.save_preferences = Mock()
        w.draw = Mock()
        w.set_minimal(True)
        self.assertTrue(w.minimal)
        w.set_minimal(False)
        self.assertFalse(w.minimal)
        self.assertEqual(w.thread, 'retained')
        self.assertIs(w.tail, tail)
        self.assertEqual(w.rate, 31.8)


if __name__ == '__main__':
    unittest.main()
