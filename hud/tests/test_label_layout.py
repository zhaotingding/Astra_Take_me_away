"""Reference Qt rendering versus the short-label path on the same host."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QFont, QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QApplication
import label_layout as labels
import skin_industrial as steam
from skin_art import base_number_font


class LabelLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_original_fonts_and_positions_across_scales(self):
        def render(face, text, flags, scale, fast):
            image = QImage(500, 88, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                p.setRenderHint(QPainter.TextAntialiasing)
                p.scale(scale,scale)
                p.setPen(Qt.white)
                p.setFont(face)
                box = QRectF(8.5,4.25,145,19)
                initial = p.font()
                if fast:
                    labels.draw(p, box, flags, text)
                    self.assertEqual(p.font(),initial)
                else:
                    p.drawText(box, flags, text)
            return image

        ui = QFont('Microsoft YaHei UI')
        ui.setPixelSize(12)
        ui.setBold(True)
        for face, text in (
            (steam.font(11),'缓存命中'), (steam.font(12),'已完成'),
            (steam.font(11),'近 6 轮均时'), (steam.font(11),'≈'),
            (steam.font(8,QFont.Bold,'Georgia'),'1.2k'),
            (base_number_font('din',13,True),'本轮  $0.38'),
            (base_number_font('din',13,True),'本对话  $1,755.37'),
            (base_number_font('din',13,True),'余 68%'),
            (ui,'查看构成  ▾'), (ui,'收起明细  ▴'), (ui,'Details  ▾'),
            (ui,'未知字符 🧭'), (ui,'Cafe\u0301'),
        ):
            self.assertEqual(labels.advance(face,text),QFontMetricsF(face).horizontalAdvance(text))
            for scale in (.8,1.,1.13906757163338,1.25,1.5,2.):
                for flags in (Qt.AlignCenter, Qt.AlignLeft | Qt.AlignVCenter, Qt.AlignRight | Qt.AlignVCenter):
                    with self.subTest(text=text,scale=scale,flags=flags):
                        self.assertEqual(render(face,text,flags,scale,True),render(face,text,flags,scale,False))

    def test_animated_scene_labels_match_native_metrics_and_pixels(self):
        from qt_painters import HUDPainting
        def image(face, text, painter, scale):
            target = QImage(520, 82, QImage.Format_ARGB32_Premultiplied)
            target.fill(Qt.transparent)
            with painter(target) as p:
                p.setRenderHint(QPainter.TextAntialiasing)
                p.scale(scale, scale)
                p.setFont(face)
                before = p.font()
                p.drawText(QRectF(4.5, 2.25, 190, 24), Qt.AlignCenter, text)
                self.assertEqual(p.font(), before)
            return target

        for family in ('pixel', 'rounded', 'sans', 'serif'):
            for size, text in ((12, 'Astra-Take-me-away'), (12, 'v1.4.3-beta.2'),
                               (12, 'tok/s'), (13, '余 68%'), (17, '526 轮'),
                               (17, '79.6%'), (12, '未知字符 🧭')):
                face = HUDPainting._font(size, medium=True, mono=True, family=family)
                with self.subTest(family=family, size=size, text=text):
                    self.assertEqual(labels.advance(face, text, scene=True),
                                     QFontMetricsF(face).horizontalAdvance(text))
                    for scale in (.8, 1., 1.13906757163338, 1.3, 1.5, 2.):
                        self.assertEqual(image(face, text, labels.ScenePainter, scale),
                                         image(face, text, QPainter, scale))

    def test_no_change_on_unverified_text_and_unavailable_fonts(self):
        font = steam.font(12)
        original = font.families()
        for text in ('', '新符号🧭', 'مرحبا', 'a\nb', 'x'*65):
            self.assertEqual(labels._resolve(font,text),(font,()))
        with patch.object(labels, 'enabled', return_value=False):
            self.assertEqual(labels._resolve(font,'已完成'), (font,()))
        labels._clear()
        self.addCleanup(labels._clear)
        with patch.object(labels, '_families',return_value=frozenset()):
            self.assertEqual(labels._resolve(font,'42'),(font,()))
        self.assertEqual(font.families(),original)

    def test_verified_route_can_keep_primary_face_and_release_plans(self):
        if not labels.enabled() or 'Bahnschrift' not in labels._families():
            self.skipTest('requires the verified Windows font configuration')
        face = QFont(steam.font(12))
        fast = labels.direct(face, '42.2')
        self.assertEqual(fast.families(),['Bahnschrift'])
        face.setPixelSize(18)
        self.assertEqual(fast.pixelSize(),12)
        self.assertGreater(labels._plan.cache_info().currsize,0)
        labels._clear()
        self.assertEqual(labels._plan.cache_info().currsize,0)
        self.assertEqual(labels._raw.cache_info().currsize,0)

    def test_system_dpi_changes_keep_the_original_qt_fallback(self):
        face = steam.font(11)
        with patch.object(labels, '_verified_platform', return_value=True), \
                patch.object(labels, 'QGuiApplication') as gui:
            for ratio in (1.25,1.5,2.):
                gui.instance.return_value.devicePixelRatio.return_value = ratio
                self.assertFalse(labels.enabled())
                self.assertEqual(labels._resolve(face,'缓存命中'),(face,()))
                other = base_number_font('pixel', 13, True)
                self.assertEqual(labels._resolve(other, '余 67%', scene=True), (other, ()))
            gui.instance.return_value.devicePixelRatio.return_value = 1.
            self.assertTrue(labels.enabled())

    def test_waiting_drums_on_animation_painter_match_original_without_multi_font(self):
        if not labels.enabled() or 'Bahnschrift' not in labels._families():
            self.skipTest('requires the verified Windows font configuration')
        faces = []

        class TickPainter(QPainter):
            def drawText(self, *args):
                faces.append(self.font().families())
                return super().drawText(*args)

        def frame(at, scale):
            image = QImage(240,100,QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with TickPainter(image) as p:
                p.scale(scale,scale)
                steam.waiting(p, QRectF(2,3,54,18), at)
            return image

        for at in (None,0.,1.2,2.75,4.9):
            for scale in (1.,1.13906757163338,2.):
                with patch.object(labels, 'enabled',return_value=False):
                    reference = frame(at,scale)
                faces.clear()
                self.assertEqual(frame(at,scale),reference)
                self.assertTrue(faces)
                self.assertEqual({tuple(f) for f in faces},{('Bahnschrift',)})
