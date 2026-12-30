"""Only bundled into loopback builds. Drive real Qt buttons on an isolated profile."""
import os
from pathlib import Path
import sys
import release
import modelbank_pipe
from runtime import capture_command
from local_io import write_json_atomic
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from context_mix import local_encoder
from dubias_local import TOOLS


def observe(hud, root):
    dialog = hud.settings_dialog
    encoder = bool(local_encoder())
    backend, command = capture_command()
    capture = backend in ('bundled', 'rust') and Path(command[0]).is_file()
    if release.RUST_CAPTURE:
        capture = capture and backend == 'rust' and Path(command[0]).with_name('AstraCapture.exe').is_file()
    modelbank = callable(modelbank_pipe.browser_paths)

    def choose(box, value):
        index = box.findData(value)
        if index < 0:
            raise AssertionError(f'Missing option: {value}')
        box.setFocus()
        QTest.keyClick(box, Qt.Key_Home)
        # Group headings are disabled items. Navigate selectable rows, not raw indexes.
        for _ in range(box.count()):
            if box.currentData() == value:
                return
            QTest.keyClick(box, Qt.Key_Down)
        raise AssertionError(f'Could not select: {value}')

    def tick():
        request = root/'click.txt'
        if request.exists():
            action = request.read_text().strip()
            request.unlink()
            if action == 'theme':
                choose(dialog.theme, 'forest')
            elif action == 'english':
                choose(dialog.language_box, 'en')
            elif action == 'join-beta':
                from PySide6.QtWidgets import QApplication, QPushButton
                def consent():
                    prompt = QApplication.activeModalWidget()
                    button = next(b for b in prompt.findChildren(QPushButton) if b.text() == 'Join beta')
                    QTest.mouseClick(button, Qt.LeftButton)
                QTimer.singleShot(50, consent)
                QTest.mouseClick(dialog.beta, Qt.LeftButton)
            elif action in ('install', 'refresh'):
                button = getattr(dialog, action)
                if button.isVisible() and button.isEnabled():
                    QTest.mouseClick(button, Qt.LeftButton)
        state = dict(pid=os.getpid(), version=release.VERSION, capture=capture, modelbank=modelbank,
                     capture_backend=hud.capture_diagnostic.get('backend'),
                     capture_state=hud.capture_diagnostic.get('state'),
                     language=hud.language, beta=hud.beta_updates, pending_probe=hud.install_reason, status=dialog.status.text(), available=hud.update_available, theme=hud.skin,
                     working=dialog.working, installer=dialog.install.isVisible(), encoder=encoder,
                     dubias=(TOOLS/'rerank.dll').is_file() and (TOOLS/'shared_detector.bin').is_file(), visible=dialog.isVisible(),
                     qt_only='tkinter' not in sys.modules, offline_rates=bool(hud.price_catalog.state[0]))
        write_json_atomic(root/'state.json', state)
    dialog.poll_state = QTimer(dialog)
    dialog.poll_state.timeout.connect(tick)
    dialog.poll_state.start(250)
