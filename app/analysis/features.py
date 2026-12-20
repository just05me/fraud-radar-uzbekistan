"""Feature flags for the scheme classifier and risk features (decisions 15.5)."""
from __future__ import annotations

from app.core.texts import dictionaries, hits

RISK_FEATURES = [
    "apk", "lookalike", "punycode", "in_feed", "shortener", "official", "ask_code", "card_data",
    "transfer", "install", "urgency", "threat", "prize", "safe", "p_not_fraud", "max_cos_confirmed",
]
DICT_FEATURES = ["ask_code", "card_data", "transfer", "install", "urgency", "threat", "prize", "safe"]
KW_SCHEMES = ["malware_apk", "tg_takeover", "prepayment", "trading", "pyramid", "bank_call", "online_credit"]
SCHEME_FLAGS = (
    ["kw_" + s for s in KW_SCHEMES]
    + ["d_" + k for k in DICT_FEATURES]
    + ["i_apk", "i_lookalike", "i_handle", "i_card", "i_phone", "i_url", "i_shortener", "i_official"]
)


def base_flags(text_norm: str, indicators: list, links: list, apk_info: dict | None, apk_mention: bool) -> dict[str, float]:
    d = dictionaries()
    f: dict[str, float] = {}
    for s in KW_SCHEMES:
        f["kw_" + s] = min(hits(text_norm, d["schemes"].get(s, [])), 3) / 3.0
    for k in DICT_FEATURES:
        f["d_" + k] = 1.0 if hits(text_norm, d["features"].get(k, [])) else 0.0
    types = {i.type for i in indicators if i.owner == "scammer"}
    f["i_apk"] = 1.0 if (apk_info or apk_mention or any(l.apk for l in links)) else 0.0
    f["i_lookalike"] = 1.0 if any(l.lookalike for l in links) else 0.0
    f["i_handle"] = 1.0 if "handle" in types else 0.0
    f["i_card"] = 1.0 if "card" in types else 0.0
    f["i_phone"] = 1.0 if "phone" in types else 0.0
    f["i_url"] = 1.0 if ("url" in types or "domain" in types) else 0.0
    f["i_shortener"] = 1.0 if any(l.shortener for l in links) else 0.0
    f["i_official"] = 1.0 if any(l.official for l in links) else 0.0
    return f


def risk_features(flags: dict, links: list, p_not_fraud: float, max_cos: float) -> dict[str, float]:
    return {
        "apk": flags["i_apk"],
        "lookalike": flags["i_lookalike"],
        "punycode": 1.0 if any(l.punycode or l.mixed_script for l in links) else 0.0,
        "in_feed": 1.0 if any(l.in_feed for l in links) else 0.0,
        "shortener": flags["i_shortener"],
        "official": flags["i_official"],
        "ask_code": flags["d_ask_code"],
        "card_data": flags["d_card_data"],
        "transfer": flags["d_transfer"],
        "install": flags["d_install"],
        "urgency": flags["d_urgency"],
        "threat": flags["d_threat"],
        "prize": flags["d_prize"],
        "safe": flags.get("d_safe", 0.0),
        "p_not_fraud": float(p_not_fraud),
        "max_cos_confirmed": float(max(0.0, max_cos)),
    }
