"""Uzbek Cyrillic -> Latin (own table, no libraries) + text normalization."""
from __future__ import annotations

import re

_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g'", "д": "d", "е": "e", "ё": "yo",
    "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "қ": "q", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ў": "o'",
    "ф": "f", "х": "x", "ҳ": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'",
    "ь": "", "ы": "i", "э": "e", "ю": "yu", "я": "ya",
}
_VOWELS = set("аеёиоуўэюяaeiou")
UZ_CYR_LETTERS = set("ўқғҳЎҚҒҲ")

_APOS = str.maketrans({"ʻ": "'", "ʼ": "'", "`": "'", "‘": "'", "’": "'", "′": "'", "´": "'", "ʹ": "'"})
_WS = re.compile(r"\s+")


def cyr_to_lat(text: str) -> str:
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        low = ch.lower()
        lat = _MAP.get(low)
        if lat is None:
            out.append(ch)
            continue
        if low == "е":
            prev = text[i - 1].lower() if i else ""
            if not prev or not prev.isalpha() or prev in _VOWELS or prev in "ъь":
                lat = "ye"
        if ch.isupper() and lat:
            nxt_upper = i + 1 < n and text[i + 1].isupper()
            prev_upper = i > 0 and text[i - 1].isupper()
            lat = lat.upper() if (nxt_upper or prev_upper) else lat[0].upper() + lat[1:]
        out.append(lat)
    return "".join(out)


def unify_apostrophes(text: str) -> str:
    return text.translate(_APOS)


def has_uz_cyr(text: str) -> bool:
    return any(ch in UZ_CYR_LETTERS for ch in text)


# 2026 Uzbek Latin reform letters (ş ç ğ ö) seen in official channels -> classic digraphs
NEW_ALPHABET = str.maketrans({"ş": "sh", "Ş": "Sh", "ç": "ch", "Ç": "Ch", "ğ": "g'", "Ğ": "G'", "ö": "o'", "Ö": "O'"})


def normalize(text: str, lang: str) -> str:
    """Lowercase, unified apostrophes, Uzbek Cyrillic transliterated to Latin."""
    t = unify_apostrophes((text or "").translate(NEW_ALPHABET))
    if lang == "uz_cyr" or (lang == "mixed" and has_uz_cyr(t)):
        t = cyr_to_lat(t)
    return _WS.sub(" ", t).strip().lower()
