# voxd

Offline dictation for Linux and Windows, with lightweight spelling correction.
Speech recognition weights are downloaded during installation. Dictation and
correction run locally afterwards.

## Installation

The standard installation opens a keyboard-first terminal UI, detects your
operating system and hardware, and downloads the matching package from the
[latest release](https://github.com/Noxy229/voxd/releases/latest). No account is
needed. You can also download installers directly from
[Releases](https://github.com/Noxy229/voxd/releases).

### Standard command — Linux

```bash
curl -fsSL https://raw.githubusercontent.com/Noxy229/voxd/main/install | bash
```

### Standard command — Windows PowerShell

```powershell
curl.exe -fsSL https://raw.githubusercontent.com/Noxy229/voxd/main/install -o "$env:TEMP\voxd-install.cmd"
if ($LASTEXITCODE -eq 0) { & "$env:TEMP\voxd-install.cmd" }
```

Both commands use **the same bootstrap URL**. It detects Linux versus Windows,
fetches the right release package and checks its SHA-256 checksum before running
it. Linux uses Bash; native Windows uses CMD/PowerShell. `curl` downloads the
bootstrap; the operating system's interpreter executes it. On Windows with Git
Bash, the Linux-style command also detects Windows and dispatches to its native
terminal installer. Windows packages currently support x64 only.

The dashboard shows CPU/RAM/GPU detection, model selection, dictionary language
and autostart choices alongside the current stage and live subprocess output.
Tab/Shift+Tab changes focus, arrows and Enter select options, Space toggles
checkboxes, S starts, R retries after failure, and Q requests cancellation.
Panels stack on narrow terminals; status and action buttons remain visible.

### Direct downloads / source installation

- **Linux:** download `voxd-linux.run` from Releases, then run `bash voxd-linux.run`.
- **Windows:** download `voxd-terminal-setup-x64.exe`, or extract
  `voxd-terminal-installer.zip` and run `Install.cmd`.
- **Source checkout:** run `./install.sh` on Linux, or `install.ps1` on Windows.

Internet is needed for the initial package and speech-weight downloads.
Minimal Python/venv/Textual bootstrapping happens before the dashboard opens;
the application, remaining system packages and speech weights install after
pressing S. On Linux, Python/venv itself may need a preliminary system-package
step if absent. Models remain usable offline afterwards.

The Linux dashboard can skip distribution packages when they already exist.
Supported package managers: apt, pacman, dnf and zypper. Sudo authentication takes
place on the real terminal; the password does not enter the log stream. System
package installation is allowed to finish before cancellation. ydotoold/uinput
permissions still depend on your distribution and are not granted automatically.

For automation, explicitly bypass the UI:

```bash
./install.sh --non-interactive --compact --no-system-deps
```

`--compact`, `--english` and `--autostart` also preselect interactive choices.
The Linux app environment is under `$XDG_DATA_HOME/voxd/app`, normally
`~/.local/share/voxd/app`. Start from the app menu or `~/.local/bin/voxd`.
Uninstall using `~/.local/share/voxd/app/uninstall.sh` (adjust for XDG_DATA_HOME).
Models/settings survive uninstall.

### Windows 10/11 x64

Run **voxd-terminal-setup-x64.exe** from Releases, or extract **voxd-terminal-installer.zip**
and double-click **Install.cmd**. Both open the terminal installer; there are no
Inno wizard pages in this path. Python 3.12 and the small Textual frontend are
prepared per-user first if needed. All application packages, model downloads,
Start-menu entries and optional autostart then run through the dashboard.
No system-wide Python PATH changes or administrator account are required.
Python is obtained through winget, with an Authenticode-verified python.org
installer as fallback. Internet is required during installation.

From source:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
# Automation without terminal interaction:
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -NonInteractive -Compact
```

Application files live in `%LOCALAPPDATA%\Programs\voxd`. Start from the Start
menu; **Uninstall voxd** retains models/settings. Installer output is logged to
`%TEMP%\voxd-install.log`; the alternate-screen UI is excluded from transcripts.
Enable microphone access for desktop apps in Windows Privacy settings.
The console EXE is unsigned. It was cross-compiled and its version entry tested
under Wine; real Windows installation and input injection remain to be tested.
The older Inno definitions are legacy build sources, not the current UI.

See [installer builds and verification](docs/INSTALLERS.md).

## Correction without an LLM

The default editing pass uses [pyspellchecker](https://pyspellchecker.readthedocs.io/)
and a bundled frequency dictionary. The compressed German dictionary is about
**1.1 MB**, rather than the previous 1.1 GB Qwen weights. It is loaded lazily in the
background and reused until idle unloading. It fixes only unambiguous lowercase typos within one edit
step and ignores very rare proposed corrections. Names, ambiguous spellings,
URLs, email addresses, inline code, paths and identifiers are preserved.
Explicit commands such as “Fragezeichen” / “question mark” and “neue Zeile” /
“new line” are converted by rules.

A stdlib-only token filter also handles explicit German and English repairs:
“Das Meeting ist am Dienstag, nein, am Mittwoch” becomes “Das Meeting ist am
Mittwoch”, and “send it to Tom, sorry, to Anna” becomes “send it to Anna”. It
removes filler sounds and immediate repetitions of one to three words, while
retaining grammatical doubles such as “die die”, “had had”, and “is is” (“ja ja”
collapses). “Also,” is removed only at a sentence start; English “you know” and
“I mean” fillers require surrounding commas. German “um” without a following
comma is retained as a preposition. Both languages' correction cues are accepted
for mixed dictation. `edit.self_correct` and `edit.remove_fillers` independently
control repairs and fillers/repetitions; both default to `true` in spelling mode.

This is conservative cleanup, not a grammar engine. Repairs need an explicit
cue; all repair cues require surrounding commas or dashes. Replacement phrases contain
one to six words and align with a nearby matching first word or a same-length
suffix, so ambiguous repairs can be missed or aligned incorrectly. No repair
crosses a sentence boundary. “Scratch that”, “vergiss das”, and “streich das” remove the preceding
clause only after a terminal comma, or the preceding sentence when spoken as
a separate sentence. Questions and opaque
URLs, emails, inline code, paths and identifiers are retained; repairs touching
opaque spans are skipped. The filter uses bounded token passes with no model,
GPU allocation or additional dependency. The old LLM
mode remains available through `edit.mode = "llm"` and an explicit catalogue
model plus llama-server installation, but is never downloaded by the default
installer. Older version-1/2 settings migrate to dictionary editing. Existing LLM
weights are retained on disk so custom configurations are not deleted.

## Hardware and speech weights

Choose a speech model in either installer or with `voxd-setup --model ID --apply`.
`voxd-setup --list` shows language-filtered choices; `--list json` includes metadata.
`--language de|en` controls filtering and recognition language. `--profile compact`
selects the smallest suitable stable download (German FastConformer or English
Moonshine), while automatic recommendations use Canary for weak German machines,
Moonshine for weak English machines, and Parakeet v3 INT8 for balanced machines.
Configured models cannot be removed with `voxd-setup --remove ID`.

| Model | Languages | Download MB | Estimated RAM MB | CPU RTFx | Status |
|---|---|---:|---:|---:|---|
| Moonshine v2 Tiny English (quantized) | en | 30 | 220 | 102.5 (measured) | stable |
| FastConformer German 115M CTC INT8 | de | 105 | 450 | 25.0 (estimated) | stable |
| Canary 180M Flash INT8 | en, de, es, fr | 154 | 550 | 13.1 (measured) | stable |
| Parakeet v3 0.6B INT8 | Multilingual including DE/EN | 487 | 1500 | 23.0 (measured) | stable |
| Parakeet ultra 0.6B INT8 | Multilingual including DE/EN | 487 | 1500 | 23.9 (measured) | stable |
| Qwen3-ASR 0.6B INT8 | Multilingual including DE/EN | 879 | 2500 | 2.0 (estimated) | experimental |
| Cohere Transcribe 2B INT8 | Multilingual including DE/EN | 1700 | 5500 | 1.7 (estimated) | experimental |
| Whisper large-v3-turbo Q5_0 | multilingual-99, de, en | 574 | 2200 | 0.3 (estimated) | stable |
| Whisper large-v3-turbo German Q5_0 | de | 574 | 2200 | 0.3 (estimated) | stable |
| Nemotron 3.5 ASR Streaming 0.6B INT8 (560ms) | Multilingual including DE/EN | 475 | 1600 | 6.7 (estimated) | Coming later, hidden |

RTFx is audio duration divided by recognition time; higher is faster. Estimates
are planning figures, not measured performance on your machine. RAM estimates
include runtime overhead and are approximate. All sherpa models run on CPU with
the bundled wheel. Whisper uses the optional `whisper-server` binary; GPU mode
requires a verified Vulkan/CUDA/HIP backend. Detecting GPU hardware alone does
not select GPU recognition. FP32 Parakeet and old LLM IDs remain compatible with
existing configurations but are hidden in pickers. Qwen/Cohere are explicit opt-in.
Nemotron is hidden until online feeding and explicit key-release flushing exist.
Generative sherpa models reject recordings over 30 seconds rather than silently
losing their tails; Parakeet remains suitable for longer push-to-talk recordings.

On the i5-13600KF, four CPU threads, short espeak samples: German median RTFx
was 23.0 for v3 and 23.9 for Ultra; English 19.7 and 20.3. On an additional
German sample Ultra reached 21.2 versus v3's 21.9, with similar recognition
errors. **v3 remains the balanced default**: this small synthetic test does not
establish an Ultra advantage. Models preload in the background and unload after five idle minutes by default.
Details and transcripts: [local evaluation](docs/ASR-EVALUATION.md).

Sources: [sherpa model exports](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models),
[Parakeet v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3),
[Ultra](https://huggingface.co/moondream/parakeet-ultra),
[German Whisper](https://huggingface.co/primeline/whisper-large-v3-turbo-german),
[Qwen3-ASR](https://huggingface.co/Qwen/Qwen3-ASR-0.6B),
[Cohere](https://huggingface.co/blog/CohereLabs/cohere-transcribe-03-2026-release),
[Nemotron](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b).
Download URLs, factory options and transfer sizes were verified in the supplied
2026-11-17 research; upstream corpus scores are not local accuracy measurements.

## KDE Plasma

On Plasma Wayland the installer creates application launchers. Assign them in
**System Settings → Keyboard → Shortcuts → Add New → Application**:

| Action | Suggested shortcut | Command |
|---|---|---|
| Start/finish dictation | Meta+H | `voxctl toggle` |
| Dictate raw | Meta+Shift+H | `voxctl raw-toggle` |
| Discard | Meta+Alt+H | `voxctl cancel` |

Automatic Unicode paste requires `wl-clipboard` plus a running `ydotoold` with
uinput access. The packages are installed, but service and permission setup
varies by distribution. Without it, the transcript stays in the clipboard for
manual Ctrl+V. Plasma uses tray status, avoiding Qt overlay focus theft on KWin.
`xdotool` is reserved for X11. Klipper may retain transcripts in clipboard history.
Clipboard restoration preserves previous text, not arbitrary MIME data.

Windows registers shortcuts at each application startup. Win + H belongs to
Windows voice typing (and Win + Alt + H focuses its keyboard controls), so voxd
defaults to Ctrl + Alt + Space, Ctrl + Alt + Shift + Space, and Ctrl + Alt + Pause.
If a binding is claimed, voxd tries documented alternatives and reports the
shortcut it registered.

## Settings and control

`voxd --setup` opens microphone/settings setup. `voxctl status`, `voxctl release`
and `voxctl quit` control the running instance. The frozen Windows application
also accepts `voxd.exe --ctl status`. `voxd-setup` or
`python -m voxd.bootstrap` prints the hardware plan without downloading;
`--apply` installs weights and saves settings after successful download.

Linux settings: `~/.config/voxd/config.toml`; models:
`~/.local/share/voxd/models` (XDG overrides respected).
Windows settings and models: `%APPDATA%\voxd\config` and `%APPDATA%\voxd\data`.
Normal logs and status do not include transcript text. Recordings are capped at
ten minutes; level monitoring retains no audio.

## Background footprint

Speech recognition and the spelling dictionary unload after five idle minutes
(`asr.idle_unload_sec = 300`; `0` keeps them resident). The tray's **Unload after
inactivity** menu offers Never / 1 / 5 / 15 / 60 minutes. Sleeping status means
the model is unloaded; dictation starts recording immediately while a cold
model loads, then waits for loading before decoding. Linux/glibc returns freed
native allocations with `malloc_trim(0)`. No idle polling is used for this timer.

Measured on 2026-11-17, Linux x86-64, Intel i5-13600KF, sherpa-onnx 2.0.1 CPU
with four recognition threads, Parakeet v3 INT8 and German spelling enabled:

| State | Process RSS |
|---|---:|
| UI constructed, before startup preload | 68.6 MiB |
| Recognizer and dictionary loaded | 1190.6 MiB |
| Idle unload plus trim | 137.9 MiB |

Idle process CPU over 30 seconds in the offscreen Qt event loop was **0.007%**
of one core (0.0% rounded). A 2.861-second synthesized German WAV through
`Session`, injection disabled, took **2.989 s warm / 3.002 s cold** from start
to text, including speaking time; release-to-text was **0.128 / 0.140 s**.
Both produced “Wir treffen uns morgen um 10 Uhr.” These are single local runs,
with cached model files; microphone, physical key dispatch and paste latency
are excluded. Offscreen Qt had no system tray. Remaining RSS includes imported
runtime libraries and allocator pages; unloading does not restore first-import RSS.

Reproduce with `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python
tools/measure_background.py` (requires espeak and ffmpeg). The harness isolates
all XDG paths, uses a short temporary runtime directory and a read-only-access
symlink to the installed model, pauses startup preload for the initial sample,
and uses a two-second unload timeout. Raw results:
[background measurement](docs/BACKGROUND-FOOTPRINT.json).

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]' build
QT_QPA_PLATFORM=offscreen .venv/bin/pytest
.venv/bin/ruff check src tests
.venv/bin/python -m build
.venv/bin/python tools/build_linux_installer.py
```

See [installer build/testing instructions](docs/INSTALLERS.md) and the
[release verification notes](docs/RELEASE.md).

## License

MIT — see [LICENSE](LICENSE). Dependencies/model weights retain their licenses:
sherpa-onnx (Apache-2.0), Parakeet weights (CC-BY-4.0), pyspellchecker (MIT),
Qt/PySide6 (LGPL-3.0), optional Qwen3 (Apache-2.0), llama.cpp/whisper.cpp (MIT).
