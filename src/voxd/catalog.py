"""Model catalogue and hardware-aware recommendation.

Every entry records where its speed figure comes from: `measured` means it was
timed on real hardware (see `measured_on`), `estimated` means it is an informed
guess. The installer surfaces that distinction — guesses must not be dressed up
as measurements.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

HF = "https://huggingface.co"


@dataclass
class ModelFile:
    name: str
    url: str
    size_mb: float
    size_bytes: int | None = None
    sha256: str | None = None


@dataclass
class Model:
    id: str
    kind: str                      # "asr" | "llm" | "vad"
    engine: str                    # "parakeet" | "whispercpp" | "llamacpp"
    title: str
    blurb: str
    files: list[ModelFile]
    family: str = ""
    runtime: str = ""
    factory: str = ""
    bindings: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    archive: dict | None = None
    required_files: list[str] = field(default_factory=list)
    required_sizes: dict[str, int] = field(default_factory=dict)
    languages: list[str] = field(default_factory=lambda: ["de", "en"])
    german: bool = True
    english: bool = True
    punctuation: bool = True
    streaming: bool = False
    tier: str = "balanced"
    status: str = "stable"
    hidden: bool = False
    legacy: bool = False
    license: str = ""
    # Speed as a multiple of real time — higher is better.
    speed_cpu: float | None = None
    speed_gpu: float | None = None
    speed_source: str = "estimated"      # "measured" | "estimated"
    measured_on: str = ""
    min_ram_mb: int = 0
    min_vram_mb: int = 0
    needs_gpu: bool = False

    @property
    def size_mb(self) -> int:
        return self.archive["size_mb"] if self.archive else sum(f.size_mb for f in self.files)

    @property
    def ram_mb_est(self):
        return self.min_ram_mb


def _parakeet(tag: str, quant: str, enc_mb: int, dec_mb: int, join_mb: int,
              **kw) -> Model:
    repo = f"csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3{tag}"
    sfx = ".int8" if quant == "int8" else ""
    return Model(
        id=f"parakeet-tdt-0.6b-v3-{quant}", kind="asr", engine="parakeet",
        title=f"Parakeet TDT 0.6B v3 ({quant})",
        files=[ModelFile(f"encoder{sfx}.onnx", f"{HF}/{repo}/resolve/main/encoder{sfx}.onnx", enc_mb),
               ModelFile(f"decoder{sfx}.onnx", f"{HF}/{repo}/resolve/main/decoder{sfx}.onnx", dec_mb),
               ModelFile(f"joiner{sfx}.onnx", f"{HF}/{repo}/resolve/main/joiner{sfx}.onnx", join_mb),
               ModelFile("tokens.txt", f"{HF}/{repo}/resolve/main/tokens.txt", 1)],
        languages="25 languages, including English and German",
        license="CC-BY-4.0 (NVIDIA)", **kw)


def _whisper(name: str, size_mb: int, title: str, blurb: str, **kw) -> Model:
    return Model(
        id=f"whisper-{name}", kind="asr", engine="whispercpp", title=title, blurb=blurb,
        files=[ModelFile(f"ggml-{name}.bin",
                         f"{HF}/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin", size_mb)],
        languages="99 languages", license="MIT (OpenAI weights)", **kw)


def _qwen(size: str, quant: str, size_mb: int, repo: str, fname: str, **kw) -> Model:
    return Model(
        id=f"qwen3-{size}-{quant}".lower(), kind="llm", engine="llamacpp",
        title=f"Qwen3 {size} ({quant})",
        files=[ModelFile(fname, f"{HF}/{repo}/resolve/main/{fname}", size_mb)],
        languages="multilingual", license="Apache-2.0", **kw)


# ----------------------------------------------------------------- Catalogue

CATALOG: list[Model] = [
    # --- Speech recognition ---------------------------------------------
    _parakeet(
        "-int8", "int8", 622, 12, 7,
        blurb="The default. Remarkably fast on CPU, and it punctuates and "
              "capitalises on its own. No graphics card required.",
        speed_cpu=15.0, speed_gpu=None, speed_source="measured",
        measured_on="i5-13600KF, 8 threads: 15x real time · only 2 cores: 5x real time",
        min_ram_mb=2048),
    Model(id="parakeet-tdt-0.6b-v3-fp32", kind="asr", engine="parakeet",
          title="Parakeet TDT v3 (full precision)",
          blurb="Full precision weights for machines with generous memory. CPU inference; "
                "higher precision is not a guarantee of better transcripts.",
          files=[ModelFile(name, f"{HF}/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3/resolve/main/{name}", size)
                 for name, size in [("encoder.onnx", 42), ("encoder.weights", 2436),
                                    ("decoder.onnx", 48), ("joiner.onnx", 26), ("tokens.txt", 1)]],
          min_ram_mb=8192, license="CC-BY-4.0 (NVIDIA)"),
    _whisper(
        "large-v3-turbo", 1625, "Whisper large-v3-turbo",
        blurb="Highest accuracy on rare words and difficult audio. Needs a "
              "graphics card — on CPU it is too slow to be usable.",
        speed_cpu=0.3, speed_gpu=6.0, speed_source="measured",
        measured_on="RX 9070 XT: 6x real time · i5-13600KF CPU: 0.3x (unusable)",
        min_ram_mb=4096, min_vram_mb=2500, needs_gpu=True),
    _whisper(
        "large-v3-turbo-q5_0", 574, "Whisper large-v3-turbo (compact)",
        blurb="Same model, a third of the memory. For graphics cards where "
              "VRAM is tight.",
        speed_cpu=0.3, speed_gpu=2.0, speed_source="measured",
        measured_on="RX 9070 XT: 8.4 s of audio in 1.3 s",
        min_ram_mb=2048, min_vram_mb=1200, needs_gpu=True),
    _whisper(
        "small", 488, "Whisper small",
        blurb="The old fallback for weak machines. Parakeet beats it on almost "
              "every axis — pick this only if you specifically need Whisper.",
        speed_cpu=1.5, speed_source="estimated", min_ram_mb=1536),

    # --- Voice activity detection ---------------------------------------
    Model(id="silero-vad", kind="vad", engine="whispercpp", title="Silero VAD",
          blurb="Finds the stretches where someone is actually speaking, so the "
                "recogniser does not invent text during silence.",
          files=[ModelFile("ggml-silero-v6.2.0.bin",
                           f"{HF}/ggml-org/whisper-vad/resolve/main/ggml-silero-v6.2.0.bin", 1)],
          license="MIT"),

    # --- Editing pass ----------------------------------------------------
    _qwen("4B", "Q5_K_M", 2780, "unsloth/Qwen3-4B-Instruct-2507-GGUF",
          "Qwen3-4B-Instruct-2507-Q5_K_M.gguf",
          blurb="Understands spoken self-corrections reliably (“no, scratch "
                "that”). The recommended choice where the machine can carry it.",
          speed_cpu=2.5, speed_gpu=0.4, speed_source="measured",
          measured_on="RX 9070 XT: 0.3 s · i5-13600KF on 8 E-cores: 2-3 s",
          min_ram_mb=6144, min_vram_mb=3500),
    _qwen("4B", "Q4_K_M", 2500, "unsloth/Qwen3-4B-Instruct-2507-GGUF",
          "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
          blurb="Slightly smaller and faster than Q5, marginally less precise.",
          speed_cpu=3.0, speed_gpu=0.4, speed_source="estimated", min_ram_mb=5120,
          min_vram_mb=3000),
    _qwen("1.7B", "Q4_K_M", 1100, "unsloth/Qwen3-1.7B-GGUF", "Qwen3-1.7B-Q4_K_M.gguf",
          blurb="For weak machines. Punctuates and strips filler words, but it "
                "missed some self-corrections in testing.",
          speed_cpu=0.9, speed_gpu=0.2, speed_source="measured",
          measured_on="i5-13600KF on 8 E-cores: 0.7 s",
          min_ram_mb=3072, min_vram_mb=1600),
]

# Exact release artifacts and factory arguments, audited 2026-11-17.
def _library():
    rows = json.loads(Path(__file__).with_name("speech_models.json").read_text())
    return [Model(files=[ModelFile(**f) for f in row.pop("_files")], **row) for row in rows]


_legacy = CATALOG
CATALOG = _library()
for model in _legacy:
    if any(m.id == model.id for m in CATALOG):
        continue
    model.runtime = "sherpa" if model.engine == "parakeet" else model.engine
    model.hidden = model.kind == "llm" or "fp32" in model.id
    model.legacy = True
    model.family = "Parakeet" if model.engine == "parakeet" else "Whisper" if model.kind == "asr" else model.title
    if model.kind == "asr":
        model.needs_gpu = False
        model.speed_gpu = None
    if model.engine == "parakeet":
        model.factory = "from_transducer"
        model.bindings = {k: k + ".onnx" for k in ("encoder", "decoder", "joiner")}
        model.bindings["tokens"] = "tokens.txt"
        model.options = {"feature_dim": 128, "model_type": "nemo_transducer"}
    model.required_files = [f.name for f in model.files]
    model.languages = ["de", "en"]
    if model.kind == "asr":
        model.blurb = "Legacy checkpoint; CPU speed and dictation quality vary by recording."
        model.speed_source = "estimated"
        model.measured_on = ""
    CATALOG.append(model)
BY_ID = {m.id: m for m in CATALOG}


def get(model_id: str) -> Model | None:
    return BY_ID.get(model_id)


def of_kind(kind: str) -> list[Model]:
    return [m for m in CATALOG if m.kind == kind and not m.hidden]


def picker_models(language="de"):
    return [m for m in of_kind("asr") if language in m.languages]


def picker_label(model, recommended=False, installed=False):
    speed = f"{model.speed_cpu:.1f}x RTFx ({model.speed_source})" if model.speed_cpu else "speed unknown"
    return (f"{model.title} | {'🇩🇪 German · ' if model.german else ''}"
            f"{', '.join(model.languages)} | {model.size_mb:.0f} MB | "
            f"RAM ~{model.ram_mb_est} MB | {speed} | {model.status}"
            + (" | recommended" if recommended else "")
            + (" | installed" if installed else ""))


# --------------------------------------------------------- Recommendation

@dataclass
class Recommendation:
    asr: Model
    llm: Model | None
    vad: Model | None
    reason: str
    asr_device: str = "cpu"          # cpu | gpu
    llm_device: str = "cpu"
    alternatives: list[Model] = field(default_factory=list)

    alternative_reasons: dict[str, str] = field(default_factory=dict)

    @property
    def primary(self):
        return self.asr

    @property
    def total_mb(self) -> int:
        return sum(m.size_mb for m in (self.asr, self.llm, self.vad) if m)


def recommend(machine, language="de") -> Recommendation:
    """Rank stable, language-compatible models within available memory."""
    ram = getattr(machine, "available_ram_mb", None)
    if ram is None:
        ram = getattr(machine, "ram_available_mb", None)
    if ram is None:
        ram = machine.ram_mb
    if ram is None:
        raise ValueError("Available RAM is unknown; cannot recommend a speech model")
    cores = machine.cpu.logical_cores
    tier = getattr(machine, "tier", None) or ("weak" if ram < 4096 or cores < 4 else "balanced")
    weak_tiers = {"minimal": True, "low": True, "mid": False,
                  "high": False, "gpu": False,
                  "weak": True, "small": True, "entry": True}
    weak = weak_tiers.get(tier, False) or ram < 4096 or cores < 4
    preferred = ("moonshine-v2-tiny-en-int8" if language == "en" else "canary-180m-flash-int8") if weak else "parakeet-tdt-0.6b-v3-int8"
    candidates = [m for m in picker_models(language) if m.status == "stable"
                  and m.ram_mb_est <= ram and m.runtime == "sherpa"]
    candidates.sort(key=lambda m: (m.id != preferred, m.id != "canary-180m-flash-int8", m.size_mb))
    if not candidates:
        raise ValueError(f"No speech model fits {language!r} and {ram} MB available RAM")
    from .engines.whispercpp import gpu_backends
    if getattr(machine, "best_gpu", None) and gpu_backends():
        candidates += [m for m in picker_models(language) if m.runtime == "whispercpp"
                       and m.ram_mb_est <= ram and not m.legacy]
    asr = candidates[0]
    reason = f"{asr.title}: {language} support within {ram} MB available RAM; CPU runtime."
    return Recommendation(asr, None, None, reason, alternatives=candidates[1:],
                          alternative_reasons={m.id: f"{language} support; ~{m.ram_mb_est} MB RAM; "
                                               f"{m.speed_source} CPU speed, {m.runtime} runtime."
                                               for m in candidates[1:]})
