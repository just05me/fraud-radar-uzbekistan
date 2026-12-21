"""Public: check form (= Telegram mini app), /api/check, profile, subscribe, health, open data, webhook."""
from __future__ import annotations

import csv
import io
import time
import uuid
from collections import defaultdict, deque

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, ORJSONResponse, StreamingResponse

from app.analysis import embed, extract
from app.analysis.feeds import feeds
from app.bot import handlers as bot_handlers
from app.config import settings
from app.core.schemes_catalog import build_check_details
from app.core.texts import t
from app.core.types import AGE_GROUPS, REGIONS, AnalysisResult, SignalInput
from app.state import state
from app.web.common import can_edit_catalog, check_init_data, client_ip, get_lang, loads, page, read_session, shell_texts

router = APIRouter()
WEB_KEYS = ("title", "subtitle", "placeholder", "attach", "file_hint", "check", "checking", "privacy", "again", "panel", "opendata",
            "save", "error", "rate", "sub_web", "bot", "apk_perms", "level_note")
UI_KEYS = ("why_label", "todo_label", "extracted", "profile_intro", "ask_age", "ask_gender", "ask_region", "skip", "thanks",
           "sub_offer", "yes", "no", "subscribed", "not_subscribed", "scheme_label")
_ip_hits: dict[str, deque] = defaultdict(deque)
WEB_COOKIE = "fr_web"


def ip_limited(ip: str) -> bool:
    now = time.time()
    dq = _ip_hits[ip]
    while dq and dq[0] < now - 60:
        dq.popleft()
    dq.append(now)
    return len(dq) > settings.c("limits", "api_per_minute", 30)


def ui_lang(request: Request, lang: str | None) -> str:
    if lang in ("ru", "uz"):
        return lang
    return "uz" if "uz" in request.headers.get("accept-language", "").lower()[:12] else "ru"


def citizen_view(res: AnalysisResult, lang: str) -> dict:
    """What a citizen sees: level, scheme, reasons, advice, masked indicators, recommendations. Never the risk number."""
    uz = lang == "uz"
    out = {"status": res.status, "error": res.error, "level": res.level, "title": t(lang, "level", res.level),
           "short": t(lang, "level_short", res.level), "verdict": t(lang, "shell", "v_" + (res.level or "N")),
           "scheme": None, "scheme_name": None, "reasons": [], "advice": None, "campaign": None, "reported": None,
           "extracted": None, "apk": None, "message": None}
    if res.status == "failed":
        key = {"extract_unavailable": "forward_text", "unsupported": "unsupported"}.get(res.error or "", "failed")
        out["message"] = t(lang, "ui", key)
        return out
    if res.level == "N":
        out["message"] = t(lang, "ui", "insufficient_hint")
    elif res.level in ("B", "C"):
        out.update(scheme=res.scheme, scheme_name=t(lang, "scheme", res.scheme),
                   reasons=[r.text_uz if uz else r.text_ru for r in res.reasons], advice=t(lang, "advice", res.scheme))
        if res.campaign_hint and res.campaign_hint.get("reporters", 0) > 1:
            out["campaign"] = t(lang, "ui", "campaign_hint", n=res.campaign_hint["reporters"], days=res.campaign_hint["days"])
            out["reported"] = res.campaign_hint["reporters"]
    else:
        out.update(reasons=[t(lang, "checked", "items")], advice=t(lang, "checked", "disclaimer"))
    if res.raw_type in ("image", "audio") and res.extracted_text:
        out["extracted"] = res.extracted_text[:600]
    if res.apk:
        out["apk"] = {"package": res.apk.get("package"), "dangerous": res.apk.get("dangerous") or []}
    out.update(build_check_details(res, lang))
    return out


@router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def index(request: Request):
    lang = get_lang(request)
    S = shell_texts(lang)
    bot_url = f"https://t.me/{state.bot_username}" if state.bot_username else None
    W = {k: t(lang, "web", k) for k in WEB_KEYS}
    ui = {k: t(lang, "ui", k) for k in UI_KEYS}
    i18n = {**W, **ui, "lang": lang, "bot_url": bot_url, "again": S["again"], "profile": S["profile"], "reported": S["reported"],
            "category_label": t(lang, "bot", "check_category"),
            "detected_label": t(lang, "bot", "check_detected"),
            "indicators_label": t(lang, "bot", "check_indicators"),
            "similar_label": t(lang, "bot", "check_similar"),
            "campaigns_label": t(lang, "bot", "check_campaigns"),
            "none_label": t(lang, "bot", "check_none"),
            "recs_label": t(lang, "bot", "check_recs"),
            "more_scheme": t(lang, "bot", "scheme_more_btn"),
            "ages": [[a, t(lang, "age", a)] for a in AGE_GROUPS],
            "genders": [[g, t(lang, "gender", g)] for g in ("male", "female")],
            "regions": [[r, t(lang, "region", r)] for r in REGIONS]}
    return await page(request, "check.html", read_session(request), nav="check", W=W, i18n=i18n)


@router.get("/schemes", response_class=HTMLResponse)
async def schemes_list(request: Request, q: str = ""):
    sess = read_session(request)
    rows = await state.repo.list_schemes(q=q or None, only_published=not bool(sess))
    counts = await state.repo.scheme_report_counts()
    return await page(request, "schemes.html", sess, nav="schemes", rows=rows, q=q, counts=counts)


@router.get("/schemes/{sid}", response_class=HTMLResponse)
async def scheme_detail(request: Request, sid: str, ok: str = ""):
    sess = read_session(request)
    row = await state.repo.get_scheme(sid)
    if not row or (not row["published"] and not sess):
        raise HTTPException(404)
    signs = loads(row["signs_json"], [])
    advice = loads(row["advice_json"], [])
    reports = (await state.repo.scheme_report_counts()).get(row["code"], 0)
    return await page(request, "scheme_detail.html", sess, nav="schemes", s=row, signs=signs, advice=advice, ok=ok,
                      reports=reports, can_edit=can_edit_catalog(sess))


