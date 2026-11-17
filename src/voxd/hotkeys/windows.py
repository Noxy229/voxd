"""Global shortcuts on Windows via RegisterHotKey.

Unlike Wayland, Windows lets an application claim a global hotkey directly, so
there is no config file to write and no compositor to ask. The daemon runs its
own message loop on a dedicated thread and posts the actions back.

NOT YET TESTED ON REAL HARDWARE.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading

from . import BindResult

user32 = ctypes.WinDLL("user32", use_last_error=True) if hasattr(ctypes, "WinDLL") else None

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
         "shift": MOD_SHIFT, "super": MOD_WIN, "win": MOD_WIN,
         "windows": MOD_WIN, "meta": MOD_WIN}

# Microsoft assigns Win+H to voice typing and Win+Alt+H to its keyboard focus.
RESERVED = {"super+h", "win+h", "windows+h", "meta+h",
            "super+alt+h", "win+alt+h", "windows+alt+h", "meta+alt+h"}
_RESERVED_PARTS = {tuple(sorted(value.split("+"))) for value in RESERVED}
# Ordered per-action retries; all avoid the Windows-logo-key namespace, and no
# chain contains another action's default (that would steal its shortcut).
FALLBACKS = {
    "toggle": ("Ctrl+Alt+Space", "Ctrl+Alt+F9", "Ctrl+Alt+F8"),
    "raw": ("Ctrl+Alt+Shift+Space", "Ctrl+Alt+Shift+F9", "Ctrl+Alt+Shift+F8"),
    "cancel": ("Ctrl+Alt+Pause", "Ctrl+Alt+F10", "Ctrl+Alt+Shift+F10"),
}


def _register(action: str, accel: str, hotkey_id: int, api):
    errors = []
    candidates = [accel] + [v for v in FALLBACKS.get(action, ()) if v.lower() != accel.lower()]
    for candidate in dict.fromkeys(candidates):
        try:
            mods, vk = parse(candidate)
        except ValueError as e:
            errors.append(str(e))
            continue
        if api.RegisterHotKey(None, hotkey_id, mods, vk):
            return candidate, errors
        errors.append(f"{candidate} is already taken")
    return None, errors


def describe() -> str:
    return "Windows (registered directly with RegisterHotKey)"


def parse(accel: str) -> tuple[int, int]:
    """'Super+Shift+H' -> (modifier mask, virtual key code)."""
    parts = tuple(sorted(p.strip().lower() for p in accel.split("+")))
    if parts in _RESERVED_PARTS:
        raise ValueError(f"{accel} is reserved by Windows voice typing")
    mods, key = 0, None
    for part in (p.strip().lower() for p in accel.split("+")):
        if part in _MODS:
            mods |= _MODS[part]
        else:
            key = part
    if not key:
        raise ValueError(f"no key in accelerator: {accel}")
    if key.isdigit() and len(key) == 1:
        vk = ord(key)
    elif len(key) == 1 and key.isalpha():
        vk = ord(key.upper())
    elif key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if not 1 <= number <= 24:
            raise ValueError(f"unsupported key: {key}")
        vk = 0x70 + number - 1
    else:
        named = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
                 "escape": 0x1B, "esc": 0x1B, "pause": 0x13, "insert": 0x2D,
                 "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
                 "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
        if key in named:
            vk = named[key]
        elif ((key.startswith("numpad") and key[6:] in "0123456789" and len(key) == 7)
              or (key.startswith("num") and key[3:] in "0123456789" and len(key) == 4)):
            vk = 0x60 + int(key[-1])
        else:
            scan = user32.VkKeyScanW(ord(key)) if user32 is not None and len(key) == 1 else -1
            if scan == -1:
                raise ValueError(f"unsupported key: {key}")
            vk = scan & 0xFF
            state = (scan >> 8) & 0xFF
            mods |= (MOD_SHIFT if state & 1 else 0) | (MOD_CONTROL if state & 2 else 0) | (MOD_ALT if state & 4 else 0)
    return mods | MOD_NOREPEAT, vk


class HotkeyThread(threading.Thread):
    """Owns the message loop. RegisterHotKey binds to the calling thread, so
    registration and the loop have to live together."""

    def __init__(self, bindings: dict[str, str], on_action, api=None):
        super().__init__(daemon=True)
        self.bindings = bindings
        self.on_action = on_action
        self.api = api or user32
        self.bound: dict[str, str] = {}
        self.failed: dict[str, str] = {}
        self.fallbacks: dict[str, str] = {}
        self._ready = threading.Event()
        self._stop_requested = False
        self._native_thread_id = None

    def run(self):
        self._native_thread_id = threading.get_native_id()
        ids = {}
        for i, (action, accel) in enumerate(self.bindings.items(), start=1):
            candidate, errors = _register(action, accel, i, self.api)
            if candidate:
                ids[i] = action
                self.bound[action] = candidate
                if candidate != accel:
                    self.fallbacks[action] = f"{accel} unavailable; using fallback {candidate}"
            else:
                self.failed[action] = "; ".join(errors)
        self._ready.set()

        msg = wt.MSG()
        while not self._stop_requested and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                action = ids.get(msg.wParam)
                if action:
                    try:
                        self.on_action(action)
                    except Exception:
                        pass
        for i in ids:
            self.api.UnregisterHotKey(None, i)

    def wait_ready(self, timeout=5):
        self._ready.wait(timeout)

    def stop(self):
        self._stop_requested = True
        if self._native_thread_id is not None:
            self.api.PostThreadMessageW(self._native_thread_id, 0x0012, 0, 0)  # WM_QUIT


_thread: HotkeyThread | None = None


def apply(bindings: dict[str, str], command: str = "voxctl") -> BindResult:
    """`command` is unused here — Windows calls back in-process instead of
    spawning voxctl, which is faster and avoids a console window flashing."""
    global _thread
    from .. import ipc

    def dispatch(action):
        ipc.send({"toggle": "toggle", "raw": "raw-toggle",
                  "cancel": "cancel"}.get(action, "toggle"))

    if _thread is not None:
        _thread.stop()
        _thread.join(timeout=6)
    _thread = HotkeyThread(bindings, dispatch)
    _thread.start()
    _thread.wait_ready()
    if _thread.failed:
        detail = "; ".join(f"{k}: {v}" for k, v in _thread.failed.items())
        return BindResult(False, "some shortcuts could not be registered", detail, _thread.bound)
    how = "registered with Windows"
    if _thread.fallbacks:
        how += "; " + "; ".join(_thread.fallbacks.values())
    return BindResult(True, how, bound=_thread.bound)


def remove(bindings: dict[str, str], command: str = "voxctl") -> BindResult:
    global _thread
    if _thread is not None:
        _thread.stop()
        _thread.join(timeout=6)
        _thread = None
        return BindResult(True, "unregistered")
    return BindResult(False, "nothing registered")
