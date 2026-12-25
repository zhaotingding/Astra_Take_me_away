"""Only bundled into loopback builds. Drive real Qt buttons on an isolated profile."""
import sys
from local_io import write_json_atomic
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from context_mix import local_encoder
from dubias_local import NODE, CLI


def observe(hud, root):
    dialog = hud.settings_dialog
    encoder = bool(local_encoder())
    def tick():
        request = root/'click.txt'
        if request.exists():
            action = request.read_text().strip()
            request.unlink()
            if action == 'theme':
                dialog.theme.setFocus()
                before = dialog.theme.currentIndex()
                QTest.keyClick(dialog.theme, Qt.Key_End)
                if sys.platform == 'darwin' and dialog.theme.currentIndex() == before and dialog.theme.count() > 1:
                    last = dialog.theme.count() - 1
                    dialog.theme.setCurrentIndex(last)
                    dialog.theme.activated.emit(last)
            elif action == 'english':
                dialog.language_box.setFocus()
                before = dialog.language_box.currentIndex()
                QTest.keyClick(dialog.language_box, Qt.Key_End)
                if sys.platform == 'darwin' and dialog.language_box.currentIndex() == before and dialog.language_box.count() > 1:
                    last = dialog.language_box.count() - 1
                    dialog.language_box.setCurrentIndex(last)
                    dialog.language_box.activated.emit(last)
            elif action in ('install', 'refresh'):
                button = getattr(dialog, action)
                if button.isVisible() and button.isEnabled():
                    QTest.mouseClick(button, Qt.LeftButton)
        state = dict(language=hud.language, pending_probe=hud.install_reason, status=dialog.status.text(), available=hud.update_available, theme=hud.skin,
                     working=dialog.working, installer=dialog.install.isVisible(), encoder=encoder,
                     dubias=NODE.is_file() and CLI.is_file(), visible=dialog.isVisible(),
                     qt_only='tkinter' not in sys.modules, offline_rates=bool(hud.price_catalog.state[0]))
        write_json_atomic(root/'state.json', state)
    dialog.poll_state = QTimer(dialog)
    dialog.poll_state.timeout.connect(tick)
    dialog.poll_state.start(250)
