"""Risk: logistic regression on features, A/B/C thresholds, hard rules, reasons (decisions 15)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from app.analysis.features import RISK_FEATURES
from app.analysis.links import brand_domain
from app.config import ARTIFACTS, settings
from app.core.texts import t
from app.core.types import Reason

# Used only until artifacts/risk.npz exists (dev/tests). Production weights come from ml/train.py.
_DEV_W = {"apk": 2.2, "lookalike": 2.5, "punycode": 1.5, "in_feed": 3.0, "shortener": 0.8, "official": -1.5,
          "ask_code": 2.0, "card_data": 2.0, "transfer": 1.4, "install": 1.2, "urgency": 0.7, "threat": 0.9,
          "prize": 0.9, "safe": -1.5, "p_not_fraud": -2.5, "max_cos_confirmed": 2.0}
_DEV_B = -1.0
RED_FLAGS = ("apk", "lookalike", "punycode", "in_feed", "shortener", "ask_code", "card_data", "transfer", "install",
             "urgency", "threat", "prize", "max_cos_confirmed")


class RiskModel:
    def __init__(self, folder: Path | None = None) -> None:
        self.load(folder)

    def load(self, folder: Path | None = None) -> None:
        folder = folder or ARTIFACTS
        self.trained = False
        self.names = list(RISK_FEATURES)
        self.w = np.array([_DEV_W[n] for n in self.names], np.float64)
        self.b = _DEV_B
        self.t_a, self.t_c = 0.35, 0.75
        p = folder / "risk.npz"
        if p.is_file():
            z = np.load(p, allow_pickle=False)
            self.names = [str(n) for n in z["feature_names"]]
            self.w = z["w"].astype(np.float64)
            self.b = float(z["b"])
            self.trained = True
        th = folder / "thresholds.json"
        if th.is_file():
            d = json.loads(th.read_text())
            self.t_a, self.t_c = float(d.get("t_a", self.t_a)), float(d.get("t_c", self.t_c))
        self.lo = settings.c("risk", "clip_low", 0.01)
        self.hi = settings.c("risk", "clip_high", 0.99)

    def score(self, f: dict) -> float:
        z = self.b + sum(w * f.get(n, 0.0) for w, n in zip(self.w, self.names))
        p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
        return min(self.hi, max(self.lo, p))

    def level(self, p: float, hard: str | None, evidence: bool = True) -> str:
        """C («высокий риск») needs a hard rule or at least one concrete red flag: on the model score alone the most a
        message gets is B («подозрительно»), so an ordinary delivery notice is never called high risk."""
        if hard:
            return "C"
        if p >= self.t_c:
            return "C" if evidence else "B"
        return "A" if p < self.t_a else "B"

    @staticmethod
    def evidence(f: dict) -> bool:
        """A concrete red flag (the same list the reasons explain)."""
        return any(f.get(n, 0.0) > (0.6 if n == "max_cos_confirmed" else 0) for n in RED_FLAGS)

    def contributions(self, f: dict) -> dict[str, float]:
        return {n: round(float(w * f.get(n, 0.0)), 4) for w, n in zip(self.w, self.names)}

    def reasons(self, f: dict, hard: str | None, level: str, links: list) -> list[Reason]:
        if level == "A":
            return [Reason("checked", 0.0, t("ru", "checked", "items"), t("uz", "checked", "items"))]
        if level not in ("B", "C"):
            return []
        brand = next((brand_domain(l.brand) for l in links if l.lookalike and l.brand), "")
        out: list[Reason] = []
        if hard:
            out.append(Reason(hard, 99.0, t("ru", "reason", hard), t("uz", "reason", hard)))
        # every red flag found in the message is explained, strongest first; the level itself comes from the model
        contrib = self.contributions(f)
        flags = sorted(((contrib.get(n, 0.0), n) for n in RED_FLAGS if f.get(n, 0.0) > (0.6 if n == "max_cos_confirmed" else 0)),
                       reverse=True)
        for c, n in flags:
            if len(out) >= 4:
                break
            out.append(Reason(n, round(c, 3), t("ru", "reason", n, brand=brand or "бренд"), t("uz", "reason", n, brand=brand or "brend")))
        if not out:
            out.append(Reason("p_not_fraud", 0.0, t("ru", "reason", "p_not_fraud"), t("uz", "reason", "p_not_fraud")))
        return out
