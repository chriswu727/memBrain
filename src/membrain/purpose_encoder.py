"""A symmetric sentence encoder solely for comparing visible purpose quotes.

No E5 prefixes, retrieval vectors, queued jobs, learned facts or text cache. Load the
verified export on the first eligible comparison and keep only the inference runtime.
"""
import threading
from pathlib import Path

from .local_embeddings import LocalEmbeddingError, _cpu_session, _normalized_embeddings
from .purpose_assets import read_verified


class PurposeEncoder:
    def __init__(self, directory: Path, threads: int):
        self._directory = Path(directory)
        self._threads = threads
        self._lock = threading.Lock()
        self._runtime = None
        self._failed = False

    def close(self):
        with self._lock:
            self._runtime = None
            self._failed = False

    def _load(self):
        with self._lock:
            if self._failed:
                raise LocalEmbeddingError("The purpose model did not load. Check the installation and restart.")
            if self._runtime is None:
                try:
                    from tokenizers import Tokenizer

                    tokenizer = Tokenizer.from_str(read_verified(self._directory, "tokenizer.json").decode())
                    tokenizer.no_truncation()
                    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"), pad_token="<pad>")
                    session = _cpu_session(read_verified(self._directory, "model.onnx"), self._threads)
                    self._runtime = session, tokenizer
                except Exception:
                    # A damaged export must not cause repeated disk reads on every timeline.
                    self._failed = True
                    raise
            return self._runtime

    def __call__(self, texts):
        import numpy

        from .experience_comparisons import MAX_PURPOSES

        if not 2 <= len(texts) <= MAX_PURPOSES or any(not 1 <= len(t) <= 60 for t in texts):
            raise ValueError("Expected a bounded batch of distinct purpose quotes.")
        session, tokenizer = self._load()
        encoded = tokenizer.encode_batch(texts)
        if any(len(item.ids) > 128 for item in encoded):
            raise ValueError("A purpose cannot be compared in full.")
        ids = numpy.array([item.ids for item in encoded], dtype=numpy.int64)
        mask = numpy.array([item.attention_mask for item in encoded], dtype=numpy.int64)
        return _normalized_embeddings(session, ids, mask)
