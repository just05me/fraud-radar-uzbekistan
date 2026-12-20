"""Sentence embeddings: fastembed (ONNX, no PyTorch); hashing fallback for tests/offline."""
from __future__ import annotations

import logging
import zlib

import numpy as np

from app.config import DATA, settings

log = logging.getLogger("embed")
MAX_CHARS = 1500


def _normalize(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return (m / n).astype(np.float32)


class HashEmbedder:
    """Deterministic signed char n-gram hashing. Used by tests and as offline fallback."""

    name = "hash"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            t = f"  {(text or '')[:MAX_CHARS].lower()}  "
            for n in (3, 4, 5):
                for j in range(len(t) - n + 1):
                    h = zlib.crc32(t[j:j + n].encode("utf-8"))
                    out[i, h % self.dim] += 1.0 if h & 0x80000000 else -1.0
        return _normalize(out)


class FastEmbedder:
    def __init__(self, name: str) -> None:
        from fastembed import TextEmbedding

        self.name = name
        self.model = TextEmbedding(name, cache_dir=str(DATA / "models"))
        self.dim = len(next(iter(self.model.embed(["probe"]))))

    def encode(self, texts: list[str]) -> np.ndarray:
        clean = [(t or " ")[:MAX_CHARS] for t in texts]
        return _normalize(np.asarray(list(self.model.embed(clean, batch_size=64)), dtype=np.float32))


_EMB = None


def get():
    global _EMB
    if _EMB is None:
        if settings.embed_model == "hash":
            _EMB = HashEmbedder()
        else:
            try:
                _EMB = FastEmbedder(settings.embed_model)
            except Exception as e:  # noqa: BLE001 - keep serving with the fallback
                log.error("fastembed unavailable (%s), using hash fallback", type(e).__name__)
                _EMB = HashEmbedder()
    return _EMB


def encode(texts: list[str]) -> np.ndarray:
    return get().encode(texts)
