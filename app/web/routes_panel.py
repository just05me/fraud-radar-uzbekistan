"""Analyst panel: campaigns, card, export, graph, queue, regions, metrics, actions (all logged)."""
from __future__ import annotations

import csv
import io
import json
import time

import bcrypt
import orjson
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, ORJSONResponse, RedirectResponse, Response

from app.config import ARTIFACTS, DATA, settings
from app.core.texts import t
from app.core.types import FRAUD_SCHEMES
from app.state import state
from app.warnings.service import sanitize
from app.web.common import (COOKIE, SESSION_AGE, TYPE_LABEL, brand_scope, can_edit_catalog, check_csrf, get_lang, loads,
                            make_session, opt_user, page, read_session, require_user, shell_texts, templates)

router = APIRouter(prefix="/panel")
EXPORT_TYPES = ("phone", "card", "domain", "url", "handle", "apk_hash")


async def campaign_or_404(cid: int, sess: dict):
    c = await state.repo.get_campaign(cid)
    if not c:
        raise HTTPException(404)
    if c["merged_into"]:
        raise HTTPException(status_code=303, headers={"Location": f"/panel/c/{c['merged_into']}"})
    scope = brand_scope(sess)
    if scope is not None and not set(loads(c["brands"], [])) & set(scope):
        raise HTTPException(404)
    return c


async def campaign_in_scope(cid: int | None, sess: dict | None):
    """The campaign (following merges) if this session may see it, else None. Same rule as the bot."""
    seen: set[int] = set()
    while cid and cid not in seen:
        seen.add(cid)
        c = await state.repo.get_campaign(cid)
        if not c:
            return None
        if c["merged_into"]:
            cid = c["merged_into"]
            continue
        scope = brand_scope(sess)
        return c if scope is None or set(loads(c["brands"], [])) & set(scope) else None
    return None


async def warning_or_404(wid: int, sess: dict):
    """A bank analyst may act only on warnings of its own campaigns: approve sends to every subscriber."""
    w = await state.repo.get_warning(wid)
    if not w or not await campaign_in_scope(w["campaign_id"], sess):
        raise HTTPException(404)
    return w


