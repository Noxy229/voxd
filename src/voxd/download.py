"""Fetching models.

Downloads to a temporary name and renames on completion, so an interrupted
download can never look like a finished model. Resumes where the server allows
it, and reports progress so the wizard can show something truthful.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import catalog
from .config import MODEL_DIR

UA = "voxd/0.1"
CHUNK = 1 << 18


@dataclass
class Progress:
    model_id: str
    file_name: str
    done_bytes: int
    total_bytes: int
    file_index: int
    file_count: int
    bytes_per_sec: float = 0.0

    @property
    def fraction(self) -> float:
        return (self.done_bytes / self.total_bytes) if self.total_bytes else 0.0

    @property
    def eta_seconds(self) -> float | None:
        if self.bytes_per_sec <= 0 or not self.total_bytes:
            return None
        return max(0.0, (self.total_bytes - self.done_bytes) / self.bytes_per_sec)


class DownloadError(RuntimeError):
    pass


def model_dir(model_id: str) -> Path:
    return MODEL_DIR / model_id


def is_installed(model_id: str) -> bool:
    model = catalog.get(model_id)
    if model is None:
        return False
    d = model_dir(model_id)
    return _valid(model, d, installed=True)


def _valid(model, directory, installed=False):
    try:
        sizes = dict(model.required_sizes)
        manifest = directory / "manifest.json"
        if manifest.exists():
            data = json.loads(manifest.read_text())
            if data["id"] != model.id or data["version"] != 1:
                return False
            sizes.update(data["files"])
        sizes.update(model.required_sizes)
        required = model.required_files or [f.name for f in model.files]
        sizes.update({f.name: f.size_bytes for f in model.files if f.size_bytes})
        for name in set(required) | set(sizes):
            path = _safe_path(directory, name)
            if not path.is_file() or path.stat().st_size <= 0:
                return False
            if name in sizes and path.stat().st_size != sizes[name]:
                return False
        if installed and model.archive and not manifest.exists() and not all(name in sizes for name in required):
            return False
        for f in model.files:
            if not _file_valid(f, _safe_path(directory, f.name)):
                return False
        return bool(required)
    except (OSError, ValueError, KeyError, TypeError, DownloadError):
        return False


def _file_valid(spec, path):
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    size = path.stat().st_size
    if spec.size_bytes and size != spec.size_bytes:
        return False
    if not spec.size_bytes and size < spec.size_mb * 1_000_000 / 2:
        return False
    if spec.sha256:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(CHUNK), b""):
                digest.update(block)
        return digest.hexdigest() == spec.sha256.removeprefix("sha256:")
    return True


def _manifest(model, directory):
    files = {p.relative_to(directory).as_posix(): p.stat().st_size
             for p in directory.rglob("*") if p.is_file() and p.name != "manifest.json"}
    (directory / "manifest.json").write_text(json.dumps(
        {"id": model.id, "version": 1, "files": files}, indent=2))


def _safe_path(root, name):
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or any(":" in p for p in path.parts):
        raise DownloadError(f"Unsafe archive path: {name}")
    target = root.joinpath(*path.parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise DownloadError(f"Path escapes extraction directory: {name}")
    return target


def extract_archive(archive, destination, max_bytes=20 * 1024**3):
    """Reject all links/special files before extracting any member."""
    total = 0
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as source:
            members = source.infolist()
            for member in members:
                _safe_path(destination, member.filename)
                mode = member.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise DownloadError("Archive links are not allowed")
                total += member.file_size
            if total > max_bytes:
                raise DownloadError("Archive exceeds extraction budget")
            for member in members:
                target = _safe_path(destination, member.filename)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source.open(member) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive) as source:
            members = source.getmembers()
            for member in members:
                _safe_path(destination, member.name)
                if not (member.isfile() or member.isdir()):
                    raise DownloadError("Archive links and special files are not allowed")
                total += member.size
            if total > max_bytes:
                raise DownloadError("Archive exceeds extraction budget")
            for member in members:
                target = _safe_path(destination, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source.extractfile(member) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)


def installed_bytes(model_id: str) -> int:
    d = model_dir(model_id)
    if not d.exists():
        return 0
    return sum(p.stat().st_size for p in d.glob("*") if p.is_file())


def remove(model_id: str) -> bool:
    if catalog.get(model_id) is None:
        return False
    d = model_dir(model_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
        return True
    return False


def _fetch(url: str, dest: Path, on_chunk=None) -> None:
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0

    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if have:
        req.add_header("Range", f"bytes={have}-")

    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if have and e.code in (416, 501):     # range not supported: start over
            part.unlink(missing_ok=True)
            have = 0
            resp = urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60)
        else:
            raise DownloadError(f"{url}: HTTP {e.code}") from e
    except Exception as e:
        raise DownloadError(f"{url}: {e}") from e

    with resp:
        if resp.status == 200:
            have = 0                           # server ignored the range
        length = int(resp.headers.get("Content-Length") or 0)
        total = have + length
        mode = "ab" if have and resp.status == 206 else "wb"
        started, last = time.time(), have
        with open(part, mode) as fh:
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                fh.write(chunk)
                have += len(chunk)
                if on_chunk:
                    elapsed = max(1e-6, time.time() - started)
                    on_chunk(have, total, (have - last) / elapsed)
    if have == 0 or (length and have != total):
        raise DownloadError("incomplete download; retry to resume")
    os.replace(part, dest)


def fetch_model(model_id: str, on_progress=None) -> Path:
    """Download every file of a model. Returns its directory."""
    model = catalog.get(model_id)
    if model is None:
        raise DownloadError(f"unknown model: {model_id}")
    d = model_dir(model_id)
    if is_installed(model_id):
        return d
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    budget = int(model.size_mb * 1_000_000 * (8 if model.archive else 2))
    if shutil.disk_usage(MODEL_DIR).free < budget + 256 * 1024**2:
        raise DownloadError("Not enough disk space for download and extraction")
    partial = MODEL_DIR / (model_id + ".partial")
    partial.mkdir(parents=True, exist_ok=True)
    if model.archive:
        spec = model.archive
        archive = MODEL_DIR / (model_id + ".download")
        def report(done, total, rate):
            if on_progress:
                on_progress(Progress(model_id, Path(spec["url"]).name, done, total, 1, 1, rate))
        # A completed transfer survives extraction interruptions. Validation
        # still runs before extraction and again on the extracted files.
        if not archive.is_file() or archive.stat().st_size == 0:
            _fetch(spec["url"], archive, report)
        expected = spec.get("sha256")
        if expected:
            digest = hashlib.sha256()
            with archive.open("rb") as source:
                for block in iter(lambda: source.read(CHUNK), b""):
                    digest.update(block)
            if digest.hexdigest() != expected.removeprefix("sha256:"):
                archive.unlink()
                raise DownloadError("Archive SHA-256 mismatch")
        # Rebuild extraction after interruption; the compressed transfer resumes.
        shutil.rmtree(partial)
        partial.mkdir()
        try:
            extract_archive(archive, partial, budget)
        except (tarfile.ReadError, zipfile.BadZipFile):
            archive.unlink(missing_ok=True)
            raise DownloadError("Invalid archive; retry to download again") from None
        inner = _safe_path(partial, spec["inner_dir"])
        if not _valid(model, inner):
            raise DownloadError("Archive is missing required model files")
        staging = MODEL_DIR / (model_id + ".ready")
        if staging.exists():
            shutil.rmtree(staging)
        inner.rename(staging)
        shutil.rmtree(partial)
        staging.rename(partial)
        archive.unlink()
    else:
        for i, f in enumerate(model.files, start=1):
            dest = partial / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            def report(done, total, rate, _f=f, _i=i):
                if on_progress:
                    on_progress(Progress(model_id, _f.name, done,
                                         total or int(_f.size_mb * 1_000_000),
                                         _i, len(model.files), rate))
            if not _file_valid(f, dest):
                _fetch(f.url, dest, report)
            if f.sha256:
                if hashlib.sha256(dest.read_bytes()).hexdigest() != f.sha256.removeprefix("sha256:"):
                    dest.unlink()
                    raise DownloadError("File SHA-256 mismatch")
    if not _valid(model, partial):
        raise DownloadError("Downloaded model files failed validation")
    _manifest(model, partial)
    if d.exists():
        # Invalid previous installs never replace a working installation.
        shutil.rmtree(d)
    os.replace(partial, d)
    return d


def fetch_all(model_ids: list[str], on_progress=None) -> list[Path]:
    return [fetch_model(mid, on_progress) for mid in model_ids
            if mid and not is_installed(mid)]
