"""Catalog-driven CPU recognizers; PCM stays in contiguous float32 arrays."""

from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np

from .. import catalog
from . import Engine, EngineError, Transcript, clean


class SherpaEngine(Engine):
    name = "sherpa"

    def __init__(self, model_dir, model=None, **kw):
        super().__init__(model_dir, **kw)
        self.model = (
            model
            or catalog.get(Path(model_dir).name)
            or catalog.get("parakeet-tdt-0.6b-v3-int8")
        )
        self._rec = None
        self.device = "cpu"

    @classmethod
    def available(cls):
        try:
            import sherpa_onnx  # noqa: F401

            return True, ""
        except ImportError as e:
            return False, str(e)

    def _thread_count(self):
        physical = (os.cpu_count() or 2) // 2
        try:
            import psutil

            physical = psutil.cpu_count(logical=False) or physical
        except ImportError:
            pass
        return max(1, min(8, physical, self.threads or 4))

    def load(self):
        if self.loaded:
            return
        if self.model.streaming:
            raise EngineError("Streaming model is coming later; select an offline model")
        try:
            import sherpa_onnx

            bindings = {
                k: str(Path(self.model_dir) / v) for k, v in self.model.bindings.items()
            }
            for path in bindings.values():
                if not Path(path).exists():
                    raise EngineError(f"model file missing: {path}")
            options = dict(self.model.options)
            language = self.language
            if language != "auto":
                if language not in self.model.languages:
                    raise EngineError(f"{self.model.title} does not support {language}")
                if self.model.factory == "from_nemo_canary":
                    options.update(src_lang=language, tgt_lang=language)
                elif self.model.factory in ("from_cohere_transcribe", "from_whisper"):
                    options["language"] = language
            started = time.perf_counter()
            factory = getattr(sherpa_onnx.OfflineRecognizer, self.model.factory)
            self._rec = factory(
                **bindings, **options, num_threads=self._thread_count(), provider="cpu"
            )
            self.load_seconds = time.perf_counter() - started
            self.loaded = True
        except EngineError:
            raise
        except Exception as e:
            raise EngineError(f"Could not load {self.model.title}: {e}") from e

    def transcribe(self, pcm, sample_rate=16000):
        if sample_rate <= 0 or len(pcm) % 2:
            raise EngineError("Expected PCM16 audio and a positive sample rate")
        seconds = len(pcm) / (2 * sample_rate)
        # Generative exports have finite decode budgets. Fail visibly rather
        # than returning a plausible transcript missing the tail.
        if (
            self.model.factory
            in ("from_qwen3_asr", "from_cohere_transcribe", "from_nemo_canary", "from_whisper")
            and seconds > 30
        ):
            raise EngineError(
                "This model accepts utterances up to 30 seconds; release the key sooner or select Parakeet"
            )
        if not pcm:
            return Transcript("", device="cpu", engine=self.name)
        if not self.loaded:
            self.load()
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        started = time.perf_counter()
        try:
            stream = self._rec.create_stream()
            stream.accept_waveform(sample_rate, samples)
            self._rec.decode_stream(stream)
            text = stream.result.text
            if self.model.factory == "from_qwen3_asr":
                budget = self.model.options.get("max_new_tokens", 512)
                tokens = getattr(stream.result, "tokens", ())
                # Some exports omit token metadata. UTF-8 bytes provide a
                # conservative bound there; false alarms beat lost audio tails.
                used = len(tokens) if tokens else len(text.encode("utf-8"))
                if used >= budget - 16:
                    raise EngineError(
                        "Qwen decode may have reached its token budget; use shorter utterances"
                    )
            return Transcript(
                clean(text), seconds, time.perf_counter() - started, self.name, "cpu"
            )
        except EngineError:
            raise
        except Exception as e:
            raise EngineError(f"Recognition failed: {e}") from e

    def unload(self):
        self._rec = None
        self.loaded = False
