import array

import pytest

from voxd import audio, problems


def test_registry_has_actionable_transcript_free_guidance():
    for code, problem in problems.REGISTRY.items():
        assert problem.title and problem.explanation and problem.steps, code
        assert problem.hint == problem.steps[0]
        assert problem.action in {"open_settings", "open_log", "retry", "copy_command"}


@pytest.mark.parametrize('text,code', [
    ('Too short', 'too_short'), ('Nothing recognised', 'nothing_recognised'),
    ('Cannot record: permission denied', 'microphone_permission'),
    ('Cannot record: device busy', 'device_busy'),
    ('Cannot record: no input', 'no_microphone'),
])
def test_legacy_messages(text, code):
    assert problems.resolve(text) == problems.REGISTRY[code]


@pytest.mark.parametrize('available,expected', [
    ({}, 'wl_clipboard_missing'),
    ({'wl-copy': True}, 'ydotoold_missing'),
    ({'wl-copy': True, 'ydotoold running': True}, 'uinput_permission'),
])
def test_wayland_guidance(monkeypatch, available, expected):
    from voxd.inject import linux
    monkeypatch.setattr(problems.sys, 'platform', 'linux')
    monkeypatch.setattr(linux, 'WAYLAND', True)
    monkeypatch.setattr(linux, 'availability', lambda: available)
    monkeypatch.setattr(problems.os.path, 'exists', lambda _: True)
    monkeypatch.setattr(problems.os, 'access', lambda *_: False)
    assert problems.injection_problem() == expected


def test_rms_is_not_peak_and_ignores_partial_sample():
    pcm = array.array('h', [16384, 0, 0, 0]).tobytes()
    assert audio.peak(pcm) == 0.5
    assert audio.rms(pcm) == 0.25
    assert audio.rms(pcm + b'\x01') == 0.25
    assert audio.rms(b'') == 0


def test_engine_errors():
    assert problems.engine_problem('No such file') == 'model_missing'
    assert problems.engine_problem('corrupt weights') == 'model_missing'
    assert problems.engine_problem('runtime failed') == 'engine_load_failed'
