"""Fast phase: analyze(SignalInput) -> AnalysisResult (tz-dev section 3)."""
from __future__ import annotations

import asyncio
import re

import numpy as np

from app.analysis import apk as apk_mod
from app.analysis import embed, extract
from app.analysis import links as links_mod
from app.analysis.features import base_flags, risk_features
from app.analysis.feeds import feeds
from app.analysis.risk import RiskModel
from app.analysis.scheme import SchemeModel, best_fraud, scheme_override
from app.config import settings
from app.core.types import SCHEMES, AnalysisResult, Indicator, SignalInput
from app.pipeline import indicators as ind_mod
from app.pipeline import lang as lang_mod
from app.pipeline import masking
from app.pipeline.translit import normalize

_WORD = re.compile(r"\w", re.U)
_URLISH = re.compile(r"(?:https?://|www\.)\S+|\S+\.[a-z]{2,24}(?:/\S*)?", re.I)


def classify_file(mime: str | None, filename: str | None, data: bytes) -> str | None:
    fn, m = (filename or "").lower(), (mime or "").lower()
    if fn.endswith(".apk") or m == "application/vnd.android.package-archive" or apk_mod.is_apk(data):
        return "apk"
    if m.startswith("image/") or data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return "image"
    if m.startswith("audio/") or m.startswith("video/") or data[:4] == b"OggS" or data[:3] == b"ID3" or fn.endswith((".ogg", ".oga", ".mp3", ".m4a", ".wav", ".opus")):
        return "audio"
    return None


class Analyzer:
    def __init__(self, store, engine=None) -> None:
        self.store = store
        self.engine = engine
        self.scheme = SchemeModel()
        self.risk = RiskModel()

    def reload(self) -> None:
        self.scheme.load()
        self.risk.load()

    async def analyze(self, inp: SignalInput, emb: np.ndarray | None = None) -> AnalysisResult:
        text = (inp.text or "").strip()
        raw_type = inp.raw_type
        apk_info = None
        if inp.file_bytes:
            kind = classify_file(inp.mime, inp.filename, inp.file_bytes)
            try:
                if kind == "image":
                    raw_type = "image"
                    text = (text + "\n" + await extract.from_image(inp.file_bytes, inp.mime)).strip()
                elif kind == "audio":
                    raw_type = "audio"
                    text = (text + "\n" + await extract.from_audio(inp.file_bytes, inp.mime)).strip()
                elif kind == "apk":
                    raw_type = "apk"
                    apk_info = await asyncio.to_thread(apk_mod.analyze, inp.file_bytes)
                else:
                    return AnalysisResult(status="failed", extracted_text=masking.apply(text, []), error="unsupported", raw_type=raw_type)
            except extract.ExtractUnavailable:
                if not text:
                    return AnalysisResult(status="failed", extracted_text="", error="extract_unavailable", raw_type=raw_type)
        return await asyncio.to_thread(self.analyze_text, text, inp.source, raw_type, apk_info, emb)

    def hard_rule(self, inds: list[Indicator], links: list, apk_info: dict | None) -> str | None:
        if self.engine and any(self.engine.is_confirmed(i.type, i.value) for i in inds if i.owner == "scammer" and i.type != "brand"):
            return "hard_confirmed"
        if any(l.in_feed for l in links):
            return "hard_feed"
        if apk_info and feeds.has_hash(apk_info.get("sha256", "")):
            return "hard_apk"
        return None

    def analyze_text(self, text: str, source: str = "citizen", raw_type: str = "text",
                     apk_info: dict | None = None, emb: np.ndarray | None = None) -> AnalysisResult:
        text = text or ""
        lang = lang_mod.detect(text)
        norm = normalize(text, lang)
        inds = ind_mod.extract(text, source)
        if apk_info and not apk_info.get("error"):
            inds.append(Indicator("apk_hash", apk_info["sha256"]))
        masked = masking.apply(text, inds)
        url_inds = [i for i in inds if i.type == "url"]
        url_hosts = {ind_mod.registrable(ind_mod._host_of(i.value)) for i in url_inds}
        targets = [i.value for i in url_inds] + [i.value for i in inds if i.type == "domain" and i.value not in url_hosts]
        links = [links_mod.analyze(v) for v in targets]
        scam = [i for i in inds if i.owner == "scammer" and i.type != "brand"]
        if raw_type == "text" and scam and not _WORD.search(_URLISH.sub("", text)):
            raw_type = "url"
        meaningful = len(_WORD.findall(_URLISH.sub("", masked)))
        if meaningful < settings.c("risk", "min_chars", 15) and not scam and not apk_info:
            return AnalysisResult(status="insufficient", extracted_text=masked, lang=lang, level="N",
                                  indicators=inds, text_norm=norm, raw_type=raw_type)
        if emb is None:
            emb = embed.encode([norm or masked])[0]
        flags = base_flags(norm, inds, links, apk_info, ind_mod.mentions_apk(text))
        scheme, conf, probs = self.scheme.predict(emb, flags)
        max_cos = self.store.max_cos_confirmed(emb) if self.store else 0.0
        feats = risk_features(flags, links, probs.get("not_fraud", 0.0), max_cos)
        hard = self.hard_rule(inds, links, apk_info)
        p = self.risk.score(feats)
        level = self.risk.level(p, hard, self.risk.evidence(feats))
        if hard:
            p = max(p, self.risk.t_c)
        if level in ("B", "C") and scheme == "not_fraud":
            scheme = best_fraud(probs)
            conf = probs.get(scheme, conf)
        protected = scheme in ("malware_apk", "trading") or (
            scheme == "prepayment" and flags.get("kw_prepayment", 0) > 0)
        override = scheme_override(norm) if level in ("B", "C") and not protected else None
        if override and override != scheme:
            scheme, conf = override, max(float(conf), probs.get(override, 0.0))
        reasons = self.risk.reasons(feats, hard, level, links)
        similar = []
        if self.store:
            similar = [{"signal_id": sid, "cos": round(c, 3)} for sid, c in self.store.topk(emb, 5, min_cos=0.6)]
        hint = self.engine.hint(scam, similar) if (self.engine and level in ("B", "C")) else None
        return AnalysisResult(
            status="ok", extracted_text=masked, lang=lang, scheme=scheme, scheme_conf=round(float(conf), 3),
            risk=round(p, 4), level=level, reasons=reasons, indicators=inds, similar=similar,
            campaign_hint=hint, embedding=emb, text_norm=norm, raw_type=raw_type,
            features={k: round(v, 3) for k, v in feats.items()}, contributions=self.risk.contributions(feats),
            links=[l.dict() for l in links], apk=apk_info, hard_rule=hard,
        )


def scheme_index(code: str) -> int:
    return SCHEMES.index(code) if code in SCHEMES else SCHEMES.index("other")
