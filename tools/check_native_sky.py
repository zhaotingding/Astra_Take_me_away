"""Compare a built AstraSky library with the source atlas, without starting the HUD."""
import argparse
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'hud'))
from PySide6.QtWidgets import QApplication
import global_cosmos
import sky_atlas as sky
from sky_projection import write_table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path)
    args = parser.parse_args()
    app = QApplication.instance() or QApplication([])
    stars, lines = sky.catalog()
    sites = (sky.BEIJING, (-90,0), (90,180), (0,0), (-33.87,151.2), (48.85,2.35),
             (0,360-sky.sidereal_angle(sky.J2000,0)))
    times = (sky.J2000,1798551000,1798637164.09,1798750000,1810750000.123,0,2147483647)
    sizes = ((460,320),(961,627),(1920,1032),(2560,1440),(3840,2160),(1080,1920))
    scenarios = points = edges = frames = 0

    def reference(*params):
        with patch.object(sky, 'catalog', return_value=(stars, lines)):
            return sky.project(*params)

    with tempfile.TemporaryDirectory() as folder:
        sky.SKY_LIBRARY = args.library.resolve(strict=True)
        sky.SKY_BINARY = Path(folder)/'sky_catalog.bin'
        write_table(sky._SOURCE, sky.SKY_BINARY, stars, lines)
        sky.catalog.cache_clear()
        packed, groups = sky.catalog()
        if list(packed) != stars or list(groups.items()) != list(lines.items()):
            raise AssertionError('Atlas changed during packing')
        for site in sites:
            for t in times:
                for w,h in sizes:
                    params = (t,site,w,h)
                    expected = reference(*params)
                    with patch.object(sky, '_project_python', side_effect=AssertionError('unexpected fallback')):
                        actual = sky.project(*params)
                    if actual != expected or list(actual[1]) != list(expected[1]):
                        raise AssertionError(params)
                    scenarios += 1
                    points += len(actual[0])
                    edges += sum(map(len,actual[1].values()))
        for site in (sky.BEIJING, (-33.87,151.2)):
            for w,h in ((771,421),(1920,1032)):
                for labels,english,lines_on in ((True,True,True),(True,False,True),(False,False,False)):
                    for style in ('black','gray','light'):
                        params = (w,h,1798551000,site,labels,english,style,lines_on)
                        with patch.object(global_cosmos, 'project', reference):
                            expected = global_cosmos._render_chart(*params)
                        actual = global_cosmos._render_chart(*params)
                        if actual[0].isNull() or actual != expected:
                            raise AssertionError(params)
                        frames += 1
    print(f'Matched {scenarios} projections, {points} points, {edges} edges, {frames} Qt images')


if __name__ == '__main__':
    main()
