import io
import json
import sys
import tarfile
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from voxd import catalog, download
from voxd.engines import EngineError, build
from voxd.engines.sherpa import SherpaEngine

BASE = Path(
    "/tmp/claude-1000/-home-noxy-voxd/f5dfb451-112e-4af9-a07e-bd0244300123/scratchpad/asr-research"
)


def test_integrity():
    assert len(catalog.BY_ID) == len(catalog.CATALOG)
    for m in catalog.CATALOG:
        assert m.size_mb > 0
        if m.runtime == "sherpa":
            for binding in m.bindings.values():
                assert binding in m.required_files or any(
                    f.startswith(binding + "/") for f in m.required_files
                )
    assert catalog.get("parakeet-tdt-0.6b-v3-int8").speed_cpu > 1
    assert catalog.get("parakeet-tdt-0.6b-v3-fp32").hidden
    assert all(m.kind != "llm" for m in catalog.picker_models())


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize(
    "tier,ram,cores", [("weak", 2048, 2), ("balanced", 8192, 8), ("strong", 32000, 20)]
)
@pytest.mark.parametrize("gpu", [None, SimpleNamespace(vendor="amd")])
def test_recommend_matrix(monkeypatch, language, tier, ram, cores, gpu):
    monkeypatch.setattr("voxd.engines.whispercpp.gpu_backends", lambda: ("vulkan",))
    machine = SimpleNamespace(
        tier=tier, ram_mb=ram, cpu=SimpleNamespace(logical_cores=cores), best_gpu=gpu
    )
    rec = catalog.recommend(machine, language)
    assert language in rec.asr.languages
    assert rec.asr.status == "stable"
    assert rec.asr.ram_mb_est <= ram
    assert all(m.status == "stable" for m in rec.alternatives)
    if tier == "weak":
        assert rec.asr.id == (
            "canary-180m-flash-int8" if language == "de" else "moonshine-v2-tiny-en-int8"
        )
    assert all(language in m.languages for m in catalog.picker_models(language))


@pytest.mark.parametrize(
    "name,link", [("../outside", False), ("/absolute", False), ("safe/link", True)]
)
def test_tar_rejects_escape(tmp_path, name, link):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        info = tarfile.TarInfo(name)
        if link:
            info.type = tarfile.SYMTYPE
            info.linkname = "../../outside"
            tf.addfile(info)
        else:
            info.size = 1
            tf.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(download.DownloadError):
        download.extract_archive(archive, tmp_path / "out")
    assert not (tmp_path / "outside").exists()


def test_archive_install_and_manifest(tmp_path, monkeypatch):
    m = catalog.Model(
        "test",
        "asr",
        "sherpa",
        "Test",
        "test",
        [],
        archive={"url": "unused", "size_mb": 1, "inner_dir": "inner"},
        required_files=["model.onnx"],
    )
    monkeypatch.setitem(catalog.BY_ID, m.id, m)
    monkeypatch.setattr(download, "MODEL_DIR", tmp_path / "models")
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        info = tarfile.TarInfo("inner/model.onnx")
        info.size = 3
        tf.addfile(info, io.BytesIO(b"abc"))

    def fetch(url, dest, cb):
        dest.write_bytes(archive.read_bytes())

    monkeypatch.setattr(download, "_fetch", fetch)
    directory = download.fetch_model("test")
    assert download.is_installed("test")
    assert json.loads((directory / "manifest.json").read_text())["files"]["model.onnx"] == 3
    (directory / "model.onnx").write_bytes(b"a")
    assert not download.is_installed("test")


