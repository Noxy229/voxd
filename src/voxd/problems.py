"""Stable problem codes and transcript-free, actionable UI guidance.

Resolution never probes the system. Run injection_problem on a worker thread.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    title: str
    explanation: str
    steps: tuple[str, ...]
    action: str = "open_settings"

    @property
    def hint(self):
        return self.steps[0]


def _p(title, explanation, *steps, action="open_settings"):
    return Problem(title, explanation, steps, action)


REGISTRY = {
    "no_microphone": _p("Microphone unavailable", "The selected input could not be opened.",
                        "Choose an available microphone in Settings.",
                        "Check the cable and the system's default recording device."),
    "device_busy": _p("Microphone busy", "Another application has exclusive access to this input.",
                      "Close other recording applications and retry.",
                      "Select a different input in Settings."),
    "microphone_permission": _p("Microphone access denied", "The system blocked recording access.",
                                "Allow microphone access in system privacy settings.",
                                "On Windows: Settings → Privacy & security → Microphone → allow desktop apps.",
                                "On Linux: check the input in Plasma System Settings → Sound."),
    "silent_input": _p("No microphone signal", "The input is muted or its gain is too low.",
                       "Unmute the microphone and raise input volume.",
                       "Use Settings → Microphone to test the selected input."),
    "too_short": _p("Recording too short", "Less than a third of a second was recorded.",
                    "Speak for a little longer, then finish dictation.", action="retry"),
    "nothing_recognised": _p("Nothing recognised", "Audio arrived but no words were recognised.",
                             "Speak closer to the microphone and try again.",
                             "Check the microphone test in Settings.", action="retry"),
    "model_missing": _p("Speech model needs setup", "Model files are missing or damaged.",
                        "Run Settings to download the speech model again.",
                        "Check free disk space before retrying."),
    "model_loading": _p("Models still loading", "The speech engine is preparing its weights.",
                        "Wait for Ready in the tray, then retry.", action="retry"),
    "engine_load_failed": _p("Speech engine unavailable", "The speech engine could not load or run.",
                             "Open Settings and check the installed speech model.",
                             "Open the log for the failing component.", action="open_log"),
    "injection_failed": _p("Could not type", "Automatic insertion failed.",
                           "Try manual paste, then check Diagnostics.",
                           "On Windows, run the target application without administrator privileges.",
                           action="open_log"),
    "clipboard_only": _p("Text copied to clipboard", "Automatic typing failed; your text is ready to paste.",
                         "Press Ctrl+V in the target field.",
                         "On Plasma Wayland, check ydotoold and /dev/uinput access.", action="open_log"),
    "wl_clipboard_missing": _p("Wayland clipboard unavailable", "wl-clipboard is required to paste text.",
                               "Install wl-clipboard, then retry dictation.",
                               "On CachyOS: sudo pacman -S wl-clipboard", action="copy_command"),
    "ydotoold_missing": _p("Typing service unavailable", "ydotoold is not running or ydotool is missing.",
                           "Start your distribution's ydotoold service.",
                           "On CachyOS, install ydotool and check systemctl status ydotoold.",
                           "Paste manually with Ctrl+V if text was copied.", action="copy_command"),
    "uinput_permission": _p("Input device access denied", "ydotool needs access to /dev/uinput.",
                            "Check ydotoold service permissions for /dev/uinput.",
                            "Use your distribution's udev setup; log out and back in after group changes.",
                            "Paste manually with Ctrl+V if text was copied.", action="open_log"),
    "hotkey_failed": _p("Shortcut unavailable", "A shortcut could not be registered.",
                        "Choose an unused shortcut in system keyboard settings.",
                        "On Plasma: Keyboard → Shortcuts → add voxd's application launchers.",
                        "Use Dictate from the tray while resolving the shortcut."),
    "disk_full": _p("Not enough disk space", "The download or settings could not be saved.",
                    "Free space on the model and configuration drive, then retry.", action="retry"),
    "download_failed": _p("Download failed", "The speech model download did not finish.",
                          "Check the connection and retry Finish in Settings."),
    "config_unreadable": _p("Settings could not be read", "voxd is using default settings.",
                            "Open the log and check the configuration file's permissions and TOML syntax.",
                            "Run Settings to save a working configuration.", action="open_log"),
    "config_save_failed": _p("Settings could not be saved", "The configuration write failed.",
                             "Check free space and configuration directory permissions.", action="open_log"),
    "dictation_failed": _p("Dictation failed", "The dictation could not be completed.",
                           "Retry dictation; open the log if it fails again.", action="retry"),
}

# Legacy callback strings remain readable, without displaying exception payloads.
LEGACY = {"Too short": "too_short", "Nothing recognised": "nothing_recognised",
          "Microphone muted or gain too low": "silent_input",
          "Could not type — text is in the clipboard": "clipboard_only",
          "Dictation failed": "dictation_failed"}


def resolve(code_or_text: str) -> Problem:
    code = LEGACY.get(code_or_text, code_or_text)
    if code.startswith("Cannot record:"):
        code = recording_problem(code)
    return REGISTRY.get(code, _p(code_or_text or "Needs attention", "voxd needs your attention.",
                                "Open Diagnostics from the tray for details.", action="open_log"))


def recording_problem(error: str) -> str:
    value = error.lower()
    if any(word in value for word in ("permission", "denied", "privacy")):
        return "microphone_permission"
    if any(word in value for word in ("busy", "exclusive", "in use")):
        return "device_busy"
    return "no_microphone"


def engine_problem(error: str) -> str:
    if any(word in error.lower() for word in ("missing", "not found", "no such file", "corrupt",
                                              "unknown model")):
        return "model_missing"
    return "engine_load_failed"


def injection_problem() -> str:
    if sys.platform == "win32":
        return "clipboard_only"
    from .inject import linux
    if not linux.WAYLAND:
        return "clipboard_only"
    available = linux.availability()
    if not available.get("wl-copy"):
        return "wl_clipboard_missing"
    if not available.get("ydotoold running"):
        return "ydotoold_missing"
    # A service can own uinput while the client cannot; do not blame the client
    # merely because its uid cannot open the device directly.
    if os.path.exists("/dev/uinput") and not os.access("/dev/uinput", os.W_OK):
        return "uinput_permission"
    return "clipboard_only"
