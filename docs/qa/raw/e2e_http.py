"""E2E over HTTP against a LOCAL replica only (refuses anything but localhost).

python e2e_http.py http://localhost:8766 <replica data dir> <out.json>
"""
import csv
import hashlib
import hmac
import io
import json
import re
import sqlite3
import sys
import time
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlencode

import httpx

BASE, DATA, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2]), Path(sys.argv[3])
assert BASE.startswith(("http://localhost", "http://127.0.0.1")), "local replica only"
FAKE_TOKEN = "123456:E2E-FAKE-TOKEN-local-only"
results: list[dict] = []
_ip = [0]


def check(area: str, name: str, ok, detail="") -> bool:
    results.append({"area": area, "name": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(("PASS " if ok else "FAIL ") + f"[{area}] {name}" + ("" if ok else f" :: {str(detail)[:300]}"), flush=True)
    return bool(ok)


def ip() -> dict:
    _ip[0] += 1
    return {"X-Forwarded-For": f"10.77.{_ip[0] // 250}.{_ip[0] % 250 + 1}"}


def db():
    c = sqlite3.connect(f"file:{DATA / 'fraudradar.db'}?mode=ro", uri=True, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def drain(c: httpx.Client, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if c.get("/health").json().get("queue") == 0:
            time.sleep(0.4)
            return True
        time.sleep(0.3)
    return False


def luhn(base15: str) -> str:
    digits = [int(x) for x in base15]
    s = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        s += d
    return base15 + str((10 - s % 10) % 10)


def init_data(user: dict, auth_date: int, token: str = FAKE_TOKEN) -> str:
    pairs = {"auth_date": str(auth_date), "query_id": "AAHe2e", "user": json.dumps(user, separators=(",", ":"))}
    chk = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode({**pairs, "hash": hmac.new(secret, chk.encode(), hashlib.sha256).hexdigest()})


def apk_bytes(perms=("READ_SMS", "INTERNET")) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("AndroidManifest.xml", "manifest " + " ".join(f"android.permission.{p}" for p in perms))
        z.writestr("classes.dex", b"dex\n035")
    return buf.getvalue()


def chk(c, text="", lang="ru", files=None, cookies=None, headers=None, data_extra=None):
    data = {"text": text, "lang": lang, **(data_extra or {})}
    h = {**ip(), **(headers or {})}
    t0 = time.perf_counter()
    r = c.post("/api/check", data=data, files=files, headers=h, cookies=cookies)
    return r, round((time.perf_counter() - t0) * 1000)


def csrf_of(html: str) -> str:
    m = re.search(r'<meta name="csrf" content="([^"]+)"', html)
    return m.group(1) if m else ""


def main():
    users = tomllib.loads((DATA / ".panel_users.toml").read_text())
    lat: list[int] = []
    pub = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)

    # ---------------- public pages
    A = "public"
    r = pub.get("/")
    m = re.search(r'<script[^>]*id="i18n"[^>]*>(.*?)</script>', r.text, re.S)
    i18n = json.loads(m.group(1)) if m else {}
    check(A, "GET / renders the check form with i18n", r.status_code == 200 and i18n.get("lang") == "ru" and 'id="check"' in r.text, r.status_code)
    check(A, "HEAD / is allowed", pub.head("/").status_code == 200)
    r = pub.get("/?lang=uz")
    m = re.search(r'<script[^>]*id="i18n"[^>]*>(.*?)</script>', r.text, re.S)
    check(A, "?lang=uz switches the interface and stores the choice", r.status_code == 200 and m and json.loads(m.group(1)).get("lang") == "uz"
          and "fr_lang=uz" in r.headers.get("set-cookie", ""), r.headers.get("set-cookie"))
    check(A, "public shell hides analyst screens", all(x not in pub.get("/").text for x in ("/panel/regions", "/panel/metrics", "/panel/queue")))
    r = pub.get("/schemes")
    check(A, "/schemes lists 9 CB categories", r.status_code == 200 and all(f"/schemes/{i}" in r.text for i in range(1, 10)))
    for sid in list(range(1, 10)) + ["malware_apk", "gaming"]:
        rr = pub.get(f"/schemes/{sid}")
        check(A, f"/schemes/{sid} opens", rr.status_code == 200, rr.status_code)
    for sid in ("0", "999", "abc", "not_fraud"):
        rr = pub.get(f"/schemes/{sid}")
        check(A, f"/schemes/{sid} is 404", rr.status_code == 404, rr.status_code)
    for q, want in (("установка", 1), ("Установка", 1), ("УСТАНОВКА", 1), ("apk", 1), ("APK", 1), ("Захват", 3), ("захват", 3),
                    ("telegram", 3), ("Telegram", 3), ("кредит", 7), ("Платежи", 8)):
        rr = pub.get("/schemes", params={"q": q})
        check(A, f"scheme search q={q!r} finds /schemes/{want}", rr.status_code == 200 and f'/schemes/{want}"' in rr.text,
              "not found" if rr.status_code == 200 else rr.status_code)
    check(A, "/more renders", pub.get("/more").status_code == 200)
    h = pub.get("/health")
    hj = h.json()
    check(A, "/health ok with counters", h.status_code == 200 and hj["status"] == "ok" and hj["db"] and "signals" in hj, hj)
    r = pub.get("/opendata/aggregates.csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    check(A, "/opendata/aggregates.csv: header and only cells n>=10", r.status_code == 200 and rows and rows[0] == ["scheme", "region", "week", "age_group", "gender", "reports"]
          and all(int(x[-1]) >= 10 for x in rows[1:]), rows[:3])
    check(A, "opendata attachment header", "attachment" in r.headers.get("content-disposition", ""))
    check(A, "webhook without secret is 403", pub.post("/tg/webhook", json={"update_id": 1}).status_code == 403)
    check(A, "webhook with wrong secret is 403", pub.post("/tg/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "x"}).status_code == 403)
    for s in ("/static/app.css", "/static/app.js", "/static/check.js", "/static/logo.svg", "/static/vendor/htmx.min.js",
              "/static/vendor/chart.umd.min.js", "/static/vendor/cytoscape.min.js"):
        check(A, f"static {s}", pub.get(s).status_code == 200)
    check(A, "unknown path is 404", pub.get("/nope-e2e").status_code == 404)
    check(A, "API docs are off", all(pub.get(p).status_code == 404 for p in ("/docs", "/openapi.json", "/redoc")))

    # ---------------- /api/check
    A = "api_check"
    r, ms = chk(pub, "")
    check(A, "empty text -> 400 empty", r.status_code == 400 and r.json().get("error") == "empty", r.text[:200])
    r, ms = chk(pub, "   \n\t ")
    check(A, "whitespace only -> 400", r.status_code == 400, r.status_code)
    r, ms = chk(pub, "привет")
    j = r.json()
    check(A, "«привет» -> N, no category", r.status_code == 200 and j["level"] == "N" and j["scheme_id"] is None
          and j["category_label"] == "Не удалось определить", j)
    check(A, "first check sets an HttpOnly fr_web cookie", "fr_web=" in r.headers.get("set-cookie", "") and "httponly" in r.headers.get("set-cookie", "").lower(),
          r.headers.get("set-cookie"))
    fraud_ru = "Здравствуйте, служба безопасности Payme. Ваша карта заблокирована, назовите код из СМС, иначе деньги спишут +998 90 123 45 67 https://payme-uz.click"
    r, ms = chk(pub, fraud_ru)
    lat.append(ms)
    j = r.json()
    check(A, "RU bank-call message -> B/C, «звонок от банка», no risk number", r.status_code == 200 and j["level"] in ("B", "C")
          and j["scheme_id"] == 2 and "risk" not in j, {k: j.get(k) for k in ("level", "scheme", "scheme_id")})
    check(A, "phone shown masked to citizen", "123 45 67" not in json.dumps(j, ensure_ascii=False), [i for i in j.get("indicators", [])])
    check(A, "domain indicator shown", any(i["value"] == "payme-uz.click" for i in j.get("indicators", [])), j.get("indicators"))
    check(A, "detected signs and recommendations present", j.get("detected_signs") and j.get("recommendations") and j.get("disclaimer"), j)
    for text, lang in (("Click xavfsizlik xizmati: kartangiz bloklandi, SMS kodni ayting https://click-uz.top/login", "uz"),
                       ("Click хавфсизлик хизмати: картангиз блокланди, SMS кодни айтинг https://click-uz.top/login", "uz")):
        r, ms = chk(pub, text, lang=lang)
        lat.append(ms)
        j = r.json()
        check(A, f"UZ {'cyr' if 'х' in text else 'lat'} bank-call -> B/C bank_call, uz labels", j["level"] in ("B", "C") and j["scheme"] == "bank_call"
              and j["status_label"] in ("Yuqori xavf", "Shubhali"), {k: j.get(k) for k in ("level", "scheme", "status_label")})
    benign = ["Привет! Завтра в 18:00 встречаемся у метро Чиланзар, не опаздывай",
              "Ваш заказ №48213 доставлен в пункт выдачи на Мустакиллик, 5. Спасибо за покупку!",
              "Mama, bugun kechqurun uyga kech qaytaman, ovqatni muzlatgichga qo'yib qo'ying",
              "Кечаси соат 10 да кино бор, келасанми? Чипталарни мен оламан",
              "Коллеги, напоминаю: планёрка в понедельник в 9:30, презентацию пришлю вечером",
              "Сынок, купи по дороге хлеб и молоко, деньги верну дома",
              "Assalomu alaykum! Ertaga darsga kitobni olib kelishni unutmang",
              "Сегодня в 19:00 родительское собрание в 5Б классе, явка обязательна"]
    fp = []
    for text in benign:
        r, ms = chk(pub, text)
        lat.append(ms)
        j = r.json()
        if j["level"] in ("B", "C"):
            fp.append((text[:40], j["level"], j["scheme"]))
    check(A, f"benign everyday messages are not B/C ({len(benign)} cases)", not fp, fp)
    lookalike = "Оплата не прошла. Подтвердите платёж по ссылке https://paymе.uz/pay?id=88"  # Cyrillic е
    r, ms = chk(pub, lookalike)
    j = r.json()
    check(A, "Cyrillic «е» in paymе.uz -> B/C with a look-alike reason", j["level"] in ("B", "C") and any("похож" in s.lower() or "двойник" in s.lower() for s in j.get("detected_signs", [])),
          j.get("detected_signs"))
    r, ms = chk(pub, "https://xn--80ak6aa92e.com/login")
    j = r.json()
    check(A, "bare punycode link -> B/C", j["level"] in ("B", "C"), {k: j.get(k) for k in ("level", "detected_signs")})
    r, ms = chk(pub, "https://payme-uz.click/kirish")
    check(A, "bare look-alike link -> B/C", r.json()["level"] in ("B", "C"), r.json().get("level"))
    r, ms = chk(pub, "https://payme.uz")
    j = r.json()
    check(A, "official payme.uz alone is not C", j["level"] != "C", {k: j.get(k) for k in ("level", "detected_signs")})
    scam_card, own_card = luhn("860012345678901"), luhn("986011112222333")
    text = f"Срочно переведите 500000 сум на карту {scam_card[:4]} {scam_card[4:8]} {scam_card[8:12]} {scam_card[12:]}, иначе арест. Моя карта {own_card}, мой номер +998 93 555 44 33"
    r, ms = chk(pub, text)
    j = r.json()
    blob = json.dumps(j, ensure_ascii=False)
    check(A, "no full card or phone number in the citizen answer", scam_card not in blob.replace(" ", "") and own_card not in blob and "555 44 33" not in blob, j.get("indicators"))
    check(A, "scammer card shown masked as indicator", any(i["type"] == "card" and i["value"].startswith(scam_card[:4]) and "****" in i["value"] for i in j.get("indicators", [])),
          j.get("indicators"))
    big = ("Ваша карта заблокирована. Срочно позвоните. " * 600)[:20000]
    r, ms = chk(pub, big)
    check(A, "20k-char text answered (cut to 5000)", r.status_code == 200 and r.json()["level"] in ("A", "B", "C"), (r.status_code, ms))
    r, ms = chk(pub, "😀😀😀 🙏🙏")
    check(A, "emoji-only -> N", r.status_code == 200 and r.json()["level"] == "N", r.json().get("level"))
    xss = "<script>alert('e2e-xss')</script><img src=x onerror=alert(1)> Срочно переведите деньги на карту, иначе арест счёта"
    r, ms = chk(pub, xss)
    check(A, "HTML in text accepted as plain text", r.status_code == 200 and "<script>" not in json.dumps(r.json()), r.status_code)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
    r, ms = chk(pub, "", files={"file": ("shot.png", png, "image/png")})
    j = r.json()
    check(A, "image without Gemini -> failed + «перешлите текстом»", j.get("status") == "failed" and j.get("error") == "extract_unavailable" and j.get("message"), j)
    r, ms = chk(pub, "Скинь код из смс, срочно, карта заблокирована", files={"file": ("shot.png", png, "image/png")})
    j = r.json()
    check(A, "image + text without Gemini -> text still analysed", j.get("status") == "ok" and j.get("level") in ("B", "C"), j.get("status"))
    r, ms = chk(pub, "", files={"file": ("voice.ogg", b"OggS" + b"\x00" * 300, "audio/ogg")})
    check(A, "audio without Gemini -> failed + «перешлите текстом»", r.json().get("error") == "extract_unavailable", r.json())
    r, ms = chk(pub, "", files={"file": ("update.apk", apk_bytes(), "application/vnd.android.package-archive")})
    j = r.json()
    check(A, "APK with READ_SMS -> C, dangerous permission shown", j.get("level") == "C" and "READ_SMS" in ((j.get("apk") or {}).get("dangerous") or []), j)
    r, ms = chk(pub, "", files={"file": ("note.txt", b"hello world", "text/plain")})
    j = r.json()
    check(A, "unsupported file -> failed/unsupported", j.get("status") == "failed" and j.get("error") == "unsupported", j)
    r, ms = chk(pub, "", files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 10), "image/png")})
    check(A, "image over 10 MB -> 413", r.status_code == 413, r.status_code)
    # rate limit: 30 per minute per IP
    same = {"X-Forwarded-For": "10.99.99.99"}
    codes = [pub.post("/api/check", data={"text": "привет", "lang": "ru"}, headers=same).status_code for _ in range(31)]
    check(A, "31st request per minute from one IP -> 429", codes[:30].count(200) == 30 and codes[30] == 429, codes[-3:])
    # same web reporter: >20 per hour -> counted=0
    c2 = httpx.Client(base_url=BASE, timeout=60)
    first = c2.post("/api/check", data={"text": "Срочно переведите предоплату за телефон на карту, продавец", "lang": "ru"}, headers=ip())
    wid = c2.cookies.get("fr_web")
    for i in range(21):
        c2.post("/api/check", data={"text": f"Продавец просит предоплату {i} сум за доставку товара на карту", "lang": "ru"}, headers=ip())
    drain(pub)
    with db() as d:
        rows = d.execute("SELECT counted FROM signal WHERE reporter_id=? ORDER BY id", ("web:" + str(wid),)).fetchall()
    check(A, "one web reporter: first 20/h counted, the rest counted=0", len(rows) == 22 and sum(r[0] for r in rows) == 20, [r[0] for r in rows])
    # profile
    r = c2.post("/api/profile", data={"age_group": "25_34", "gender": "female", "region": "samarkand", "lang": "ru"})
    with db() as d:
        rep = d.execute("SELECT age_group, gender, region, asked_profile FROM reporter WHERE id=?", ("web:" + str(wid),)).fetchone()
    check(A, "/api/profile stores age, gender, region", r.json().get("ok") and rep and tuple(rep) == ("25_34", "female", "samarkand", 1), tuple(rep) if rep else None)
    r = c2.post("/api/profile", data={"age_group": "999", "gender": "x", "region": "mars"})
    with db() as d:
        rep = d.execute("SELECT age_group, gender, region FROM reporter WHERE id=?", ("web:" + str(wid),)).fetchone()
    check(A, "/api/profile ignores invalid values", tuple(rep) == ("25_34", "female", "samarkand"), tuple(rep))
    check(A, "/api/profile without cookie -> 400", pub.post("/api/profile", data={"age_group": "25_34"}, cookies={}).status_code == 400)
    r = pub.post("/api/subscribe", data={"on": "1"})
    check(A, "/api/subscribe on the website -> 400 telegram_only", r.status_code == 400 and r.json().get("error") == "telegram_only", r.text)
    # mini app
    uid = 7770001
    good = init_data({"id": uid, "first_name": "E2E", "language_code": "ru"}, int(time.time()))
    mini = httpx.Client(base_url=BASE, timeout=60)
    r = mini.post("/api/check", data={"text": "Hurmatli mijoz! Kartangiz bloklandi, SMS kodni ayting", "lang": "uz", "init_data": good}, headers=ip())
    drain(pub)
    with db() as d:
        last = d.execute("SELECT channel, reporter_id FROM signal ORDER BY id DESC LIMIT 1").fetchone()
    check(A, "mini app check with valid initData -> channel miniapp, hashed reporter", r.status_code == 200 and last["channel"] == "miniapp"
          and len(last["reporter_id"]) == 32 and str(uid) not in last["reporter_id"], dict(last))
    r = mini.post("/api/subscribe", data={"init_data": good, "lang": "uz", "on": "1"})
    with db() as d:
        sub = d.execute("SELECT chat_id, lang FROM subscriber WHERE chat_id=?", (uid,)).fetchone()
    check(A, "mini app subscribe stores chat_id and language", r.json().get("ok") and sub and sub["lang"] == "uz", dict(sub) if sub else None)
    r = mini.post("/api/subscribe", data={"init_data": good, "on": "0"})
    with db() as d:
        sub = d.execute("SELECT 1 FROM subscriber WHERE chat_id=?", (uid,)).fetchone()
    check(A, "mini app unsubscribe removes chat_id", r.json().get("ok") and sub is None)
    bad = good.replace("hash=", "hash=0")
    r = pub.post("/api/check", data={"text": "Kartangiz bloklandi, SMS kodni ayting", "lang": "uz", "init_data": bad}, headers=ip())
    drain(pub)
    with db() as d:
        last = d.execute("SELECT channel FROM signal ORDER BY id DESC LIMIT 1").fetchone()
    check(A, "tampered initData is treated as a plain web check", last["channel"] == "web", last["channel"])
    old = init_data({"id": uid, "first_name": "E2E"}, int(time.time()) - 3 * 86400)
    check(A, "expired initData cannot subscribe", pub.post("/api/subscribe", data={"init_data": old, "on": "1"}).status_code == 400)

    # stored signals are consistent
    drain(pub)
    with db() as d:
        bad_rows = d.execute("SELECT COUNT(*) FROM signal WHERE source='citizen' AND processing_error IS NOT NULL").fetchone()[0]
        own = d.execute("SELECT COUNT(*) FROM signal WHERE text_masked LIKE ?", (f"%{own_card}%",)).fetchone()[0]
        scam_ind = d.execute("SELECT COUNT(*) FROM indicator WHERE type='card' AND value=?", (scam_card,)).fetchone()[0]
        own_ind = d.execute("SELECT COUNT(*) FROM indicator WHERE value=?", (own_card,)).fetchone()[0]
        xss_row = d.execute("SELECT text_masked FROM signal WHERE text_masked LIKE '%e2e-xss%' ORDER BY id DESC LIMIT 1").fetchone()
    check("storage", "no processing_error on citizen signals", bad_rows == 0, bad_rows)
    check("storage", "reporter's own card masked in stored text", own == 0, own)
    check("storage", "scammer card stored in full as indicator (analyst only)", scam_ind == 1, scam_ind)
    check("storage", "reporter's own card not stored as indicator", own_ind == 0, own_ind)

    # ---------------- panel
    A = "panel"
    an = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)
    r = an.get("/panel")
    check(A, "/panel without session -> 303 /panel/login", r.status_code == 303 and r.headers["location"].endswith("/panel/login"), r.status_code)
    r = an.get("/panel", headers={"HX-Request": "true"})
    check(A, "HTMX without session -> 401 + HX-Redirect", r.status_code == 401 and r.headers.get("hx-redirect") == "/panel/login", (r.status_code, dict(r.headers)))
    for p in ("/panel/regions", "/panel/metrics", "/panel/queue", "/panel/log", "/panel/c/1", "/panel/c/1/export.csv", "/panel/c/1/graph.json"):
        rr = an.get(p)
        check(A, f"{p} needs login", rr.status_code == 303, rr.status_code)
    check(A, "login form renders", an.get("/panel/login").status_code == 200)
    r = an.post("/panel/login", data={"login": "e2e_admin", "password": "wrong-password"})
    check(A, "wrong password -> 401", r.status_code == 401, r.status_code)
    with db() as d:
        lf = d.execute("SELECT COUNT(*) FROM action_log WHERE action='login_failed' AND actor='e2e_admin'").fetchone()[0]
    check(A, "failed login is logged", lf >= 1, lf)
    r = an.post("/panel/login", data={"login": "e2e_admin", "password": users["e2e_admin"]["password"]})
    sc = r.headers.get("set-cookie", "").lower()
    check(A, "correct login -> 303 /panel + HttpOnly SameSite=Lax cookie", r.status_code == 303 and "fr_panel=" in sc and "httponly" in sc and "samesite=lax" in sc, sc)
    check(A, "login page redirects a signed-in analyst", an.get("/panel/login").status_code == 303)
    r = an.get("/panel")
    csrf = csrf_of(r.text)
    n_live = r.text.count('class="crow"')
    check(A, "campaign list renders (live)", r.status_code == 200 and n_live >= 1 and csrf, (r.status_code, n_live))
    with db() as d:
        camps = [dict(x) for x in d.execute("SELECT * FROM campaign WHERE merged_into IS NULL ORDER BY id")]
    r = an.get("/panel", params={"status": "all"})
    check(A, "status=all shows every campaign", r.text.count('class="crow"') == len(camps), (r.text.count('class="crow"'), len(camps)))
    for st in ("new", "active", "quiet", "resumed", "live"):
        rr = an.get("/panel/rows", params={"status": st})
        check(A, f"/panel/rows status={st}", rr.status_code == 200)
    for sc_ in ("malware_apk", "tg_takeover", "prepayment", "trading", "pyramid", "bank_call", "online_credit", "other"):
        rr = an.get("/panel/rows", params={"status": "all", "scheme": sc_})
        want = sum(1 for c in camps if c["scheme"] == sc_)
        check(A, f"filter scheme={sc_}", rr.status_code == 200 and rr.text.count('class="crow"') == want, (rr.text.count('class="crow"'), want))
    for src in ("citizen", "channel", "dataset", "synthetic"):
        rr = an.get("/panel/rows", params={"status": "all", "source": src})
        want = sum(1 for c in camps if json.loads(c["sources"] or "{}").get(src, 0) > 0)
        check(A, f"filter source={src}", rr.status_code == 200 and rr.text.count('class="crow"') == want, (rr.text.count('class="crow"'), want))
    for srt in ("last", "signals", "growth", "first", "bogus"):
        check(A, f"sort={srt}", an.get("/panel/rows", params={"status": "all", "sort": srt}).status_code == 200)
    cid0 = camps[0]["id"]
    rr = an.get("/panel/rows", params={"status": "all", "q": f"#{cid0}"})
    check(A, "search by #id", f"/panel/c/{cid0}\"" in rr.text and rr.text.count('class="crow"') == 1, rr.text.count('class="crow"'))
    with db() as d:
        ind = d.execute("SELECT i.value FROM indicator i JOIN signal_indicator si ON si.indicator_id=i.id JOIN signal s ON s.id=si.signal_id "
                        "WHERE s.campaign_id IS NOT NULL AND i.type='domain' LIMIT 1").fetchone()
    if ind:
        for q in (ind[0], ind[0].upper()):
            rr = an.get("/panel/rows", params={"status": "all", "q": q})
            check(A, f"search by indicator {q!r}", rr.text.count('class="crow"') >= 1, rr.text.count('class="crow"'))
    rr = an.get("/panel", params={"q": "<script>alert(1)</script>"})
    check(A, "search query is escaped in the page", "<script>alert(1)</script>" not in rr.text, "reflected")
    for c in camps:
        rr = an.get(f"/panel/c/{c['id']}")
        check(A, f"campaign card #{c['id']} renders", rr.status_code == 200 and "Выгрузить" in rr.text or rr.status_code == 200, rr.status_code)
        ex = an.get(f"/panel/c/{c['id']}/export.csv")
        rows_ = list(csv.reader(io.StringIO(ex.text)))
        check(A, f"export.csv #{c['id']}", ex.status_code == 200 and rows_[0][:2] == ["type", "value"] and "attachment" in ex.headers.get("content-disposition", ""),
              (ex.status_code, rows_[:1]))
        ej = an.get(f"/panel/c/{c['id']}/export.json")
        check(A, f"export.json #{c['id']}", ej.status_code == 200 and ej.json()["campaign"]["campaign_id"] == c["id"], ej.status_code)
        g = an.get(f"/panel/c/{c['id']}/graph.json")
        check(A, f"graph.json #{c['id']}", g.status_code == 200 and isinstance(g.json().get("elements"), list), g.status_code)
    check(A, "export.xml -> 404", an.get(f"/panel/c/{cid0}/export.xml").status_code == 404)
    check(A, "missing campaign -> 404", an.get("/panel/c/999999").status_code == 404)
    for p in ("/panel/queue", "/panel/regions", "/panel/metrics", "/panel/log", "/more", "/schemes"):
        rr = an.get(p)
        check(A, f"{p} renders for analyst", rr.status_code == 200, rr.status_code)
    rr = an.get("/panel/regions")
    check(A, "regions shows the open-data captions", "не национальные" in rr.text or "выборка" in rr.text, "captions missing")
    # actions: CSRF
    r = an.post(f"/panel/c/{cid0}/verdict", data={"verdict": "real"})
    check(A, "verdict without CSRF -> 403", r.status_code == 403, r.status_code)
    r = an.post(f"/panel/c/{cid0}/verdict", data={"verdict": "real", "csrf": "forged"})
    check(A, "verdict with a forged CSRF -> 403", r.status_code == 403, r.status_code)
    target = max(camps, key=lambda c: c["signal_count"] if c["status"] != "quiet" else -1)
    r = an.post(f"/panel/c/{target['id']}/verdict", data={"verdict": "real", "csrf": csrf})
    with db() as d:
        v = d.execute("SELECT verdict FROM campaign WHERE id=?", (target["id"],)).fetchone()[0]
        lg = d.execute("SELECT COUNT(*) FROM action_log WHERE action='verdict' AND object_id=?", (target["id"],)).fetchone()[0]
    check(A, "verdict real saved and logged", r.status_code == 303 and v == "real" and lg >= 1, (r.status_code, v, lg))
    # confirmed campaign -> hard rule for a matching check
    with db() as d:
        ex_ind = d.execute("SELECT i.type, i.value FROM indicator i JOIN signal_indicator si ON si.indicator_id=i.id JOIN signal s ON s.id=si.signal_id "
                           "WHERE s.campaign_id=? AND i.type IN ('domain','handle','phone','url') LIMIT 1", (target["id"],)).fetchone()
    if ex_ind:
        val = ex_ind["value"] if ex_ind["type"] != "handle" else ex_ind["value"]
        rr, ms = chk(pub, f"Посмотри {val}")
        jj = rr.json()
        check("logic", "indicator of a confirmed (real) campaign -> C", jj["level"] == "C", (val, jj.get("level"), jj.get("detected_signs")))
    r = an.post(f"/panel/c/{target['id']}/verdict", data={"verdict": "bogus", "csrf": csrf})
    with db() as d:
        v = d.execute("SELECT verdict FROM campaign WHERE id=?", (target["id"],)).fetchone()[0]
    check(A, "unknown verdict ignored", v == "real", v)
    an.post(f"/panel/c/{target['id']}/verdict", data={"verdict": "unchecked", "csrf": csrf})
    # merge + split
    live = [c for c in camps if c["status"] != "quiet"]
    a_, b_ = live[0]["id"], live[1]["id"]
    r = an.post(f"/panel/c/{a_}/merge", data={"other": "abc", "csrf": csrf})
    check(A, "merge with garbage -> err=merge", "err=merge" in r.headers.get("location", ""), r.headers.get("location"))
    r = an.post(f"/panel/c/{a_}/merge", data={"other": str(a_), "csrf": csrf})
    check(A, "merge with itself -> err=merge", "err=merge" in r.headers.get("location", ""), r.headers.get("location"))
    r = an.post(f"/panel/c/{a_}/merge", data={"other": f"#{b_}", "csrf": csrf})
    keep = min(a_, b_)
    drop = max(a_, b_)
    with db() as d:
        mi = d.execute("SELECT merged_into FROM campaign WHERE id=?", (drop,)).fetchone()[0]
        n_keep = d.execute("SELECT COUNT(*) FROM signal WHERE campaign_id=?", (keep,)).fetchone()[0]
        n_drop = d.execute("SELECT COUNT(*) FROM signal WHERE campaign_id=?", (drop,)).fetchone()[0]
        cnt = d.execute("SELECT signal_count FROM campaign WHERE id=?", (keep,)).fetchone()[0]
    check(A, f"merge #{a_}+#{b_}: younger merged into older, signals moved", "ok=merge" in r.headers.get("location", "") and mi == keep and n_drop == 0, (r.headers.get("location"), mi, n_keep, n_drop))
    check(A, "merged campaign counters = its signals", cnt == n_keep, (cnt, n_keep))
    rr = an.get(f"/panel/c/{drop}")
    check(A, "merged campaign URL redirects to the kept one", rr.status_code == 303 and rr.headers.get("location") == f"/panel/c/{keep}", (rr.status_code, rr.headers.get("location")))
    with db() as d:
        sid = d.execute("SELECT id FROM signal WHERE campaign_id=? ORDER BY id DESC LIMIT 1", (keep,)).fetchone()[0]
    r = an.post(f"/panel/s/{sid}/split", data={"cid": str(keep), "csrf": csrf})
    with db() as d:
        s_c = d.execute("SELECT campaign_id FROM signal WHERE id=?", (sid,)).fetchone()[0]
        blk = d.execute("SELECT COUNT(*) FROM split_block WHERE signal_id=? AND campaign_id=?", (sid, keep)).fetchone()[0]
    check(A, "split takes the signal out and blocks re-merge", "ok=split" in r.headers.get("location", "") and s_c is None and blk == 1, (r.headers.get("location"), s_c, blk))
    r = an.post("/panel/s/99999999/split", data={"cid": str(keep), "csrf": csrf})
    check(A, "split of unknown signal -> err=split", "err=split" in r.headers.get("location", ""), r.headers.get("location"))
    # warnings: draft -> approve -> recall; reject
    r = an.post(f"/panel/c/{keep}/warn", data={"csrf": csrf})
    with db() as d:
        w = d.execute("SELECT * FROM warning WHERE campaign_id=? ORDER BY id DESC LIMIT 1", (keep,)).fetchone()
    check(A, "warning draft goes to the queue", r.status_code == 303 and w and w["state"] == "queued", dict(w) if w else None)
    if w:
        digits = re.findall(r"\d[\d\s\-()]{7,}\d", (w["text_ru"] or "") + (w["text_uz"] or ""))
        check("logic", "warning text has no card/phone numbers", not digits, digits)
        check("logic", "warning text <= 600 chars", len(w["text_ru"]) <= 600 and len(w["text_uz"]) <= 600, (len(w["text_ru"]), len(w["text_uz"])))
        r = an.post(f"/panel/w/{w['id']}/approve", data={"csrf": csrf, "text_ru": w["text_ru"] + " Звоните 8600123456789012", "text_uz": w["text_uz"]})
        with db() as d:
            w2 = d.execute("SELECT * FROM warning WHERE id=?", (w["id"],)).fetchone()
        check(A, "approve -> sent", w2["state"] == "sent", w2["state"])
        check("logic", "number added by the analyst is removed before sending", "8600123456789012" not in (w2["text_ru"] or ""), w2["text_ru"][-60:])
        r = an.post(f"/panel/w/{w['id']}/recall", data={"csrf": csrf})
        with db() as d:
            w3 = d.execute("SELECT state, recalled_at FROM warning WHERE id=?", (w["id"],)).fetchone()
        check(A, "recall -> recalled", w3["state"] == "recalled" and w3["recalled_at"], dict(w3))
        r = an.post(f"/panel/w/{w['id']}/recall", data={"csrf": csrf})
        check(A, "second recall is a no-op", r.status_code == 303)
    with db() as d:
        q = d.execute("SELECT id FROM warning WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
    if q:
        an.post(f"/panel/w/{q[0]}/reject", data={"csrf": csrf})
        with db() as d:
            st = d.execute("SELECT state FROM warning WHERE id=?", (q[0],)).fetchone()[0]
        check(A, "reject -> rejected", st == "rejected", st)
    # scheme catalogue edit + publish flag + stored XSS
    with db() as d:
        orig = dict(d.execute("SELECT * FROM scheme_catalog WHERE id=1").fetchone())
    payload = {"title": orig["title"] + " <img src=x onerror=alert(7)>", "summary": orig["summary"], "description": orig["description"],
               "signs": "\n".join(json.loads(orig["signs_json"])), "advice": "\n".join(json.loads(orig["advice_json"])), "published": "1", "csrf": csrf}
    r = an.post("/panel/schemes/1", data=payload)
    page_ = pub.get("/schemes/1")
    check(A, "scheme edit saved by analyst", r.status_code == 303 and "ok=saved" in r.headers.get("location", ""), r.headers.get("location"))
    check("security", "analyst-entered HTML is escaped on the public scheme page", "<img src=x onerror=alert(7)>" not in page_.text, "raw tag rendered")
    r = an.post("/panel/schemes/1", data={**payload, "title": orig["title"], "published": "0"})
    check(A, "unpublished scheme hidden from the public", pub.get("/schemes/1").status_code == 404 and "/schemes/1\"" not in pub.get("/schemes").text)
    check(A, "unpublished scheme visible to the analyst", an.get("/schemes/1").status_code == 200)
    an.post("/panel/schemes/1", data={**payload, "title": orig["title"], "published": "1"})
    r = an.post("/panel/schemes/1", data={**payload, "csrf": ""})
    check(A, "scheme edit without CSRF -> 403", r.status_code == 403, r.status_code)
    rr = an.post("/panel/bot-link", data={"csrf": csrf})
    check(A, "bot sign-in link without a bot -> clear error", rr.status_code in (503, 303), rr.status_code)
    rr = an.get("/panel/log")
    check(A, "action log shows analyst actions", "merge" in rr.text and "verdict" in rr.text, "missing")
    # tampered session
    bad = httpx.Client(base_url=BASE, timeout=30, follow_redirects=False, cookies={"fr_panel": an.cookies.get("fr_panel")[:-3] + "abc"})
    check("security", "tampered session cookie -> login", bad.get("/panel").status_code == 303)
    r = an.get("/panel/logout")
    check(A, "logout clears the session", r.status_code == 303 and an.get("/panel").status_code == 303)

    # ---------------- bank scope
    A = "bank"
    bk = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)
    r = bk.post("/panel/login", data={"login": "e2e_bank", "password": users["e2e_bank"]["password"]})
    check(A, "bank analyst signs in", r.status_code == 303)
    with db() as d:
        mine = [x[0] for x in d.execute(
            "SELECT id FROM campaign c WHERE merged_into IS NULL AND EXISTS (SELECT 1 FROM signal s JOIN signal_indicator si ON si.signal_id=s.id "
            "JOIN indicator i ON i.id=si.indicator_id WHERE s.campaign_id=c.id AND i.type='brand' AND i.value IN ('payme','click'))")]
        allc = [x[0] for x in d.execute("SELECT id FROM campaign WHERE merged_into IS NULL")]
    rr = bk.get("/panel", params={"status": "all"})
    shown = set(int(x) for x in re.findall(r'href="/panel/c/(\d+)"', rr.text))
    check(A, "bank sees only campaigns with its brands", shown == set(mine), (sorted(shown), sorted(mine)))
    other = next((c for c in allc if c not in mine), None)
    if other:
        check(A, "bank cannot open another campaign", bk.get(f"/panel/c/{other}").status_code == 404)
        check(A, "bank cannot export another campaign", bk.get(f"/panel/c/{other}/export.csv").status_code == 404)
        check(A, "bank cannot see the graph of another campaign", bk.get(f"/panel/c/{other}/graph.json").status_code == 404)
    # campaign-list brand scope vs card scope use different sources (brands column vs indicators)
    with db() as d:
        by_col = [x[0] for x in d.execute("SELECT id, brands FROM campaign WHERE merged_into IS NULL") if set(json.loads(x[1] or "[]")) & {"payme", "click"}]
    check(A, "list scope and card scope agree", set(by_col) == set(mine), (sorted(by_col), sorted(mine)))

    # ---------------- load: 50 concurrent text checks
    import concurrent.futures as cf
    texts = [f"Ваша карта заблокирована, назовите код из СМС {i}, служба безопасности банка" for i in range(50)]

    def one(i):
        with httpx.Client(base_url=BASE, timeout=120) as c:
            t0 = time.perf_counter()
            r = c.post("/api/check", data={"text": texts[i], "lang": "ru"}, headers={"X-Forwarded-For": f"10.200.0.{i + 1}"})
            return r.status_code, round((time.perf_counter() - t0) * 1000)

    t0 = time.time()
    with cf.ThreadPoolExecutor(50) as ex:
        res = list(ex.map(one, range(50)))
    ms = sorted(x[1] for x in res)
    check("load", "50 concurrent /api/check without errors", all(x[0] == 200 for x in res), [x[0] for x in res if x[0] != 200])
    check("load", f"50 concurrent: p50 {ms[25]} ms, p95 {ms[47]} ms, all in {round(time.time() - t0, 1)} s", True)
    drain(pub, 60)
    lat_s = sorted(lat)
    check("load", f"single text check latency p50 {lat_s[len(lat_s) // 2]} ms, max {lat_s[-1]} ms (target p95 <= 1000)", lat_s[-1] <= 1000, lat_s)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"\n{sum(r['ok'] for r in results)}/{len(results)} passed")


if __name__ == "__main__":
    main()
