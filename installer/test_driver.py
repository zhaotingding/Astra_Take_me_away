"""Only bundled into loopback builds. Drive real Qt buttons on an isolated profile."""
import json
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
                QTest.keyClick(dialog.theme, Qt.Key_End)
            elif action in ('install', 'refresh'):
                button = getattr(dialog, action)
                if button.isVisible() and button.isEnabled():
                    QTest.mouseClick(button, Qt.LeftButton)
        state = dict(status=dialog.status.text(), available=hud.update_available, theme=hud.skin,
                     working=dialog.working, installer=dialog.install.isVisible(), encoder=encoder,
                     dubias=NODE.is_file() and CLI.is_file(), visible=dialog.isVisible())
        tmp = root/'state.tmp'
        tmp.write_text(json.dumps(state))
        tmp.replace(root/'state.json')
    dialog.poll_state = QTimer(dialog)
    dialog.poll_state.timeout.connect(tick)
    dialog.poll_state.start(250)
