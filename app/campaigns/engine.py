"""Campaigns: union-find with explicit membership, cards (>=5 in 72h), statuses, merge/split, verdicts."""
from __future__ import annotations

import json
import logging
import math
import time
from collections import Counter
from dataclasses import dataclass

import numpy as np

from app.config import ARTIFACTS, settings
from app.core.types import SCHEMES

log = logging.getLogger("campaigns")


def scheme_index(code: str) -> int:
    return SCHEMES.index(code) if code in SCHEMES else SCHEMES.index("other")


@dataclass(slots=True)
class Sig:
    id: int
    ts: int
    level: str
    counted: int
    source: str
    channel: str
    reporter: str
    lang: str
    scheme: str
    eligible: bool
    malicious: bool


STRICT_SOURCES = ("dataset", "channel")


def union_keys(source: str, keys: list[tuple[str, str]], links: list | None) -> list[tuple[str, str]]:
    """Channel and dataset posts quote official sites and promote their own handles: for them only clearly
    malicious indicators (lookalike / feed / punycode domain, APK hash) may join signals into one campaign."""
    if source not in STRICT_SOURCES:
        return keys
    bad = {x for l in links or [] if l.get("lookalike") or l.get("in_feed") or l.get("punycode") or l.get("apk")
           for x in (l.get("registrable"), l.get("host")) if x}
    return [k for k in keys if k[0] == "apk_hash" or (k[0] == "domain" and k[1] in bad)
            or (k[0] == "url" and any(b in k[1] for b in bad))]


def _malicious(links: list, apk, features: dict) -> bool:
    return any(l.get("lookalike") or l.get("in_feed") or l.get("apk") for l in links or []) or bool(apk) or (features or {}).get("apk", 0) > 0


