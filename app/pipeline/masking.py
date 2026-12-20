"""Masking (decision 14.1): reporter's card, phone and name are hidden; scammer indicators stay."""
from __future__ import annotations

import re

from app.core.types import Indicator

_SEP = r"[\s\-().]{0,3}"
_GENERIC = {
    "mijoz", "mijozimiz", "foydalanuvchi", "abonent", "клиент", "абонент", "пользователь",
    "пользователи", "клиенты", "mijozlar", "fuqaro", "гражданин", "do'st", "друг",
}
_NAME_RE = [
    re.compile(r"(?i)\b(меня зовут|mening ismim|ismim|с уважением,?)\s+([A-ZА-ЯЁЎҚҒҲ][\w'’-]+(?:\s+[A-ZА-ЯЁЎҚҒҲ][\w'’-]+)?)"),
    re.compile(r"\b([Уу]важаем(?:ый|ая)|[Hh]urmatli|[Ҳҳ]урматли|[Дд]орог(?:ой|ая))\s+([A-ZА-ЯЁЎҚҒҲ][\w'’-]+)"),
]


def _digit_rx(digits: str) -> re.Pattern:
    return re.compile(r"(?<!\d)\+?" + _SEP.join(re.escape(d) for d in digits) + r"(?!\d)")


def mask_card(digits: str) -> str:
    return f"{digits[:4]} **** **** {digits[-4:]}"


def mask_phone(num: str) -> str:
    d = re.sub(r"\D", "", num)
    if d.startswith("998") and len(d) == 12:
        return f"+998 ** *** ** {d[-2:]}"
    return "+" + "*" * max(0, len(d) - 2) + d[-2:]


def apply(text: str, indicators: list[Indicator]) -> str:
    if not text:
        return ""
    out = text
    for ind in indicators:
        if ind.owner != "reporter":
            continue
        if ind.type == "card":
            out = _digit_rx(ind.value).sub(mask_card(ind.value), out)
        elif ind.type == "phone":
            d = re.sub(r"\D", "", ind.value)
            variants = [d] + ([d[3:]] if d.startswith("998") else [])
            for v in variants:
                out = _digit_rx(v).sub(mask_phone(ind.value), out)
    for rx in _NAME_RE:
        out = rx.sub(lambda m: m.group(0) if m.group(2).lower() in _GENERIC else f"{m.group(1)} [имя]", out)
    return out
