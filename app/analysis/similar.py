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

    def _view(self):
        """One consistent snapshot for a reader. The analyzer reads in worker threads while the slow-phase worker adds
        vectors on the event loop, so n is read once and every array is cut to it: rows below n are already written
        (and copied before any reallocation), so a reader never mixes lengths."""
        n = self.n
        return n, self.M[:n], self.ids[:n], self.scheme[:n], self.ts[:n], self.eligible[:n], self.confirmed[:n]

    def _row(self, sid: int | None, n: int) -> int | None:
        i = self.pos.get(sid) if sid is not None else None
        return i if i is not None and i < n else None

    def topk(self, emb: np.ndarray | None, k: int = 5, min_cos: float = 0.6, exclude: int | None = None,
             eligible_only: bool = True) -> list[tuple[int, float]]:
        if emb is None or emb.shape[0] != self.dim:
            return []
        n, M, ids, _, _, elig, _ = self._view()
        if not n:
            return []
        cos = M @ emb.astype(np.float32)
        if eligible_only:
            cos = np.where(elig, cos, -1.0)
        ex = self._row(exclude, n)
        if ex is not None:
            cos[ex] = -1.0
        k = min(k, n)
        idx = np.argpartition(-cos, k - 1)[:k]
        idx = idx[np.argsort(-cos[idx])]
        return [(int(ids[i]), float(cos[i])) for i in idx if cos[i] >= min_cos]

    def top1_same_scheme(self, emb: np.ndarray | None, scheme_idx: int, ts: int, lookback_s: int,
                         exclude: int | None = None) -> tuple[int | None, float]:
        if emb is None or emb.shape[0] != self.dim:
            return None, 0.0
        n, M, ids, scheme, tss, elig, _ = self._view()
        if not n:
            return None, 0.0
        mask = elig & (scheme == scheme_idx) & (np.abs(tss - ts) <= lookback_s)
        ex = self._row(exclude, n)
        if ex is not None:
            mask[ex] = False
        if not mask.any():
            return None, 0.0
        cos = np.where(mask, M @ emb.astype(np.float32), -1.0)
        i = int(np.argmax(cos))
        return int(ids[i]), float(cos[i])

    def max_cos_confirmed(self, emb: np.ndarray | None, exclude: int | None = None) -> float:
        if emb is None or emb.shape[0] != self.dim:
            return 0.0
        n, M, _, _, _, _, conf = self._view()
        conf = conf.copy()  # an analyst verdict may flip flags while we read
        ex = self._row(exclude, n)
        if ex is not None:
            conf[ex] = False
        if not n or not conf.any():
            return 0.0
        cos = np.where(conf, M @ emb.astype(np.float32), -1.0)
        return float(max(0.0, cos.max()))

    def vector(self, sid: int) -> np.ndarray | None:
        i = self.pos.get(sid)
        return None if i is None else self.M[i]
