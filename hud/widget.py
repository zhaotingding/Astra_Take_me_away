"""Source CLI and compatibility imports. Tk is optional for the Qt backend."""
import argparse
from pathlib import Path
import sys

from runtime import RuntimeEngine, snapshot_caption, subprocess, threading, time


def __getattr__(name):
    if name in ('Widget', 'tk', 'ttk'):
        import tk_hud
        return getattr(tk_hud, name)
    raise AttributeError(name)


def launch(thread=None, home=None, data=None, backend='auto', demo=False, standalone=False):
    if backend in ('auto', 'qt'):
        try:
            from hud_qt import run_qt_hud
        except ImportError:
            if backend == 'qt':
                raise
        else:
            return run_qt_hud(thread=thread, home=home, data=data, demo=demo, standalone=standalone)
    from tk_hud import Widget
    widget = Widget(thread, home, data)
    widget.run()
    return getattr(widget, 'exit_code', 0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--thread')
    parser.add_argument('--home', type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--backend', choices=('auto', 'qt', 'tk'), default='auto')
    parser.add_argument('--demo', action='store_true', help='直接显示交互式磨砂浮窗体验模式（不依赖 Codex 窗口）')
    parser.add_argument('--standalone', action='store_true', help='直接显示独立浮窗并读取本地会话（无需先授权辅助功能）')
    args = parser.parse_args()
    sys.exit(launch(args.thread, args.home, args.data, args.backend, demo=args.demo, standalone=args.standalone))
