"""Dataset -> scheme classifier + risk model -> thresholds -> metrics. Writes artifacts/.

    python -m ml.train            # fetches legit channel posts once (cached in data/raw/legit_posts.jsonl)
    python -m ml.train --no-fetch

Honest split: whole templates / posts are held out (grouped split), so the test set has no near-duplicates
of training texts. Labels are automatic (see LABELING_NOTE); metrics.json says so and lists the limits.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import time
from collections import Counter, defaultdict

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_recall_fscore_support, roc_auc_score
from sklearn.model_selection import GroupKFold

from app.analysis import embed
from app.analysis import links as links_mod
from app.analysis.features import RISK_FEATURES, SCHEME_FLAGS, base_flags, risk_features
from app.analysis.scheme import rule_predict
from app.config import ARTIFACTS, DATA
from app.core.types import SCHEMES
from app.ingest import channels as ch_mod
from app.ingest import fraudlens
from app.pipeline import indicators as ind_mod
from app.pipeline import lang as lang_mod
from app.pipeline.translit import normalize
from ml.synth import generate

LEGIT_CACHE = DATA / "raw" / "legit_posts.jsonl"
LEGIT_CHANNELS = {"iivuz": 8, "click_uz": 4, "centralbankuzbekistan": 4}
LABELING_NOTE = ("Разметка автоматическая, ручной проверки не было. Синтетические сообщения (шаблоны, черновик ИИ) размечены "
                 "по шаблону. Цитаты мошеннических сообщений из постов FraudLens (российские каналы) помечены как мошенничество, "
                 "схема - по словарю и типу FraudLens. Легитимные примеры - посты официальных каналов (МВД, ЦБ, Click) "
                 "без признаков мошенничества. На синтетике метрики завышены: тексты шаблонные.")
SEED = 13


# ---------------- data
def fetch_legit() -> list[dict]:
    if LEGIT_CACHE.is_file():
        return [json.loads(x) for x in LEGIT_CACHE.read_text(encoding="utf-8").splitlines() if x.strip()]
    import httpx

    async def run():
        out = []
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": ch_mod.UA}, follow_redirects=True) as c:
            for name, pages in LEGIT_CHANNELS.items():
                before = None
                for _ in range(pages):
                    try:
                        posts = await ch_mod.fetch(c, name, before)
                    except httpx.HTTPError:
                        break
                    if not posts:
                        break
                    out += [{"channel": p["channel"], "post_id": p["post_id"], "text": p["text"]} for p in posts]
                    before = min(p["post_id"] for p in posts)
                    await asyncio.sleep(1.0)
        return out
    rows = asyncio.run(run())
    LEGIT_CACHE.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return rows


def real_rows(fetch: bool) -> list[dict]:
    rows = []
    # scam quotes inside FraudLens posts (RU)
    for r in fraudlens.rows():
        text = fraudlens.clean(r.get("text_clean", ""))
        for q in re.findall(r"[«“\"]([^«»“”\"]{40,600})[»”\"]", text):
            norm = normalize(q, "ru")
            flags = base_flags(norm, [], [], None, ind_mod.mentions_apk(q))
            if not any(v > 0 for k, v in flags.items() if k.startswith(("d_", "kw_"))):
                continue  # an expert quote or a headline, not a scam message
            rule, _, _ = rule_predict(flags)
            scheme = rule if rule not in ("not_fraud",) else (fraudlens.TYPE_HINT.get(r.get("fraud_type")) or "other")
            rows.append({"text": q.strip(), "scheme": scheme, "fraud": 1, "group": f"fl:{r['id']}", "source": "dataset"})
    # legit: official channel posts without fraud vocabulary
    if fetch or LEGIT_CACHE.is_file():
        for p in fetch_legit():
            t = (p.get("text") or "").strip()
            if len(t) < 40 or ch_mod.looks_relevant(t):
                continue
            rows.append({"text": t[:1500], "scheme": "not_fraud", "fraud": 0, "group": f"legit:{p['channel']}:{p['post_id']}", "source": "legit"})
    return rows


def featurize(rows: list[dict]) -> tuple[np.ndarray, list[dict], list[list]]:
    norms, flags_all, links_all = [], [], []
    for r in rows:
        text = r["text"]
        lg = lang_mod.detect(text)
        r["lang"] = r.get("lang") if r.get("source") == "synthetic" else lg
        norm = normalize(text, lg)
        inds = ind_mod.extract(text, "citizen")
        url_inds = [i for i in inds if i.type == "url"]
        url_hosts = {ind_mod.registrable(ind_mod._host_of(i.value)) for i in url_inds}
        targets = [i.value for i in url_inds] + [i.value for i in inds if i.type == "domain" and i.value not in url_hosts]
        links = [links_mod.analyze(v) for v in targets]
        flags_all.append(base_flags(norm, inds, links, None, ind_mod.mentions_apk(text)))
        links_all.append(links)
        norms.append(norm or text)
    E = np.zeros((0, embed.get().dim), np.float32)
    for i in range(0, len(norms), 256):
        E = np.vstack([E, embed.encode(norms[i:i + 256])])
    return E, flags_all, links_all


def scheme_matrix(E, flags):
    F = np.array([[f.get(n, 0.0) for n in SCHEME_FLAGS] for f in flags], np.float32)
    return np.hstack([E, F])


def confirmed_cos(E, y_fraud, groups, rng) -> np.ndarray:
    """Simulates «similar to an analyst-confirmed campaign»: 30% of fraud groups are 'confirmed'."""
    fraud_groups = sorted({g for g, y in zip(groups, y_fraud) if y == 1})
    conf = set(rng.sample(fraud_groups, max(1, int(len(fraud_groups) * 0.3))))
    idx = np.array([i for i, g in enumerate(groups) if g in conf])
    out = np.zeros(len(groups), np.float32)
    if not len(idx):
        return out
    S = E @ E[idx].T
    for i, g in enumerate(groups):
        mask = np.array([groups[j] != g for j in idx])  # never count its own template/post
        out[i] = float(S[i][mask].max()) if mask.any() else 0.0
    return np.clip(out, 0, 1)


def risk_matrix(flags, links, p_nf, cos):
    rows = [risk_features(f, l, float(p), float(c)) for f, l, p, c in zip(flags, links, p_nf, cos)]
    return np.array([[r[n] for n in RISK_FEATURES] for r in rows], np.float64)


def fit_scheme(X, y):
    m = LogisticRegression(C=2.0, max_iter=3000, class_weight="balanced")
    m.fit(X, y)
    return m


def fit_risk(X, y):
    m = LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced")
    m.fit(X, y)
    return m


def oof_not_fraud(X, y, groups, k=5) -> np.ndarray:
    out = np.zeros(len(y))
    for tr, te in GroupKFold(n_splits=k).split(X, y, groups):
        m = fit_scheme(X[tr], y[tr])
        cls = list(m.classes_)
        out[te] = m.predict_proba(X[te])[:, cls.index("not_fraud")] if "not_fraud" in cls else 0.0
    return out


def pick_thresholds(p: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    grid = np.round(np.arange(0.05, 0.96, 0.01), 2)
    t_c = 0.75
    for t in grid:
        sel = p >= t
        if sel.sum() >= 10 and y[sel].mean() >= 0.90:
            t_c = float(t)
            break
    t_a, best = None, (9.0, 0.05)
    for t in grid[::-1]:
        sel = p < t
        if t >= t_c or sel.sum() < 10:
            continue
        share = float(y[sel].mean())
        if share <= 0.10:
            t_a = float(t)
            break
        best = min(best, (share, float(t)))
    if t_a is None:  # no cut keeps A clean enough: take the cleanest one, the rest goes to B ("be careful")
        t_a = best[1]
    return t_a, max(t_c, t_a + 0.05)


def level_stats(p, y, t_a, t_c):
    lv = np.where(p >= t_c, "C", np.where(p < t_a, "A", "B"))
    out = {L: {"n": int((lv == L).sum()), "fraud": int(y[lv == L].sum())} for L in "ABC"}
    nc, na = out["C"]["n"], out["A"]["n"]
    return out, (out["C"]["fraud"] / nc if nc else None), (out["A"]["fraud"] / na if na else None)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args()
    rng = random.Random(SEED)
    t0 = time.time()
    rows = generate(n_per=40, seed=SEED) + real_rows(not a.no_fetch)
    print(f"rows: {len(rows)} {Counter(r['source'] for r in rows)}")
    E, flags, links = featurize(rows)
    print(f"features in {time.time() - t0:.0f}s, embed={embed.get().name}")
    y_s = np.array([r["scheme"] for r in rows])
    y_f = np.array([r["fraud"] for r in rows])
    groups = np.array([r["group"] for r in rows])
    langs = np.array([r["lang"] for r in rows])
    srcs = np.array([r["source"] for r in rows])
    Xs = scheme_matrix(E, flags)

    # grouped hold-out: 25% of groups never seen in training
    uniq = sorted(set(groups))
    rng.shuffle(uniq)
    test_g = set(uniq[: len(uniq) // 4])
    te = np.array([g in test_g for g in groups])
    tr = ~te

    p_nf = oof_not_fraud(Xs, y_s, groups)  # out-of-fold everywhere: no leakage into the risk model
    cos = confirmed_cos(E, y_f, list(groups), rng)
    Xr = risk_matrix(flags, links, p_nf, cos)

    # --- evaluation models (train split only)
    ms = fit_scheme(Xs[tr], y_s[tr])
    pred = ms.predict(Xs[te])
    mr = fit_risk(Xr[tr], y_f[tr])
    p_tr = np.zeros(tr.sum())
    for a_, b_ in GroupKFold(n_splits=5).split(Xr[tr], y_f[tr], groups[tr]):
        p_tr[b_] = fit_risk(Xr[tr][a_], y_f[tr][a_]).predict_proba(Xr[tr][b_])[:, 1]
    t_a, t_c = pick_thresholds(p_tr, y_f[tr])
    p_te = mr.predict_proba(Xr[te])[:, 1]

    fraud_te = y_s[te] != "not_fraud"
    labels = [c for c in SCHEMES if c in set(y_s[te])]
    pr, rc, f1, sup = precision_recall_fscore_support(y_s[te], pred, labels=labels, zero_division=0)
    per_class = {c: {"precision": round(float(a), 3), "recall": round(float(b), 3), "f1": round(float(c_), 3), "support": int(d)}
                 for c, a, b, c_, d in zip(labels, pr, rc, f1, sup)}
    by_lang_s = {}
    for lg in ("ru", "uz_lat", "uz_cyr", "mixed", "other"):
        m_ = langs[te] == lg
        if m_.sum() >= 10:
            by_lang_s[lg] = {"n": int(m_.sum()), "macro_f1": round(float(f1_score(y_s[te][m_], pred[m_], average="macro", zero_division=0)), 3),
                             "accuracy": round(float(accuracy_score(y_s[te][m_], pred[m_])), 3)}
    levels, prec_c, fraud_a = level_stats(p_te, y_f[te], t_a, t_c)
    by_lang_r = {}
    for lg in ("ru", "uz_lat", "uz_cyr", "mixed", "other"):
        m_ = langs[te] == lg
        if m_.sum() >= 10:
            _, pc, fa = level_stats(p_te[m_], y_f[te][m_], t_a, t_c)
            auc = roc_auc_score(y_f[te][m_], p_te[m_]) if len(set(y_f[te][m_])) == 2 else None
            by_lang_r[lg] = {"n": int(m_.sum()), "precision_C": pc, "fraud_in_A": fa, "auc": auc}
    by_src = {}
    for s in sorted(set(srcs[te])):
        m_ = srcs[te] == s
        _, pc, fa = level_stats(p_te[m_], y_f[te][m_], t_a, t_c)
        by_src[s] = {"n": int(m_.sum()), "precision_C": pc, "fraud_in_A": fa,
                     "scheme_acc": round(float(accuracy_score(y_s[te][m_], pred[m_])), 3)}

    # campaign threshold: purity of fraud pairs above the cosine threshold (test split)
    fi = np.where(te & (y_f == 1))[0]
    sims = E[fi] @ E[fi].T
    iu = np.triu_indices(len(fi), 1)
    same = (y_s[fi][:, None] == y_s[fi][None, :])[iu]
    s_vals = sims[iu]
    cos_t, pair_prec, n_pairs = 0.85, None, 0
    for t in (0.80, 0.82, 0.85, 0.88, 0.90, 0.92, 0.95):
        sel = s_vals >= t
        if sel.sum() >= 20 and same[sel].mean() >= 0.95:
            cos_t, pair_prec, n_pairs = t, float(same[sel].mean()), int(sel.sum())
            break
    if pair_prec is None:
        sel = s_vals >= cos_t
        pair_prec, n_pairs = (float(same[sel].mean()) if sel.any() else None), int(sel.sum())

    # --- final models on all data
    ms_all = fit_scheme(Xs, y_s)
    mr_all = fit_risk(Xr, y_f)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    np.savez(ARTIFACTS / "scheme.npz", W=ms_all.coef_.T.astype(np.float32), b=ms_all.intercept_.astype(np.float32),
             classes=np.array(ms_all.classes_), flag_names=np.array(SCHEME_FLAGS), dim=np.array(E.shape[1]))
    np.savez(ARTIFACTS / "risk.npz", feature_names=np.array(RISK_FEATURES), w=mr_all.coef_[0], b=np.array(mr_all.intercept_[0]))
    (ARTIFACTS / "thresholds.json").write_text(json.dumps({"t_a": t_a, "t_c": t_c, "cos_threshold": cos_t, "embed": embed.get().name}, indent=1))
    metrics = {
        "generated_at": int(time.time()), "embed": embed.get().name, "labeling_note": LABELING_NOTE,
        "data": {"total": len(rows), "train": int(tr.sum()), "test": int(te.sum()), "by_source": dict(Counter(srcs.tolist())),
                 "by_lang": dict(Counter(langs.tolist())), "by_scheme": dict(Counter(y_s.tolist()))},
        "scheme": {"accuracy": round(float(accuracy_score(y_s[te], pred)), 3),
                   "macro_f1": round(float(f1_score(y_s[te], pred, average="macro", zero_division=0)), 3),
                   "fraud_only_macro_f1": round(float(f1_score(y_s[te][fraud_te], pred[fraud_te], average="macro", zero_division=0)), 3),
                   "per_class": per_class, "by_lang": by_lang_s},
        "risk": {"n": int(te.sum()), "auc": round(float(roc_auc_score(y_f[te], p_te)), 3), "t_a": t_a, "t_c": t_c,
                 "precision_C": prec_c, "fraud_in_A": fraud_a, "levels": levels, "by_lang": by_lang_r, "by_source": by_src,
                 "weights": {n: round(float(w), 3) for n, w in zip(RISK_FEATURES, mr_all.coef_[0])}},
        "clusters": {"cos_threshold": cos_t, "pair_precision": pair_prec, "pairs": n_pairs,
                     "note": "Чистота = доля пар сообщений с косинусом выше порога, у которых совпадает схема (тест, только мошеннические)."},
        "notes": [
            "Реальных размеченных сообщений из Узбекистана нет: узбекские мошеннические примеры только синтетические.",
            "FraudLens - посты российских каналов; цитаты в них - примеры мошеннических сообщений, не жалобы граждан Узбекистана.",
            "Признак «похоже на подтверждённую схему» при обучении смоделирован: 30% групп считались подтверждёнными аналитиком.",
            "Метрики на синтетике завышены: шаблонные тексты легче реальных. Цифры на реальных данных - в разбивке по источникам.",
            "Тест - отложенные целиком шаблоны и посты (25% групп), поэтому почти-дубликатов обучения в тесте нет.",
        ],
    }
    (ARTIFACTS / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1, default=float))
    print(json.dumps({k: metrics[k] for k in ("scheme", "risk", "clusters")}, ensure_ascii=False, indent=1, default=float)[:4000])
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
