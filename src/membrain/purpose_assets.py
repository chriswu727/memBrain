"""Explicit installation and offline verification of the optional purpose comparison model."""
from __future__ import annotations

import hashlib
import mmap
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx

from .local_embeddings import model_directory
from .outbound import provider_transport

REPOSITORY = "onnx-community/Qwen3-4B-Instruct-2507-ONNX"
REVISION = "2bdfea4417ee390519508a6bc7dfbc36f3572981"
PURPOSE_SUBDIR = "purpose-qwen3-4b-" + REVISION[:12]
WEIGHT_FILES = ("model_q4.onnx_data", "model_q4.onnx_data_1")
FILES = {
    "model_q4.onnx": ("onnx/model_q4.onnx", 454851,
                      "bd0b111dd18c881a220d146e5491a1111d46438a11b5087354667bf16a83207c"),
    "tokenizer.json": ("tokenizer.json", 9117040,
                       "e7a95fce95bf5b0946d0ddb3f9d7caa030b7e850bbe92b0edb26bcf563e9f3d5"),
    "model_q4.onnx_data": ("onnx/model_q4.onnx_data", 2085644288,
                           "21e214a9c87271f4cfe5828794f9af288a3d856482ef99881bd54f6d4dfbb83a"),
    "model_q4.onnx_data_1": ("onnx/model_q4.onnx_data_1", 1875968000,
                             "3f9ffba3de283d1740cb4153ec6fd4104f2444a91036cbdca1dafa1ea4a3ba9f"),
}


class PurposeAssetError(ValueError):
    """A missing, unsafe or unverified purpose model."""


def _check_directory(directory: Path) -> None:
    # Check the installation and the model tree, while allowing system aliases above it (e.g. /var).
    parents = directory.absolute().parents[:len(model_directory(Path()).parts) + 1]
    for path in (*reversed(parents), directory):
        if path.is_symlink() or path.is_junction():
            raise PurposeAssetError("The purpose model directory must not contain links.")


@contextmanager
def _open_asset(path: Path, size: int):
    try:
        info = path.lstat()
    except FileNotFoundError:
        yield None
        return
    if not stat.S_ISREG(info.st_mode):
        raise PurposeAssetError("Purpose model assets must be regular files, without links.")
    if info.st_size != size:
        yield None
        return
    # Avoid following a swapped symlink or blocking on a FIFO between lstat and open.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_size != size:
            raise PurposeAssetError("Purpose model asset changed during verification.")
        yield stream


def _matches(path: Path, size: int, expected: str) -> bool:
    with _open_asset(path, size) as stream:
        return stream is not None and hashlib.file_digest(stream, "sha256").hexdigest() == expected


def enabled(directory: Path) -> bool:
    """Only a completed installation opts the service in, even after an interrupted fetch."""
    try:
        _check_directory(directory)
        with _open_asset(directory / ".verified", 0) as marker:
            return marker is not None
    except (OSError, PurposeAssetError):
        return False


def read_verified(directory: Path, name: str) -> bytes:
    """Only hand the runtime the exact bytes whose digest we checked. Never fetch on a read."""
    if name not in FILES:
        raise PurposeAssetError("Unknown purpose model asset.")
    _, size, expected = FILES[name]
    path = directory / name
    try:
        _check_directory(directory)
        with _open_asset(path, size) as stream:
            if stream is not None:
                data = stream.read(size + 1)
                if len(data) == size and hashlib.sha256(data).hexdigest() == expected:
                    return data
    except OSError as error:
        raise PurposeAssetError("Cannot read the purpose model files.") from error
    raise PurposeAssetError(f"Purpose model asset {name} is missing or invalid.")


def verify(directory: Path) -> None:
    """Stream the checksums of all pinned files without downloading or replacing anything."""
    try:
        _check_directory(directory)
        for name, (_, size, expected) in FILES.items():
            if not _matches(directory / name, size, expected):
                raise PurposeAssetError(f"Purpose model asset {name} is missing or invalid.")
    except OSError as error:
        raise PurposeAssetError("Cannot read the purpose model files.") from error


@contextmanager
def verified_weights(directory: Path) -> Iterator[dict[str, mmap.mmap]]:
    """Map and hash the same open weight files used for session creation. Never reopen by name."""
    with ExitStack() as stack:
        weights = {}
        try:
            _check_directory(directory)
            for name in WEIGHT_FILES:
                _, size, expected = FILES[name]
                stream = stack.enter_context(_open_asset(directory / name, size))
                if stream is None:
                    raise PurposeAssetError(f"Purpose model asset {name} is missing or invalid.")
                data = stack.enter_context(mmap.mmap(stream.fileno(), size, access=mmap.ACCESS_READ))
                if hashlib.sha256(data).hexdigest() != expected:
                    raise PurposeAssetError(f"Purpose model asset {name} did not match its pinned checksum.")
                weights[name] = data
        except PurposeAssetError:
            raise
        except (OSError, ValueError, OverflowError) as error:
            raise PurposeAssetError("Cannot map the purpose model weights.") from error
        yield weights


def _fetch(client, url, target, size, expected):
    # Never expose partial bytes to a running service. Concurrent installers have separate files.
    stream = tempfile.NamedTemporaryFile(dir=target.parent, suffix=".partial", delete=False)
    partial = Path(stream.name)
    try:
        with stream, client.stream("GET", url) as response:
            if response.status_code != 200:
                raise PurposeAssetError(f"Purpose model download failed with HTTP {response.status_code}.")
            written = 0
            for chunk in response.iter_bytes(1 << 20):
                written += len(chunk)
                if written > size:
                    raise PurposeAssetError("Purpose model download is larger than expected.")
                stream.write(chunk)
        if not _matches(partial, size, expected):
            raise PurposeAssetError("Purpose model download did not match its pinned checksum.")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def download(installation: Path, *, timeout: float = 600.0, transport: httpx.BaseTransport | None = None) -> Path:
    """Fetch only missing or damaged purpose assets. The recall model is managed separately."""
    directory = model_directory(installation) / PURPOSE_SUBDIR
    endpoint = (os.environ.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")
    base = f"{endpoint}/{REPOSITORY}/resolve/{REVISION}/"
    try:
        _check_directory(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        missing = [(directory / name, remote, size, digest) for name, (remote, size, digest) in FILES.items()
                   if not _matches(directory / name, size, digest)]
        if missing:
            with httpx.Client(transport=transport or provider_transport(base), follow_redirects=True,
                              trust_env=False, timeout=httpx.Timeout(timeout, connect=30)) as client:
                for target, remote, size, expected in missing:
                    _fetch(client, base + remote, target, size, expected)
        if not enabled(directory):
            # The empty marker is atomic. Only the verified model bytes are trusted at load time.
            try:
                (directory / ".verified").touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                if not enabled(directory):
                    raise PurposeAssetError("Invalid purpose model activation marker.") from None
    except PurposeAssetError:
        raise
    except (OSError, ValueError, ImportError, httpx.HTTPError, httpx.InvalidURL) as error:
        raise PurposeAssetError(f"Purpose model installation failed ({type(error).__name__}).") from error
    return directory


def disable(installation: Path) -> None:
    """Remove just the opt-in marker. Leave the model files and the active service alone."""
    directory = model_directory(installation) / PURPOSE_SUBDIR
    try:
        _check_directory(directory)
        (directory / ".verified").unlink(missing_ok=True)
    except OSError as error:
        raise PurposeAssetError("Could not disable the purpose model.") from error
