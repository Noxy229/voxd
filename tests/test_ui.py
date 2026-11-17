import os
import time
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from voxd.ui.overlay import Overlay
from voxd.ui.widgets import label
from voxd.ui.wizard import Wizard


@pytest.fixture(scope='module')
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def wizard(qt, monkeypatch):
    machine = SimpleNamespace(
        ram_mb=8192, best_gpu=None, cpu=SimpleNamespace(logical_cores=8),
        system={'os': 'linux', 'session': 'wayland', 'desktop': 'KDE'}, summary=lambda: [])
    monkeypatch.setattr(Wizard, 'list_inputs', lambda _: [{'label': 'Default', 'id': 7}])
    win = Wizard(machine=machine)
    yield win
    win.close()


def test_dynamic_text_is_not_interpreted_as_html(qt):
    assert label('<b>dictated text</b>').textFormat() == Qt.PlainText


def test_overlay_thinking_cancels_previous_hide(qt):
    overlay = Overlay()
    overlay.tray_only = False
    overlay.show_done('previous', hold_ms=10)
    overlay.show_thinking('next')
    assert not overlay._hide_timer.isActive()
    assert overlay.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert overlay.windowFlags() & Qt.WindowTransparentForInput
    overlay.dismiss()


def test_download_page_does_not_duplicate_rows(wizard):
    page = wizard.stack.widget(6)
    page.on_enter()
    count = page.rows.box.count()
    page.on_enter()
    assert page.rows.box.count() == count
    assert wizard.result()['audio_device'] is None
    wizard.stack.widget(4).combo.setCurrentIndex(1)
    assert wizard.result()['audio_device'] == 7


def test_finish_waits_for_download_and_returns_to_ui_thread(wizard, qt, monkeypatch):
    from voxd import download
    calls, finished = [], []
    monkeypatch.setattr(download, 'fetch_all', lambda ids, cb: calls.extend(ids))
    wizard.finished.connect(finished.append)
    wizard.stack.setCurrentIndex(6)
    wizard.next()
    deadline = time.monotonic() + 2
    while not finished and time.monotonic() < deadline:
        qt.processEvents()
        time.sleep(0.005)
    assert calls == ['parakeet-tdt-0.6b-v3-int8', None]
    assert finished
    assert not wizard._downloading


def test_plasma_wayland_suppresses_focus_stealing_overlay(qt, monkeypatch):
    from voxd.ui import overlay as module
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setattr(module.QGuiApplication, "platformName", lambda: "wayland")
    win = Overlay()
    win.show_listening()
    assert win.tray_only
    assert not win.isVisible()
    assert not win._tick.isActive()


def test_overlay_fades_and_stops_all_hidden_timers(qt):
    win = Overlay()
    win.tray_only = False
    win.show_listening('quiet speech')
    win.push_level(0.015)
    for _ in range(20):
        win._animate()
    assert win.wave.level > 0.2
    assert win._fade == 1
    win.dismiss()
    for _ in range(20):
        win._animate()
    assert not win.isVisible()
    assert not win._tick.isActive()
    assert not win._hide_timer.isActive()


def test_static_overlay_states_settle_without_frame_timer(qt):
    win = Overlay()
    win.tray_only = False
    for show in (lambda: win.show_done('Inserted'), lambda: win.show_problem('silent_input')):
        show()
        for _ in range(20):
            win._animate()
        assert not win._tick.isActive()
        assert win._hide_timer.isActive()
    assert 'No microphone signal' in win.text
    assert 'Unmute' in win.text
    win.hide()


def test_waveform_attack_release_and_stale_decay():
    from voxd.ui.waveform import Waveform
    wave = Waveform()
    wave.push(0.01)  # -40dBFS speech is visible
    for _ in range(10):
        wave.step()
    assert wave.level > 0.25
    wave.push(float('nan'))
    assert wave.target == 0
    first = wave.level
    wave.step()
    assert 0 < wave.level < first
    wave.updated -= 5
    for _ in range(120):
        wave.step()
    assert wave.level < 0.001


def test_level_meter_stops_when_hidden(qt):
    from voxd.ui.theme import DARK
    from voxd.ui.widgets import LevelMeter
    win = LevelMeter(DARK)
    win.show()
    win.push(0.1)
    assert win._tick.isActive()
    win.hide()
    assert not win._tick.isActive()
    win.push(0.2)
    assert not win._tick.isActive()


