"""打开现有指纹面板，不切换对话，也不触发检测请求。"""
from pathlib import Path
import json
import subprocess

from lifecycle import runtime_dir
from widget_control import SHOW_PANEL, WidgetRequests


def open_panel():
    cfg = json.loads((runtime_dir() / 'config.json').read_text(encoding='utf-8'))
    folder = Path(__file__).resolve().parent
    if Path(cfg['plugin_root']).resolve() != folder:
        raise RuntimeError('当前使用的是另一个版本的用量浮窗。请先启用指纹浮窗。')
    home = Path(cfg['codex_home']).resolve()
    def start():
        return subprocess.Popen([cfg['pythonw'], str(folder/'widget.py'), '--home', str(home),
                                 '--data', cfg['data'], '--backend', 'qt'], cwd=folder,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    return WidgetRequests(home).send(SHOW_PANEL, start)


if __name__ == '__main__':
    try:
        open_panel()
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication([])
        QMessageBox.warning(None, '模型指纹', f'无法打开模型指纹面板。请确认 ChatGPT 桌面版已打开。\n{error}')
