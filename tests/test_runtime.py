import threading
from types import SimpleNamespace

from voxd import catalog
from voxd.config import Config
from voxd.session import Session


def test_compact_defaults_and_residency():
    cfg = Config()
    assert cfg.get('edit.model') == ''
    assert cfg.get('edit.mode') == 'spelling'
    assert cfg.get('edit.idle_unload_sec') == 0
    machine = SimpleNamespace(ram_mb=32768, best_gpu=None,
                              cpu=SimpleNamespace(logical_cores=16))
    assert catalog.recommend(machine).llm is None


def test_preload_warms_recogniser_and_dictionary(monkeypatch):
    session = Session(Config(), inject_enabled=False)
    ready = threading.Event()
    monkeypatch.setattr(session, '_get_engine', lambda: SimpleNamespace(load=lambda: None))
    monkeypatch.setattr(session.spelling, 'load', lambda: ready.set())
    session.preload()
    assert ready.wait(1), 'editing model must load before the first recording'
    session.redactor.close()


def test_busy_session_rejects_new_recording(monkeypatch):
    from voxd import audio
    session = Session(Config(), inject_enabled=False)
    session._busy = True
    def forbidden(*a, **kw):
        raise AssertionError('must not open microphone during insertion')
    monkeypatch.setattr(audio, 'Recorder', forbidden)
    session.start()
    assert not session.recording
    session._busy = False
    session.close()


def test_close_waits_for_warmup_and_unloads(monkeypatch):
    session = Session(Config(), inject_enabled=False)
    loaded, unloaded = [], []
    engine = SimpleNamespace(load=lambda: loaded.append(True),
                             unload=lambda: unloaded.append(True))
    monkeypatch.setattr(session, '_get_engine', lambda: engine)
    session._engine = engine
    monkeypatch.setattr(session.redactor, 'ensure', lambda: True)
    session.preload()
    session.close()
    assert unloaded
    assert not session._workers
    assert not session.redactor._watch.is_alive()


def test_punctuation_commands_preserve_question_and_newline():
    from voxd.redact import spoken_punctuation
    assert spoken_punctuation('Kannst du mir die Datei schicken Fragezeichen neue Zeile Danke') == (
        'Kannst du mir die Datei schicken?\nDanke')
    assert spoken_punctuation('Das bringt es auf den Punkt.') == 'Das bringt es auf den Punkt.'


def test_editor_cannot_silently_remove_question_or_requested_line_breaks(monkeypatch):
    cfg = Config()
    cfg.set("edit.mode", "llm")
    session = Session(cfg, inject_enabled=False)
    monkeypatch.setattr(type(session.redactor), 'enabled', property(lambda _: True))
    monkeypatch.setattr(session.redactor, 'edit', lambda raw: 'Die Datei schicken.')
    try:
        out, note, _ = session._edit(
            'Kannst du mir die Datei schicken Fragezeichen neue Zeile Danke')
        assert out == 'Kannst du mir die Datei schicken?\nDanke'
        assert 'removed a question' in note
    finally:
        session.close()


def test_engine_cache_changes_with_language_and_model(monkeypatch):
    session = Session(Config(), inject_enabled=False)
    created, unloaded = [], []
    def build(name, directory, **kw):
        engine = SimpleNamespace(unload=lambda: unloaded.append(True))
        created.append((name, directory, kw))
        return engine
    monkeypatch.setattr('voxd.session.build_engine', build)
    try:
        first = session._get_engine()
        assert session._get_engine() is first
        session.cfg.set('asr.language', 'en')
        assert session._get_engine() is not first
        session.cfg.set('asr.model', 'canary-180m-flash-int8')
        session._get_engine()
        assert created[-1][2]['model'].id == 'canary-180m-flash-int8'
        assert created[-1][2]['language'] == 'en'
        assert len(unloaded) == 2
    finally:
        session.close()


def wait_workers(session):
    import time
    deadline = time.monotonic() + 3
    while session._workers and time.monotonic() < deadline:
        time.sleep(.005)
    assert not session._workers


def test_settings_queued_during_preload(monkeypatch):
    from copy import deepcopy
    session = Session(Config(), inject_enabled=False)
    started, proceed = threading.Event(), threading.Event()
    engine = SimpleNamespace(loaded=False, unload=lambda: None)
    def load():
        started.set()
        assert proceed.wait(2)
        engine.loaded = True
    engine.load = load
    monkeypatch.setattr(session, '_get_engine', lambda: engine)
    monkeypatch.setattr(session.spelling, 'load', lambda: None)
    session.preload()
    assert started.wait(1)
    cfg = Config(deepcopy(session.cfg.data))
    cfg.set('asr.model', 'moonshine-v2-tiny-en-int8')
    cfg.set('edit.enabled', False)
    assert not session.reconfigure(cfg)
    assert session.cfg.get('asr.model') != cfg.get('asr.model')
    proceed.set()
    wait_workers(session)
    assert session.cfg is cfg
    session.close()


def test_idle_timer_unloads_and_cold_recording_retains_audio(monkeypatch):
    import time

    from voxd import audio
    from voxd.engines import Transcript
    states, received, engines, trims = [], [], [], []
    slept = threading.Event()
    done = threading.Event()
    from voxd.session import Callbacks
    def state(name, text, level):
        states.append((name, text))
        if name == 'sleeping':
            slept.set()
    cfg = Config()
    cfg.set('asr.idle_unload_sec', .03)
    session = Session(cfg, Callbacks(on_state=state, on_result=lambda r: done.set(),
                                     on_log=lambda _: None), inject_enabled=False)
    pcm = b'\x00\x10' * 16000
    class Recorder:
        error = ''
        def __init__(self, *a, **kw):
            pass
        def start(self):
            pass
        def stop(self):
            return pcm
    class Engine:
        loaded = False
        def load(self):
            time.sleep(.02)
            self.loaded = True
        def unload(self):
            self.loaded = False
        def transcribe(self, data):
            self.load()
            received.append(data)
            return Transcript('Hallo.', 1, .01, 'fake', 'cpu')
    def build(*a, **kw):
        engine = Engine()
        engines.append(engine)
        return engine
    monkeypatch.setattr('voxd.session.build_engine', build)
    monkeypatch.setattr('voxd.session._trim_memory', lambda: trims.append(True))
    monkeypatch.setattr(audio, 'Recorder', Recorder)
    monkeypatch.setattr(session.spelling, 'load', lambda: setattr(session.spelling, '_spell', {'hallo'}))
    session.preload()
    assert slept.wait(2)
    assert session._engine is None and session.spelling._spell is None
    assert trims
    session.start()
    assert ('listening', 'Loading model…') in states
    time.sleep(.08)
    assert session.recording and engines[-1].loaded
    session.stop()
    assert done.wait(2)
    assert received == [pcm]
    assert session._recorder is None
    session.close()


def test_never_unload_and_timer_cancel_on_close(monkeypatch):
    session = Session(Config(), inject_enabled=False)
    session._engine = SimpleNamespace(loaded=True, unload=lambda: None)
    session.set_idle_unload(0)
    assert session._idle_timer is None
    session.set_idle_unload(60)
    timer = session._idle_timer
    assert timer is not None
    session.close()
    assert timer.finished.is_set()
