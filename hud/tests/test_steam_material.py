"""Pixel equivalence, lifetime and fallback for predecoded steam textures."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
import skin_industrial as steam
import steam_material as material


def clear_textures():
    for texture in steam.Scene.textures:
        texture.cache_clear()


def images():
    return [steam.steel_texture(name) for name in material.SOURCES] + [
        steam.grain().textureImage(), steam.oxidation().toImage(), steam.chipped_paint().textureImage()
    ]


class SteamMaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in material._TEXTURES:
            shutil.copyfile(Path(steam.__file__).with_name(name),self.root/name)
        self.bundle = self.root/material.FILENAME
        clear_textures()
        self.enterContext(patch.object(material,'BUNDLE',self.bundle))
        self.addCleanup(clear_textures)

    def test_predecoded_textures_match_all_six_originals(self):
        originals = images()
        self.assertFalse(material.cached_materials())
        clear_textures()
        material.build(self.root)
        with patch.object(material, 'decode_steel', side_effect=AssertionError('unexpected fallback')):
            mapped = images()
        self.assertEqual(len(material.cached_materials()),6)
        clear_textures()
        self.assertEqual(material.cached_materials.cache_info().currsize, 0)
        for a,b in zip(originals,mapped,strict=True):
            self.assertFalse(a.isNull() or b.isNull())
            self.assertEqual((a.size(),a.format(),a.offset(),a.devicePixelRatio()),
                             (b.size(),b.format(),b.offset(),b.devicePixelRatio()))
            self.assertEqual(a,b)
        del a,b,originals,mapped
        self.bundle.unlink()

    def test_mapped_bubble_cycle_matches_pixels_and_survives_cache_release(self):
        material.build_bubbles(self.root, steam.render_bubbles)
        for height in (8, 12):
            for i in range(24):
                expected = steam.render_bubbles(height, i)
                with patch.object(steam, 'render_bubbles', side_effect=AssertionError('unexpected redraw')):
                    tile = steam.bubble_strip(height, i)
                self.assertEqual(tile.toImage(), expected)
                self.assertEqual(tile.devicePixelRatio(), 2)
        clear_textures()
        self.assertEqual(tile.toImage(), expected)
        del tile
        (self.root/material.BUBBLES).unlink()

    def test_bubbles_redraw_on_missing_or_bad_table_and_unusual_height(self):
        path = self.root/material.BUBBLES
        self.assertIsNone(material.bubble_pixels())
        self.assertEqual(steam.bubble_strip(12, 2).toImage(), steam.render_bubbles(12, 2))
        material.build_bubbles(self.root, steam.render_bubbles)
        clear_textures()
        self.assertIsNone(material.bubble(10, 0))
        self.assertEqual(steam.bubble_strip(10, 0).toImage(), steam.render_bubbles(10, 0))
        pixels = path.read_bytes()
        for damaged in (pixels[:-1], bytes([pixels[0]^1]) + pixels[1:]):
            clear_textures()
            path.write_bytes(damaged)
            self.assertIsNone(material.bubble_pixels())
            self.assertEqual(steam.bubble_strip(8, 23).toImage(), steam.render_bubbles(8, 23))

    def test_fractional_backdrop_waits_for_stable_geometry_and_discards_stale_job(self):
        from concurrent.futures import Future, ThreadPoolExecutor
        from unittest.mock import Mock
        from PySide6.QtGui import QColor, QPixmap

        self.enterContext(patch.object(material, '_art_folder', None))
        self.enterContext(patch.object(material, '_art_version', ''))
        self.enterContext(patch.object(material, '_written', set()))
        material.configure_cache(self.root/'art', 'test')
        scene = steam.Scene()
        pix = QPixmap(397, 808)
        pix.setDevicePixelRatio(1.139)
        pix.fill(QColor(169,135,101,235))
        scene.backdrop = (347., 709., 1.139, False, False, ()), pix
        pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        with patch('skin_industrial.time.monotonic', return_value=1) as now:
            scene.sync_backdrop(pool)
            now.return_value = 2
            scene.sync_backdrop(pool)
            self.assertIsNone(scene._plate_job)
            now.return_value = 3
            scene.sync_backdrop(pool)
            scene._plate_job.result(timeout=5)
            scene.sync_backdrop(pool)
            mapped = scene.backdrop[1]
            self.assertIsNot(mapped, pix)
            self.assertEqual(mapped.devicePixelRatio(), pix.devicePixelRatio())
            self.assertEqual(mapped.toImage(), pix.toImage())
            # 收起后在两次 tick 之间恢复到同一尺寸，必须重新使用原有映射。
            scene.backdrop = tuple(list(scene.backdrop[0])), pix
            scene.sync_backdrop(pool)
            now.return_value = 5
            scene.sync_backdrop(pool)
            scene._plate_job.result(timeout=5)
            scene.sync_backdrop(pool)
            self.assertIsNot(scene.backdrop[1], pix)
            task = Future()
            task.set_running_or_notify_cancel()
            delayed = Mock()
            delayed.submit.return_value = task
            scene.backdrop = ('first', pix)
            scene.sync_backdrop(delayed)
            now.return_value = 8
            scene.sync_backdrop(delayed)
            delayed.submit.assert_called_once()
            scene.backdrop = None
            scene.sync_backdrop(delayed)
            task.set_result(pix.toImage())
            scene.sync_backdrop(delayed)
            self.assertIsNone(scene.backdrop)
            del mapped
        (self.root/'art/backdrop.bin').unlink()

    def test_stamps_reuse_a_full_page_and_drop_obsolete_values(self):
        from PySide6.QtCore import QRectF, Qt
        from PySide6.QtGui import QColor
        scene = steam.Scene()
        image = QImage(80, 24, QImage.Format_ARGB32_Premultiplied)
        def frame(texts):
            with steam.StampedPainter(image, scene) as painter:
                painter.setPen(QColor('#121416'))
                for text in texts:
                    painter.drawText(QRectF(0, 0, 80, 24), Qt.AlignCenter, text)
        fixed = [str(i) for i in range(70)]
        with patch.object(steam, 'stamped_label', wraps=steam.stamped_label) as render:
            frame([*fixed, 'old', 'old'])
            self.assertEqual(render.call_count, 71)
            frame([*fixed, 'new'])
            self.assertEqual(render.call_count, 72)
            self.assertEqual({k[0] for k in scene.stamps}, {*fixed, 'new'})
            frame([])
            self.assertFalse(scene.stamps)

    def test_cached_art_matches_original_and_survives_theme_change(self):
        self.enterContext(patch.object(material, '_art_folder', None))
        self.enterContext(patch.object(material, '_art_version', ''))
        self.enterContext(patch.object(material, '_written', set()))
        material.configure_cache(self.root/'art', 'test')
        for draw, args in [(steam.patina, ()), (steam.steel_blank, (316.25, 45., True)),
                           (steam.sight_glass, (265, 8, 5)), (steam.wheel_tile, (12,)),
                           (steam.gauge_face, (7,)), (steam.paper_surface, (316.25, 71.)),
                           (steam.recorder_glass, (316.25, 71.))]:
            with self.subTest(name=draw.__name__):
                def pixels(item):
                    return item.textureImage() if draw is steam.patina else item.toImage()
                expected = pixels(draw.__wrapped__(*args)).copy()
                first = draw(*args)
                self.assertEqual(pixels(first), expected)
                draw.cache_clear()
                with patch.object(material, '_store_art', side_effect=AssertionError('cache miss')):
                    second = draw(*args)
                    self.assertTrue(hasattr(second, '_mapped_source'))
                actual = pixels(second)
                del first, second
                clear_textures()
                self.assertEqual(actual, expected)
                self.assertEqual(actual.devicePixelRatio(), expected.devicePixelRatio())
                del actual

    def test_invalid_art_cache_and_resize_repaint_without_repeated_writes(self):
        self.enterContext(patch.object(material, '_art_folder', None))
        self.enterContext(patch.object(material, '_art_version', ''))
        self.enterContext(patch.object(material, '_written', set()))
        folder = self.root/'art'
        material.configure_cache(folder, 'test')
        draw = steam.steel_blank
        args = (316.25, 45., True)
        expected = draw.__wrapped__(*args).toImage()
        self.assertEqual(draw(*args).toImage(), expected)
        clear_textures()
        path, = folder.glob('steel_blank-*.bin')
        original = path.read_bytes()
        for bad in (b'', original[:80], original[:-1]+bytes([original[-1]^1])):
            path.write_bytes(bad)
            material.configure_cache(folder, 'test')
            self.assertEqual(draw(*args).toImage(), expected)
            clear_textures()
            self.assertEqual(path.read_bytes(), original)
        with patch.object(material, '_store_art', side_effect=AssertionError('resize write')):
            for width in (312., 311.5, 310.):
                self.assertEqual(draw(width,45.,True).toImage(), draw.__wrapped__(width,45.,True).toImage())
        clear_textures()
        material.configure_cache(folder, 'next-version')
        with patch.object(material, '_store_art', side_effect=PermissionError) as store:
            self.assertEqual(draw(*args).toImage(), expected)
            self.assertEqual(sum(call.args[0] == path for call in store.call_args_list), 1)

    def test_editing_a_returned_image_does_not_modify_the_mapped_source(self):
        material.build(self.root)
        name = next(iter(material.SOURCES))
        im = material.image(name)
        self.assertIsInstance(im,QImage)
        original = im.pixel(0,0)
        clear_textures()
        im.setPixel(0,0,original ^ 0x00ffffff)
        self.assertNotEqual(im.pixel(0,0),original)
        self.assertEqual(material.image(name).pixel(0,0),original)
        del im

    def test_mismatched_source_and_bad_table_fall_back_to_decoding(self):
        expected = images()
        clear_textures()
        material.build(self.root)
        table = self.bundle.read_bytes()
        for bad in (b'',table[:80],table[:-1],table+b'!'):
            self.bundle.write_bytes(bad)
            self.assertEqual(images(),expected)
            self.assertFalse(material.cached_materials())
            clear_textures()
        self.bundle.write_bytes(table)
        (self.root/'steam-plates.jpg').write_bytes(b'changed')
        self.assertEqual(images(),expected)
        self.assertFalse(material.cached_materials())
