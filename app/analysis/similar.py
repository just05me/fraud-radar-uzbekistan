"""In-memory embedding matrix: top-k neighbours, same-scheme top-1, similarity to confirmed fraud."""
from __future__ import annotations

import numpy as np


class VectorStore:
    def __init__(self, dim: int = 384, cap: int = 4096) -> None:
        self.dim = dim
        self.n = 0
        self._alloc(cap)
        self.pos: dict[int, int] = {}

    def _alloc(self, cap: int) -> None:
        old = self.n
        M = np.zeros((cap, self.dim), np.float32)
        ids = np.zeros(cap, np.int64)
        scheme = np.full(cap, -1, np.int16)
        ts = np.zeros(cap, np.int64)
        elig = np.zeros(cap, bool)
        conf = np.zeros(cap, bool)
        if old:
            M[:old], ids[:old], scheme[:old] = self.M[:old], self.ids[:old], self.scheme[:old]
            ts[:old], elig[:old], conf[:old] = self.ts[:old], self.eligible[:old], self.confirmed[:old]
        self.M, self.ids, self.scheme, self.ts, self.eligible, self.confirmed = M, ids, scheme, ts, elig, conf
        self.cap = cap

    def add(self, sid: int, emb: np.ndarray, scheme_idx: int, ts: int, eligible: bool, confirmed: bool = False) -> None:
        if emb is None or emb.shape[0] != self.dim:
            return
        if self.n == self.cap:
            self._alloc(self.cap * 2)
        i = self.n
        self.M[i], self.ids[i], self.scheme[i], self.ts[i] = emb, sid, scheme_idx, ts
        self.eligible[i], self.confirmed[i] = eligible, confirmed
        self.pos[sid] = i
        self.n += 1

    def set_confirmed(self, sids, flag: bool) -> None:
        for s in sids:
            i = self.pos.get(s)
            if i is not None:
                self.confirmed[i] = flag

    def _cos(self, emb: np.ndarray) -> np.ndarray:
        return self.M[: self.n] @ emb.astype(np.float32)

    def topk(self, emb: np.ndarray | None, k: int = 5, min_cos: float = 0.6, exclude: int | None = None,
             eligible_only: bool = True) -> list[tuple[int, float]]:
        if emb is None or not self.n or emb.shape[0] != self.dim:
            return []
        cos = self._cos(emb)
        if eligible_only:
            cos = np.where(self.eligible[: self.n], cos, -1.0)
        if exclude is not None and exclude in self.pos:
            cos[self.pos[exclude]] = -1.0
        k = min(k, self.n)
        idx = np.argpartition(-cos, k - 1)[:k]
        idx = idx[np.argsort(-cos[idx])]
        return [(int(self.ids[i]), float(cos[i])) for i in idx if cos[i] >= min_cos]

    def top1_same_scheme(self, emb: np.ndarray | None, scheme_idx: int, ts: int, lookback_s: int,
                         exclude: int | None = None) -> tuple[int | None, float]:
        if emb is None or not self.n or emb.shape[0] != self.dim:
            return None, 0.0
        n = self.n
        mask = self.eligible[:n] & (self.scheme[:n] == scheme_idx) & (np.abs(self.ts[:n] - ts) <= lookback_s)
        if exclude is not None and exclude in self.pos:
            mask[self.pos[exclude]] = False
        if not mask.any():
            return None, 0.0
        cos = np.where(mask, self._cos(emb), -1.0)
        i = int(np.argmax(cos))
        return int(self.ids[i]), float(cos[i])

    def max_cos_confirmed(self, emb: np.ndarray | None, exclude: int | None = None) -> float:
        if emb is None or not self.n or emb.shape[0] != self.dim or not self.confirmed[: self.n].any():
            return 0.0
        cos = np.where(self.confirmed[: self.n], self._cos(emb), -1.0)
        if exclude is not None and exclude in self.pos:
            cos[self.pos[exclude]] = -1.0
        return float(max(0.0, cos.max()))

    def vector(self, sid: int) -> np.ndarray | None:
        i = self.pos.get(sid)
        return None if i is None else self.M[i]
