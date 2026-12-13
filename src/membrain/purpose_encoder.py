"""Bidirectional inference on visible purpose quotes with an optional local NLI model.

A fixed frame puts a short phrase into the same context on each side. We use the
weaker entailment versus contradiction margin as one feature, never as a truth label.
"""
import threading
from pathlib import Path

from .local_embeddings import LocalEmbeddingError, _cpu_session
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
                    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
                    session = _cpu_session(read_verified(self._directory, "model.onnx"), self._threads)
                    self._runtime = session, tokenizer
                except Exception:
                    # A damaged export must not cause repeated disk reads on every timeline.
                    self._failed = True
                    raise
            return self._runtime

    def __call__(self, left: str, right: str) -> float:
        import numpy

        def goal(phrase):
            return "My goal is " + phrase + "." if phrase.isascii() else "我的目的是" + phrase + "。"

        if any(not 1 <= len(text) <= 60 for text in (left, right)):
            raise ValueError("Expected two bounded purpose quotes.")
        session, tokenizer = self._load()
        a, b = map(goal, sorted((left, right)))
        encoded = tokenizer.encode_batch([(a, b), (b, a)])
        if any(len(item.ids) > 512 for item in encoded):
            raise ValueError("The two purposes cannot be compared in full.")
        ids = numpy.array([item.ids for item in encoded], dtype=numpy.int64)
        mask = numpy.array([item.attention_mask for item in encoded], dtype=numpy.int64)
        logits, = session.run(["logits"], {"input_ids": ids, "attention_mask": mask})
        if logits.shape != (2, 3) or not numpy.isfinite(logits).all():
            raise LocalEmbeddingError("Invalid inference result.")
        # The pinned export uses entailment, neutral, contradiction, in that order.
        return float((logits[:, 0] - logits[:, 2]).min())
