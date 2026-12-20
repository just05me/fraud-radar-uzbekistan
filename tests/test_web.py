"""HTTP: public check, health, panel auth and pages, warnings queue, bank scope, mini app signature."""
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlencode

import bcrypt
from fastapi.testclient import TestClient

from app.core.types import SignalInput
from app.main import app
from app.state import state
from app.web import common

CLICK_WAVE = "Click xavfsizlik xizmati: kartangiz bloklandi, SMS kodni ayting https://click-uz.top/login"
OTHER_WAVE = "Kuniga 5% daromad! Investitsiya platformasi, kartaga 500 ming so'm o'tkazing, batafsil @trade_pro_uz"


def _client():
    return TestClient(app)


def test_public_pages_and_check():
    with _client() as c:
        home = c.get("/")
        assert home.status_code == 200
        assert "База схем" in home.text
        assert "Кампании" not in home.text and "Регионы" not in home.text and "Метрики" not in home.text
        assert c.get("/?lang=uz").status_code == 200
        h = c.get("/health").json()
        assert h["db"] is True
        r = c.post("/api/check", data={"text": "Здравствуйте, служба безопасности Payme. Назовите код из СМС, иначе карта будет заблокирована +998 90 123 45 67 https://payme-uz.click", "lang": "ru"})
        body = r.json()
        assert r.status_code == 200 and body["level"] in ("B", "C")
        assert "risk" not in body  # the citizen never sees the raw score
        assert body["status_label"] in ("Высокий риск", "Подозрительно")
        assert body["scheme_id"] == 2 and body["recommendations"] and body["disclaimer"]
        assert any(i["type"] == "domain" and i["value"] == "payme-uz.click" for i in body["indicators"])
        assert "123 45 67" not in str(body["indicators"])
        safe = c.post("/api/check", data={"text": "привет"}).json()
        assert safe["level"] == "N" and safe["scheme_id"] is None and safe["category_label"] == "Не удалось определить"


