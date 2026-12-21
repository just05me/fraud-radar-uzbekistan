"""VectorStore under concurrency: the analyzer reads it in worker threads while the slow-phase worker adds vectors."""
import sys
import threading

import numpy as np

from app.analysis.similar import VectorStore


def test_reads_while_adding_never_fail():
    rng = np.random.default_rng(1)
    vecs = rng.standard_normal((3000, 16)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    store = VectorStore(dim=16, cap=4)  # tiny capacity: the arrays get reallocated many times while readers run
    errors: list[str] = []
    stop = threading.Event()

    def reader():
        q = vecs[0]
        while not stop.is_set():
            try:
                store.topk(q, 5, min_cos=-1.0, exclude=7)
                store.top1_same_scheme(q, 0, 0, 10**9, exclude=3)
                store.max_cos_confirmed(q, exclude=5)
            except Exception as e:  # noqa: BLE001 - any exception is the bug
                errors.append(repr(e))
                return

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads as often as possible to hit the window
    threads = [threading.Thread(target=reader) for _ in range(4)]
    try:
        for t in threads:
            t.start()
        for i, v in enumerate(vecs):
            store.add(i + 1, v, i % 3, i, eligible=True, confirmed=(i % 7 == 0))
    finally:
        stop.set()
        for t in threads:
            t.join()
        sys.setswitchinterval(old)
    assert not errors, errors[:3]
    assert store.n == len(vecs)
    assert store.topk(vecs[10], 1)[0][0] == 11
