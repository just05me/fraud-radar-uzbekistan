"""Scheme classifier: multinomial LR on [embedding + flags], weights in numpy (artifacts/scheme.npz)."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from app.analysis.features import DICT_FEATURES, KW_SCHEMES
from app.config import ARTIFACTS
from app.core.types import SCHEMES


def rule_predict(flags: dict) -> tuple[str, float, dict]:
    scores = {s: flags.get("kw_" + s, 0.0) for s in KW_SCHEMES}
    if flags.get("i_apk"):
        scores["malware_apk"] += 1.0
    if flags.get("i_lookalike") or flags.get("d_ask_code") or flags.get("d_card_data"):
        scores["bank_call"] += 0.4
    best = max(scores, key=scores.get)
    if scores[best] <= 0:
        fraudish = any(flags.get("d_" + k) for k in ("ask_code", "transfer", "prize", "install", "card_data"))
        best = "other" if fraudish else "not_fraud"
    probs = {s: 0.02 for s in SCHEMES}
    probs[best] = 0.6
    if best != "not_fraud":
        probs["not_fraud"] = 0.1
    return best, 0.6, probs


class SchemeModel:
    def __init__(self, path: Path | None = None) -> None:
        self.load(path)

    def load(self, path: Path | None = None) -> None:
        path = path or ARTIFACTS / "scheme.npz"
        self.ok = False
        if path.is_file():
            z = np.load(path, allow_pickle=False)
            self.W = z["W"].astype(np.float32)
            self.b = z["b"].astype(np.float32)
            self.classes = [str(c) for c in z["classes"]]
            self.flag_names = [str(c) for c in z["flag_names"]]
            self.dim = int(z["dim"])
            self.ok = True

    def vector(self, emb: np.ndarray, flags: dict) -> np.ndarray:
        return np.concatenate([emb.astype(np.float32), np.array([flags.get(n, 0.0) for n in self.flag_names], np.float32)])

    def predict(self, emb: np.ndarray | None, flags: dict) -> tuple[str, float, dict]:
        if not self.ok or emb is None or emb.shape[0] != self.dim:
            return rule_predict(flags)
        z = self.vector(emb, flags) @ self.W + self.b
        z = z - z.max()
        p = np.exp(z)
        p /= p.sum()
        probs = {c: float(v) for c, v in zip(self.classes, p)}
        best = max(probs, key=probs.get)
        return best, probs[best], probs


# Explicit rules for two frequent patterns the statistical model confuses (found on real checks, 20.12.2026).
# They run on normalized text (lowercase, Uzbek Cyrillic already in Latin) and only for levels B and C.
_LOAN = re.compile(r"(?<![\w'])(?:займи(?:те)?|займ[её]шь|одолжи(?:те)?|одолжишь|дай в долг|в долг|"
                   r"верну завтра|завтра верну|верну вечером|верну через|верну сегодня|qarz\w*|qaytaraman|"
                   r"qaytarib beraman)(?![\w])")
_CARD_BLOCKED = re.compile(r"(карт\w{0,4}[^.!?]{0,30}заблокир|заблокир\w{0,6}[^.!?]{0,30}карт|karta\w{0,6}[^.!?]{0,30}blok|"
                           r"blok\w{0,8}[^.!?]{0,30}karta)")
_CODE = re.compile(r"(?<![\w])(?:код\w*|kod\w*|sms\w*|смс\w*|cvv\w*|парол\w*|parol\w*)")


def scheme_override(norm: str) -> str | None:
    """A message from a hijacked account asking to borrow money, or a «bank» that blocked the card and wants a code."""
    s = norm or ""
    if _CARD_BLOCKED.search(s) and _CODE.search(s):
        return "bank_call"
    if _LOAN.search(s):
        return "tg_takeover"
    return None


def best_fraud(probs: dict) -> str:
    cand = {k: v for k, v in probs.items() if k != "not_fraud"}
    return max(cand, key=cand.get) if cand else "other"


__all__ = ["SchemeModel", "rule_predict", "best_fraud", "scheme_override", "DICT_FEATURES"]
