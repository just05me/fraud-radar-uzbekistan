"""Shared web helpers: templates, filters, panel session, CSRF, Telegram initData check."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import ROOT, settings
from app.core.texts import t, texts
from app.core.types import AGE_GROUPS, FRAUD_SCHEMES, REGIONS, SCHEMES

TZ = timezone(timedelta(hours=5))  # Asia/Tashkent
COOKIE = "fr_panel"
LANG_COOKIE = "fr_lang"
SESSION_AGE = 12 * 3600
BRAND_NAME = {"payme": "Payme", "click": "Click", "uzum": "Uzum", "humo": "Humo", "uzcard": "Uzcard", "paynet": "Paynet",
              "kapitalbank": "Kapitalbank", "xalqbank": "Xalq banki", "agrobank": "Agrobank", "ipotekabank": "Ipoteka-bank",
              "hamkorbank": "Hamkorbank", "aloqabank": "Aloqabank", "tbcbank": "TBC Bank", "anorbank": "Anorbank",
              "asakabank": "Asakabank", "nbu": "NBU", "davrbank": "Davr Bank", "cbu": "CBU", "soliq": "Soliq", "mygov": "my.gov.uz",
              "iiv": "IIV", "olx": "OLX", "telegram": "Telegram", "beeline": "Beeline", "ucell": "Ucell", "uzmobile": "Uzmobile",
              "mobiuz": "Mobiuz"}
_ser = URLSafeTimedSerializer(settings.session_secret, salt="panel")

templates = Jinja2Templates(directory=str(ROOT / "app" / "web" / "templates"))

LANG_LABEL = {"ru": "RU", "uz_lat": "UZ lat", "uz_cyr": "UZ кир", "mixed": "смеш.", "other": "другое"}
STATUS_LABEL = {"new": "новая", "active": "активная", "quiet": "затихла", "resumed": "возобновилась"}
VERDICT_LABEL = {"real": "реальная", "false": "ложная", "unchecked": "не проверена"}
SOURCE_LABEL = {"citizen": "гражданин", "channel": "канал", "dataset": "датасет", "synthetic": "синтетика", "legit": "легитимное"}
WARN_LABEL = {"queued": "в очереди", "sent": "отправлено", "rejected": "отклонено", "recalled": "отозвано"}
FEATURE_LABEL = {"apk": "APK-файл", "lookalike": "домен-двойник бренда", "punycode": "punycode в домене", "in_feed": "в базе угроз",
                 "shortener": "сокращатель ссылок", "official": "официальный домен", "ask_code": "просят код", "card_data": "данные карты",
                 "transfer": "просят перевод", "install": "просят установить", "urgency": "срочность", "threat": "угроза",
                 "prize": "выигрыш или бонус", "safe": "типичное предупреждение банка", "p_not_fraud": "похоже на обычное сообщение", "max_cos_confirmed": "похоже на подтверждённую схему"}
TYPE_LABEL = {"domain": "домен", "url": "ссылка", "phone": "телефон", "card": "карта", "handle": "@handle", "apk_hash": "APK sha256", "brand": "бренд"}


def dt(ts, fmt: str = "%d.%m.%Y %H:%M") -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(int(ts), TZ).strftime(fmt)


def ago(ts, lang: str = "ru") -> str:
    if not ts:
        return "-"
    s = int(time.time() - int(ts))
    if s < 60:
        return t(lang, "shell", "ago_now")
    if s < 3600:
        return t(lang, "shell", "ago_min", n=s // 60)
    if s < 86400:
        return t(lang, "shell", "ago_h", n=s // 3600)
    if s < 86400 * 60:
        return t(lang, "shell", "ago_d", n=s // 86400)
    return dt(ts, "%d.%m.%Y")


def brand(key: str) -> str:
    return BRAND_NAME.get(key, (key or "").capitalize())


def loads(v, default=None):
    if v is None or v == "":
        return default if default is not None else {}
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default if default is not None else {}


def pct(x) -> str:
    return f"{round((x or 0) * 100)}%"


def nf(n) -> str:
    try:
        return f"{int(n):,}".replace(",", "\u202f")
    except (TypeError, ValueError):
        return str(n)


def reports_label(n, lang: str = "ru") -> str:
    """«1 обращение», «3 обращения», «5 обращений»; in Uzbek «5 ta murojaat»."""
    n = int(n or 0)
    if lang == "uz":
        return f"{nf(n)} ta murojaat"
    word = "обращений" if 11 <= n % 100 <= 14 else {1: "обращение", 2: "обращения", 3: "обращения", 4: "обращения"}.get(n % 10, "обращений")
    return f"{nf(n)} {word}"


templates.env.filters.update(dt=dt, ago=ago, loads=loads, pct=pct, brand=brand, nf=nf, reports_label=reports_label)
templates.env.globals.update(
    t=t, SCHEMES=SCHEMES, FRAUD_SCHEMES=FRAUD_SCHEMES, REGIONS=REGIONS, AGE_GROUPS=AGE_GROUPS,
    LANG_LABEL=LANG_LABEL, STATUS_LABEL=STATUS_LABEL, VERDICT_LABEL=VERDICT_LABEL, SOURCE_LABEL=SOURCE_LABEL,
    WARN_LABEL=WARN_LABEL, TYPE_LABEL=TYPE_LABEL, FEATURE_LABEL=FEATURE_LABEL,
    WARN_RULE={"share": settings.c("warning", "auto_share_c", 0.70), "reporters": settings.c("warning", "auto_reporters", 10)},
    scheme_ru=lambda c: t("ru", "scheme", c or "other"),
)


# ---------------- panel session
def make_session(user) -> str:
    brands = loads(user["org_brands"], []) if user["org_brands"] else []
    return _ser.dumps({"u": user["login"], "org": user["org_id"], "kind": user["org_kind"] or "operator",
                       "org_name": user["org_name"] or "Fraud Radar", "brands": brands, "role": user["role"],
                       "csrf": secrets.token_urlsafe(16)})


def read_session(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        return _ser.loads(token, max_age=SESSION_AGE)
    except (BadSignature, SignatureExpired):
        return None


def require_user(request: Request) -> dict:
    sess = read_session(request)
    if not sess:
        if request.headers.get("HX-Request"):
            raise HTTPException(status_code=401, headers={"HX-Redirect": "/panel/login"})
        raise HTTPException(status_code=303, headers={"Location": "/panel/login"})
    return sess


def opt_user(request: Request) -> dict | None:
    """Shared screens: anyone may open them; an analyst session adds the analyst-only parts."""
    return read_session(request)


# ---------------- language and the shared shell
def get_lang(request: Request) -> str:
    q = request.query_params.get("lang")
    if q in ("ru", "uz"):
        return q
    c = request.cookies.get(LANG_COOKIE)
    if c in ("ru", "uz"):
        return c
    return "uz" if "uz" in request.headers.get("accept-language", "").lower()[:12] else "ru"


def shell_texts(lang: str) -> dict:
    out = dict(texts("ru").get("shell", {}))
    if lang != "ru":
        out.update(texts(lang).get("shell", {}))
    return out


async def page(request: Request, name: str, sess: dict | None, nav: str = "", status_code: int = 200, **ctx):
    """Every screen renders through the same shell: sidebar on desktop and tablet, tab bar on phones."""
    from app.state import state  # late import: state imports the web layer indirectly
    lang = get_lang(request)
    nq = await state.repo.queued_count(brand_scope(sess)) if sess else 0
    bot_url = f"https://t.me/{state.bot_username}" if state.bot_username else None
    resp = templates.TemplateResponse(request, name, {"sess": sess, "nav": nav, "nq": nq, "lang": lang, "S": shell_texts(lang),
                                                      "bot_url": bot_url, **ctx}, status_code=status_code)
    if request.query_params.get("lang") in ("ru", "uz"):
        resp.set_cookie(LANG_COOKIE, lang, max_age=365 * 86400, samesite="lax", secure=bool(settings.domain))
    return resp


def check_csrf(request: Request, sess: dict, form_token: str | None) -> None:
    token = form_token or request.headers.get("X-CSRF-Token", "")
    if not token or not hmac.compare_digest(token, sess.get("csrf", "")):
        raise HTTPException(status_code=403, detail="csrf")


def brand_scope(sess: dict | None) -> list[str] | None:
    """Banks see only campaigns mentioning their brands; operator/CBU/MVD and the public see all (public: de-identified)."""
    if not sess:
        return None
    return sess.get("brands") or [] if sess.get("kind") == "bank" else None


def can_edit_catalog(sess: dict | None) -> bool:
    """The public scheme catalogue is edited by administrators of the operator, CBU or MVD, never by a bank."""
    return bool(sess) and sess.get("role") == "admin" and sess.get("kind") != "bank"


# ---------------- Telegram mini app
def check_init_data(init_data: str, max_age: int = 86400) -> dict | None:
    if not init_data or not settings.bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", settings.bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        return None
    if time.time() - int(pairs.get("auth_date", "0") or 0) > max_age:
        return None
    try:
        return json.loads(pairs.get("user", "{}")) or None
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")
