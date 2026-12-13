"""Explicit installation and offline verification of the optional purpose comparison model."""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

import httpx

from .local_embeddings import model_directory
from .outbound import provider_transport

REPOSITORY = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
PURPOSE_SUBDIR = "purpose-minilm-" + REVISION[:12]
FILES = {
    "model.onnx": ("onnx/model_quint8_avx2.onnx", 118453870,
                   "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f"),
    "tokenizer.json": ("tokenizer.json", 9081518,
                       "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"),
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
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise PurposeAssetError("Purpose model asset changed during verification.")
        yield stream


def _matches(path: Path, size: int, expected: str) -> bool:
    with _open_asset(path, size) as stream:
        return stream is not None and hashlib.file_digest(stream, "sha256").hexdigest() == expected


def enabled(directory: Path) -> bool:
    """Only a completed installation opts the service in, even after an interrupted fetch."""
    try:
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
    """Check both pinned files without downloading or replacing anything."""
    for name in FILES:
        read_verified(directory, name)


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
    except (OSError, httpx.HTTPError, httpx.InvalidURL) as error:
        raise PurposeAssetError(f"Purpose model installation failed ({type(error).__name__}).") from error
    return directory
