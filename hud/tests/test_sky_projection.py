"""Compare offline projection, fallback paths and the original catalogue."""
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sky_atlas as sky
from sky_projection import read_table, write_table


@contextmanager
def atlas(table, library=None):
    with patch.object(sky, 'SKY_BINARY', table), patch.object(sky, 'SKY_LIBRARY', library):
        sky.catalog.cache_clear()
        sky._projector.cache_clear()
        try:
            yield
        finally:
            sky.catalog.cache_clear()
            sky._projector.cache_clear()


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.table = Path(folder.name)/'sky_catalog.bin'
        with atlas(None):
            self.stars, self.lines = sky.catalog()
        write_table(sky._SOURCE, self.table, self.stars, self.lines)

    def test_all_rows_edges_and_projected_points(self):
        stars, lines = read_table(sky._SOURCE, self.table)
        self.assertEqual(list(stars), self.stars)
        self.assertEqual(stars[-1], self.stars[-1])
        self.assertEqual(list(lines.items()), list(self.lines.items()))
        for t, site, w, h in ((sky.J2000,(0,0),461,321), (1798551000,sky.BEIJING,1920,1032),
                              (1798750000,(-90,180),3840,2160)):
            with atlas(None):
                expected = sky.project(t,site,w,h)
            with atlas(self.table, sky.SKY_LIBRARY):
                self.assertEqual(sky.project(t,site,w,h),expected)
                if sky.SKY_LIBRARY:
                    self.assertIsNotNone(sky._projector())
                    with patch.object(sky, '_project_python', side_effect=AssertionError('unexpected fallback')):
                        self.assertEqual(sky.project(t,site,w,h),expected)

    def test_missing_library_or_invalid_count_keeps_all_points(self):
        args = (1798551000,sky.BEIJING,960,600)
        with atlas(None):
            expected = sky.project(*args)
        with atlas(self.table, self.table.with_suffix('.missing')):
            self.assertEqual(sky.project(*args),expected)
            for counts in (-1, 1 << 56, 1000000):
                with patch.object(sky, '_projector', return_value=lambda *a: counts):
                    self.assertEqual(sky.project(*args),expected)

    def test_truncation_and_source_mismatch_use_original_catalogue(self):
        data = self.table.read_bytes()
        for bad in (b'', data[:8], data[:10]+bytes(30)+data[40:], data[:-1], data+b'x'):
            self.table.write_bytes(bad)
            with atlas(self.table):
                self.assertEqual(sky.catalog(), (self.stars,self.lines))
