"""Discover, verify, and repair the offline writing dependency."""
from __future__ import annotations

import os
from pathlib import Path
import zipfile

from PySide6 import QtCore

from application_identity import APPLICATION_NAME, PUBLISHER_NAME
from dictation_models import digest, download
from language_runtime import MODEL, MODEL_HASHES, PROJECTOR, ModelFiles, runtime_hashes, verify_runtime
from transactional_io import PathTransaction, is_link_or_reparse_point

_REPOSITORY = "Qwen/Qwen3-VL-4B-Instruct-GGUF"
_REVISION = "1cd86afb9a95c410a6038ab3b40d8b578c892266"
_RUNTIME_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b11969/llama-b11969-bin-win-vulkan-x64.zip"
_RUNTIME_HASH = "bc0c860370f38958fa62b487ed012eeb326f31135acffed61adbc08da0b537fa"


def _pack_directories(managed: Path, selected: str, isolated: bool) -> tuple[Path, ...]:
    directories = [managed]
    if selected:
        directories.append(Path(selected).expanduser())
    if not isolated:
        appdata = Path.home() / "AppData"
        holo_pack = Path("HoloDesk/offline_models/notes")
        letter_pack = Path(PUBLISHER_NAME) / APPLICATION_NAME / "offline_models/writing"
        roaming = Path(os.environ.get("APPDATA") or appdata / "Roaming")
        directories.extend((roaming / holo_pack, appdata / "Roaming" / holo_pack,
                            appdata / "Local" / letter_pack))
        # Packaged Windows hosts can redirect the writes while the ordinary
        # Roaming location still contains a different, incomplete download.
        for package in sorted((appdata / "Local/Packages").glob("*")):
            directories.extend((package / "LocalCache/Roaming" / holo_pack,
                                package / "LocalCache/Local" / letter_pack))
    return tuple(dict.fromkeys(directories))


def _weight_paths(name: str, expected: str, directories: tuple[Path, ...], isolated: bool):
    yield from (directory / name for directory in directories)
    if isolated:
        return
    home = Path.home()
    hf_home = Path(os.environ.get("HF_HOME") or home / ".cache/huggingface")
    hub = Path(os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE") or hf_home / "hub")
    repo_cache = hub / ("models--" + _REPOSITORY.replace("/", "--"))
    yield repo_cache / "snapshots" / _REVISION / name
    yield repo_cache / "blobs" / expected
    yield home / ".lmstudio/models" / _REPOSITORY / name
    ollama = Path(os.environ.get("OLLAMA_MODELS") or home / ".ollama/models")
    yield ollama / "blobs" / f"sha256-{expected}"


def _find_weight(name: str, expected: str, directories: tuple[Path, ...], isolated: bool) -> Path | None:
    seen = set()
    for candidate in _weight_paths(name, expected, directories, isolated):
        try:
            path = candidate.resolve(strict=True)
            if path not in seen and path.is_file() and digest(path) == expected:
                return path
            seen.add(path)
        except OSError:
            continue
    return None


def _find_runtime(directories: tuple[Path, ...]) -> Path | None:
    for directory in directories:
        runtime = directory / "runtime"
        if (runtime / "llama-server.exe").is_file():
            try:
                return verify_runtime(runtime)
            except (OSError, ValueError):
                continue
    return None


def _download_asset(destination: Path, url: str, expected: str) -> Path:
    partial = destination.with_suffix(destination.suffix + ".part")
    if any(is_link_or_reparse_point(path) for path in (destination, partial)):
        raise OSError("A writing-model download path is linked.")
    download(destination, url, expected, lambda: False, lambda *_: None, max_bytes=4 * 1024**3)
    return destination.resolve(strict=True)


def _install_runtime(managed: Path, trusted: dict[str, str]) -> Path:
    runtime = managed / "runtime"
    if is_link_or_reparse_point(runtime):
        raise OSError("The managed writing engine directory is linked.")

    transaction = PathTransaction(runtime)
    staging = transaction.prepare()
    if (runtime / "llama-server.exe").is_file():
        try:
            return verify_runtime(runtime)
        except (OSError, ValueError):
            pass

    archive_path = _download_asset(managed / "runtime.zip", _RUNTIME_URL, _RUNTIME_HASH)
    try:
        staging.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            if sum(info.file_size for info in archive.infolist()) > 2 * 1024**3:
                raise ValueError("The writing engine archive is too large.")
            for name in trusted:
                info = archive.getinfo(name)
                if info.is_dir() or info.file_size > 512 * 1024**2:
                    raise ValueError("Invalid writing engine archive.")
                with archive.open(info) as source, (staging / name).open("wb") as destination:
                    while block := source.read(1024**2):
                        destination.write(block)
        transaction.commit(validator=verify_runtime)
    except Exception:
        transaction.abort()
        raise
    try:
        archive_path.unlink(missing_ok=True)
    except OSError:
        pass
    return runtime.resolve(strict=True)


def prepare_writing_model(managed: Path, *, selected: str = "", isolated: bool = False) -> ModelFiles:
    """Use verified files in place and download only the missing assets."""
    trusted = runtime_hashes()
    managed = managed.resolve()
    directories = _pack_directories(managed, selected, isolated)
    weights = {name: _find_weight(name, expected, directories, isolated)
               for name, expected in MODEL_HASHES.items()}
    runtime = _find_runtime(directories)
    if runtime is not None and all(weights.values()):
        return ModelFiles(weights[MODEL], weights[PROJECTOR], runtime)

    managed.mkdir(parents=True, exist_ok=True)
    lock = QtCore.QLockFile(str(managed / ".install.lock"))
    lock.setStaleLockTime(0)
    if not lock.lock():
        raise OSError("Could not secure the managed writing model folder.")
    try:
        if runtime is None:
            runtime = _find_runtime(directories) or _install_runtime(managed, trusted)
        for name, expected in MODEL_HASHES.items():
            if weights[name] is None:
                weights[name] = _find_weight(name, expected, directories, isolated) or _download_asset(
                    managed / name, f"https://huggingface.co/{_REPOSITORY}/resolve/{_REVISION}/{name}", expected
                )
        return ModelFiles(weights[MODEL], weights[PROJECTOR], runtime)
    finally:
        lock.unlock()
