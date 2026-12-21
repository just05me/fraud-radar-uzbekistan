"""Indicators: URLs, domains, .apk, phones, cards (Luhn), @handles, t.me, brands."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import tldextract

from app.core.brands import PLATFORM_DOMAINS, match_brands
from app.core.types import Indicator
from app.pipeline.translit import normalize, unify_apostrophes

# bundled Public Suffix List snapshot, never goes to the network
_TLD = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)

URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"'«»()\[\]{}|\\^]+")
DOMAIN_RE = re.compile(
    r"(?i)(?<![@\w.\-/])((?:[a-z0-9Ѐ-ӿ](?:[a-z0-9Ѐ-ӿ\-]{0,61}[a-z0-9Ѐ-ӿ])?\.)+"
    r"(?:[a-z]{2,24}|рф))(?![\w\-])(/[^\s<>\"'«»()]*)?"
)
TME_RE = re.compile(r"(?i)\b(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(\+?[A-Za-z0-9_\-]{2,64})")
HANDLE_RE = re.compile(r"(?<![\w@./])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
CARD_RE = re.compile(r"(?<!\d)(\d{4})[ \-]?(\d{4})[ \-]?(\d{4})[ \-]?(\d{4})(?!\d)")
PHONE_UZ_RE = re.compile(r"(?<![\d+])\+?\s?998[\s\-().]*(\d{2})[\s\-().]*(\d{3})[\s\-.]*(\d{2})[\s\-.]*(\d{2})(?!\d)")
PHONE_LOCAL_RE = re.compile(
    r"(?<![\d+])\(?(20|33|50|55|61|62|65|66|67|69|71|72|73|74|75|76|77|78|79|88|90|91|93|94|95|97|98|99)\)?"
    r"[\s\-.]?(\d{3})[\s\-.]?(\d{2})[\s\-.]?(\d{2})(?!\d)"
)
PHONE_INTL_RE = re.compile(r"(?<![\d+])\+(?!998)(\d[\d\s\-().]{8,17}\d)(?!\d)")
APK_RE = re.compile(r"(?i)\.apk\b|\bapk[\s-]?(?:файл|fayl|file)")  # «app.apk» and «apk-файл» / «apk fayl»

_TME_SKIP = {"s", "c", "share", "addstickers", "addemoji", "joinchat", "iv", "proxy", "socks", "login"}

SCAMMER_MARKERS = (
    "переведи", "перевод", "перечисл", "на карт", "на номер", "карта для", "номер карты", "оплат",
    "отправ", "скинь", "скиньте", "звони", "позвони", "свяжи", "пиши", "напиши", "whatsapp",
    "ватсап", "телеграм", "контакт", "получател", "реквизит", "пополни", "менеджер", "оператор",
    "o'tkaz", "kartaga", "karta raqami", "raqamiga", "to'lov", "qo'ng'iroq", "bog'lan", "yozing",
    "murojaat", "telefon qiling", "yubor", "tashla", "hisobiga", "raqamga", "operator", "menejer",
)
REPORTER_MARKERS = (
    "моя карта", "моей карт", "мою карт", "мой номер", "моего номер", "с моей", "мне ", "меня ",
    "mening kartam", "kartamdan", "kartamga", "mening raqamim", "raqamimga", "menga ", "meni ",
)
# The reporter's own card or number right before it: always masked, whatever else is around.
OWN_MARKERS = (
    "моя карта", "моей карт", "мою карт", "мой номер", "моего номер", "мой телефон", "моего телефон",
    "mening kartam", "kartam", "mening raqamim", "raqamim", "менинг картам", "менинг рақамим", "рақамим",
)
# A number the reporter got a call or a message from, or was told to pay to, belongs to the other side even when the
# reporter speaks about themselves: «мне звонили с номера …», «menga … raqamidan qo'ng'iroq qilishdi».
INCOMING_MARKERS = (
    "звонил", "звонок с", "звонок от", "звонят с", "с номера", "с телефона", "с этого номер", "написал", "пишут с",
    "смс с", "sms с", "сообщение с", "прислал", "просил", "просят", "требова", "сказал", "мошенни", "звонивш",
    "raqamidan", "raqamdan", "nomerdan", "nomeridan", "qo'ng'iroq qil", "telefon qil", "yozishdi", "so'rashdi",
    "so'radi", "talab qil", "firibgar",
    "рақамидан", "рақамдан", "қўнғироқ қил", "телефон қил", "ёзишди", "сўрашди", "сўради", "фирибгар",
)


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def registrable(host: str) -> str:
    host = host.lower().strip(".")
    ext = _TLD(host)
    if not ext.suffix or not ext.domain:
        return ""
    return f"{ext.domain}.{ext.suffix}"


def _host_of(url: str) -> str:
    u = url if "://" in url else "http://" + url
    try:
        return (urlsplit(u).hostname or "").lower()
    except ValueError:
        return ""


def _owner(text_low: str, start: int, end: int, source: str | None) -> str:
    if source in ("channel", "dataset", "synthetic"):
        return "scammer"
    before = text_low[max(0, start - 70):start]
    after = text_low[end:end + 25]
    if any(m in before[-25:] for m in OWN_MARKERS):
        return "reporter"
    if any(m in before[-45:] or m in after for m in INCOMING_MARKERS):
        return "scammer"
    rep = any(m in before[-35:] for m in REPORTER_MARKERS)
    scam = any(m in before or m in after for m in SCAMMER_MARKERS)
    if scam and not rep:
        return "scammer"
    return "reporter"


def extract(text: str, source: str | None = None) -> list[Indicator]:
    if not text:
        return []
    raw = unify_apostrophes(text)
    low = raw.lower()
    out: list[Indicator] = []
    seen: set[tuple[str, str]] = set()
    taken: list[tuple[int, int]] = []

    def add(t: str, v: str, owner: str = "scammer") -> None:
        if v and (t, v) not in seen:
            seen.add((t, v))
            out.append(Indicator(t, v, owner))

    def overlaps(a: int, b: int) -> bool:
        return any(a < y and x < b for x, y in taken)

    # t.me links -> handles
    for m in TME_RE.finditer(raw):
        name = m.group(1)
        taken.append(m.span())
        if name.startswith("+") or name.lower() == "joinchat":
            add("url", m.group(0).lower())
        elif name.lower() not in _TME_SKIP:
            add("handle", "@" + name.lower())

    # URLs and bare domains
    spans: list[tuple[int, int, str]] = []
    for m in URL_RE.finditer(raw):
        spans.append((m.start(), m.end(), m.group(0).rstrip(".,;:!?)»")))
    for m in DOMAIN_RE.finditer(raw):
        if not any(m.start() < e and s < m.end() for s, e, _ in spans):
            spans.append((m.start(), m.end(), m.group(0).rstrip(".,;:!?)»")))
    for s, e, url in spans:
        if overlaps(s, e):
            continue
        host = _host_of(url)
        reg = registrable(host) if host else ""
        if not reg or reg in ("t.me", "telegram.me", "telegram.dog"):
            continue
        taken.append((s, e))
        path = url.split(host, 1)[-1] if host and host in url.lower() else ""
        if reg not in PLATFORM_DOMAINS:
            add("domain", reg)
        if (path and path not in ("/", "")) or reg in PLATFORM_DOMAINS:
            norm = url.lower() if url.lower().startswith("http") else "http://" + url.lower()
            add("url", norm)

    # cards (Luhn) - before phones so 16 digits are not read as a phone
    work = list(raw)
    for m in CARD_RE.finditer(raw):
        digits = "".join(m.groups())
        if luhn_ok(digits):
            add("card", digits, _owner(low, m.start(), m.end(), source))
            for i in range(m.start(), m.end()):
                work[i] = " "
    wtext = "".join(work)

    for rx, local in ((PHONE_UZ_RE, False), (PHONE_LOCAL_RE, True)):
        for m in rx.finditer(wtext):
            if overlaps(*m.span()):
                continue
            num = "+998" + "".join(m.groups())
            taken.append(m.span())
            add("phone", num, _owner(low, m.start(), m.end(), source))
    for m in PHONE_INTL_RE.finditer(wtext):
        if overlaps(*m.span()):
            continue
        digits = re.sub(r"\D", "", m.group(1))
        if 10 <= len(digits) <= 15:
            taken.append(m.span())
            add("phone", "+" + digits, _owner(low, m.start(), m.end(), source))

    for m in HANDLE_RE.finditer(raw):
        if not overlaps(*m.span()):
            add("handle", "@" + m.group(1).lower())

    for b in match_brands(normalize(raw, "mixed")):
        add("brand", b)
    return out


def mentions_apk(text: str) -> bool:
    return bool(APK_RE.search(text or ""))