class Engine:
    def __init__(self, repo, store) -> None:
        self.repo, self.store = repo, store
        c = lambda k, d: settings.c("campaign", k, d)  # noqa: E731
        self.min_signals = int(c("min_signals", 5))
        self.window = int(c("window_hours", 72)) * 3600
        self.quiet = int(c("quiet_days", 7)) * 86400
        self.new_s = int(c("new_hours", 24)) * 3600
        self.resumed_s = int(c("resumed_hours", 24)) * 3600
        self.tau = float(c("cos_threshold", 0.85))
        self.lookback = int(c("lookback_days", 30)) * 86400
        th = ARTIFACTS / "thresholds.json"
        if th.is_file():
            self.tau = float(json.loads(th.read_text()).get("cos_threshold", self.tau))
        self.sig: dict[int, Sig] = {}
        self.cluster_of: dict[int, int] = {}
        self.members: dict[int, set[int]] = {}
        self.ind_index: dict[tuple[str, str], int] = {}
        self.sig_inds: dict[int, list[tuple[str, str]]] = {}
        self.sig_brands: dict[int, list[str]] = {}
        self.root_campaign: dict[int, int] = {}
        self.cstats: dict[int, dict] = {}
        self.split_block: set[tuple[int, int]] = set()
        self.confirmed_keys: set[tuple[str, str]] = set()
        self.persisted: dict[int, tuple[int, int | None]] = {}
        self.pending_merges: list[tuple[int, int]] = []
        self.on_update = None  # async callback(campaign_id)

    def citizen_reporters(self, root: int | None) -> int:
        """Distinct real people in a cluster: synthetic demo, dataset and channel posts are not people."""
        members = list(self.members.get(root, ()))  # copied in one step: the event loop may grow the set meanwhile
        return len({self.sig[m].reporter for m in members if m in self.sig and self.sig[m].source == "citizen"})

    @staticmethod
    def rkey(source: str, channel: str | None, reporter_id: str | None, sid: int) -> str:
        if reporter_id:
            return reporter_id
        return f"{source}:{channel}:{sid}"  # every channel post is a separate source

    # ---------- loading
    async def load(self) -> None:
        links_of: dict[int, list] = {}
        for r in await self.repo.signals_for_memory():
            meta = json.loads(r["meta"] or "{}")
            links_of[r["id"]] = meta.get("links") or []
            eligible = bool(r["counted"]) and r["level"] in ("B", "C") and r["source"] != "legit"
            s = Sig(r["id"], r["ts"], r["level"] or "N", r["counted"], r["source"], r["channel"] or "",
                    self.rkey(r["source"], r["channel"], r["reporter_id"], r["id"]), r["lang"] or "other",
                    r["scheme"] or "other", eligible, _malicious(meta.get("links"), meta.get("apk"), meta.get("features")))
            self.sig[s.id] = s
            root = r["cluster_id"] or s.id
            self.cluster_of[s.id] = root
            self.persisted[s.id] = (r["cluster_id"], r["campaign_id"])
            if r["embedding"]:
                self.store.add(s.id, np.frombuffer(r["embedding"], np.float32), scheme_index(s.scheme), s.ts, eligible)
        for sid, root in self.cluster_of.items():
            self.members.setdefault(root, set()).add(sid)
        for sid, typ, val in await self.repo.signal_indicators_all():
            if typ == "brand":
                self.sig_brands.setdefault(sid, []).append(val)
                continue
            key = (typ, val)
            self.sig_inds.setdefault(sid, []).append(key)
            if sid in self.sig and self.sig[sid].eligible and key not in self.ind_index \
                    and union_keys(self.sig[sid].source, [key], links_of.get(sid)):
                self.ind_index[key] = sid
        for r in await self.repo.campaigns_all():
            if r["merged_into"]:
                continue
            self.cstats[r["id"]] = dict(r)
            self.root_campaign[r["root"]] = r["id"]
        for r in await self.repo.split_blocks():
            self.split_block.add((r[0], r[1]))
        self._rebuild_confirmed()
        log.info("engine loaded: %d signals, %d clusters, %d campaigns", len(self.sig), len(self.members), len(self.cstats))

    # ---------- core
    def _blocked(self, sid: int, root: int) -> bool:
        cid = self.root_campaign.get(root)
        return cid is not None and (sid, cid) in self.split_block

    def _union(self, a: int, b: int) -> int:
        a, b = self.cluster_of[a], self.cluster_of[b]
        if a == b:
            return a
        if len(self.members[a]) < len(self.members[b]):
            a, b = b, a
        moved = self.members.pop(b)
        for m in moved:
            self.cluster_of[m] = a
        self.members[a] |= moved
        ca, cb = self.root_campaign.pop(a, None), self.root_campaign.pop(b, None)
        if ca and cb:
            keep, drop = min(ca, cb), max(ca, cb)
            self.pending_merges.append((drop, keep))
            self.root_campaign[a] = keep
        elif ca or cb:
            self.root_campaign[a] = ca or cb
        return a

    async def add(self, sid: int, res, source: str, channel: str | None, reporter_id: str | None, counted: int, ts: int) -> int | None:
        eligible = bool(counted) and res.status == "ok" and res.level in ("B", "C") and source != "legit"
        s = Sig(sid, ts, res.level, counted, source, channel or "", self.rkey(source, channel, reporter_id, sid),
                res.lang, res.scheme, eligible, _malicious(res.links, res.apk, res.features))
        self.sig[sid] = s
        self.cluster_of[sid] = sid
        self.members[sid] = {sid}
        if res.embedding is not None:
            self.store.add(sid, res.embedding, scheme_index(res.scheme), ts, eligible)
        keys = [(i.type, i.value) for i in res.scammer_indicators if i.type != "brand"]
        self.sig_inds[sid] = keys
        self.sig_brands[sid] = [i.value for i in res.indicators if i.type == "brand"]
        if not eligible:
            await self._persist(sid)
            return None
        roots: set[int] = set()
        for k in union_keys(source, keys, res.links):
            rep = self.ind_index.get(k)
            if rep is None:
                self.ind_index[k] = sid
            elif rep != sid and rep in self.cluster_of:
                roots.add(self.cluster_of[rep])
        if not roots and res.embedding is not None:
            j, cos = self.store.top1_same_scheme(res.embedding, scheme_index(res.scheme), ts, self.lookback, exclude=sid)
            if j is not None and cos >= self.tau:
                roots.add(self.cluster_of[j])
        root = sid
        for r in roots:
            if not self._blocked(sid, r):
                root = self._union(root, r)
        await self._apply_merges()
        cid = await self._refresh(root, trigger=sid)
        await self._persist(root)
        return cid

    def _window(self, mem: list[Sig]) -> tuple[bool, int, int]:
        ts = sorted(m.ts for m in mem)
        k = self.min_signals
        for i in range(len(ts) - k + 1):
            if ts[i + k - 1] - ts[i] <= self.window:
                return True, i + k, ts[i + k - 1]
        return False, 0, 0

    def _status(self, created_at: int, last: int, resumed_at: int | None, now: float) -> str:
        if now - last >= self.quiet:
            return "quiet"
        if resumed_at and now - resumed_at < self.resumed_s:
            return "resumed"
        if now - created_at < self.new_s:
            return "new"
        return "active"

    async def _refresh(self, root: int, trigger: int | None = None) -> int | None:
        mem = [self.sig[m] for m in self.members.get(root, ()) if self.sig[m].eligible]
        if not mem:
            return None
        cid = self.root_campaign.get(root)
        if cid is None:
            ok, at_idx, at_ts = self._window(mem)
            if not ok:
                return None
            first = min(m.ts for m in mem)
            row = {"root": root, "scheme": "other", "status": "new", "verdict": "unchecked", "created_at": at_ts,
                   "first_signal_at": first, "last_signal_at": at_ts, "created_at_signal": at_idx,
                   "created_after_hours": round((at_ts - first) / 3600, 2), "updated_at": int(time.time())}
            cid = await self.repo.create_campaign(row)
            self.root_campaign[root] = cid
            self.cstats[cid] = {**row, "id": cid, "merged_into": None, "resumed_at": None}
            await self.repo.log("system", "campaign_created", "campaign", cid, {"signals": len(mem)})
        stats = self._stats(root, cid, trigger, mem)
        self.cstats[cid].update(stats)
        await self.repo.update_campaign(cid, **stats)
        await self._persist(root)  # members must carry campaign_id before a warning quotes them
        if self.on_update:
            try:
                await self.on_update(cid)
            except Exception:  # noqa: BLE001
                log.exception("warning evaluation failed for campaign %s", cid)
        return cid

    def _stats(self, root: int, cid: int, trigger: int | None, mem: list[Sig]) -> dict:
        now = time.time()
        prev = self.cstats[cid]
        first, last = min(m.ts for m in mem), max(m.ts for m in mem)
        resumed_at = prev.get("resumed_at")
        if trigger is not None and prev.get("last_signal_at") and self.sig[trigger].ts - prev["last_signal_at"] >= self.quiet:
            resumed_at = self.sig[trigger].ts
        schemes = Counter(m.scheme for m in mem if m.scheme != "not_fraud")
        brands = Counter(b for m in mem for b in self.sig_brands.get(m.id, ()))
        return {
            "root": root,
            "scheme": schemes.most_common(1)[0][0] if schemes else "other",
            "signal_count": len(mem),
            "reporter_count": len({m.reporter for m in mem}),
            "share_c": round(sum(m.level == "C" for m in mem) / len(mem), 3),
            "growth_24h": sum(1 for m in mem if m.ts >= now - 86400),
            "langs": json.dumps(dict(Counter(m.lang for m in mem))),
            "sources": json.dumps(dict(Counter(m.source for m in mem))),
            "brands": json.dumps([b for b, _ in brands.most_common(5)]),
            "malicious": int(any(m.malicious for m in mem)),
            "first_signal_at": first,
            "last_signal_at": last,
            "resumed_at": resumed_at,
            "status": self._status(prev["created_at"], last, resumed_at, now),
            "updated_at": int(now),
        }

    async def _persist(self, root: int) -> None:
        cid = self.root_campaign.get(root)
        pairs = []
        for m in self.members.get(root, ()):
            want = (root, cid)
            if self.persisted.get(m) != want:
                self.persisted[m] = want
                pairs.append((m, root, cid))
        await self.repo.set_cluster(pairs)

    async def _apply_merges(self) -> None:
        while self.pending_merges:
            drop, keep = self.pending_merges.pop()
            await self.repo.merge_campaign_rows(drop, keep)
            self.cstats.pop(drop, None)
            for k, v in self.persisted.items():
                if v[1] == drop:
                    self.persisted[k] = (v[0], keep)
            await self.repo.log("system", "campaign_merged", "campaign", keep, {"merged": drop})

    # ---------- analyst actions
    async def merge(self, a: int, b: int, actor: str) -> int | None:
        ca, cb = self.cstats.get(a), self.cstats.get(b)
        if not ca or not cb or a == b:
            return None
        root = self._union(ca["root"], cb["root"])
        await self._apply_merges()
        cid = await self._refresh(root)
        await self._persist(root)
        await self.repo.log(actor, "merge", "campaign", cid, {"a": a, "b": b})
        return cid

    async def split(self, sid: int, actor: str) -> bool:
        if sid not in self.cluster_of:
            return False
        root = self.cluster_of[sid]
        cid = self.root_campaign.get(root)
        if len(self.members.get(root, ())) <= 1:
            return False
        self.members[root].discard(sid)
        new_root = root
        if sid == root:
            new_root = min(self.members[root])
            self.members[new_root] = self.members.pop(root)
            for m in self.members[new_root]:
                self.cluster_of[m] = new_root
            if cid:
                self.root_campaign[new_root] = self.root_campaign.pop(root)
        self.cluster_of[sid] = sid
        self.members[sid] = {sid}
        if cid:
            self.split_block.add((sid, cid))
            await self.repo.add_split_block(sid, cid)
        for k in self.sig_inds.get(sid, []):
            if self.ind_index.get(k) == sid:
                alt = next((m for m in self.members[new_root] if k in self.sig_inds.get(m, ())), None)
                if alt is not None:
                    self.ind_index[k] = alt
        await self._persist(sid)
        if cid:
            await self._refresh(new_root)
        await self._persist(new_root)
        await self.repo.log(actor, "split", "signal", sid, {"campaign": cid})
        return True

    async def set_verdict(self, cid: int, verdict: str, actor: str) -> None:
        if cid not in self.cstats or verdict not in ("real", "false", "unchecked"):
            return
        self.cstats[cid]["verdict"] = verdict
        await self.repo.update_campaign(cid, verdict=verdict)
        self._rebuild_confirmed()
        await self.repo.log(actor, "verdict", "campaign", cid, {"verdict": verdict})

    def _rebuild_confirmed(self) -> None:
        keys: set[tuple[str, str]] = set()
        self.store.confirmed[: self.store.n] = False
        for cid, c in self.cstats.items():
            if c.get("verdict") == "real" and c.get("root") in self.members:
                mem = self.members[c["root"]]
                self.store.set_confirmed(mem, True)
                for m in mem:
                    keys.update(self.sig_inds.get(m, ()))
        self.confirmed_keys = keys

    def is_confirmed(self, typ: str, value: str) -> bool:
        return (typ, value) in self.confirmed_keys

    # ---------- queries
    def campaign_of(self, sid: int) -> int | None:
        root = self.cluster_of.get(sid)
        return self.root_campaign.get(root) if root is not None else None

    def _hint(self, cid: int | None) -> dict | None:
        c = self.cstats.get(cid) if cid is not None else None  # the analyzer calls this from a worker thread
        if not c:
            return None
        days = max(1, math.ceil(((c.get("last_signal_at") or 0) - (c.get("first_signal_at") or 0)) / 86400))
        # «уже сообщили N чел.» counts people: demo, dataset and channel posts are not people
        return {"campaign_id": cid, "reporters": self.citizen_reporters(c.get("root")), "days": days, "scheme": c.get("scheme")}

    def hint(self, scam_inds: list, similar: list[dict]) -> dict | None:
        for i in scam_inds:
            rep = self.ind_index.get((i.type, i.value))
            if rep is not None:
                h = self._hint(self.campaign_of(rep))
                if h:
                    return h
        for s in similar:
            if s["cos"] >= self.tau:
                h = self._hint(self.campaign_of(s["signal_id"]))
                if h:
                    return h
        return None

    async def tick_statuses(self, now: float | None = None) -> int:
        now = now or time.time()
        changed = 0
        for cid, c in list(self.cstats.items()):
            st = self._status(c["created_at"], c["last_signal_at"], c.get("resumed_at"), now)
            growth = 0
            if st != "quiet":
                growth = sum(1 for m in self.members.get(c["root"], ()) if self.sig[m].eligible and self.sig[m].ts >= now - 86400)
            if st != c.get("status") or growth != c.get("growth_24h"):
                c["status"], c["growth_24h"] = st, growth
                await self.repo.update_campaign(cid, status=st, growth_24h=growth)
                changed += 1
        return changed
