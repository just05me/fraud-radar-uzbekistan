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
from app.core.texts import t
from app.core.types import AGE_GROUPS, FRAUD_SCHEMES, REGIONS, SCHEMES

TZ = timezone(timedelta(hours=5))  # Asia/Tashkent
COOKIE = "fr_panel"
SESSION_AGE = 12 * 3600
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


def ago(ts) -> str:
    if not ts:
        return "-"
    s = int(time.time() - int(ts))
    if s < 60:
        return "только что"
    if s < 3600:
        return f"{s // 60} мин назад"
    if s < 86400:
        return f"{s // 3600} ч назад"
    if s < 86400 * 60:
        return f"{s // 86400} дн назад"
    return dt(ts, "%d.%m.%Y")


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


templates.env.filters.update(dt=dt, ago=ago, loads=loads, pct=pct)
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


def check_csrf(request: Request, sess: dict, form_token: str | None) -> None:
    token = form_token or request.headers.get("X-CSRF-Token", "")
    if not token or not hmac.compare_digest(token, sess.get("csrf", "")):
        raise HTTPException(status_code=403, detail="csrf")


def brand_scope(sess: dict) -> list[str] | None:
    """Banks see only campaigns mentioning their brands; operator/CBU/MVD see all."""
    return sess.get("brands") or [] if sess.get("kind") == "bank" else None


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