def test_tray_states_render_distinctly_without_running_app(qt):
    from voxd.app import Application
    from voxd.ui.theme import DARK
    app = Application.__new__(Application)
    app.qt, app.palette, app._tray_level = qt, DARK, 0.6
    rendered = []
    for state in ('idle', 'loading', 'listening', 'thinking', 'problem'):
        app._state = state
        image = app._tray_icon().pixmap(32, 32).toImage()
        rendered.append(bytes(image.constBits()))
    assert len(set(rendered)) == 5


def test_problem_details_are_nonmodal_and_plain_text(qt):
    from voxd.problems import resolve
    from voxd.ui.problem_details import ProblemDetails
    from voxd.ui.theme import DARK
    win = ProblemDetails(resolve('silent_input'), DARK)
    win.show()
    assert not win.isModal()
    win.resize(380, 260)
    qt.processEvents()
    assert win.width() == 380
    win.close()


def test_recommendation_wraps_without_horizontal_scroll(wizard, qt):
    from PySide6.QtWidgets import QScrollArea
    wizard.resize(520, 430)
    wizard.stack.setCurrentIndex(2)
    wizard.show()
    qt.processEvents()
    scroll = wizard.stack.widget(2).findChild(QScrollArea)
    assert scroll.horizontalScrollBar().maximum() == 0


def test_plasma_tray_receives_problem_and_throttles_levels(qt):
    from voxd.app import Application
    from voxd.config import Config
    app = Application.__new__(Application)
    messages, icons, tips = [], [], []
    app.qt, app.cfg = qt, Config()
    app.session = SimpleNamespace(cfg=app.cfg, _loading_text=lambda: "")
    from voxd.ui.theme import DARK
    app.palette = DARK
    app.overlay = SimpleNamespace(tray_only=True)
    app._state, app._last_latency, app._last_icon_update = 'idle', 0.7, 0
    app._problem_action = SimpleNamespace(setText=lambda _: None, setEnabled=lambda _: None)
    app.tray = SimpleNamespace(setIcon=icons.append, setToolTip=tips.append,
                               showMessage=lambda *args: messages.append(args))
    for _ in range(20):
        app._on_state('listening', '', 0.03)
    assert len(icons) == 1
    assert 'Listening' in tips[-1] and '0.7s' in tips[-1]
    app._on_state('problem', 'silent_input', 0)
    assert messages[-1][0] == 'No microphone signal'
    assert 'Unmute' in messages[-1][1]


def test_picker_filters_languages_and_records_selection(wizard, qt):
    from voxd import catalog
    step = wizard.stack.widget(2)
    step.language.setCurrentIndex(1)
    qt.processEvents()
    ids = [step.combo.itemData(i) for i in range(step.combo.count())]
    assert 'moonshine-v2-tiny-en-int8' in ids
    assert 'fastconformer-de-ctc-int8' not in ids
    assert wizard.result()['language'] == 'en'
    step.combo.setCurrentIndex(ids.index('moonshine-v2-tiny-en-int8'))
    assert wizard.result()['asr'] == 'moonshine-v2-tiny-en-int8'
    assert all('en' in catalog.get(mid).languages for mid in ids)


def test_existing_settings_preserved(qt, monkeypatch):
    from voxd.config import Config
    cfg = Config()
    cfg.set('asr.model', 'moonshine-v2-tiny-en-int8')
    cfg.set('asr.language', 'en')
    cfg.set('edit.language', 'en')
    cfg.set('audio.device', 7)
    machine = SimpleNamespace(ram_mb=8192, best_gpu=None,
                              cpu=SimpleNamespace(logical_cores=8),
                              system={'os': 'linux'}, summary=lambda: [])
    monkeypatch.setattr('voxd.download.is_installed', lambda _: False)
    win = Wizard(machine=machine, inputs=[{'id': 7, 'label': 'Chosen mic'}], cfg=cfg)
    try:
        choices = win.result()
        assert choices['language'] == 'en'
        assert choices['asr'] == cfg.get('asr.model')
        assert choices['audio_device'] == 7
    finally:
        win.close()