@pytest.mark.parametrize(
    "mid",
    [
        "canary-180m-flash-int8",
        "parakeet-ultra-int8",
        "moonshine-v2-tiny-en-int8",
        "fastconformer-de-ctc-int8",
        "qwen3-asr-06b-int8",
        "cohere-transcribe-int8",
    ],
)
def test_factory_dispatch(tmp_path, monkeypatch, mid):
    m = catalog.get(mid)
    calls = []
    stream = SimpleNamespace(result=SimpleNamespace(text="hello"))

    def accept(rate, samples):
        assert isinstance(samples, np.ndarray) and samples.dtype == np.float32

    stream.accept_waveform = accept
    rec = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda s: None)

    def factory(**kwargs):
        calls.append(kwargs)
        return rec

    fake = SimpleNamespace(OfflineRecognizer=SimpleNamespace(**{m.factory: factory}))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake)
    for binding in m.bindings.values():
        p = tmp_path / binding
        if binding == "tokenizer":
            p.mkdir()
        else:
            p.touch()
    engine = build(
        "sherpa", tmp_path, model=m, language="en" if m.english else "de", threads=200
    )
    engine.load()
    engine.transcribe(b"\0\0" * 100)
    assert calls[0]["provider"] == "cpu" and calls[0]["num_threads"] <= 8
    if m.factory == "from_nemo_canary":
        assert calls[0]["src_lang"] == calls[0]["tgt_lang"] == "en"
    if m.factory == "from_qwen3_asr":
        with pytest.raises(EngineError, match="30 seconds"):
            engine.transcribe(b"\0\0" * 16000 * 31)


@pytest.mark.skipif(
    not (BASE / "sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8").exists(),
    reason="local smoke model absent",
)
def test_real_canary():
    pytest.importorskip("sherpa_onnx")
    engine = SherpaEngine(
        BASE / "sherpa-onnx-nemo-canary-180m-flash-en-es-de-fr-int8",
        model=catalog.get("canary-180m-flash-int8"),
        language="de",
    )
    try:
        with wave.open(str(BASE / "de.wav")) as w:
            result = engine.transcribe(w.readframes(w.getnframes()), w.getframerate())
        assert "Termin" in result.text and result.realtime_factor > 0
    finally:
        engine.unload()


def test_catalog_integrity():
    assert len(catalog.CATALOG) == len({m.id for m in catalog.CATALOG})
    for model in catalog.CATALOG:
        assert model.size_mb > 0
        if model.runtime == "sherpa":
            assert model.factory
            for binding in model.bindings.values():
                assert binding in model.required_files or any(
                    f.startswith(binding + "/") for f in model.required_files
                )
        if model.kind == "asr":
            assert model.languages and model.ram_mb_est > 0
    # Research input specifies RTF=0.5, not 0.5x audio throughput.
    assert catalog.get("qwen3-asr-06b-int8").speed_cpu == 2
    assert catalog.get("parakeet-tdt-0.6b-v3-fp32").hidden
    assert all(m.kind != "llm" and not m.streaming for m in catalog.picker_models("de"))
    assert catalog.get("moonshine-v2-tiny-en-int8") not in catalog.picker_models("de")


def test_zip_rejects_escape_and_symlink(tmp_path):
    import zipfile

    for name, mode in [("../outside", 0), ("link", 0o120777)]:
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            zf.writestr(info, "../../outside")
        with pytest.raises(download.DownloadError):
            download.extract_archive(archive, tmp_path / "out")


def test_configured_model_removal_refused(tmp_path, monkeypatch):
    from voxd import bootstrap, config

    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(download, "remove", lambda _: pytest.fail("configured model removed"))
    assert bootstrap.main(["--remove", config.Config().get("asr.model")]) == 1


@pytest.mark.parametrize('available,total', [(None, None), (0, 16384)])
def test_real_machine_unknown_and_exhausted_ram(available, total):
    from voxd.hardware import Cpu, Machine
    machine = Machine(Cpu('test', 8, 16, architecture='x86_64', flags=['avx2']),
                      total, [], {}, available)
    with pytest.raises(ValueError, match='RAM'):
        catalog.recommend(machine)


@pytest.mark.parametrize('language,expected', [
    ('en', 'moonshine-v2-tiny-en-int8'), ('de', 'canary-180m-flash-int8')])
