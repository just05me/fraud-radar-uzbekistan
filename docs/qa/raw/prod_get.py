"""Read-only checks of the production site: GET/HEAD only, nothing is written."""
import json, ssl, socket, sys, time
from datetime import datetime, timezone
import httpx
out = []
def check(name, ok, detail=""):
    out.append({"name": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" :: {detail}"), flush=True)
for host in ("hoolee.uz", "www.hoolee.uz", "52-59-86-239.sslip.io"):
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, 443), timeout=10) as s, ctx.wrap_socket(s, server_hostname=host) as ss:
            cert = ss.getpeercert()
        exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        days = (exp - datetime.now(timezone.utc)).days
        check(f"TLS {host} valid, {days} days left", days > 14, cert.get("issuer"))
    except Exception as e:
        check(f"TLS {host}", False, repr(e))
r = httpx.get("http://hoolee.uz/", follow_redirects=False, timeout=15)
check("http:// redirects to https://", r.status_code in (301, 308) and r.headers.get("location", "").startswith("https://"), (r.status_code, r.headers.get("location")))
c = httpx.Client(base_url="https://hoolee.uz", timeout=30, follow_redirects=False)
r = c.get("/")
for h in ("strict-transport-security", "x-content-type-options", "referrer-policy"):
    check(f"header {h}", h in r.headers, dict(r.headers))
for h in ("content-security-policy", "x-frame-options"):
    check(f"header {h} (clickjacking/CSP)", h in r.headers, "absent")
check("server header does not leak versions", "uvicorn" not in r.headers.get("server", "").lower(), r.headers.get("server"))
times = {}
for path, want in (("/", 200), ("/?lang=uz", 200), ("/schemes", 200), ("/schemes/1", 200), ("/schemes/8", 200), ("/more", 200),
                   ("/health", 200), ("/opendata/aggregates.csv", 200), ("/panel", 303), ("/panel/login", 200), ("/panel/queue", 303),
                   ("/static/app.css", 200), ("/static/check.js", 200), ("/docs", 404), ("/openapi.json", 404)):
    t0 = time.perf_counter(); rr = c.get(path); ms = round((time.perf_counter() - t0) * 1000)
    times[path] = ms
    check(f"GET {path} -> {want} ({ms} ms)", rr.status_code == want, rr.status_code)
h = c.get("/health").json()
check("health: ok, db, gemini, bot=webhook, MiniLM", h["status"] == "ok" and h["db"] and h["gemini"] and h["bot"] == "webhook" and "MiniLM" in h["embed"], h)
check(f"threat feeds fresh (<= 6 h): {h['feeds_age_h']} h", (h["feeds_age_h"] or 99) <= 6, h["feeds_age_h"])
check(f"MalwareBazaar hashes loaded: {h['feeds']['hashes']}", h["feeds"]["hashes"] > 0, h["feeds"])
rr = c.get("/schemes", params={"q": "Захват"})
check("prod scheme search 'Захват' finds /schemes/3", '/schemes/3"' in rr.text, "not found")
rr = c.get("/opendata/aggregates.csv")
check("opendata csv has data rows", len(rr.text.strip().splitlines()) > 1, rr.text[:200])
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, indent=1)
