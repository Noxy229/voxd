from types import SimpleNamespace

import pytest

from voxd.hotkeys import windows


@pytest.mark.parametrize("accelerator,vk", [
    ("Ctrl+7", ord("7")), ("F1", 0x70), ("F24", 0x87),
    ("Up", 0x26), ("Space", 0x20), ("Pause", 0x13),
    ("Insert", 0x2D), ("Home", 0x24), ("End", 0x23),
    ("PageUp", 0x21), ("PageDown", 0x22), ("NumPad3", 0x63),
])
def test_parse_named_keys(accelerator, vk):
    assert windows.parse(accelerator)[1] == vk


@pytest.mark.parametrize("accelerator", ["Win+H", "Super+Alt+H", "Win+Alt+H"])
def test_rejects_windows_voice_typing_chords(accelerator):
    with pytest.raises(ValueError, match="reserved by Windows"):
        windows.parse(accelerator)


def test_punctuation_uses_vk_key_scan(monkeypatch):
    monkeypatch.setattr(windows, "user32", SimpleNamespace(VkKeyScanW=lambda _: 0x010D))
    mods, vk = windows.parse("Ctrl+!")
    assert vk == 0x0D
    assert mods & windows.MOD_SHIFT


def test_register_uses_and_reports_first_available_fallback():
    calls = []

    class API:
        def RegisterHotKey(self, hwnd, ident, modifiers, vk):
            calls.append((modifiers, vk))
            return True

    chosen, errors = windows._register("toggle", "Win+H", 1, API())
    assert chosen == "Ctrl+Alt+Space"
    assert errors == ["Win+H is reserved by Windows voice typing"]
    assert len(calls) == 1  # reserved chord never reaches RegisterHotKey


def test_fallback_after_conflict():
    class API:
        def __init__(self): self.calls = []
        def RegisterHotKey(self, hwnd, ident, modifiers, vk):
            self.calls.append(vk)
            return len(self.calls) == 2

    api = API()
    chosen, errors = windows._register("toggle", "Ctrl+Alt+Space", 1, api)
    assert chosen == "Ctrl+Alt+F9"
    assert errors == ["Ctrl+Alt+Space is already taken"]


def test_windows_config_defaults_and_exact_legacy_migration(tmp_path, monkeypatch):
    from voxd import config

    monkeypatch.setattr(config, "IS_WINDOWS", True)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    defaults = config.Config()
    assert defaults.get("hotkeys.toggle") == "Ctrl+Alt+Space"
    assert defaults.get("hotkeys.raw") == "Ctrl+Alt+Shift+Space"
    assert defaults.get("hotkeys.cancel") == "Ctrl+Alt+Pause"

    config.CONFIG_PATH.write_text(
        '[hotkeys]\ntoggle = "Super+H"\nraw = "Super+Shift+H"\n'
        'cancel = "Super+Alt+H"\n', encoding="utf-8")
    loaded = config.Config.load()
    assert loaded.get("hotkeys") == config.WINDOWS_HOTKEYS
    config.CONFIG_PATH.write_text('[hotkeys]\ntoggle = "Ctrl+F8"\n', encoding="utf-8")
    assert config.Config.load().get("hotkeys.toggle") == "Ctrl+F8"
