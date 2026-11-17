"""Isolated Linux footprint and Session latency probe (requires espeak/ffmpeg).

Run with PYTHONPATH=src QT_QPA_PLATFORM=offscreen python tools/measure_background.py.
The installed model directory is only read through a temporary symlink.
"""
import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from unittest.mock import patch


def main():
    with tempfile.TemporaryDirectory(prefix='vxr.', dir='/tmp') as root:
        root = Path(root)
        for key in ('CONFIG', 'STATE', 'DATA', 'CACHE'):
            os.environ[f'XDG_{key}_HOME'] = str(root / key.lower())
        os.environ['XDG_RUNTIME_DIR'] = str(root)
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        models = root / 'data/voxd/models'
        models.mkdir(parents=True)
        model_id = 'parakeet-tdt-0.6b-v3-int8'
        (models / model_id).symlink_to(Path.home() / '.local/share/voxd/models' / model_id,
                                      target_is_directory=True)
        subprocess.run(['espeak', '-v', 'de', '-s', '130', '-w', str(root / 'speech.wav'),
                        'Wir treffen uns morgen um zehn Uhr.'], check=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(root / 'speech.wav'),
                        '-ar', '16000', '-ac', '1', str(root / 'pcm.wav')], check=True)
        with wave.open(str(root / 'pcm.wav')) as source:
            pcm = source.readframes(source.getnframes())
        from PySide6.QtCore import QTimer

        from voxd.app import Application
        from voxd.config import Config
        from voxd.session import Session
        cfg = Config()
        cfg.set('setup.completed', True)
        cfg.set('asr.idle_unload_sec', 2)
        cfg.save()
        # Pause only startup preload to sample the fully constructed UI first.
        with patch.object(Session, 'preload'):
            app = Application(['voxd-footprint'])
        session = app.session
        session.inject_enabled = False
        def rss():
            pages = int(Path('/proc/self/statm').read_text().split()[1])
            return round(pages * os.sysconf('SC_PAGE_SIZE') / 1024**2, 1)
        def settle():
            deadline = time.monotonic() + 30
            while session._workers and time.monotonic() < deadline:
                app.qt.processEvents()
                time.sleep(.01)
            assert not session._workers
        report = {'audio_seconds': len(pcm) / 32000, 'rss_before_load_mib': rss(),
                  'cpu': sorted(os.sched_getaffinity(0)), 'machine': subprocess.check_output(
                      ['lscpu'], text=True)}
        session.preload()
        settle()
        report['rss_loaded_mib'] = rss()
        session.set_idle_unload(0)
        class Recorder:
            error = ''
            def __init__(self, *a, **kw):
                pass
            def start(self):
                pass
            def stop(self):
                return pcm
        def dictate():
            done = threading.Event()
            original = session.cb.on_result
            session.cb.on_result = lambda r: (original(r), done.set())
            started = time.monotonic()
            with patch('voxd.audio.Recorder', Recorder):
                session.start()
                # Feed a complete recording at its real-time speaking duration.
                time.sleep(len(pcm) / 32000)
                session.stop()
                assert done.wait(30)
            settle()
            session.cb.on_result = original
            assert session.last.ok, session.last
            return {'keypress_to_text_sec': round(time.monotonic() - started, 3),
                    'release_to_text_sec': round(session.last.total_seconds, 3),
                    'text': session.last.final}
        report['warm'] = dictate()
        session.set_idle_unload(2)
        deadline = time.monotonic() + 15
        while session._engine is not None and time.monotonic() < deadline:
            app.qt.processEvents()
            time.sleep(.01)
        with session._control:
            assert session._engine is None and session.spelling._spell is None
            report['rss_unloaded_trimmed_mib'] = rss()
        # Let queued completion/dismissal events finish before sampling idle.
        QTimer.singleShot(500, app.qt.quit)
        app.qt.exec()
        started_cpu = time.process_time()
        started_wall = time.monotonic()
        QTimer.singleShot(30_000, app.qt.quit)
        app.qt.exec()
        report['idle_cpu_30s_percent'] = round(
            100 * (time.process_time() - started_cpu) / (time.monotonic() - started_wall), 3)
        report['cold'] = dictate()
        app.server.stop()
        session.close()
        app._worker.shutdown()
        app.overlay.close()
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
