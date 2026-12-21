"""Bot e2e on a copy of the production snapshot with the real model: citizen flow + crawl of every screen.

Uses the fake Telegram session from tests/test_bot.py (no network) and validates every outgoing message:
text <= 4096, caption <= 1024, callback_data <= 64 bytes, only Telegram HTML tags.
"""
import asyncio
import csv
import json
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

# usage: DATA_DIR=<data dir with models> python docs/qa/raw/e2e_bot.py <copy of a database> <work dir>
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
SNAP, S = Path(sys.argv[1]), Path(sys.argv[2])
TMP = S / "bot_e2e"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True)
shutil.copy(SNAP, TMP / "bot.db")

import test_bot as tb  # noqa: E402
from app.bot import handlers  # noqa: E402
from app.state import state  # noqa: E402

ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a", "code", "pre", "tg-spoiler", "blockquote", "span"}
TAG = re.compile(r"<\s*(/?)\s*([a-zA-Z][\w-]*)[^>]*>")
issues: list[dict] = []
results: list[dict] = []


def check(area, name, ok, detail=""):
    results.append({"area": area, "name": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(("PASS " if ok else "FAIL ") + f"[{area}] {name}" + ("" if ok else f" :: {str(detail)[:300]}"), flush=True)


def validate(calls_from: int, env, where: str):
    for m in env.session.calls[calls_from:]:
        name = type(m).__name__
        text = getattr(m, "text", None)
        cap = getattr(m, "caption", None)
        if text and len(text) > 4096:
            issues.append({"where": where, "what": f"{name} text {len(text)} chars > 4096"})
        if cap and len(cap) > 1024:
            issues.append({"where": where, "what": f"{name} caption {len(cap)} chars > 1024"})
        for body in (text, cap):
            if not body:
                continue
            stack = []
            for close, tag in TAG.findall(body):
                tag = tag.lower()
                if tag not in ALLOWED:
                    issues.append({"where": where, "what": f"{name} has non-Telegram tag <{tag}>", "sample": body[:120]})
                    break
                if close:
                    if not stack or stack.pop() != tag:
                        issues.append({"where": where, "what": f"{name} unbalanced </{tag}>", "sample": body[:120]})
                        break
                else:
                    stack.append(tag)
            if stack:
                issues.append({"where": where, "what": f"{name} unclosed tags {stack}", "sample": body[:120]})
        rm = getattr(m, "reply_markup", None)
        if rm is not None and hasattr(rm, "inline_keyboard"):
            for row in rm.inline_keyboard:
                for b in row:
                    if b.callback_data and len(b.callback_data.encode()) > 64:
                        issues.append({"where": where, "what": f"callback_data {len(b.callback_data.encode())} bytes > 64: {b.callback_data}"})
                    if len(b.text) > 64:
                        issues.append({"where": where, "what": f"button text {len(b.text)} chars", "sample": b.text})


def sample_rows():
    rows = list(csv.DictReader(open(ROOT / "data/testsets/fraudradar_test_dataset_450.csv", encoding="utf-8-sig")))
    seen, out = set(), []
    for r in rows:
        if r["class_id"] not in seen:
            seen.add(r["class_id"])
            out.append(r)
    return out


async def go():
    async with tb.bot_env(TMP) as env:
        uid, chat = 5001, 5001
        n0 = len(env.session.calls)
        await env.send("/start", uid=uid, lang="ru")
        check("bot_citizen", "/start offers the language choice", set(env.callbacks()) == {"lang:ru", "lang:uz"}, env.callbacks())
        await env.click("lang:ru", uid=uid)
        validate(n0, env, "start")
        # dataset texts, one per class, real model
        for r in sample_rows():
            n0 = len(env.session.calls)
            await env.send(r["content"], uid=uid)
            await env.drain()
            msgs = [m for m in env.session.calls[n0:] if type(m).__name__ in ("SendMessage", "EditMessageText")]
            first = getattr(msgs[0], "text", "") if msgs else ""
            res_txt = next((getattr(m, "text", "") for m in msgs if type(m).__name__ == "EditMessageText"), "")
            cat = re.search(r"Категория: (.+)", res_txt)
            check("bot_citizen", f"class {r['class_id']}: «Проверяю…» then a result ({cat.group(1) if cat else '?'})",
                  "Провер" in first and ("Высокий риск" in res_txt or "Подозрительно" in res_txt or "Явных признаков" in res_txt), res_txt[:200])
            validate(n0, env, f"check class {r['class_id']}")
        texts = [getattr(m, "text", "") or "" for m in env.session.calls]
        asked = sum(1 for t_ in texts if "возраст" in t_.lower())
        check("bot_citizen", "profile question asked exactly once", asked == 1, asked)
        await env.click("age:35_44", uid=uid)
        await env.click("gen:male", uid=uid)
        await env.click("reg:fergana", uid=uid)
        rep = await state.repo.get_reporter(handlers.reporter_id(uid))
        check("bot_citizen", "profile answers stored", rep and (rep["age_group"], rep["gender"], rep["region"]) == ("35_44", "male", "fergana"), dict(rep) if rep else None)
        cbs = env.callbacks()
        sub_cb = next((c for c in cbs if c.startswith("sub:") and c.split(":")[1] in ("yes", "1", "on")), None)
        check("bot_citizen", "subscription offered after the profile", bool(sub_cb), cbs)
        if sub_cb:
            await env.click(sub_cb, uid=uid)
            n = await state.repo.val("SELECT COUNT(*) FROM subscriber WHERE chat_id=?", (chat,), 0)
            check("bot_citizen", "subscribe stores chat_id", n == 1, n)
        # edge inputs
        for label, text in (("html", "<b>жирный</b> & <script>alert(1)</script> срочно переведите деньги на карту, иначе арест"),
                            ("long", "Ваша карта заблокирована. " * 300), ("hello", "привет"), ("url", "https://payme-uz.click/login"),
                            ("only emoji", "😀😀"), ("uz-cyr", "Ҳурматли мижоз! Картангиз блокланди, SMS кодни айтинг")):
            n0 = len(env.session.calls)
            await env.send(text, uid=uid)
            await env.drain()
            validate(n0, env, f"edge {label}")
            res_txt = env.last_text()
            check("bot_citizen", f"edge input «{label}» answered", bool(res_txt) and "Не удалось проанализировать" not in res_txt, res_txt[:150])
        n0 = len(env.session.calls)
        await env.click("m:report", uid=uid)
        check("bot_citizen", "«Сообщить о мошенничестве» keeps the check result visible",
              not any(type(m).__name__ == "EditMessageText" for m in env.session.calls[n0:]), "the result message is replaced by «Обращение учтено»")
        await env.send("/stop", uid=uid)
        n = await state.repo.val("SELECT COUNT(*) FROM subscriber WHERE chat_id=?", (chat,), 0)
        check("bot_citizen", "/stop unsubscribes", n == 0, n)

        # crawl every reachable screen: as a citizen, then as an analyst
        destructive = re.compile(r"^(a:(verdict|merge|split|warn|logout)|q:(send|reject|recall|edit)|sub:|age:|gen:|reg:|lang:)")

        async def crawl(uid_, start, label, limit=450):
            seen, queue, clicks = set(), list(start), 0
            sizes = Counter()
            while queue and clicks < limit:
                data = queue.pop(0)
                if data in seen or destructive.match(data):
                    continue
                seen.add(data)
                n0 = len(env.session.calls)
                try:
                    await env.click(data, uid=uid_)
                except Exception as e:  # noqa: BLE001
                    issues.append({"where": f"{label} {data}", "what": f"exception {type(e).__name__}: {e}"})
                    continue
                clicks += 1
                validate(n0, env, f"{label} {data}")
                for m in env.session.calls[n0:]:
                    sizes[type(m).__name__] += 1
                    txt = getattr(m, "text", "") or ""
                    if "Не удалось" in txt or "Traceback" in txt or "error" in txt.lower() and "terror" not in txt.lower():
                        issues.append({"where": f"{label} {data}", "what": "error text shown", "sample": txt[:150]})
                for c in env.callbacks():
                    if c not in seen:
                        queue.append(c)
            return clicks, sizes

        clicks, sizes = await crawl(7001, ["m:home", "m:schemes", "m:camp", "m:regions", "m:metrics", "m:more", "m:csv", "m:check"], "citizen")
        check("bot_crawl", f"citizen crawl: {clicks} screens", clicks > 10, sizes)
        await tb.add_user("e2ebot")
        await env.send("/login", uid=7002)
        await env.send(f"e2ebot {tb.PW}", uid=7002)
        check("bot_analyst", "analyst signs in with /login", handlers.auth(7002) is not None, env.last_text()[:100])
        clicks, sizes = await crawl(7002, ["m:home", "m:camp", "m:queue", "m:log", "m:regions", "m:metrics", "m:more", "q:hist:0"], "analyst", limit=700)
        check("bot_crawl", f"analyst crawl: {clicks} screens, documents {len(env.documents())}", clicks > 30, sizes)
        by = Counter(i["what"].split(" ")[0] + " " + i["what"].split(" ")[1] if len(i["what"].split(" ")) > 1 else i["what"] for i in issues)
        check("bot_crawl", f"Telegram limits and HTML valid on every screen ({len(issues)} issues)", not issues, json.dumps(issues[:12], ensure_ascii=False))
    (S / "e2e_bot.json").write_text(json.dumps({"results": results, "issues": issues}, ensure_ascii=False, indent=1))


asyncio.run(go())