def test_real_machine_without_avx2(language, expected):
    from voxd.hardware import Cpu, Machine
    machine = Machine(Cpu('old', 8, 16, architecture='x86_64', flags=['avx']),
                      16384, [], {}, 8192)
    assert machine.tier == 'minimal'
    assert catalog.recommend(machine, language).asr.id == expected


def test_fresh_tiny_http_model_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(download, 'MODEL_DIR', tmp_path)
    class Response(io.BytesIO):
        status = 200
        headers = {'Content-Length': '1'}
    monkeypatch.setattr(download.urllib.request, 'urlopen', lambda *a, **k: Response(b'x'))
    with pytest.raises(download.DownloadError):
        download.fetch_model('whisper-small')
    assert not download.is_installed('whisper-small')
    assert not (tmp_path / 'whisper-small.partial/manifest.json').exists()


def test_extraction_retry_reuses_archive(tmp_path, monkeypatch):
    original = download.extract_archive
    calls = []
    def interrupted(*args):
        calls.append(True)
        if len(calls) == 1:
            raise OSError('interrupted extraction')
        return original(*args)
    monkeypatch.setattr(download, 'extract_archive', interrupted)
    with pytest.raises(OSError):
        test_archive_install_and_manifest(tmp_path, monkeypatch)
    # The second call must get through extraction without another transfer.
    def no_network(*args):
        pytest.fail('complete archive downloaded twice')
    monkeypatch.setattr(download, '_fetch', no_network)
    download.fetch_model('test')
    assert download.is_installed('test')


def test_staging_reuses_valid_file_and_rejects_hash(tmp_path, monkeypatch):
    import hashlib
    spec = catalog.ModelFile('graph.bin', 'unused', .000004,
                        sha256=hashlib.sha256(b'good').hexdigest(), size_bytes=4)
    model = catalog.Model('stage-test', 'asr', 'sherpa', 'Test', '', [spec])
    monkeypatch.setitem(catalog.BY_ID, model.id, model)
    monkeypatch.setattr(download, 'MODEL_DIR', tmp_path)
    staging = tmp_path / (model.id + '.partial')
    staging.mkdir()
    (staging / spec.name).write_bytes(b'good')
    monkeypatch.setattr(download, '_fetch', lambda *a: pytest.fail('valid file refetched'))
    directory = download.fetch_model(model.id)
    assert download.is_installed(model.id)
    (directory / spec.name).write_bytes(b'evil')
    assert not download.is_installed(model.id)


@pytest.mark.parametrize('physical,total,flags,battery,tier,small', [
    (8, 16384, ['avx'], False, 'minimal', True),
    (4, 8192, ['avx2'], False, 'low', True),
    (6, 16384, ['avx2'], False, 'mid', False),
    (8, 32768, ['avx2'], False, 'high', False),
])
def test_hardware_tier_mapping(physical, total, flags, battery, tier, small):
    from voxd.hardware import Cpu, Machine
    machine = Machine(Cpu('test', physical, 16, architecture='x86_64', flags=flags),
                      total, [], {}, 8192, power={'on_battery': battery})
    assert machine.tier == tier
    expected = 'moonshine-v2-tiny-en-int8' if small else 'parakeet-tdt-0.6b-v3-int8'
    assert catalog.recommend(machine, 'en').asr.id == expected


def test_gpu_hardware_keeps_cpu_balanced_recommendation(monkeypatch):
    from voxd.hardware import Cpu, Gpu, Machine
    machine = Machine(Cpu('test', 8, 16, architecture='x86_64', flags=['avx2']),
                      32768, [Gpu('nvidia', 'test', 8192, 'cuda', integrated=False)],
                      {}, 16384)
    monkeypatch.setattr('voxd.engines.whispercpp.gpu_backends', lambda: ())
    assert machine.tier == 'gpu'
    assert catalog.recommend(machine).asr.id == 'parakeet-tdt-0.6b-v3-int8'