def test_shared_screens_are_public_analyst_screens_are_not():
    with _client() as c:
        for path in ("/", "/?lang=uz", "/schemes", "/schemes/1", "/schemes/9", "/more"):
            assert c.get(path).status_code == 200, path
        for path in ("/panel", "/panel/regions", "/panel/metrics", "/panel/queue", "/panel/log", "/panel/rows?status=all"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"].endswith("/panel/login"), path


def test_schemes_catalog_search_and_analyst_edit():
    with _client() as c:
        res = c.get("/schemes")
        assert res.status_code == 200
        for i in range(1, 10):
            assert f"/schemes/{i}" in res.text
        q_res = c.get("/schemes?q=Telegram")
        assert "Захват аккаунтов Telegram" in q_res.text
        assert "Платежи в онлайн-играх" not in q_res.text

        detail = c.get("/schemes/1")
        assert "Как работает схема?" in detail.text and "Как распознать мошенничество?" in detail.text and "Как защитить себя?" in detail.text

        csrf = _login(c, "scheme_editor")
        upd = c.post("/panel/schemes/1", data={
            "csrf": csrf,
            "title": "Установка вредоносных программ (обновлено)",
            "summary": "Обновлённое описание",
            "description": "Подробное описание",
            "signs": "Признак 1\nПризнак 2",
            "advice": "Совет 1",
            "published": "1",
        }, follow_redirects=False)
        assert upd.status_code == 303
        assert "Установка вредоносных программ (обновлено)" in c.get("/schemes/1").text


def test_public_campaign_card_is_de_identified():
    with _client() as c:
        cid = _wave(c, "Srochno pozvonite +998 90 123 45 67, karta zablokirovana, nazovite kod iz SMS https://payme-uz.click", "pub")
        assert cid
        c.cookies.clear()
        for path in (f"/panel/c/{cid}", f"/panel/c/{cid}/export.csv", f"/panel/c/{cid}/export.json", f"/panel/c/{cid}/graph.json"):
            assert c.get(path, follow_redirects=False).status_code == 303, path


def test_panel_login_and_analyst_screens_render():
    with _client() as c:

        async def mk():
            org = await state.repo.ensure_org("Test org", "operator", [])
            await state.repo.upsert_user("t", bcrypt.hashpw(b"pw-test-123", bcrypt.gensalt()).decode(), org, "admin")
            await state.repo.commit()
        c.portal.call(mk)
        assert c.post("/panel/login", data={"login": "t", "password": "wrong"}).status_code == 401
        r = c.post("/panel/login", data={"login": "t", "password": "pw-test-123"}, follow_redirects=False)
        assert r.status_code == 303
        for path in ("/panel", "/panel/queue", "/panel/regions", "/panel/metrics", "/panel/log", "/panel/rows?status=new"):
            assert c.get(path).status_code == 200, path
        # actions without CSRF are refused
        assert c.post("/panel/c/1/verdict", data={"verdict": "real"}).status_code in (403, 404)


def _login(c, login, kind="operator", brands=()):
    async def mk():
        org = await state.repo.ensure_org(f"{login} org", kind, list(brands))
        await state.repo.upsert_user(login, bcrypt.hashpw(b"pw-test-123", bcrypt.gensalt()).decode(), org, "admin")
        await state.repo.commit()
    c.portal.call(mk)
    c.cookies.clear()
    assert c.post("/panel/login", data={"login": login, "password": "pw-test-123"}, follow_redirects=False).status_code == 303
    return re.search(r'<meta name="csrf" content="([^"]+)"', c.get("/panel/queue").text).group(1)


def _wave(c, text, prefix, n=6):
    async def go():
        now = int(time.time())
        for i in range(n):
            body = f"{text} {i}"
            inp = SignalInput(source="citizen", channel="web", ts=now - 600 + i * 10, raw_type="text", text=body,
                              reporter_id=f"{prefix}{i}")
            await state.process(inp, state.analyzer.analyze_text(body, "citizen"), 1)
        await state.repo.commit()
        return await state.repo.val("SELECT campaign_id FROM signal WHERE reporter_id=?", (f"{prefix}{n - 1}",))
    return c.portal.call(go)


def test_warning_queue_approve_then_recall_reaches_same_chats():
    with _client() as c:
        token = _login(c, "w1")
        cid = _wave(c, CLICK_WAVE, "wq")
        assert cid
        sent = []

        async def sender(chat_id, text):
            sent.append((chat_id, text))
            return "ok"

        async def prep():
            state.warnings.sender = sender
            await state.repo.subscribe("sub-a", 501, "ru")
            await state.repo.subscribe("sub-b", 502, "uz")
            await state.repo.commit()
        c.portal.call(prep)
        try:
            c.post(f"/panel/c/{cid}/warn", data={"csrf": token}, follow_redirects=False)
            wid = c.portal.call(state.repo.val, "SELECT id FROM warning WHERE campaign_id=? AND state='queued' ORDER BY id DESC", (cid,))
            assert wid
            assert c.post(f"/panel/w/{wid}/approve", data={"text_ru": "x"}, follow_redirects=False).status_code == 403  # no CSRF
            r = c.post(f"/panel/w/{wid}/approve", data={"csrf": token, "text_ru": "Осторожно: поддельный сайт Click, карта 8600 1234 5678 9012",
                                                       "text_uz": "Ehtiyot bo'ling: soxta Click sayti"}, follow_redirects=False)
            assert r.status_code == 303
            assert {ch for ch, _ in sent} == {501, 502}
            assert not any("8600" in text for _, text in sent)  # numbers never leave in a warning
            r = c.post(f"/panel/w/{wid}/recall", data={"csrf": token}, follow_redirects=False)
            assert r.status_code == 303 and "n=2" in r.headers["location"]
            assert len(sent) == 4 and {ch for ch, _ in sent[2:]} == {501, 502}
            assert c.get("/panel/log").status_code == 200
            acts = c.portal.call(state.repo.q, "SELECT action FROM action_log WHERE object_id=?", (wid,))
            assert {"warning_sent", "warning_recalled"} <= {a["action"] for a in acts}
        finally:
            state.warnings.sender = None


def test_bank_sees_only_its_brands_and_exports():
    with _client() as c:
        cid_click = _wave(c, CLICK_WAVE, "bk")
        cid_other = _wave(c, OTHER_WAVE, "bo")
        assert cid_click and cid_other and cid_click != cid_other
        _login(c, "bank1", "bank", ["click"])
        assert c.get(f"/panel/c/{cid_click}").status_code == 200
        assert c.get(f"/panel/c/{cid_other}").status_code == 404
        assert c.get(f"/panel/c/{cid_other}/export.csv").status_code == 404
        assert f"/panel/c/{cid_other}\"" not in c.get("/panel/rows").text
        assert "click-uz.top" in c.get(f"/panel/c/{cid_click}/export.csv").text
        js = c.get(f"/panel/c/{cid_click}/export.json").json()
        assert js["campaign"]["campaign_id"] == cid_click and js["indicators"]
        els = c.get(f"/panel/c/{cid_click}/graph.json").json()["elements"]
        assert any(e["data"].get("kind") == "signal" for e in els) and any("source" in e["data"] for e in els)


def test_opendata_publishes_only_large_cells():
    with _client() as c:
        rows = c.get("/opendata/aggregates.csv").text.strip().splitlines()
        assert rows[0] == "scheme,region,week,age_group,gender,reports"
        assert all(int(r.rsplit(",", 1)[1]) >= 10 for r in rows[1:])


def test_webhook_needs_secret_and_miniapp_signature_is_checked(monkeypatch):
    with _client() as c:
        assert c.post("/tg/webhook", json={"update_id": 1}).status_code == 403
        assert c.post("/api/subscribe", data={"init_data": "user=%7B%22id%22%3A1%7D&hash=00"}).status_code == 400
    token = "123456:TEST-TOKEN"
    monkeypatch.setattr(common.settings, "bot_token", token)
    fields = {"auth_date": str(int(time.time())), "query_id": "q1", "user": json.dumps({"id": 42, "first_name": "T"}, separators=(",", ":"))}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    good = urlencode({**fields, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})
    assert common.check_init_data(good)["id"] == 42
    assert common.check_init_data(good.replace("first_name", "first_namX")) is None  # tampered
    assert common.check_init_data(good, max_age=-1) is None  # expired
