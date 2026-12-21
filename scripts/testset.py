"""Run a labelled test set through the platform pipeline and report quality.

CSV columns: id, class_id, class_name, content, source_type, synthetic. class_id is one of the 9 CB categories
(app/core/schemes_catalog.py). «Платежи в онлайн-играх» has no class in the model: by tz-mvp 4.3 it counts as
«прочее» (other); the report shows that row group separately.

    python scripts/testset.py eval   data/testsets/fraudradar_test_dataset_450.csv   # analysis only, nothing stored
    python scripts/testset.py ingest data/testsets/fraudradar_test_dataset_450.csv   # stored on the platform

ingest uses the same pipeline as a citizen check (analysis -> signal -> campaigns), but every row is marked
source='synthetic' (badge «синтетика»), channel='testset', ext_ref='testset:<id>': a re-run skips stored rows, and
synthetic signals never trigger an automatic warning. Warnings are not queued unless --warnings is given.
The web app keeps campaigns in memory: run ingest while it is stopped, or restart it afterwards.
Every stored row carries ext_ref='testset:<id>', so it can be found later; removing them also needs their
campaigns and signal_indicator links removed (there is no recompute command yet).

Results: <out>/results.csv (one row per message) and <out>/summary.json; the summary is printed too.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import DATA  # noqa: E402
from app.core.types import SCHEMES, SignalInput  # noqa: E402

# class_id of the CB catalogue -> scheme code the platform must answer
CB_CODE = {1: "malware_apk", 2: "bank_call", 3: "tg_takeover", 4: "trading", 5: "pyramid", 6: "prepayment",
           7: "online_credit", 8: "gaming", 9: "other"}
EXPECTED = {k: (v if v in SCHEMES else "other") for k, v in CB_CODE.items()}  # gaming -> other (tz-mvp 4.3)
FIELDS = ["id", "class_id", "class_name", "expected", "status", "level", "scheme", "scheme_conf", "risk", "lang",
          "shown_category", "correct_scheme", "detected", "reasons", "hard_rule", "similar", "campaign_hint",
          "signal_id", "campaign_id", "stored", "ms", "source_type"]


def read_rows(path: Path, limit: int | None) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if (r.get("content") or "").strip()]
    return rows[:limit] if limit else rows


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
            "support": tp + fn}


def summarize(out: list[dict], mode: str, wall_s: float, campaigns: dict | None) -> dict:
    n = len(out)
    levels = Counter(r["level"] for r in out)
    by_class: dict[int, list[dict]] = defaultdict(list)
    for r in out:
        by_class[r["class_id"]].append(r)
    # scheme quality: all rows (the model's answer) and the citizen's view (category is shown only for B/C)
    codes = sorted({r["expected"] for r in out} | {r["scheme"] for r in out}, key=lambda c: SCHEMES.index(c) if c in SCHEMES else 99)
    per_code = {}
    for c in sorted({r["expected"] for r in out}, key=SCHEMES.index):
        tp = sum(r["expected"] == c and r["scheme"] == c for r in out)
        fp = sum(r["expected"] != c and r["scheme"] == c for r in out)
        fn = sum(r["expected"] == c and r["scheme"] != c for r in out)
        per_code[c] = prf(tp, fp, fn)
    confusion = {cid: dict(Counter(r["scheme"] for r in rows)) for cid, rows in sorted(by_class.items())}
    ms = sorted(r["ms"] for r in out)
    s = {
        "mode": mode, "rows": n, "generated_at": int(time.time()), "wall_seconds": round(wall_s, 1),
        "levels": dict(levels),
        "detected_share": round(sum(r["detected"] for r in out) / n, 3) if n else 0,
        "missed_as_A": levels.get("A", 0), "insufficient_N": levels.get("N", 0),
        "scheme_accuracy_all": round(sum(r["correct_scheme"] for r in out) / n, 3) if n else 0,
        "scheme_accuracy_shown": round(sum(r["correct_scheme"] and r["detected"] for r in out) / n, 3) if n else 0,
        "macro_f1": round(sum(v["f1"] for v in per_code.values()) / len(per_code), 3) if per_code else 0,
        "per_scheme": per_code,
        "per_class": {cid: {"name": rows[0]["class_name"], "expected": rows[0]["expected"], "n": len(rows),
                            "levels": dict(Counter(r["level"] for r in rows)),
                            "detected": sum(r["detected"] for r in rows),
                            "correct_scheme": sum(r["correct_scheme"] for r in rows),
                            "top_predicted": Counter(r["scheme"] for r in rows).most_common(3)}
                      for cid, rows in sorted(by_class.items())},
        "confusion": confusion, "codes": codes,
        "reasons": dict(Counter(code for r in out for code in r["reasons"].split("|") if code).most_common()),
        "latency_ms": {"mean": round(sum(ms) / n, 1) if n else 0, "p50": ms[n // 2] if n else 0,
                       "p95": ms[min(n - 1, int(n * 0.95))] if n else 0, "max": ms[-1] if n else 0},
    }
    if campaigns is not None:
        s["campaigns"] = campaigns
    return s


async def stored_rows(repo) -> dict[str, tuple[int, int | None]]:
    """testset id -> (signal id, campaign id) as stored on the platform."""
    rows = await repo.q("SELECT ext_ref, id, campaign_id FROM signal WHERE ext_ref LIKE 'testset:%'")
    return {r["ext_ref"][len("testset:"):]: (r["id"], r["campaign_id"]) for r in rows}


def campaign_stats(out: list[dict], repo_rows: list) -> dict:
    by_c: dict[int, list[dict]] = defaultdict(list)
    for r in out:
        if r["campaign_id"]:
            by_c[r["campaign_id"]].append(r)
    eligible = sum(1 for r in out if r["detected"])
    in_c = sum(len(v) for v in by_c.values())
    purity_num = sum(Counter(r["class_id"] for r in v).most_common(1)[0][1] for v in by_c.values())
    cards = []
    for cid, v in sorted(by_c.items(), key=lambda kv: -len(kv[1])):
        top, top_n = Counter(r["class_id"] for r in v).most_common(1)[0]
        c = next((x for x in repo_rows if x["id"] == cid), None)
        cards.append({"campaign_id": cid, "testset_signals": len(v), "majority_class": top, "purity": round(top_n / len(v), 3),
                      "classes": dict(Counter(r["class_id"] for r in v)),
                      "scheme": c["scheme"] if c else None, "status": c["status"] if c else None,
                      "signal_count": c["signal_count"] if c else None, "sources": json.loads(c["sources"] or "{}") if c else None})
    # a class split over several campaigns is fine (several waves); a campaign that mixes classes is not
    return {"eligible_rows": eligible, "rows_in_campaigns": in_c, "campaigns": len(by_c),
            "n_to_k": f"{in_c} -> {len(by_c)}", "purity": round(purity_num / in_c, 3) if in_c else None,
            "cards": cards}


def print_summary(s: dict) -> None:
    print(f"\n== {s['mode']}: {s['rows']} rows in {s['wall_seconds']} s ==")
    print("levels:", s["levels"], f"| detected (B/C): {s['detected_share']:.1%}",
          f"| missed as A: {s['missed_as_A']} | N: {s['insufficient_N']}")
    print(f"scheme accuracy: all rows {s['scheme_accuracy_all']:.1%}, correct category shown to the citizen "
          f"{s['scheme_accuracy_shown']:.1%}, macro-F1 {s['macro_f1']}")
    print(f"{'class':<44} {'expected':<14} {'B/C':>5} {'ok':>5}  levels / top predicted")
    for cid, c in s["per_class"].items():
        print(f"{str(cid) + ' ' + c['name']:<44} {c['expected']:<14} {c['detected']:>3}/{c['n']:<2}"
              f"{c['correct_scheme']:>3}/{c['n']:<2} {c['levels']} {c['top_predicted']}")
    print("latency ms:", s["latency_ms"])
    if "campaigns" in s:
        c = s["campaigns"]
        print(f"campaigns: {c['n_to_k']} (rows in campaigns -> campaigns), purity {c['purity']}")
        for card in c["cards"][:15]:
            print("  ", card)


async def main() -> None:
    p = argparse.ArgumentParser(prog="testset")
    p.add_argument("mode", choices=["eval", "ingest"])
    p.add_argument("csv", type=Path)
    p.add_argument("--out", type=Path, help="report folder (default: <DATA_DIR>/testsets/<csv name>-<mode>)")
    p.add_argument("--limit", type=int)
    p.add_argument("--warnings", action="store_true", help="ingest: let new testset campaigns queue warnings")
    a = p.parse_args()
    rows = read_rows(a.csv, a.limit)
    out_dir = a.out or DATA / "testsets" / f"{a.csv.stem}-{a.mode}"
    out_dir.mkdir(parents=True, exist_ok=True)

    from app.state import state
    await state.init()
    state.warnings.enabled = bool(a.warnings)
    out: list[dict] = []
    t_all = time.time()
    try:
        for i, row in enumerate(rows, 1):
            cid = int(row["class_id"])
            inp = SignalInput(source="synthetic", channel="testset", ts=int(time.time()), raw_type="text",
                              text=row["content"], reporter_id=None, ui_lang="ru", ext_ref=f"testset:{row['id']}")
            t0 = time.perf_counter()
            if a.mode == "eval":
                res, sid, stored = await state.analyzer.analyze(inp), None, False
            else:
                sid, res = await state.ingest(inp)
                stored = sid is not None
            ms = round((time.perf_counter() - t0) * 1000, 1)
            if a.mode == "ingest" and not stored:  # already on the platform: report what was stored then
                r = await state.repo.q1("SELECT id, level, scheme, scheme_conf, risk, lang, reasons, meta FROM signal WHERE ext_ref=?",
                                        (inp.ext_ref,))
                meta = json.loads(r["meta"] or "{}")
                rec = {"status": meta.get("status") or "ok", "level": r["level"], "scheme": r["scheme"], "scheme_conf": r["scheme_conf"],
                       "risk": r["risk"], "lang": r["lang"], "reasons": "|".join(x["code"] for x in json.loads(r["reasons"] or "[]")),
                       "hard_rule": meta.get("hard") or "", "similar": len(meta.get("similar") or []), "campaign_hint": "",
                       "signal_id": r["id"]}
            else:
                rec = {"status": res.status, "level": res.level, "scheme": res.scheme, "scheme_conf": res.scheme_conf,
                       "risk": res.risk, "lang": res.lang, "reasons": "|".join(x.code for x in res.reasons),
                       "hard_rule": res.hard_rule or "", "similar": len(res.similar or []),
                       "campaign_hint": (res.campaign_hint or {}).get("campaign_id") or "", "signal_id": sid}
            detected = rec["level"] in ("B", "C")
            out.append({"id": row["id"], "class_id": cid, "class_name": row["class_name"], "expected": EXPECTED[cid],
                        "shown_category": rec["scheme"] if detected else "", "correct_scheme": rec["scheme"] == EXPECTED[cid],
                        "detected": detected, "campaign_id": None, "stored": stored, "ms": ms,
                        "source_type": row.get("source_type", ""), **rec})
            if i % 50 == 0:
                print(f"  {i}/{len(rows)}", flush=True)
        campaigns = None
        if a.mode == "ingest":
            await state.engine.tick_statuses()
            await state.repo.commit()
            where = await stored_rows(state.repo)
            for r in out:
                if r["id"] in where:
                    r["signal_id"], r["campaign_id"] = where[r["id"]]
            ids = sorted({r["campaign_id"] for r in out if r["campaign_id"]})
            crow = await state.repo.q(f"SELECT id, scheme, status, signal_count, sources FROM campaign WHERE id IN ({','.join('?' * len(ids))})",
                                      ids) if ids else []
            campaigns = campaign_stats(out, crow)
            campaigns["platform_counts"] = await state.repo.counts()
    finally:
        await state.close()
    s = summarize(out, a.mode, time.time() - t_all, campaigns)
    with (out_dir / "results.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    (out_dir / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    print_summary(s)
    print(f"\nreport: {out_dir}/results.csv, {out_dir}/summary.json")


if __name__ == "__main__":
    asyncio.run(main())
