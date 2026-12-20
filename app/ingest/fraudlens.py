"""FraudLens v2 (posts of Russian anti-fraud Telegram channels) -> dataset signals for the cold start.

These are posts *about* fraud, not scam messages, and they are about Russia: they are stored with
source='dataset' (badge «датасет»), never shown as Uzbek citizen reports, and only clearly malicious
indicators may join them into a campaign (see campaigns.engine.union_keys).
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from app.config import DATA
from app.core.types import SignalInput

RAW = DATA / "raw" / "fraudlens_v2_combined.jsonl"
_MD = re.compile(r"\*\*|__|`")

# FraudLens fraud_type -> nearest scheme of ours (used only as a weak hint for training, never as ground truth)
TYPE_HINT = {"phishing": "tg_takeover", "investment_scam": "trading", "bank_scam": "bank_call", "phone_scam": "bank_call",
             "recruitment_scam": "prepayment", "online_scam": "prepayment", "social_engineering": None}


def rows(path: Path = RAW) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def clean(text: str) -> str:
    return _MD.sub("", text or "").strip()


def to_input(r: dict) -> SignalInput | None:
    text = clean(r.get("text_clean", ""))
    if len(text) < 40:
        return None
    try:
        ts = int(datetime.fromisoformat(r["date"]).timestamp())
    except (KeyError, ValueError):
        return None
    return SignalInput(source="dataset", channel=f"fraudlens:{r.get('channel', '?')}", ts=ts, raw_type="text",
                       text=text[:5000], reporter_id=None, ui_lang="ru", ext_ref=f"fraudlens:{r['id']}")


def inputs(limit: int | None = None, since: int | None = None) -> list[SignalInput]:
    out = [i for i in (to_input(r) for r in rows()) if i and (since is None or i.ts >= since)]
    out.sort(key=lambda i: i.ts)
    return out[-limit:] if limit else out
