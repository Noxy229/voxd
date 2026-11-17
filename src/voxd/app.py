"""The application: Qt event loop, overlay, tray, and the daemon socket.

The dictation logic lives in session.py and knows nothing about Qt. This module
is the adapter between the two — it marshals the session's callbacks onto the
Qt thread, because touching widgets from a worker thread is a reliable way to
crash.
"""

from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import catalog, ipc, problems
from .config import Config, ensure_dirs
from .session import Callbacks, Session
from .ui import theme
from .ui.overlay import Overlay


def log(*parts):
    if sys.stderr is not None:
        print("[voxd]", *parts, file=sys.stderr, flush=True)


class Bridge(QObject):
    """Carries session events from worker threads onto the Qt thread."""
    state = Signal(str, str, float)
    result = Signal(object)
    command = Signal(object)
    task = Signal(object)


class Application:
    def __init__(self, argv: list[str]):
        ensure_dirs()
        self.cfg = Config.load()
        if self.cfg.problem:
            log(self.cfg.problem)

        self.qt = QApplication(argv)
        self.qt.setApplicationName("voxd")
        self.qt.setQuitOnLastWindowClosed(False)   # the overlay comes and goes

        self.palette = self._palette()
        self.overlay = Overlay(self.palette)

        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voxd-ui-work")
        self._state = "idle"
        self._last_latency = None
        self._last_problem = None
        self._last_icon_update = 0.0
        self._tray_level = 0.0
        self._details = None
        self._quitting = False
        self.bridge = Bridge()
        self.bridge.task.connect(lambda fn: fn(), Qt.QueuedConnection)
        self.bridge.state.connect(self._on_state, Qt.QueuedConnection)
        self.bridge.result.connect(self._on_result, Qt.QueuedConnection)
        self.bridge.command.connect(self._command, Qt.QueuedConnection)

        self.session = Session(self.cfg, Callbacks(
            on_state=lambda s, t, lv: self.bridge.state.emit(s, t, lv),
            on_result=lambda r: self.bridge.result.emit(r),
            on_log=log))

        self.tray = self._build_tray()
        self._update_tray()
        handlers = {name: (lambda n=name: self._dispatch(n)) for name in self._handlers()}
        self.server = ipc.Server(handlers, log=log)
        self.server.start()

        if sys.platform == "win32":
            self._background(self._apply_hotkeys)
        self.wizard = None
        if not self.cfg.get("setup.completed", False):
            QTimer.singleShot(0, self.open_setup)
        else:
            from .download import is_installed
            needed = [self.cfg.get("asr.model")]
            if self.cfg.get("edit.enabled") and self.cfg.get("edit.mode") == "llm":
                needed.append(self.cfg.get("edit.model"))
            if not all(is_installed(mid) for mid in needed):
                QTimer.singleShot(0, lambda: self._on_state("problem", "model_missing", 0))
                QTimer.singleShot(0, self.open_setup)
            else:
                self.session.preload()
        if self.cfg.problem:
            QTimer.singleShot(0, lambda: self._on_state("problem", "config_unreadable", 0))

    # ------------------------------------------------------------- theme
    def _palette(self):
        choice = self.cfg.get("ui.theme", "system")
        if choice == "dark":
            return theme.DARK
        if choice == "light":
            return theme.LIGHT
        return theme.detect_palette()

    # -------------------------------------------------------------- tray
    def _tray_icon(self) -> QIcon:
        dpr = self.qt.devicePixelRatio()
        pm = QPixmap(round(32 * dpr), round(32 * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.Antialiasing)
        state = self._state
        col = self.palette.warn if state == "problem" else self.palette.accent
        qp.setBrush(QColor(col if state != "idle" else self.palette.text_dim))
        qp.setPen(Qt.NoPen)
        if state == "problem":
            qp.drawRoundedRect(QRectF(14, 5, 4, 14), 2, 2)
            qp.drawEllipse(QRectF(14, 23, 4, 4))
        elif state in ("thinking", "loading"):
            qp.setPen(QColor(col))
            qp.setBrush(Qt.NoBrush)
            qp.drawArc(5, 5, 22, 22, 35 * 16, 275 * 16)
            if state == "loading":
                qp.drawEllipse(14, 14, 4, 4)
        else:
            heights = (8, 8, 8) if state == "idle" else (12, 24, 16)
            for i, h in enumerate(heights):
                if state == "listening":
                    h = 5 + h * max(0.08, self._tray_level)
                qp.drawRoundedRect(QRectF(6 + i * 8, 16 - h / 2, 4, h), 2, 2)
        qp.end()
        return QIcon(pm)

    def _model_title(self):
        model = catalog.get(self.session.cfg.get("asr.model"))
        return model.title if model else "Not configured"

    def _update_tray(self):
        if not self.tray:
            return
        self.tray.setIcon(self._tray_icon())
        status = {"idle": "Idle", "ready": "Ready", "loading": "Loading model…",
                  "sleeping": "Sleeping (model unloaded)",
                  "listening": "Listening", "thinking": "Processing", "done": "Ready",
                  "problem": "Needs attention", "cancelled": "Discarded"}.get(self._state, self._state)
        if self._state == "listening" and self.session._loading_text():
            status = "Listening · Loading model…"
        latency = f" · Last: {self._last_latency:.1f}s" if self._last_latency is not None else ""
        self.tray.setToolTip(f"voxd — {status}\n{self._model_title()}{latency}")

    def _build_tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log("no system tray available")
            return None
        tray = QSystemTrayIcon(self._tray_icon())
        tray.setToolTip("voxd")
        menu = QMenu()

        act_toggle = QAction(f"Dictate  ({self.cfg.get('hotkeys.toggle')})", menu)
        act_toggle.triggered.connect(lambda: self._control_action("toggle"))
        act_raw = QAction("Dictate raw", menu)
        act_raw.triggered.connect(lambda: self._control_action("raw-toggle"))
        act_setup = QAction("Settings…", menu)
        act_setup.triggered.connect(self.open_setup)
        act_release = QAction("Unload models", menu)
        act_release.triggered.connect(lambda: self._control_action("release"))
        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(self.quit)

        for a in (act_toggle, act_raw):
            menu.addAction(a)
        menu.addSeparator()
        for title, key in (("Self-correction", "edit.self_correct"),
                           ("Remove filler words", "edit.remove_fillers")):
            action = QAction(title, menu)
            action.setCheckable(True)
            action.setChecked(bool(self.cfg.get(key, True)))
            action.toggled.connect(lambda value, k=key: self._set_edit(k, value))
            menu.addAction(action)
        self._model_action = menu.addAction("Model: " + self._model_title())
        self._model_action.setEnabled(False)
        menu.addSeparator()
        menu.addAction(act_setup)
        menu.addAction(act_release)
        idle_menu = menu.addMenu("Unload after inactivity")
        idle_group = QActionGroup(idle_menu)
        idle_group.setExclusive(True)
        for title, seconds in (("Never", 0), ("1 min", 60), ("5 min", 300),
                               ("15 min", 900), ("60 min", 3600)):
            action = idle_menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(self.cfg.get("asr.idle_unload_sec", 300) == seconds)
            idle_group.addAction(action)
            action.triggered.connect(lambda checked, value=seconds: self._set_idle(value))
        menu.addSeparator()
        diagnostics = menu.addAction("Diagnostics…")
        diagnostics.triggered.connect(self.open_diagnostics)
        self._problem_action = menu.addAction("Last problem: None")
        self._problem_action.setEnabled(False)
        self._problem_action.triggered.connect(self.open_problem)
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_clicked)
        tray.show()
        return tray

    def _tray_clicked(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self._control_action("toggle")

    # ------------------------------------------------------ session events
    def _on_state(self, state: str, text: str, level: float):
        if state == "configured":
            if self.tray:
                self._model_action.setText("Model: " + self._model_title())
            self._update_tray()
            return
        # Late preload completion must not erase an active dictation.
        if state in ("loading", "ready") and self._state in ("listening", "thinking"):
            return
        previous = self._state
        self._state = state
        now = time.monotonic()
        if state != "listening" or previous != state or now - self._last_icon_update >= 0.125:
            self._tray_level = max(0.0, min(1.0, (level * 12) ** 0.5))
            self._update_tray()
            self._last_icon_update = now
        if state == "problem":
            self._last_problem = problems.resolve(text)
            if self.tray:
                self._problem_action.setText("Last problem: " + self._last_problem.title)
                self._problem_action.setEnabled(True)
                self.tray.showMessage(self._last_problem.title, self._last_problem.hint)
        if self.overlay.tray_only:
            return
        if state == "listening":
            self.overlay.push_level(level)
            if not self.overlay.isVisible() or self.overlay.state != "listening":
                self.overlay.show_listening(text)
            else:
                self.overlay.set_text(text)
        elif state == "thinking":
            self.overlay.show_thinking(text)
        elif state == "done":
            self.overlay.show_done(text)
        elif state == "cancelled":
            self.overlay.show_done("Discarded", hold_ms=700)
        elif state == "problem":
            self.overlay.show_problem(text)
        elif state in ("idle", "ready", "sleeping"):
            self.overlay.dismiss()

    def _on_result(self, result):
        self._last_latency = result.total_seconds
        self._update_tray()

    # ------------------------------------------------------------ windows
    def open_setup(self):
        if self.session.recording or self.session.status()["busy"]:
            self._on_state("problem", "Finish dictation before opening settings", 0)
            return
        if self.wizard is not None and self.wizard.isVisible():
            self.wizard.raise_()
            self.wizard.activateWindow()
            return
        # Hardware and microphone discovery can invoke subprocesses.
        self.session.suspended = True
        self._background(self._prepare_setup)

    def _prepare_setup(self):
        from . import audio, hardware
        try:
            machine = hardware.detect()
            inputs = audio.list_input_devices()
        except Exception:
            self.session.suspended = False
            raise
        self.bridge.task.emit(lambda: self._show_setup(machine, inputs))

    def _show_setup(self, machine, inputs):
        from .ui.wizard import Wizard
        if self._quitting or (self.wizard is not None and self.wizard.isVisible()):
            return
        self.wizard = Wizard(self.palette, machine=machine, inputs=inputs, cfg=self.cfg)
        self.wizard.finished.connect(self._setup_finished)
        self.wizard.closed.connect(lambda: setattr(self.session, "suspended", False))
        self.session.suspended = True
        self.wizard.show()

    def _setup_finished(self, choices: dict):
        from copy import deepcopy
        self.cfg = Config(deepcopy(self.cfg.data))
        for key, value in (("asr.model", choices.get("asr")),
                           ("asr.device", choices.get("asr_device")),
                           ("edit.model", choices.get("llm")),
                           ("edit.device", choices.get("llm_device"))):
            if value:
                self.cfg.set(key, value)
        device = choices.get("audio_device")
        self.cfg.set("audio.device", device if device is not None else "")
        self.cfg.set("edit.idle_unload_sec", 0)
        self.cfg.set("edit.enabled", True)
        self.cfg.set("edit.mode", "spelling")
        self.cfg.set("edit.model", "")
        self.cfg.set("asr.language", choices.get("language", "de"))
        self.cfg.set("edit.language", choices.get("language", "de"))
        self.cfg.set("setup.version", 3)
        self.cfg.set("setup.completed", True)
        cfg = self.cfg
        self._background(lambda: self._save_and_configure(cfg))
        if self.wizard:
            self.wizard.close()

    def _background(self, fn):
        if self._quitting:
            return
        def run():
            try:
                fn()
            except Exception as exc:
                log("background operation failed:", type(exc).__name__)
                self.bridge.state.emit("problem", "dictation_failed", 0)
        self._worker.submit(run)

    def _save(self, cfg):
        try:
            cfg.save()
        except OSError as exc:
            import errno
            code = "disk_full" if exc.errno == errno.ENOSPC else "config_save_failed"
            self.bridge.state.emit("problem", code, 0)

    def _save_and_configure(self, cfg):
        self._save(cfg)
        self.session.reconfigure(cfg)
        self._apply_hotkeys()

    def _apply_hotkeys(self):
        import shutil

        from . import hotkeys
        bindings = {k: self.cfg.get(f"hotkeys.{k}") for k in ("toggle", "raw", "cancel")}
        result = hotkeys.apply(bindings, shutil.which("voxctl") or "voxctl")
        if not result.ok:
            log(result.how, result.manual_hint)
            self.bridge.state.emit("problem", "hotkey_failed", 0)
        # Windows may register a fallback (e.g. when another program owns the
        # chord). Persist what is actually bound and say so.
        changed = {k: v for k, v in result.bound.items() if v and v != bindings.get(k)}
        if changed:
            from copy import deepcopy
            for key, value in changed.items():
                self.cfg.set(f"hotkeys.{key}", value)
            self._save(Config(deepcopy(self.cfg.data)))
            message = "Using " + ", ".join(changed.values())
            log("shortcut fallback:", message)
            if self.tray:
                tray = self.tray
                self.bridge.task.emit(lambda: tray.showMessage("Shortcut setup", message))

    def _set_idle(self, seconds):
        from copy import deepcopy
        self.cfg.set("asr.idle_unload_sec", seconds)
        self.session.set_idle_unload(seconds)
        snapshot = Config(deepcopy(self.cfg.data))
        self._background(lambda: self._save(snapshot))

    def _set_edit(self, key, value):
        from copy import deepcopy
        self.cfg.set(key, value)
        # These two flags are read live by the editing pass; do not unload models.
        self.session.cfg.set(key, value)
        snapshot = Config(deepcopy(self.cfg.data))
        self._background(lambda: self._save(snapshot))

    def _control_action(self, name):
        if name in ("toggle", "raw-toggle", "start") and not self.session.recording:
            if not self.session.status()["busy"] and not self.session.suspended:
                self._on_state("listening", "", 0)
        def run():
            actions = {"toggle": lambda: self.session.toggle(False),
                       "raw-toggle": lambda: self.session.toggle(True),
                       "start": self.session.start, "stop": self.session.stop,
                       "cancel": self.session.cancel, "release": self.session.release,
                       "insert-raw": self.session.insert_last_raw}
            result = actions[name]()
            if name == "release" and result:
                self.bridge.state.emit("sleeping", "", 0)
        self._background(run)

    def open_problem(self):
        if self._last_problem:
            self._show_details(self._last_problem)

    def _show_details(self, problem):
        from .ui.problem_details import ProblemDetails
        if self._details:
            self._details.close()
        self._details = ProblemDetails(problem, self.palette)
        def act(action):
            if action == "open_settings":
                self.open_setup()
            elif action == "retry":
                self._control_action("toggle")
            elif action == "copy_command":
                command = ("sudo pacman -S wl-clipboard" if problem == problems.REGISTRY["wl_clipboard_missing"]
                           else "systemctl status ydotoold")
                self.qt.clipboard().setText(command)
        self._details.action_requested.connect(act)
        self._details.show()

    def open_diagnostics(self):
        def probe():
            available = self.session.injector.available()
            details = tuple(f"{key}: {'available' if value else 'unavailable'}"
                            for key, value in available.items())
            problem = problems.Problem("Diagnostics", "Input integration availability.", details, "open_log")
            self.bridge.task.emit(lambda: self._show_details(problem))
        self._background(probe)

    # ---------------------------------------------------------- lifecycle
    def _dispatch(self, name):
        request = {"name": name, "done": threading.Event(), "reply": "error: timed out"}
        self.bridge.command.emit(request)
        if not request["done"].wait(10):
            request["done"].set()
        return request["reply"]

    def _command(self, request):
        if request["done"].is_set():
            return
        if request["name"] in ("release", "reload"):
            def run():
                try:
                    if request["name"] == "reload":
                        request["reply"] = self.reload()
                    else:
                        released = self.session.release()
                        request["reply"] = "ok" if released else "busy"
                        if released:
                            self.bridge.state.emit("sleeping", "", 0)
                finally:
                    request["done"].set()
            self._background(run)
            return
        try:
            request["reply"] = self._handlers()[request["name"]]()
        except Exception as e:
            request["reply"] = f"error: {e}"
        finally:
            request["done"].set()

    def _handlers(self) -> dict:
        handlers = {name: (lambda n=name: (self._control_action(n), "ok")[1])
                    for name in ("toggle", "raw-toggle", "start", "stop", "cancel", "insert-raw", "release")}
        handlers.update(status=self.session.status,
                        reload=lambda: (self._background(self.reload), "ok")[1],
                        setup=lambda: (self.open_setup(), "ok")[1],
                        quit=lambda: (QTimer.singleShot(0, self.quit), "ok")[1])
        return handlers

    def reload(self) -> str:
        cfg = Config.load()
        if cfg.problem:
            return cfg.problem
        if not self.session.reconfigure(cfg):
            return "busy: finish dictation/model loading before reload"
        self.cfg = cfg
        return "ok"

    def quit(self):
        self._quitting = True
        self.overlay.hide()
        if self.wizard:
            self.wizard.stop_monitor()
            self.wizard.close()
        def close():
            if sys.platform == "win32":
                from . import hotkeys
                hotkeys.remove({})
            self.server.stop()
            self.session.close()
            self.bridge.task.emit(self.qt.quit)
        self._worker.submit(close)
        self._worker.shutdown(wait=False)

    def run(self) -> int:
        return self.qt.exec()
