# Local speech model evaluation — 2026-11-17

Intel i5-13600KF, sherpa-onnx 2.0.1 CPU, four threads. Engine path:
`SherpaEngine.load()` then `transcribe(pcm, rate)`, three sequential decodes.
Input: supplied espeak DE 8.40381 s and EN 8.66136 s, PCM16 mono 22050 Hz.
An extra German clip was synthesized with `espeak-ng -v de -s 165`:

> Am Mittwoch beginnt die Besprechung um halb neun. Bitte öffne die Einstellungen und aktiviere die automatische Rechtschreibkorrektur. Die Rechnung beträgt siebenunddreißig Euro und fünfzig Cent.

| Model | DE load s / median RTFx | EN load s / median RTFx | Peak process RSS MiB |
|---|---|---|---|
| Parakeet v3 INT8 | 2.403 / 23.03 | 1.479 / 19.66 | 1105 |
| Ultra INT8 | 1.315 / 23.86 | 1.040 / 20.26 | 1153 |
| Canary INT8 | 0.781 / 15.36 | 0.512 / 12.04 | 513 |

Extra German: v3 load 1.258 s, median 21.87x, peak RSS 1157 MiB;
Ultra load 1.796 s, median 21.16x, peak RSS 1191 MiB.
RSS is process high-water, not isolated model or steady-state memory.
Loads include warm filesystem caches and are not cold-start comparisons.
Timing includes waveform acceptance/resampling and decoding, excluding model load.
No natural speech, dialect/noise corpus, 60-second memory, Windows or GPU decode
was evaluated. Timings varied; these short samples cannot establish broad WER.

v3 and Ultra returned identical supplied German/English texts. Both confused
Rechtschreibkorrektur and the currency phrase on the extra clip, with different
incorrect endings. Ultra was slightly slower on that clip, so v3 stays the
balanced default. Canary stays the low-memory German recommendation, despite
omitting the greeting and misrecognizing Linux in the supplied sample. Moonshine
is English-only. Qwen and Cohere remain experimental opt-in; German CTC is
unverified locally. Nemotron stays hidden, coming later, because online feeding
and release flushing are not implemented.

`ldd /usr/bin/whisper-server` does not directly link Vulkan; `whisper-server
--help` explicitly reports loading `/usr/lib/ggml/libggml-vulkan.so` and the RX
9070 XT. This confirms backend availability, not measured GPU decoding speed.

[Raw timings and transcripts](asr-measurements.json). All application test
writes used temporary XDG paths; installed v3 weights were read only.