@router.get("/more", response_class=HTMLResponse)
async def more(request: Request):
    """Phone «More» tab: theme, language, sign-in; for analysts also metrics and the log."""
    return await page(request, "more.html", read_session(request), nav="more")


@router.post("/api/check")
async def api_check(request: Request, text: str = Form(""), lang: str = Form("ru"), init_data: str = Form(""),
                    file: UploadFile | None = File(None)):
    lang = "uz" if lang == "uz" else "ru"
    if ip_limited(client_ip(request)):
        return ORJSONResponse({"status": "failed", "error": "rate_limited", "message": "Too many requests"}, status_code=429)
    data = mime = fname = None
    raw_type = "text"
    if file is not None and file.filename:
        fname, mime = file.filename, file.content_type
        low = fname.lower()
        kind = "apk" if low.endswith(".apk") else "image" if (mime or "").startswith("image/") else "audio"
        limit_mb = {"apk": settings.c("limits", "apk_mb", 50), "image": settings.c("limits", "image_mb", 10)}.get(kind, settings.c("limits", "audio_mb", 20))
        data = await file.read(limit_mb * 1024 * 1024 + 1)
        if len(data) > limit_mb * 1024 * 1024:
            return ORJSONResponse({"status": "failed", "error": "too_big", "message": f"≤ {limit_mb} MB"}, status_code=413)
        raw_type = kind
    if not data and not text.strip():
        return ORJSONResponse({"status": "failed", "error": "empty", "message": t(lang, "ui", "insufficient_hint")}, status_code=400)
    user = check_init_data(init_data)
    new_cookie = None
    if user:
        rid, channel = bot_handlers.reporter_id(int(user["id"])), "miniapp"
    else:
        wid = request.cookies.get(WEB_COOKIE)
        if not wid or len(wid) > 40:
            wid = new_cookie = uuid.uuid4().hex
        rid, channel = "web:" + wid, "web"
    inp = SignalInput(source="citizen", channel=channel, ts=int(time.time()), raw_type=raw_type, text=text[:5000],
                      file_bytes=data, mime=mime, reporter_id=rid, ui_lang=lang, filename=fname)
    res, _ = await state.check(inp)
    resp = ORJSONResponse(citizen_view(res, lang))
    if new_cookie:
        resp.set_cookie(WEB_COOKIE, new_cookie, max_age=365 * 86400, httponly=True, samesite="lax", secure=bool(settings.domain))
    return resp


def _rid(request: Request, init_data: str) -> tuple[str | None, dict | None]:
    user = check_init_data(init_data)
    if user:
        return bot_handlers.reporter_id(int(user["id"])), user
    wid = request.cookies.get(WEB_COOKIE)
    return ("web:" + wid if wid else None), None


@router.post("/api/profile")
async def api_profile(request: Request, init_data: str = Form(""), age_group: str = Form(""), gender: str = Form(""),
                      region: str = Form(""), lang: str = Form("ru")):
    rid, _ = _rid(request, init_data)
    if not rid:
        return ORJSONResponse({"ok": False}, status_code=400)
    fields = {"asked_profile": 1, "lang": "uz" if lang == "uz" else "ru"}
    if age_group in AGE_GROUPS:
        fields["age_group"] = age_group
    if gender in ("male", "female"):
        fields["gender"] = gender
    if region in REGIONS:
        fields["region"] = region
    await state.repo.set_reporter(rid, **fields)
    return {"ok": True}


@router.post("/api/subscribe")
async def api_subscribe(request: Request, init_data: str = Form(""), lang: str = Form("ru"), on: str = Form("1")):
    rid, user = _rid(request, init_data)
    if not user or not rid:
        return ORJSONResponse({"ok": False, "error": "telegram_only"}, status_code=400)
    if on == "1":
        await state.repo.subscribe(rid, int(user["id"]), "uz" if lang == "uz" else "ru")
    else:
        await state.repo.unsubscribe(rid)
    return {"ok": True}


@router.api_route("/health", methods=["GET", "HEAD"])
async def health():
    ok = state.ready
    db_ok = False
    if ok:
        try:
            db_ok = (await state.repo.val("SELECT 1")) == 1
        except Exception:  # noqa: BLE001
            db_ok = False
    counts = await state.repo.counts() if db_ok else {}
    return ORJSONResponse({
        "status": "ok" if (ok and db_ok) else "degraded", "db": db_ok, "gemini": extract.available(),
        "bot": settings.bot_mode, "embed": getattr(embed.get(), "name", "?"), "feeds_age_h": feeds.age_hours(),
        "feeds": {"urls": len(feeds.urls), "hashes": len(feeds.sha256)}, "queue": state.queue.qsize() if state.queue else None,
        "uptime_s": int(time.time() - state.started), **counts,
    }, status_code=200 if (ok and db_ok) else 503)


@router.get("/opendata/aggregates.csv")
async def opendata():
    rows = await state.repo.aggregates()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["scheme", "region", "week", "age_group", "gender", "reports"])
    for r in rows:
        if r["n"] >= 10:  # small cells are never published
            w.writerow([r["scheme"], r["region"] or "", r["week"], r["age_group"] or "", r["gender"] or "", r["n"]])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=fraudradar_aggregates.csv"})


@router.post("/tg/webhook")
async def tg_webhook(request: Request):
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != settings.webhook_secret:
        return ORJSONResponse({"ok": False}, status_code=403)
    await bot_handlers.feed(await request.json())
    return {"ok": True}
