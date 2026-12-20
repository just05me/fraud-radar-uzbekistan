"""Smoke test of a running instance: python scripts/smoke.py https://52-59-86-239.sslip.io"""
import sys

import httpx

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
ok = True
with httpx.Client(base_url=base, timeout=40, follow_redirects=False) as c:
    h = c.get("/health")
    print("health", h.status_code, h.json())
    ok &= h.status_code == 200
    for path, want in (("/", 200), ("/?lang=uz", 200), ("/panel", 303), ("/panel/login", 200), ("/opendata/aggregates.csv", 200)):
        r = c.get(path)
        print(path, r.status_code)
        ok &= r.status_code == want
    cases = [("Payme xavfsizlik xizmati: kartangiz bloklandi, SMS kodni ayting https://payme-uz.click", ("B", "C")),
             ("Скинь, пожалуйста, фото с праздника, очень хочу посмотреть", ("A",)),
             ("привет", ("N",))]
    for text, levels in cases:
        r = c.post("/api/check", data={"text": text, "lang": "ru"}).json()
        print(r["level"], "|", text[:50], "|", r.get("scheme"), r.get("reasons"))
        ok &= r["level"] in levels
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
