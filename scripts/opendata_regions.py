"""Regional baseline from MVD open data set 1-008-0031 «Зарегистрированные преступления» (data.egov.uz).

python -I scripts/opendata_regions.py [path/to/downloaded.csv]   # without a path it downloads the CSV
Writes data/opendata/regions_baseline.csv (comment lines start with #).
"""
import collections
import csv
import io
import pathlib
import sys
import urllib.request

SET_ID = "6b1be27e24304bd66c6d3912"
URL = f"https://data.egov.uz/apiData/MainData/GetByFile?id={SET_ID}&fileType=4&tableType=2"
OUT = pathlib.Path(__file__).resolve().parent.parent / "data" / "opendata" / "regions_baseline.csv"
SOATO = {"1703": "andijan", "1706": "bukhara", "1708": "jizzakh", "1710": "kashkadarya", "1712": "navoi", "1714": "namangan",
         "1718": "samarkand", "1722": "surkhandarya", "1724": "syrdarya", "1726": "tashkent_city", "1727": "tashkent",
         "1730": "fergana", "1733": "khorezm", "1735": "karakalpakstan"}
ONLINE = "Internet (ijtimoiy tarmoqlar) orqali pul mablagʻlarini egallab olish"


def load(path: str | None) -> list[dict]:
    if path:
        text = pathlib.Path(path).read_text(encoding="utf-8-sig")
    else:
        with urllib.request.urlopen(URL, timeout=60) as r:  # noqa: S310 - fixed https URL
            text = r.read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def main() -> None:
    rows = load(sys.argv[1] if len(sys.argv) > 1 else None)
    dates = sorted(r["royxat_sana"] for r in rows if r.get("royxat_sana"))
    total, fraud, online = collections.Counter(), collections.Counter(), collections.Counter()
    for r in rows:
        reg = SOATO.get(r.get("viloyat_soato", ""))
        if not reg:
            continue
        total[reg] += 1
        if r.get("modda", "").split("/")[0] == "168":
            fraud[reg] += 1
            online[reg] += r.get("jinoyat_turi") == ONLINE
    n_fraud, n_online = sum(fraud.values()), sum(online.values())
    unplaced = len(rows) - sum(total.values())
    d0, d1 = (".".join(reversed(d.split("-"))) for d in (dates[0], dates[-1]))
    lines = [
        f"# Источник: МВД Республики Узбекистан, набор 1-008-0031 «Зарегистрированные преступления», data.egov.uz/rus/data/{SET_ID} (CSV; открытый - бесплатно, без регистрации).",
        f"# Это выборка из {len(rows)} записей (дата регистрации {d0}-{d1}), а не полная статистика; набор размечен для ИИ (train/val/test).",
        f"# Мошенничество (ст. 168) в выборке: {n_fraud} из {len(rows)} ({100 * n_fraud / len(rows):.0f}%), из них «через интернет (соцсети)» - {n_online}."
        + (f" Без кода региона: {unplaced} записи (не учтены)." if unplaced else ""),
        "# Регион определён по коду СОАТО (viloyat_soato). Пересчёт: python -I scripts/opendata_regions.py",
    ]
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["region", "Преступлений в выборке", "Мошенничество, ст. 168", "из них через интернет и соцсети", "Доля ст. 168, %"])
    for reg in sorted(total, key=lambda k: (-fraud[k], k)):
        w.writerow([reg, total[reg], fraud[reg], online[reg], f"{100 * fraud[reg] / total[reg]:.0f}"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n" + out.getvalue(), encoding="utf-8")
    print(f"{OUT}: {len(total)} regions, art.168 {n_fraud}, online {n_online}, period {d0}-{d1}")


if __name__ == "__main__":
    main()
