"""One-off: load the 450-row test set as regular citizen checks (owner's decision, 20.12.2026).

Same pipeline as a citizen check. Rows stay identifiable inside the database: channel='testset',
ext_ref='testset:<id>'. No reporter is attached, so they never reach /opendata/aggregates.csv (it joins reporter).
Warnings are off while loading. Re-running skips rows already stored (ext_ref is unique).

python load_testset.py <csv> [--limit N]
"""
import argparse
import asyncio
import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

for p in ("/app", str(Path(__file__).resolve().parents[1]), "/home/rizo/projects/open_data"):
    if Path(p, "app", "state.py").is_file():
        sys.path.insert(0, p)
        break

from app.core.types import SignalInput  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", type=Path)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    with a.csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if (r.get("content") or "").strip()]
    rows = rows[: a.limit] if a.limit else rows

    from app.state import state
    await state.init()
    state.warnings.enabled = False
    before = await state.repo.counts()
    agg_before = len([r for r in await state.repo.aggregates() if r["n"] >= 10])
    t0 = time.time()
    stored, skipped, levels = 0, 0, Counter()
    try:
        for i, r in enumerate(rows, 1):
            inp = SignalInput(source="citizen", channel="testset", ts=int(time.time()), raw_type="text", text=r["content"],
                              reporter_id=None, ui_lang="ru", ext_ref=f"testset:{r['id']}")
            sid, res = await state.ingest(inp)
            if sid:
                stored += 1
                levels[res.level] += 1
            else:
                skipped += 1
            if i % 50 == 0:
                print(f"  {i}/{len(rows)}", flush=True)
        await state.engine.tick_statuses()
        await state.repo.commit()
        after = await state.repo.counts()
        agg_after = len([r for r in await state.repo.aggregates() if r["n"] >= 10])
        ts_rows = await state.repo.q("SELECT campaign_id, COUNT(*) n FROM signal WHERE ext_ref LIKE 'testset:%' GROUP BY campaign_id")
        camps = {r["campaign_id"]: r["n"] for r in ts_rows if r["campaign_id"]}
        errors = await state.repo.val("SELECT COUNT(*) FROM signal WHERE ext_ref LIKE 'testset:%' AND processing_error IS NOT NULL", (), 0)
        warnings = await state.repo.val("SELECT COUNT(*) FROM warning", (), 0)
        print(json.dumps({
            "stored": stored, "skipped_already_there": skipped, "levels": dict(levels), "seconds": round(time.time() - t0, 1),
            "testset_in_campaigns": sum(camps.values()), "testset_campaigns": len(camps), "processing_errors": errors,
            "opendata_cells_before_after": [agg_before, agg_after], "warnings_total": warnings,
            "counts_before": before, "counts_after": after,
        }, ensure_ascii=False, indent=1))
    finally:
        await state.close()


asyncio.run(main())
