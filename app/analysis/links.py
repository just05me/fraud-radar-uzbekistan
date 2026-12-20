"""Static link analysis (nothing is opened): brand look-alikes, punycode, mixed scripts, feeds."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict, dataclass

from rapidfuzz.distance import Levenshtein

from app.analysis.feeds import feeds
from app.core.brands import SHORTENERS, brands, official_domains
from app.pipeline.indicators import _host_of, registrable

_CONF = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
    "ԁ": "d", "ѕ": "s", "ү": "y", "к": "k", "м": "m", "н": "h", "т": "t", "в": "b", "ɡ": "g",
    "ӏ": "l", "ո": "n", "ս": "u", "ı": "i", "0": "o", "1": "l", "3": "e", "5": "s", "$": "s",
})
_TOKEN = re.compile(r"[-._\d]+")


def skeleton(s: str) -> str:
    return s.lower().translate(_CONF)


@dataclass
class LinkInfo:
    raw: str
    host: str
    registrable: str
    brand: str | None = None
    official: bool = False
    lookalike: bool = False
    punycode: bool = False
    mixed_script: bool = False
    shortener: bool = False
    in_feed: bool = False
    ip: bool = False
    apk: bool = False

    def dict(self) -> dict:
        return asdict(self)


def _brand_labels() -> list[tuple[str, str]]:
    out = []
    for key, b in brands().items():
        for d in b["domains"]:
            lab = d.split(".")[0]
            if lab not in ("my", "gov", "t", "xb"):
                out.append((key, lab))
    return out


def _decode_host(host: str) -> tuple[str, bool]:
    labels, puny = [], False
    for lb in host.split("."):
        if lb.startswith("xn--"):
            puny = True
            try:
                lb = lb.encode("ascii").decode("idna")
            except UnicodeError:
                pass
        labels.append(lb)
    return ".".join(labels), puny


def analyze(raw: str) -> LinkInfo:
    host = _host_of(raw)
    uhost, puny = _decode_host(host)
    reg = registrable(uhost) or registrable(host) or uhost
    info = LinkInfo(raw=raw, host=uhost, registrable=reg, punycode=puny)
    info.apk = raw.lower().split("?")[0].endswith(".apk")
    try:
        ipaddress.ip_address(uhost)
        info.ip = True
    except ValueError:
        pass
    has_cyr = any("Ѐ" <= c <= "ӿ" for c in uhost)
    has_lat = any("a" <= c <= "z" for c in uhost)
    tld = uhost.rsplit(".", 1)[-1] if "." in uhost else ""
    info.mixed_script = (has_cyr and has_lat) or (has_cyr and tld.isascii())
    info.shortener = reg in SHORTENERS
    info.in_feed = feeds.has_host(host) or feeds.has_host(uhost) or feeds.has_url(raw) or (reg != uhost and feeds.has_host(reg))
    off = official_domains()
    if reg in off or any(uhost == d or uhost.endswith("." + d) for d in off):
        info.official = not info.mixed_script and not puny
        info.brand = off.get(reg) or next((v for d, v in off.items() if uhost.endswith("." + d)), None)
        if info.official:
            return info
    # look-alike: homoglyph skeleton, brand token inside host, or small edit distance
    body = uhost[: -len(tld) - 1] if tld else uhost
    skel_body = skeleton(body)
    tokens = [t for t in _TOKEN.split(skel_body) if t]
    reg_label = skeleton(reg.split(".")[0]) if reg else ""
    raw_label = reg.split(".")[0] if reg else ""
    for key, lab in _brand_labels():
        hit = False
        if reg_label == lab and raw_label != lab:
            hit = True
        elif len(lab) >= 4 and any(t == lab or (t.startswith(lab) or t.endswith(lab)) and len(t) - len(lab) <= 5 for t in tokens):
            hit = True
        elif len(lab) >= 5 and reg_label and abs(len(reg_label) - len(lab)) <= 2:
            dist = Levenshtein.distance(reg_label, lab)
            hit = 0 < dist <= (1 if len(lab) < 8 else 2)
        if hit:
            info.lookalike = True
            info.brand = key
            break
    return info


def brand_domain(key: str | None) -> str:
    if not key:
        return ""
    doms = brands().get(key, {}).get("domains", [])
    return doms[0] if doms else key
