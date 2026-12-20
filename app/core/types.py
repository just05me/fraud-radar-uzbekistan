"""Module contracts (tz-dev section 6)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SCHEMES = [
    "malware_apk", "tg_takeover", "prepayment", "trading", "pyramid",
    "bank_call", "online_credit", "other", "not_fraud",
]
FRAUD_SCHEMES = SCHEMES[:-1]
LANGS = ["ru", "uz_lat", "uz_cyr", "mixed", "other"]
SOURCES = ["citizen", "channel", "dataset", "synthetic", "legit"]
REGIONS = [
    "tashkent_city", "tashkent", "andijan", "bukhara", "jizzakh", "kashkadarya", "navoi",
    "namangan", "samarkand", "surkhandarya", "syrdarya", "fergana", "khorezm", "karakalpakstan",
]
AGE_GROUPS = ["lt18", "18_24", "25_34", "35_44", "45_59", "60p"]


@dataclass
class SignalInput:
    source: str
    channel: str
    ts: int
    raw_type: str
    text: str | None = None
    file_bytes: bytes | None = None
    mime: str | None = None
    reporter_id: str | None = None
    ui_lang: str = "ru"
    filename: str | None = None
    ext_ref: str | None = None


@dataclass
class Indicator:
    type: str
    value: str
    owner: str = "scammer"  # 'scammer' | 'reporter'


@dataclass
class Reason:
    code: str
    weight: float
    text_ru: str
    text_uz: str


@dataclass
class AnalysisResult:
    status: str  # 'ok' | 'insufficient' | 'failed'
    extracted_text: str  # masked
    lang: str = "other"
    scheme: str = "other"
    scheme_conf: float = 0.0
    risk: float = 0.0
    level: str = "N"  # A/B/C or N
    reasons: list[Reason] = field(default_factory=list)
    indicators: list[Indicator] = field(default_factory=list)
    similar: list[dict] = field(default_factory=list)
    campaign_hint: dict | None = None
    embedding: np.ndarray | None = None
    # extras for the analyst / storage
    text_norm: str = ""
    raw_type: str = "text"
    features: dict = field(default_factory=dict)
    contributions: dict = field(default_factory=dict)
    links: list[dict] = field(default_factory=list)
    apk: dict | None = None
    hard_rule: str | None = None
    error: str | None = None

    @property
    def scammer_indicators(self) -> list[Indicator]:
        return [i for i in self.indicators if i.owner == "scammer"]
