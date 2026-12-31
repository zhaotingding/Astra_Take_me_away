import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skins import DEFAULT_SKIN, SKINS, hud_theme, motion_cells, read_preferences, write_preferences


class SkinTests(unittest.TestCase):
    def test_new_full_panel_and_explicit_selections_across_upgrades(self):
        from hud_model import DISPLAY_GROUPS, display_options
        defaults = display_options()
        self.assertEqual(set(DISPLAY_GROUPS['full']) - set(defaults['full']), {'fingerprint', 'speed'})
        self.assertEqual((defaults['mini'], defaults['card'], defaults['limit']), ([], [], 0))
        self.assertEqual(display_options({'rate_mode': 'total'})['full'], defaults['full'])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ui-settings.json'
            for beta in (False, True):
                for hidden in ([], ['cost'], ['fingerprint', 'quota', 'timing']):
                    with self.subTest(beta=beta, hidden=hidden):
                        path.write_text(json.dumps(dict(display=dict(full=hidden, limit=2), beta_updates=beta)))
                        write_preferences(path, 'cosmos', False, False, beta_updates=not beta)
                        saved = read_preferences(path)['display']
                        self.assertEqual(saved['full'], hidden)
                        self.assertEqual(saved['limit'], 2)

    def test_global_theme_preserves_explicit_off_and_legacy_ui_choices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'ui-settings.json'
            write_preferences(path,'forest',False,False,global_theme='off')
            write_preferences(path,'cosmos',False,False,scale=1.25)
            self.assertEqual(read_preferences(path)['global_theme'],'off')
            path.write_text(json.dumps(dict(ocean_default_applied=True,skin='industrial',global_theme='unknown')))
            self.assertEqual(read_preferences(path)['skin'],'industrial')
            self.assertNotIn('global_theme',read_preferences(path))

    def test_preferences_survive_restart_and_ignore_untrusted_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            write_preferences(p, 'forest', True, False, pin=True, view_mode='compact', hover_opens_panel=True)
            self.assertEqual(
                read_preferences(p),
                dict(skin='forest', minimal=False, compact=False, pin=True, position=None, scale=1.0, view_mode='expanded', hover_opens_panel=True),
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
            self.assertEqual((prefs['view_mode'], prefs['skin']), ('expanded','ocean'))
            self.assertFalse(prefs['minimal'] or prefs['compact'] or prefs['pin'])
            for mode in ('auto','expanded','floating'):
                write_preferences(path, 'transparent', mode in ('auto','floating'), False, view_mode=mode)
                saved = read_preferences(path)
                self.assertEqual((saved['view_mode'], saved['skin']), (mode, 'transparent'))
            path.write_text('{"minimal":true}')
            self.assertEqual(read_preferences(path)['view_mode'], 'auto')

    def test_removed_system_skin_never_changes_the_language_selection(self):
        self.assertNotIn('system', SKINS)
        self.assertEqual(hud_theme('system'),hud_theme('obsidian'))
        self.assertEqual(hud_theme('frosted')['bg'], '#f4f5f6')
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'settings.json'
            f.write_text('{"skin":"system","language":"en"}')
            self.assertEqual(read_preferences(f)['language'],'en')

    def test_retired_skins_migrate_without_losing_layout_or_custom_colors(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/'ui-settings.json'
            for old, expected in [('sumi','obsidian'), ('celadon','frosted'),
                                  ('system','obsidian'), ('transparent','transparent')]:
                data = dict(skin=old, ocean_default_applied=True, view_mode='floating', panel_open=False, scale=1.25,
                            position=[25,50], position_locked=True, language='en',
                            display=dict(trend_color='#9972ff'))
                file.write_text(json.dumps(data))
                saved = read_preferences(file)
                self.assertEqual(saved['skin'], expected)
                for k in ('view_mode','scale','position','panel_open','language'):
                    self.assertEqual(saved[k], data[k])
                self.assertTrue(saved['pin'])
                self.assertEqual(saved['display']['trend_color'], '#9972ff')

    def test_legacy_install_uses_ocean_once_then_follows_saved_choices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'ui-settings.json'
            for old in [*SKINS,'sumi','celadon','system','unknown',None]:
                with self.subTest(previous=old):
                    data = dict(view_mode='floating', panel_open=False, position_locked=True,
                                position=[-80,120], scale=1.25, language='en',
                                display=dict(full=['trend'], trend_color='#aa1256'))
                    if old is not None:
                        data['skin'] = old
                    path.write_text(json.dumps(data))
                    before = path.read_bytes()
                    prefs = read_preferences(path)
                    self.assertEqual(prefs['skin'],'ocean')
                    self.assertEqual(path.read_bytes(),before)
                    self.assertTrue(prefs['pin'])
                    for key in ('position','scale','language','view_mode','panel_open'):
                        self.assertEqual(prefs[key],data[key])
                    self.assertEqual(prefs['display']['full'],['trend'])
                    for choice in ('forest','transparent','obsidian','ocean','cosmos','cream'):
                        write_preferences(path,choice,True,False,view_mode='floating')
                        self.assertTrue(json.loads(path.read_text())['ocean_default_applied'])
                        self.assertEqual(read_preferences(path)['skin'],choice)
                        self.assertEqual(read_preferences(path)['language'],'en')
                        self.assertEqual(read_preferences(path)['display']['trend_color'],'#aa1256')

    def test_ocean_data_colors_tide_progress_and_digit_pitch(self):
        from skin_ocean import advance, tide_fractions, SEALIFE_GLYPHS
        from transparent import contrast
        from hud_model import quota_alert_level
        t = hud_theme('ocean')
        self.assertEqual(len({advance(str(n)) for n in range(10)}),1)
        self.assertEqual(len({SEALIFE_GLYPHS[str(n)] for n in range(10)}),10)
        for n in (5,7):
            for percent in (0, 12.5, 50, 93, 100):
                arcs = tide_fractions(percent,n)
                self.assertEqual(len(arcs),n)
                self.assertAlmostEqual(sum(arcs),percent*n/100)
            self.assertAlmostEqual(tide_fractions(100*(1-4/(24*7)),7)[0],5/6)
        for gap,level in ((31,'abundant'), (30,'surplus'), (10,'normal'), (-11,'critical'), (-31,'severe')):
            self.assertEqual(quota_alert_level(gap),level)
            self.assertGreaterEqual(contrast(t['quota_text'][level], t['bg']),4.5)
            self.assertGreaterEqual(contrast(t['quota_bar'][level], t['track']),3)

    def test_ocean_timer_runs_counterclockwise_and_tracks_the_remaining_arc(self):
        from skin_ocean import turtle_angle, tide_fractions
        for left,expected in ((100,0), (75,-90), (50,-180), (25,-270), (0,-360)):
            self.assertAlmostEqual(turtle_angle(left),expected)
        self.assertAlmostEqual(turtle_angle(100*(1-4/168)), -360/42)
        for count in (5,7):
            for left in range(101):
                filled = sum(tide_fractions(left,count))
                self.assertAlmostEqual((1+turtle_angle(left)/360)*count,filled)

    def test_steam_digit_transitions_and_dial_intervals(self):
        from skin_industrial import DrumRollState,ROLL_SECONDS,level_height,readout_slots,drum_boxes
        from PySide6.QtCore import QRectF
        state=DrumRollState()
        state.sync('42.2',1,True)
        self.assertFalse(state.slots)
        state.sync('42.3',2,True)
        self.assertEqual(set(state.slots),{-1})
        slot=state.slots[-1]
        self.assertEqual((slot.previous,slot.target,slot.direction),('2','3',1))
        state.sync('42.3',2.1,True)
        self.assertIs(slot,state.slots[-1])
        self.assertGreater(slot.progress(2.08),0)
        self.assertAlmostEqual(slot.progress(2+ROLL_SECONDS),1)
        for text,direction in [('49.9',1),('50.0',1),('48.5',-1),('100.0',1)]:
            state.sync(text,3,True)
            self.assertTrue(state.slots)
            self.assertTrue(all(s.direction==direction for s in state.slots.values()))
            if text=='50.0': self.assertEqual(set(state.slots),{-1,0,1})
        state.sync('24.5',4,False)
        self.assertFalse(state.slots)
        rect=QRectF(0,0,107,46)
        self.assertEqual(len({drum_boxes(rect,v)[1] for v in ('9.9','49.9','100.0')}),1)
        for text in ('6d20h','2h14m','12m 03s','98.6%','350ms','109轮'):
            self.assertEqual(''.join(ch for _,ch in readout_slots(text)),text.replace(' ',''))
        for ticks in (5,7):
            self.assertAlmostEqual(30-level_height(100*(1-1/(ticks*6))),30/(ticks*6))
        self.assertEqual([level_height(p) for p in (100,75,50,25,0,None)], [30,22.5,15,7.5,0,0])
        self.assertEqual(level_height(80, .5), 12)

    def test_steam_recorder_dulls_bright_pens_without_replacing_custom_hues(self):
        from PySide6.QtGui import QColor
        from skin_industrial import recorder_ink
        for color in ('#26bd76','#9972ff','#e87520'):
            source=QColor(color)
            ink=recorder_ink(color)
            self.assertAlmostEqual(ink.hslHue(),source.hslHue(),delta=1)
            self.assertLess(ink.hslSaturation(),source.hslSaturation())
            self.assertLess(ink.lightness(),source.lightness())
        self.assertEqual(recorder_ink('#303030').name(),'#303030')

    def test_steam_pen_chatter_is_stable_and_passes_through_samples(self):
        from skin_industrial import pen_trace
        readings=((0.,9.),(40.,2.),(80.,11.),(120.,11.))
        trace=pen_trace(readings)
        self.assertGreater(trace.elementCount(),120)
        self.assertEqual(trace,pen_trace(readings))
        coords=[(trace.elementAt(i).x,trace.elementAt(i).y) for i in range(trace.elementCount())]
        self.assertTrue(all(a[0]<b[0] for a,b in zip(coords,coords[1:])))
        for pt in readings:
            self.assertIn(pt,coords)
        self.assertTrue(any(y!=11 for x,y in coords if x>80))

    def test_cosmos_true_aspect_and_arc_length_progress(self):
        from PySide6.QtCore import QRectF,QLineF,QPointF
        from skin_cosmos import sky_points,lit_chain,BIG_DIPPER_7
        import math
        def length(pts):
            return sum(QLineF(a,b).length() for a,b in zip(pts,pts[1:]))
        for box in (QRectF(67,25,265,54),QRectF(0,0,88,72),QRectF(0,0,410,54)):
            for ticks,aspect in ((5,3.068),(7,3.219)):
                points=sky_points(box,ticks)
                self.assertEqual(len(points),ticks)
                xs,ys=[p.x() for p in points],[p.y() for p in points]
                if ticks==7:
                    # Undo the rotation and check every relative coordinate, including the bowl.
                    c,s=math.cos(math.radians(10)),math.sin(math.radians(10))
                    xs,ys=zip(*[(x*c+y*s,y*c-x*s) for x,y in zip(xs,ys)])
                    if box.width()==265:
                        old_length=42*length([QPointF(x*aspect,y) for x,y in BIG_DIPPER_7])
                        self.assertGreater(length(points),1.19*old_length)
                        self.assertGreater(points[0].x()-box.left(),58)
                    for (x,y),(sx,sy) in zip(zip(xs,ys),BIG_DIPPER_7):
                        self.assertAlmostEqual((x-min(xs))/(max(xs)-min(xs)),sx)
                        self.assertAlmostEqual((y-min(ys))/(max(ys)-min(ys)),sy)
                self.assertAlmostEqual((max(xs)-min(xs))/(max(ys)-min(ys)),aspect)
                self.assertTrue(all(box.contains(p) for p in points))
                for pct in (None,0,25,50,75,94,99.5,100):
                    path,n=lit_chain(points,pct)
                    target=length(points)*(pct or 0)/100
                    self.assertAlmostEqual(length(path),target)
                    self.assertEqual(n,sum(length(points[:i])<=target+1e-8 for i in range(1,ticks+1)) if pct else 0)
                if ticks==7:
                    self.assertGreater(xs[-2],xs[-1])
                    self.assertLess(lit_chain(points,99)[0][-1].y(),lit_chain(points,94)[0][-1].y())

    def test_meteors_vary_between_flights_but_not_between_frames(self):
        from random import Random
        from PySide6.QtCore import QRectF
        from skin_cosmos import new_meteor
        rng=Random(47)
        band=QRectF(75,25,250,36)
        flights=[new_meteor(rng,band,0) for _ in range(100)]
        for field in ('size','duration','opacity','trail'):
            self.assertGreater(len({getattr(f,field) for f in flights}),90)
        self.assertTrue(any(f.origin.x()<f.destination.x() for f in flights))
        self.assertTrue(any(f.origin.x()>f.destination.x() for f in flights))
        for f in flights:
            self.assertTrue(.67<=f.size<=1.32)
            self.assertTrue(68<=f.opacity<=120)
            self.assertTrue(.75<=f.duration<=1.45)
            self.assertEqual(f.point(0),f.origin)
            self.assertEqual(f.point(1),f.destination)
            self.assertTrue(all(band.contains(f.point(j/20)) for j in range(21)))

    def test_cosmos_spline_flat_extrema_and_monotone_segments(self):
        from PySide6.QtCore import QPointF
        from skin_cosmos import slopes,spline
        for values in ((0,0,0,0), (0,1,99,100), (90,89,5,5,4,110,0),(10,), (2,2,80,82,83)):
            points=[QPointF(i*10,y) for i,y in enumerate(values)]
            path,last=spline(points)
            m=slopes(points)
            self.assertEqual(last,m[-1])
            self.assertEqual(path.currentPosition(),points[-1])
            for i,point in enumerate(points):
                node = path.elementAt(i*3)
                self.assertEqual((node.x,node.y),(point.x(),point.y()))
            for i,(a,b) in enumerate(zip(values,values[1:])):
                if a==b:
                    self.assertEqual(m[i:i+2],[0,0])
                for j in range(101):
                    f=j/100
                    y=(1-f)**3*a+3*(1-f)**2*f*(a+m[i]*10/3)+3*(1-f)*f*f*(b-m[i+1]*10/3)+f**3*b
                    self.assertLessEqual(min(a,b)-1e-8,y)
                    self.assertLessEqual(y,max(a,b)+1e-8)

    def test_comet_arc_samples_follow_a_sharp_turn_at_uniform_distance(self):
        from math import hypot
        from PySide6.QtCore import QPointF as P
        from skin_cosmos import sample_tail_arc
        for points in ([],[P(3,4)]):
            self.assertEqual(sample_tail_arc(points,74),[])
        for points in ([P(0,0),P(20,5)], [P(0,9),P(38,1),P(76,32),P(114,4)]):
            samples=sample_tail_arc(points,74)
            self.assertEqual([s[0] for s in samples],[i/18 for i in range(19)])
            self.assertEqual(samples[0][1],points[-1])
            steps=[]
            for i,(_,pos,tangent,normal) in enumerate(samples):
                for v in (tangent,normal):
                    self.assertAlmostEqual(hypot(v.x(),v.y()),1)
                self.assertAlmostEqual(P.dotProduct(tangent,normal),0)
                if i:
                    delta=samples[i-1][1]-pos
                    self.assertGreater(delta.x(),0)
                    steps.append(hypot(delta.x(),delta.y()))
            self.assertLess(max(steps)/min(steps),1.1)

    def test_clock_figures_preserve_atlas_positions_and_magnitudes(self):
        from itertools import combinations
        from math import dist, hypot
        from sky_atlas import catalog
        from skin_cosmos import DIAL_STARS
        stars, lines = catalog()
        for name, indices in (
            ('Cep', (25393, 24570, 23920, 22971, 23165)),
            ('Psc', (25212, 25406, 25489, 25436, 25189, 25029, 25093)),
        ):
            shape = DIAL_STARS[len(indices)]
            self.assertEqual([p[2] for p in shape], [stars[i][3] for i in indices])
            self.assertEqual(shape[0][1], min(y for x,y,m in shape))
            self.assertLess(sum(shape[i-1][0]*y - shape[i-1][1]*x
                                for i,(x,y,m) in enumerate(shape)), 0)
            for i, star in enumerate(indices):
                self.assertIn(sorted((indices[i-1], star)), lines[name])

            # 以星群平均方向为切面法向，比较所有点对（含对角线），允许平移、旋转与统一缩放。
            vectors = [stars[i][:3] for i in indices]
            total = tuple(map(sum, zip(*vectors)))
            normal = tuple(x/hypot(*total) for x in total)
            projected = []
            for v in vectors:
                denom = 1 + sum(a*b for a,b in zip(normal,v))
                projected.append(tuple((a+b)/denom for a,b in zip(normal,v)))
            scale = dist(shape[0][:2],shape[1][:2])/dist(projected[0],projected[1])
            for i,j in combinations(range(len(shape)),2):
                self.assertAlmostEqual(dist(shape[i][:2],shape[j][:2]),
                                       scale*dist(projected[i],projected[j]), delta=.001)

    def test_cosmos_digit_pitch_time_and_band_contrast(self):
        from skin_cosmos import advance,CONSTELLATION_SEGMENTS
        from skin_scene import remaining_arcs
        from transparent import contrast
        t=hud_theme('cosmos')
        self.assertGreaterEqual(contrast(t['quota_ring'],t['track']),3)
        self.assertLess(contrast(t['quota_ring'],t['bg']),contrast(t['fg'],t['bg']))
        self.assertGreaterEqual(contrast(t['series1'],t['track']),3)
        self.assertLess(contrast(t['series1'],t['bg']),contrast(t['green'],t['bg']))
        self.assertTrue(set('0123456789~')<=set(CONSTELLATION_SEGMENTS))
        self.assertEqual({advance(i) for i in '0123456789'},{.62})
        self.assertEqual(advance('.'),.26)
        for n in (5,7):
            for pct in (0,25,50,94,100):
                self.assertAlmostEqual(sum(remaining_arcs(pct,n)),pct*n/100)
        self.assertAlmostEqual(1-remaining_arcs(100*(1-4/168),7)[0],1/6)
        for level,color in t['quota_text'].items():
            self.assertGreaterEqual(contrast(color,t['surface']),4.5)
            self.assertGreaterEqual(contrast(t['quota_bar'][level],t['track']),3)

    def test_ocean_depth_tracks_visible_modules_and_keeps_quota_legible(self):
        from hud_model import detail_layout
        from skin_ocean import COST_INSET, depth_stops
        from transparent import contrast
        theme = hud_theme('ocean')
        self.assertGreaterEqual(contrast(theme['fg'],theme['tide_water']), 7)
        self.assertGreaterEqual(contrast(theme['tide_ring'], '#d4ebf5'), 3)
        for pair in theme['water_cards']:
            for color in pair:
                for token in ('fg', 'muted', 'accent'):
                    self.assertGreaterEqual(contrast(color,theme[token]),4.5,(color,token))
        for hidden in ((), ('context',), ('trend','timing'), ('cost',), ('quota',), ('quota','cost')):
            layout = detail_layout(2,False,True,has_context=True,hidden=hidden,cost_inset=COST_INSET,ant_height=20)
            middle, reef, sand = depth_stops(layout.height,layout,False)
            self.assertLessEqual(39,middle)
            self.assertLessEqual(middle,reef)
            self.assertLessEqual(reef,sand)
            if layout.cost_title.height:
                self.assertEqual(sand + COST_INSET, layout.cost_title.top)
                self.assertLess(sand, layout.amounts.top)
            else:
                self.assertEqual(sand + COST_INSET, layout.ant_footer.top)
                self.assertGreaterEqual(layout.height - sand, 32)

    def test_sticker_contrast_on_every_card(self):
        from transparent import contrast
        t = hud_theme('pop')
        self.assertEqual(len(set(t['stickers'])),4)
        for fill in t['stickers']:
            self.assertGreaterEqual(contrast(fill,t['surface']),1.12)
            for key in ('fg','muted','faint','accent','ok','live','warn','danger'):
                self.assertGreaterEqual(contrast(fill,t[key]),4.5, (fill,key))

    def test_all_modern_and_classic_skins_have_complete_tokens(self):
        self.assertEqual(set(SKINS), {'ocean','cosmos','transparent','obsidian','frosted',
                                      'cream','forest','cyber','industrial','pop'})
        for key in SKINS:
            self.assertIn(key, SKINS)
            theme = hud_theme(key)
            for token in ('shell','tile_style','digit_style','chart_style','gauge_style','numeric','chip_style','icon_style','bg', 'surface', 'tile', 'border', 'fg', 'muted', 'faint', 'dim', 'accent', 'live', 'warn', 'danger'):
                self.assertIn(token, theme, (key, token))

    def test_theme_contrast_and_priority(self):
        from hud_model import quota_color, trend_color
        from transparent import contrast, luminance, mix
        for name in SKINS:
            with self.subTest(name=name):
                t = hud_theme(name)
                tile = mix(t['tile'], t['surface'], t['tile_alpha']/255)
                self.assertGreaterEqual(contrast(tile,t['surface']), 1.12)
                for key in ('fg','muted','faint','accent','ok','live','warn','danger'):
                    for bg in ('surface','tile'):
                        self.assertGreaterEqual(contrast(t[key], t[bg]), 4.5, (key,bg))
                for key in ('green','series2','series3'):
                    self.assertGreaterEqual(contrast(t[key],t['track']), 3)
                for gap in range(-100,101):
                    color = quota_color(gap,t['dark'],t.get('quota'))
                    self.assertGreaterEqual(contrast(color,t['surface']),4.5,gap)
                    self.assertGreaterEqual(contrast(color,t['track']),3,gap)
                if t['dark']:
                    self.assertGreater(luminance(quota_color(40,True,t.get('quota'))),
                                       luminance(quota_color(20,True,t.get('quota'))))
                for key in ('trend_color','ring_color','render_color','wrench_color'):
                    self.assertEqual(trend_color({},t,key),t['green'])
                    self.assertEqual(trend_color({key:'theme'},t,key),t['accent'])
                    self.assertEqual(trend_color({key:'#26bd76'},t,key),'#26bd76')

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
            self.assertEqual(read_preferences(p)['view_mode'], 'expanded')
            p.write_text(json.dumps(dict(view_mode='compact', minimal=True, compact=True,
                                         display=dict(full=['trend'], limit=3))))
            old = read_preferences(p)
            self.assertEqual(old['view_mode'], 'expanded')
            self.assertFalse(old['minimal'] or old['compact'])
            self.assertEqual(old['display']['full'], ['trend'])
            self.assertEqual(old['display']['limit'], 3)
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

    def test_v129_display_options_language_and_position_size_persist_and_sanitize(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'ui-settings.json'
            display = dict(
                full=['timing', 'cost'],
                mini=['pace'],
                card=['rounds'],
                limit=4,
                rate_mode='total',
                wait_style='ring',
                dragon_motion=False,
                dragon_ink='#28243D',
                trend_color='#ABCDEF',
                wrench_color='theme',
                ring_color='#12AB34',
                phrases=dict(normal='按计划用', abundant='速冲'),
            )
            write_preferences(
                p, 'obsidian', False, False, pin=True, position=[-420, 180], scale=1.25,
                view_mode='expanded', position_size=[348, 608], display=display, language='en',
            )
            # 后续只改主题与缩放时，不传 display / language 也必须保留已有设置
            write_preferences(p, 'frosted', False, False, pin=True, position=[-420, 180],
                              scale=1.5, view_mode='expanded', position_size=[348, 608])
            saved = read_preferences(p)
            self.assertEqual(saved['language'], 'en')
            self.assertEqual(saved['position_size'], [348, 608])
            self.assertEqual(
                saved['display'],
                dict(
                    full=['timing', 'cost'],
                    mini=['pace'],
                    card=['rounds'],
                    limit=4,
                    rate_mode='total',
                    wait_style='ring',
                    dragon_motion=False,
                    dragon_ink='#28243d',
                    trend_color='#abcdef',
                    wrench_color='theme',
                    ring_color='#12ab34',
                    phrases=dict(normal='按计划用', abundant='速冲'),
                ),
            )

            # 非法枚举、线稿色填 theme、无坐标时的尺寸及非法语言均应被过滤回默认安全值
            p.write_text(json.dumps(dict(
                skin='obsidian',
                language='fr',
                position=None,
                position_size=[348, 608],
                display=dict(
                    rate_mode='bogus',
                    wait_style='dragon',
                    dragon_motion='no',
                    dragon_ink='theme',
                    wrench_color='#12345g',
                    ring_color=123,
                ),
            )), encoding='utf-8')
            cleaned = read_preferences(p)
            self.assertNotIn('language', cleaned)
            self.assertNotIn('position_size', cleaned)
            for omitted in ('rate_mode', 'wait_style', 'dragon_motion', 'dragon_ink', 'wrench_color', 'ring_color'):
                self.assertNotIn(omitted, cleaned['display'])


class QtViewModeStateTests(unittest.TestCase):
    def test_new_install_checks_only_fingerprint_and_speed_then_remembers_all(self):
        import importlib.util
        if not importlib.util.find_spec('PySide6'):
            self.skipTest('PySide6 not installed')
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow
        from hud_model import DISPLAY_GROUPS

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for first in (True, False):
                w = QtHUDWindow(home=root/'home', data=root/'data', start_services=False)
                try:
                    w.show_display_options()
                    dialog = w.display_dialog
                    buttons = {k: dialog.buttons['full', k] for k in DISPLAY_GROUPS['full']}
                    selected = {k for k, button in buttons.items() if button.isChecked()}
                    self.assertEqual(selected, {'fingerprint', 'speed'} if first else set(buttons))
                    if first:
                        for button in buttons.values():
                            if not button.isChecked():
                                button.click()
                        self.assertEqual(w.display_options['full'], [])
                    else:
                        dialog.reset()
                        self.assertEqual({k for k, b in buttons.items() if b.isChecked()}, {'fingerprint', 'speed'})
                    dialog.accept()
                finally:
                    w.close()
                    w.meter.db.close()
                    w.deleteLater()
                    app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_qt_view_modes_preserve_bound_chat_telemetry_and_display_options(self):
        import importlib.util
        if not importlib.util.find_spec('PySide6'):
            self.skipTest('PySide6 not installed')
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from hud_qt import QtHUDWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            w = QtHUDWindow(home=root / 'home', data=root / 'data', start_services=False)
            try:
                sentinel = object()
                w.thread = 'retained-chat'
                w.tail = sentinel
                w.rate = 42.2
                w.display_options['wait_style'] = 'timer'
                w.display_options['rate_mode'] = 'total'
                for mode in ('floating', 'auto', 'expanded'):
                    w.set_view_mode(mode)
                    self.assertEqual(w.view_mode, mode)
                    self.assertEqual(w.thread, 'retained-chat')
                    self.assertIs(w.tail, sentinel)
                    self.assertEqual(w.rate, 42.2)
                reloaded = read_preferences(w.preferences_path)
                self.assertEqual(reloaded['display'].get('wait_style'), 'timer')
                self.assertEqual(reloaded['display'].get('rate_mode'), 'total')
            finally:
                w.meter.db.close()
                w.close()
                w.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_cosmos_frame_and_dialog_edges_avoid_bright_white_rims(self):
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from skin_art import dialog_edge
        from skin_cosmos import shell
        QApplication.instance() or QApplication([])
        for skin in ('cosmos', 'ocean', 'pop', 'cyber', 'industrial', 'forest'):
            theme = hud_theme(skin)
            self.assertIn('border-radius:0px;', dialog_edge(theme))
            if skin != 'forest':
                self.assertNotIn('border-radius:0px;', dialog_edge(theme, frameless=True))
        t = hud_theme('cosmos')
        im = QImage(376, 596, QImage.Format_RGB32)
        im.fill(0xff000003)
        with QPainter(im) as p:
            p.setRenderHint(QPainter.Antialiasing)
            shell(p, 376, 596, t, False, False, ())
        top_edge = [max(im.pixelColor(x, 1).getRgb()[:3]) for x in range(30, 346)]
        self.assertLess(max(top_edge), 95)


class TkMotionTests(unittest.TestCase):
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
        from tk_hud import Widget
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
