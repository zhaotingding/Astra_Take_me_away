"""Run all HUD regressions, a focused subset, or the separate Windows upgrade test."""
import argparse
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT/'hud'/'tests'
# Some Qt modules exercise multiple features. A union still loads each file once.
GROUPS = {
    'ui': 'astra_panel composer global_cosmos global_ocean global_view scene_restart sky_projection label_layout steam_material hud_interaction hud_model placement sizing skins transparent window_controls',
    'fingerprint': 'astra_panel astra_watch auto_probe dubias_local',
    'telemetry': 'accounts algorithm catalog context_mix costs live meter round_history telemetry turn_stats',
    'runtime': 'capture_recovery lifecycle read_recovery routing message_match widget_state',
    'update': 'updates astra_panel',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', action='append', choices=[*GROUPS, 'installer'],
                        help='可重复指定。默认发现全部单元测试，不安装软件。')
    parser.add_argument('-v', '--verbose', action='store_true')
    parser.add_argument('--old', help='安装验收起始版本，默认上一个稳定标签')
    parser.add_argument('--new', help='安装验收目标版本，默认当前源码版本')
    parser.add_argument('--root', type=Path, help='新建的隔离安装验收目录')
    parser.add_argument('--recovery', action='store_true', help='在隔离目录验证安装失败恢复')
    parser.add_argument('--missing-base', action='store_true', help='隔离验证复用文件缺失时自动回退完整包')
    parser.add_argument('--missing-registration', action='store_true', help='隔离验证旧安装登记恢复和文件清单校验')
    parser.add_argument('--stale-registration', action='store_true', help='隔离验证桌面版本登记过期时的增量升级')
    args = parser.parse_args()
    if not __debug__:
        parser.error('请勿以 -O 关闭测试断言')
    if 'installer' in (args.group or []):
        if args.group != ['installer'] or not args.root:
            parser.error('安装验收须单独指定 --group installer 和 --root 新目录')
        command = [sys.executable, '-s', str(ROOT/'installer'/'test_upgrade.py'),
                   '--root', str(args.root.resolve()), '--uninstall']
        for flag, value in [('--old', args.old), ('--new', args.new)]:
            if value is not None:
                command.extend([flag, value])
        if args.recovery:
            command.append('--recovery')
        if args.missing_base:
            command.append('--missing-base')
        if args.missing_registration:
            command.append('--missing-registration')
        if args.stale_registration:
            command.append('--stale-registration')
        return subprocess.call(command, cwd=ROOT)
    if (args.old or args.new or args.root or args.recovery or args.missing_base
            or args.missing_registration or args.stale_registration):
        parser.error('安装参数需要 --group installer')

    loader = unittest.TestLoader()
    if args.group:
        names = sorted({'test_' + stem for group in args.group for stem in GROUPS[group].split()})
        sys.path.insert(0, str(TESTS))
        suite = loader.loadTestsFromNames(names)
    else:
        suite = loader.discover(str(TESTS))
    if not suite.countTestCases():
        parser.error('未发现测试')
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