# ---------------- auth
@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request, error: str = ""):
    if read_session(request):
        return RedirectResponse("/panel", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": error})


@router.post("/login")
async def login(request: Request, login: str = Form(""), password: str = Form("")):
    user = await state.repo.get_user(login.strip())
    ok = bool(user) and bcrypt.checkpw(password.encode()[:72], (user["pw_hash"] or "").encode())
    if not ok:
        await state.repo.log(login.strip()[:40] or "?", "login_failed")
        return templates.TemplateResponse(request, "login.html", {"error": "Неверный логин или пароль"}, status_code=401)
    resp = RedirectResponse("/panel", status_code=303)
    resp.set_cookie(COOKIE, make_session(user), max_age=SESSION_AGE, httponly=True, samesite="lax", secure=bool(settings.domain))
    await state.repo.log(user["login"], "login", org_id=user["org_id"])
    return resp


@router.get("/logout")
async def logout():
    resp = RedirectResponse("/panel/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@router.post("/bot-link")
async def bot_link(request: Request, csrf: str = Form(""), sess: dict = Depends(require_user)):
    """One-time Telegram bot sign-in link from the website (10 minutes, single use)."""
    check_csrf(request, sess, csrf)
    username = state.bot_username
    if not username:
        raise HTTPException(status_code=503, detail="bot disabled")
    token = await state.repo.create_login_link(sess["u"], ttl=600)
    await state.repo.log(sess["u"], "login_link", "user", None, {"ttl": 600}, sess.get("org"))
    return RedirectResponse(f"https://t.me/{username}?start=link_{token}", status_code=303)


# ---------------- campaigns
async def _rows(sess, scheme, status, verdict, source, sort, q):
    status = status or "live"
    if not sess:  # the public list: status only, no search by indicator
        scheme = verdict = source = q = ""
    return await state.repo.list_campaigns(scheme or None, None if status == "all" else status, verdict or None, source or None,
                                           sort or "last", q or None, 300, brand_scope(sess))


@router.get("", response_class=HTMLResponse)
async def campaigns(request: Request, sess: dict = Depends(require_user), scheme: str = "", status: str = "live",
                    verdict: str = "", source: str = "", sort: str = "last", q: str = ""):
    rows = await _rows(sess, scheme, status, verdict, source, sort, q)
    f = {"scheme": scheme, "status": status or "live", "verdict": verdict, "source": source, "sort": sort, "q": q}
    return await page(request, "campaigns.html", sess, nav="campaigns", rows=rows, f=f)


@router.get("/rows", response_class=HTMLResponse)
async def campaign_rows(request: Request, sess: dict = Depends(require_user), scheme: str = "", status: str = "live",
                        verdict: str = "", source: str = "", sort: str = "last", q: str = ""):
    rows = await _rows(sess, scheme, status, verdict, source, sort, q)
    lang = get_lang(request)
    return templates.TemplateResponse(request, "_rows.html", {"rows": rows, "sess": sess, "lang": lang, "S": shell_texts(lang)})


@router.get("/c/{cid}", response_class=HTMLResponse)
async def campaign(request: Request, cid: int, sess: dict = Depends(require_user)):
    c = await campaign_or_404(cid, sess)
    daily = await state.repo.campaign_daily(cid)
    lang = get_lang(request)
    chart = {"labels": [d["d"] for d in daily], "all": [d["n"] for d in daily], "c": [d["c"] or 0 for d in daily],
             "label_c": t(lang, "card", "chart_c"), "label_rest": t(lang, "card", "chart_rest")}
    ctx = {"c": c, "chart": orjson.dumps(chart).decode(), "days": len(daily), "br": loads(c["brands"], []),
           "scheme_name": t(lang, "scheme", c["scheme"] or "other"), "advice": t(lang, "advice", c["scheme"] or "other")}
    if not sess:
        # public card: no indicators, signal texts, decisions or graph; one example with every number removed
        sigs = await state.repo.campaign_signals(cid, 12)
        ctx["example"] = next((sanitize(s["text_masked"], 280) for s in sigs if s["text_masked"]), None)
        return await page(request, "campaign.html", None, nav="campaigns", **ctx)
    inds = [i for i in await state.repo.campaign_indicators(cid) if i["type"] != "brand"]
    sigs = await state.repo.campaign_signals(cid, 60)
    demo = await state.repo.campaign_demography(cid)
    contrib = await state.repo.campaign_contributions(cid)
    warning = await state.repo.last_warning(cid)
    decide = state.warnings.decide(state.engine.cstats.get(cid, dict(c)))
    people = state.engine.citizen_reporters(state.engine.cstats.get(cid, {}).get("root"))
    return await page(request, "campaign.html", sess, nav="campaigns", inds=inds, sigs=sigs, demo=demo, contrib=contrib,
                      warning=warning, decide=decide, people=people, type_label=TYPE_LABEL, **ctx)


@router.get("/c/{cid}/export.{fmt}")
async def export(cid: int, fmt: str, sess: dict = Depends(require_user)):
    if fmt not in ("csv", "json"):
        raise HTTPException(404)
    c = await campaign_or_404(cid, sess)
    inds = [r for r in await state.repo.campaign_indicators(cid) if r["type"] in EXPORT_TYPES]
    await state.repo.log(sess["u"], "export_" + fmt, "campaign", cid, {"indicators": len(inds)}, sess.get("org"))
    meta = {"campaign_id": cid, "scheme": c["scheme"], "first_signal_at": c["first_signal_at"], "last_signal_at": c["last_signal_at"],
            "signals": c["signal_count"], "reporters": c["reporter_count"], "verdict": c["verdict"], "status": c["status"]}
    name = f"fraudradar_campaign_{cid}_indicators"
    if fmt == "json":
        body = {"campaign": meta, "generated_at": int(time.time()), "source": "Fraud Radar",
                "indicators": [{"type": r["type"], "value": r["value"], "first_seen": r["first"], "last_seen": r["last"],
                                "signals": r["n"], "in_threat_feed": bool(r["in_feed"])} for r in inds]}
        return Response(orjson.dumps(body, option=orjson.OPT_INDENT_2), media_type="application/json",
                        headers={"Content-Disposition": f"attachment; filename={name}.json"})
    if fmt != "csv":
        raise HTTPException(404)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["type", "value", "first_seen", "last_seen", "signals", "in_threat_feed", "campaign_id", "scheme",
                "campaign_first_signal", "campaign_last_signal", "campaign_signals"])
    for r in inds:
        w.writerow([r["type"], r["value"], r["first"], r["last"], r["n"], int(r["in_feed"] or 0), cid, c["scheme"],
                    c["first_signal_at"], c["last_signal_at"], c["signal_count"]])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename={name}.csv"})


@router.get("/c/{cid}/graph.json")
async def graph(cid: int, sess: dict = Depends(require_user)):
    await campaign_or_404(cid, sess)
    sigs, edges = await state.repo.graph(cid)
    nodes = [{"data": {"id": f"s{s['id']}", "label": f"#{s['id']}", "kind": "signal", "level": s["level"], "source": s["source"]}} for s in sigs]
    seen = set()
    links = []
    for e in edges:
        iid = f"i{e['iid']}"
        if iid not in seen:
            seen.add(iid)
            val = e["value"] if len(e["value"]) <= 28 else e["value"][:26] + "…"
            nodes.append({"data": {"id": iid, "label": val, "kind": e["type"]}})
        links.append({"data": {"id": f"e{e['signal_id']}_{e['iid']}", "source": f"s{e['signal_id']}", "target": iid}})
    return ORJSONResponse({"elements": nodes + links})


@router.post("/c/{cid}/verdict")
async def verdict(request: Request, cid: int, verdict: str = Form(...), csrf: str = Form(""), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await campaign_or_404(cid, sess)
    await state.engine.set_verdict(cid, verdict, sess["u"])
    return RedirectResponse(f"/panel/c/{cid}?ok=verdict", status_code=303)


@router.post("/c/{cid}/merge")
async def merge(request: Request, cid: int, other: str = Form(...), csrf: str = Form(""), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await campaign_or_404(cid, sess)
    try:
        oid = int(other.strip().lstrip("#"))
    except ValueError:
        return RedirectResponse(f"/panel/c/{cid}?err=merge", status_code=303)
    if not await campaign_in_scope(oid, sess):
        return RedirectResponse(f"/panel/c/{cid}?err=merge", status_code=303)
    new = await state.engine.merge(cid, oid, sess["u"])
    return RedirectResponse(f"/panel/c/{new or cid}?ok=merge" if new else f"/panel/c/{cid}?err=merge", status_code=303)


@router.post("/s/{sid}/split")
async def split(request: Request, sid: int, csrf: str = Form(""), cid: int = Form(0), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    if brand_scope(sess) is not None:
        sig = await state.repo.get_signal(sid)
        if not sig or not await campaign_in_scope(sig["campaign_id"], sess):
            raise HTTPException(404)
    ok = await state.engine.split(sid, sess["u"])
    return RedirectResponse(f"/panel/c/{cid}?ok=split" if ok else f"/panel/c/{cid}?err=split", status_code=303)


@router.post("/c/{cid}/warn")
async def warn(request: Request, cid: int, csrf: str = Form(""), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await campaign_or_404(cid, sess)
    last = await state.repo.last_warning(cid)
    if not last or last["state"] in ("rejected", "recalled", "sent"):
        ru, uz, gen = await state.warnings.compose(cid)
        wid = await state.repo.create_warning(cid, ru, uz, "analyst", "queued", sess["u"], gen)
        await state.repo.update_campaign(cid, warning_state="queued")
        await state.repo.log(sess["u"], "warning_drafted", "warning", wid, {"campaign": cid}, sess.get("org"))
    return RedirectResponse("/panel/queue?ok=draft", status_code=303)


# ---------------- warnings queue
@router.get("/queue", response_class=HTMLResponse)
async def queue(request: Request, sess: dict = Depends(require_user)):
    queued = [w for w in await state.repo.warnings_list(("queued",)) if await campaign_in_scope(w["campaign_id"], sess)]
    done = [w for w in await state.repo.warnings_list(("sent", "recalled", "rejected"))
            if await campaign_in_scope(w["campaign_id"], sess)]
    subs = await state.repo.val("SELECT COUNT(*) FROM subscriber", (), 0)
    return await page(request, "queue.html", sess, nav="queue", queued=queued, done=done, subs=subs)


@router.post("/w/{wid}/approve")
async def approve(request: Request, wid: int, text_ru: str = Form(""), text_uz: str = Form(""), csrf: str = Form(""),
                  sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await warning_or_404(wid, sess)
    n = await state.warnings.send(wid, sess["u"], text_ru or None, text_uz or None)
    return RedirectResponse(f"/panel/queue?ok=sent&n={n}", status_code=303)


@router.post("/w/{wid}/reject")
async def reject(request: Request, wid: int, csrf: str = Form(""), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await warning_or_404(wid, sess)
    await state.warnings.reject(wid, sess["u"])
    return RedirectResponse("/panel/queue?ok=rejected", status_code=303)


@router.post("/w/{wid}/recall")
async def recall(request: Request, wid: int, csrf: str = Form(""), sess: dict = Depends(require_user)):
    check_csrf(request, sess, csrf)
    await warning_or_404(wid, sess)
    n = await state.warnings.recall(wid, sess["u"])
    return RedirectResponse(f"/panel/queue?ok=recalled&n={n}", status_code=303)


# ---------------- regions & metrics
def _csv(path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(line for line in fh if not line.startswith("#"))]


def _csv_notes(path) -> list[str]:
    if not path.is_file():
        return []
    return [line[1:].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#")]


@router.get("/regions", response_class=HTMLResponse)
async def regions(request: Request, sess: dict = Depends(require_user)):
    od = DATA / "opendata"
    base = []
    for r in _csv(od / "regions_baseline.csv"):  # columns: region, total, art.168, online, share (headers are Russian)
        v = list(r.values())
        try:
            base.append({"region": r["region"], "total": int(v[1]), "fraud": int(v[2]), "online": int(v[3]), "share": int(v[4])})
        except (KeyError, IndexError, ValueError):
            continue
    siat = _csv(od / "siat_901.csv")
    sig = {r["region"]: {"n": r["n"], "reporters": r["reporters"]} for r in await state.repo.region_signals()}
    return await page(request, "regions.html", sess, nav="regions", base=base, base_notes=_csv_notes(od / "regions_baseline.csv"),
                siat=siat, siat_notes=_csv_notes(od / "siat_901.csv"), sig=sig,
                siat_json=orjson.dumps({"labels": [r["year"] for r in siat], "values": [int(r["frauds"]) for r in siat],
                                        "label": t(get_lang(request), "shell", "reg_chart_label")}).decode())


@router.get("/metrics", response_class=HTMLResponse)
async def metrics(request: Request, sess: dict = Depends(require_user)):
    p = ARTIFACTS / "metrics.json"
    m = json.loads(p.read_text()) if p.is_file() else None
    counts = await state.repo.counts()
    singles = max(0, counts["eligible"] - counts["in_campaigns"])
    live = {"n": counts["in_campaigns"], "k": counts["campaigns"], "ratio": round(counts["in_campaigns"] / counts["campaigns"], 1) if counts["campaigns"] else None,
            "eligible": counts["eligible"], "objects": counts["campaigns"] + singles,
            "ratio_all": round(counts["eligible"] / (counts["campaigns"] + singles), 2) if (counts["campaigns"] + singles) else None}
    speed = await state.repo.q("SELECT created_at_signal s, created_after_hours h FROM campaign WHERE merged_into IS NULL AND created_at_signal IS NOT NULL")
    sp = sorted(r["h"] for r in speed if r["h"] is not None)
    live["median_hours"] = sp[len(sp) // 2] if sp else None
    live["median_signal"] = sorted(r["s"] for r in speed)[len(speed) // 2] if speed else None
    return await page(request, "metrics.html", sess, nav="metrics", m=m, counts=counts, live=live, schemes=FRAUD_SCHEMES)


@router.get("/log", response_class=HTMLResponse)
async def action_log(request: Request, sess: dict = Depends(require_user)):
    rows = await state.repo.action_log_rows(sess.get("org") if brand_scope(sess) is not None else None)
    return await page(request, "log.html", sess, nav="log", rows=rows)


@router.post("/schemes/{sid}")
async def update_scheme(
    request: Request,
    sid: int,
    title: str = Form(...),
    summary: str = Form(...),
    description: str = Form(...),
    signs: str = Form(""),
    advice: str = Form(""),
    published: str = Form("1"),
    csrf: str = Form(""),
    sess: dict = Depends(require_user),
):
    check_csrf(request, sess, csrf)
    if not can_edit_catalog(sess):
        raise HTTPException(403)
    row = await state.repo.get_scheme(sid)
    if not row:
        raise HTTPException(404)
    signs_list = [s.strip() for s in signs.splitlines() if s.strip()]
    advice_list = [a.strip() for a in advice.splitlines() if a.strip()]
    pub = 1 if published in ("1", "true", "on") else 0
    await state.repo.update_scheme(row["id"], title, summary, description, signs_list, advice_list, pub)
    await state.repo.log(sess["u"], "scheme_updated", "scheme", row["id"], {"code": row["code"]}, sess.get("org"))
    return RedirectResponse(f"/schemes/{row['id']}?ok=saved", status_code=303)
