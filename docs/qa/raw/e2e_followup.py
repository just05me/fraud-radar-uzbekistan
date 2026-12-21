"""Follow-up checks on the local replica: test artefacts re-run, false positives on everyday texts, hard rule, race rate."""
import concurrent.futures as cf
import json
import re
import sqlite3
import sys
import time
import tomllib
from pathlib import Path

import httpx

BASE, DATA, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2]), Path(sys.argv[3])
assert BASE.startswith(("http://localhost", "http://127.0.0.1"))
res = []
n_ip = [0]


def check(area, name, ok, detail=""):
    res.append({"area": area, "name": name, "ok": bool(ok), "detail": str(detail)[:800]})
    print(("PASS " if ok else "FAIL ") + f"[{area}] {name}" + ("" if ok else f" :: {str(detail)[:400]}"), flush=True)


def ip():
    n_ip[0] += 1
    return {"X-Forwarded-For": f"10.88.{n_ip[0] // 250}.{n_ip[0] % 250 + 1}"}


def db():
    c = sqlite3.connect(f"file:{DATA / 'fraudradar.db'}?mode=ro", uri=True, timeout=10)
    c.row_factory = sqlite3.Row
    return c


fresh = httpx.Client(base_url=BASE, timeout=60)
r = fresh.post("/api/profile", data={"age_group": "25_34"})
check("api_check", "/api/profile without a cookie -> 400", r.status_code == 400, r.status_code)

# false positives on everyday texts (hand-written, not from any dataset)
benign = [
    "Привет! Завтра в 18:00 встречаемся у метро Чиланзар, не опаздывай",
    "Ваш заказ №48213 доставлен в пункт выдачи на Мустакиллик, 5. Спасибо за покупку!",
    "Mama, bugun kechqurun uyga kech qaytaman, ovqatni muzlatgichga qo'yib qo'ying",
    "Кечаси соат 10 да кино бор, келасанми? Чипталарни мен оламан",
    "Коллеги, напоминаю: планёрка в понедельник в 9:30, презентацию пришлю вечером",
    "Сынок, купи по дороге хлеб и молоко, деньги верну дома",
    "Assalomu alaykum! Ertaga darsga kitobni olib kelishni unutmang",
    "Сегодня в 19:00 родительское собрание в 5Б классе, явка обязательна",
    "С днём рождения, дорогая! Здоровья, счастья и всего самого лучшего",
    "Tug'ilgan kuning bilan, do'stim! Baxtli bo'l",
    "Ваш код для входа в приложение: 4821. Никому его не сообщайте",
    "Списание 45 000 сум, Korzinka, карта *1234. Баланс 1 250 000 сум",
    "Zakazingiz yo'lda, kuryer 30 daqiqada yetib boradi",
    "Скидка 20% на всю обувь в эти выходные в нашем магазине на Чорсу",
    "Напоминаем о записи к врачу на четверг в 10:00, кабинет 214",
    "Привет, скинь фотки с выходных, пожалуйста",
    "Brat, ertaga futbolga chiqamizmi? Soat 7 da maydonda",
    "Счёт за электричество за ноябрь: 86 400 сум, оплатить до 25 декабря",
    "Поезд Ташкент - Самарканд отправляется с 3 пути, вагон 5, место 12",
    "Dars jadvali o'zgardi: dushanba kuni matematika 2-soatda",
    "Документы готовы, можете забрать в ЦГУ с 9 до 18",
    "Отличная погода сегодня, пойдём гулять в парк вечером?",
    "Iltimos, ertaga hujjatlarni ofisga olib keling",
    "Мы переехали, новый адрес офиса: ул. Амира Темура, 15",
    "Подписка на интернет продлена на месяц, спасибо что вы с нами",
    "Ойижон, соғлиғингиз яхшими? Якшанба куни борамиз",
    "Встреча выпускников 2010 года состоится 28 декабря в кафе",
    "Kecha bergan kitobingni o'qib chiqdim, rahmat!",
    "Ваша посылка прибыла на почту, отделение 100011, срок хранения 30 дней",
    "Готовлю плов, приходи к восьми",
]
fp = []
levels = {}
for t in benign:
    r = fresh.post("/api/check", data={"text": t, "lang": "ru"}, headers=ip()).json()
    levels[r["level"]] = levels.get(r["level"], 0) + 1
    if r["level"] in ("B", "C"):
        fp.append({"text": t[:60], "level": r["level"], "scheme": r.get("scheme"), "signs": r.get("detected_signs")})
check("quality", f"everyday messages: {len(fp)}/{len(benign)} flagged B/C (levels {levels})", len(fp) <= len(benign) * 0.1, json.dumps(fp, ensure_ascii=False))

# hard rule: indicator of a confirmed campaign must give C (spec 7.5)
an = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)
users = tomllib.loads((DATA / ".panel_users.toml").read_text())
an.post("/panel/login", data={"login": "e2e_admin", "password": users["e2e_admin"]["password"]})
csrf = re.search(r'<meta name="csrf" content="([^"]+)"', an.get("/panel").text).group(1)
with db() as d:
    row = d.execute("SELECT s.campaign_id cid, i.value FROM indicator i JOIN signal_indicator si ON si.indicator_id=i.id JOIN signal s ON s.id=si.signal_id "
                    "JOIN campaign c ON c.id=s.campaign_id WHERE i.type='phone' AND c.merged_into IS NULL LIMIT 1").fetchone()
if row:
    an.post(f"/panel/c/{row['cid']}/verdict", data={"verdict": "real", "csrf": csrf})
    for text in (f"Позвоните по номеру {row['value']}", f"Мне звонили с номера {row['value']}, сказали что из банка"):
        r = fresh.post("/api/check", data={"text": text, "lang": "ru"}, headers=ip()).json()
        check("logic", f"confirmed campaign phone -> C: {text[:45]!r}", r["level"] == "C" and any("подтвержд" in s.lower() for s in r.get("detected_signs", [])),
              {k: r.get(k) for k in ("level", "detected_signs")})
    an.post(f"/panel/c/{row['cid']}/verdict", data={"verdict": "unchecked", "csrf": csrf})

# race rate under bursts of 50 concurrent checks
def one(i, burst):
    with httpx.Client(base_url=BASE, timeout=120) as c:
        r = c.post("/api/check", data={"text": f"Ваша карта заблокирована, назовите код из СМС {burst}-{i}", "lang": "ru"},
                   headers={"X-Forwarded-For": f"10.{150 + burst}.1.{i + 1}"})
        return r.status_code


codes = []
for burst in range(3):
    with cf.ThreadPoolExecutor(50) as ex:
        codes += list(ex.map(lambda i: one(i, burst), range(50)))
    time.sleep(1.5)
bad = [c for c in codes if c != 200]
check("load", f"3 bursts x 50 concurrent checks: {len(bad)} errors {sorted(set(bad))}", not bad, len(bad))
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
