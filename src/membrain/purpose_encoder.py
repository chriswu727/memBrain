"""Compare two verbatim activity descriptions with a closed, one-token local decision.

The model sees only plain text quotes in canonical order. The only reusable attention
state is for the constant instruction. Never retain a continuation or generate text.
"""
import os
import threading
from pathlib import Path

from .local_embeddings import LocalEmbeddingError, _onnxruntime
from .purpose_assets import read_verified, verified_weights

_PREFIX = (
    "<|im_start|>system\nDecide whether two descriptions denote the same specific activity, "
    "possibly in different words or languages. Require equivalent actions, objects, goals and "
    "direction. If either describes a different task or you are unsure, answer No. "
    "Reply only Yes or No.<|im_end|>\n<|im_start|>user\n"
)
_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n"


def _inputs(ids, past):
    import numpy as np

    previous = next(iter(past.values())).shape[2]
    return {**past, "input_ids": np.array([ids], dtype=np.int64),
            "attention_mask": np.ones((1, previous + len(ids)), dtype=np.int64)}


def _load(directory, threads):
    import numpy as np
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_str(read_verified(directory, "tokenizer.json").decode())
    tokenizer.no_truncation()
    tokenizer.no_padding()
    ort = _onnxruntime()
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, min(threads, os.cpu_count() or 1))
    options.inter_op_num_threads = 1
    model = read_verified(directory, "model_q4.onnx")
    with verified_weights(directory) as weights:
        options.add_external_initializers_from_files_in_memory(
            list(weights), list(weights.values()), [len(w) for w in weights.values()])
        session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])

    names = [item.name for item in session.get_inputs() if item.name.startswith("past_key_values.")]
    empty = {name: np.empty((1, 8, 0, 128), dtype=np.float32) for name in names}
    outputs = [name.replace("past_key_values.", "present.") for name in names]
    prefix = tokenizer.encode(_PREFIX, add_special_tokens=False).ids
    states = session.run(outputs, _inputs(prefix, empty))
    return session, tokenizer, dict(zip(names, states, strict=True))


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

    def __call__(self, left: str, right: str) -> float:
        import numpy as np

        if any(not 1 <= len(text) <= 60 or not all(c.isalpha() or c == " " for c in text)
               for text in (left, right)):
            raise ValueError("Expected two bounded plain-text purpose quotes.")
        if not self._lock.acquire(blocking=False):
            raise LocalEmbeddingError("The purpose model is busy.")
        try:
            if self._failed:
                raise LocalEmbeddingError("Check the purpose model installation and restart.")
            if self._runtime is None:
                try:
                    self._runtime = _load(self._directory, self._threads)
                except Exception:
                    self._failed = True
                    raise
            session, tokenizer, past = self._runtime
            text = "\n".join(sorted((left, right))) + _SUFFIX
            ids = tokenizer.encode(text, add_special_tokens=False).ids
            if len(ids) > 160:
                raise ValueError("The purposes cannot be compared in full.")
            logits, = session.run(["logits"], _inputs(ids, past))
            row = logits[0, -1]
            if not np.isfinite(row).all():
                raise LocalEmbeddingError("Invalid inference result.")
            return float(row[tokenizer.token_to_id("Yes")] - row[tokenizer.token_to_id("No")])
        finally:
            self._lock.release()
