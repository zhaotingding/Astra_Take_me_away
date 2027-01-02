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
from context_mix import _CompactEncoder, local_encoder
from dubias_local import TOOLS


def check_sky():
    """Exercise the packaged DLL without changing the global theme or starting a probe."""
    import sky_atlas as sky
    if not sky.SKY_LIBRARY or not sky.SKY_LIBRARY.is_file():
        return False
    from math import hypot
    stars, lines = sky.catalog()
    native = sky._projector()
    if not native or not hasattr(stars, 'project') or len(lines) != 88:
        return False
    west, south, up = sky.sky_axes(sky.J2000, *sky.BEIJING)
    frame = (*west, *south, *up, 480., 300., hypot(480.,300.), 6.)
    expected = sky._project_python(stars, frame, 960, 600)
    actual = stars.project(native, frame)
    sky.catalog.cache_clear()
    return bool(expected[0] and actual == expected)


def check_event_order():
    from context_mix import TOKEN_LIBRARY
    from telemetry import _EventBatch, _NativeRolloutStore, _event_sorter, _rollout_api
    native = _event_sorter(TOKEN_LIBRARY)
    rollout = _rollout_api(TOKEN_LIBRARY)
    if not native or not rollout:
        return False
    store = _NativeRolloutStore(rollout)
    try:
        code, slim = store.distill(
            b'{"timestamp":"2026-12-30T00:00:00Z","type":"response_item","payload":{"type":"function_call_output","call_id":"c","output":"hello world"}}',
            True,
        )
        if code != 1 or b'"_mix":1' not in slim or store.count_item(1).get('exchange') != 2:
            return False
    finally:
        store.close()
    calls = []
    def checked(ptr, size):
        calls.append(native(ptr, size))
        return calls[-1]
    batch = _EventBatch(checked)
    for index, (at, ordinal) in enumerate([(2., 3), (None, 1), (2., 3), (2., -1)]):
        batch.append((at, ordinal, index, None))
    order = [index for _, index, _ in batch.ordered()]
    return calls == [1] and order == [1, 3, 0, 2]


def observe(hud, root):
    import steam_material
    from skin_industrial import render_bubbles
    materials = len(steam_material.cached_materials())
    steam_material.cached_materials.cache_clear()
    bubbles = all(steam_material.bubble(h, i) == render_bubbles(h, i)
                  for h in (8, 12) for i in range(steam_material.FRAME_COUNT))
    steam_material.bubble_pixels.cache_clear()
    dialog = hud.settings_dialog
    codec = local_encoder()
    encoder = bool(codec)
    native_encoder = isinstance(codec, _CompactEncoder)
    native_sky = check_sky()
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
                     deferred_settings='--background' in sys.argv and not dialog._controls_ready,
                     native_encoder=native_encoder, native_order=check_event_order(),
                     native_sky=native_sky, materials=materials, bubbles=bubbles,
                     dubias=(TOOLS/'rerank.dll').is_file() and (TOOLS/'shared_detector.bin').is_file(), visible=dialog.isVisible(),
                     qt_only='tkinter' not in sys.modules, offline_rates=bool(hud.price_catalog.state[0]))
        write_json_atomic(root/'state.json', state)
    dialog.poll_state = QTimer(dialog)
    dialog.poll_state.timeout.connect(tick)
    dialog.poll_state.start(250)
