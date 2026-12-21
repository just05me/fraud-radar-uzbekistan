"""All SQL lives here. One aiosqlite connection, WAL; writes are serialized by a lock."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections import Counter
from pathlib import Path

import aiosqlite
import numpy as np
import orjson

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def now() -> int:
    return int(time.time())


def dumps(obj) -> str:
    return orjson.dumps(obj, option=orjson.OPT_SERIALIZE_NUMPY).decode()


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.db: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()
        self.batch = False

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()
        await self.ensure_scheme_catalog()

    async def close(self) -> None:
        if self.db:
            await self.db.commit()
            await self.db.close()
            self.db = None

    # ---- generic helpers
    async def q(self, sql: str, args=()) -> list[aiosqlite.Row]:
        async with self.db.execute(sql, args) as cur:
            return await cur.fetchall()

    async def q1(self, sql: str, args=()):
        async with self.db.execute(sql, args) as cur:
            return await cur.fetchone()

    async def val(self, sql: str, args=(), default=None):
        r = await self.q1(sql, args)
        return r[0] if r and r[0] is not None else default

    async def x(self, sql: str, args=()) -> int:
        async with self.lock:
            cur = await self.db.execute(sql, args)
            if not self.batch:
                await self.db.commit()
            return cur.lastrowid

    async def xmany(self, sql: str, rows) -> None:
        async with self.lock:
            await self.db.executemany(sql, rows)
            if not self.batch:
                await self.db.commit()

    async def commit(self) -> None:
        async with self.lock:
            await self.db.commit()

    async def log(self, actor: str, action: str, object_type: str = "", object_id: int | None = None,
                  payload: dict | None = None, org_id: int | None = None) -> None:
        await self.x("INSERT INTO action_log(actor,org_id,action,object_type,object_id,payload,ts) VALUES (?,?,?,?,?,?,?)",
                     (actor, org_id, action, object_type, object_id, dumps(payload or {}), now()))

    # ---- signals
    async def ext_exists(self, ext_ref: str) -> bool:
        return await self.q1("SELECT 1 FROM signal WHERE ext_ref=?", (ext_ref,)) is not None

    async def insert_signal(self, inp, res, counted: int) -> int:
        meta = {
            "features": res.features, "contributions": res.contributions, "links": res.links,
            "apk": res.apk, "hard": res.hard_rule, "similar": res.similar[:5], "status": res.status,
            "error": res.error,
        }
        emb = res.embedding.astype(np.float32).tobytes() if res.embedding is not None else None
        reasons = [{"code": r.code, "w": r.weight, "ru": r.text_ru, "uz": r.text_uz} for r in res.reasons]
        async with self.lock:
            cur = await self.db.execute(
                "INSERT INTO signal(source,channel,ts,raw_type,text_masked,text_norm,lang,scheme,scheme_conf,risk,level,"
                "reasons,meta,reporter_id,counted,processing_error,ext_ref,embedding) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (inp.source, inp.channel, inp.ts, res.raw_type if res.raw_type in ("text", "image", "audio", "apk", "url") else "text",
                 res.extracted_text, res.text_norm, res.lang, res.scheme, res.scheme_conf, res.risk, res.level,
                 dumps(reasons), dumps(meta), inp.reporter_id, counted, res.error, inp.ext_ref, emb))
            sid = cur.lastrowid
            in_feed_hosts = {l["host"] for l in res.links if l.get("in_feed")} | {l["registrable"] for l in res.links if l.get("in_feed")}
            for ind in res.scammer_indicators:
                feed = 1 if (ind.value in in_feed_hosts or any(ind.value == l["raw"] and l.get("in_feed") for l in res.links)) else 0
                c2 = await self.db.execute(
                    "INSERT INTO indicator(type,value,in_feed,first_seen,last_seen) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(type,value) DO UPDATE SET first_seen=min(first_seen,excluded.first_seen), "
                    "last_seen=max(last_seen,excluded.last_seen), in_feed=max(in_feed,excluded.in_feed) RETURNING id",
                    (ind.type, ind.value, feed, inp.ts, inp.ts))
                row = await c2.fetchone()
                await self.db.execute("INSERT OR IGNORE INTO signal_indicator(signal_id,indicator_id) VALUES (?,?)", (sid, row[0]))
            if not self.batch:
                await self.db.commit()
        return sid

    async def set_cluster(self, pairs: list[tuple[int, int, int | None]]) -> None:
        """pairs: (signal_id, cluster_id, campaign_id)."""
        if pairs:
            await self.xmany("UPDATE signal SET cluster_id=?, campaign_id=? WHERE id=?", [(c, k, s) for s, c, k in pairs])

    async def signals_for_memory(self):
        return await self.q("SELECT id,ts,level,counted,source,channel,reporter_id,lang,scheme,cluster_id,campaign_id,"
                            "embedding,meta FROM signal ORDER BY id")

    async def signal_indicators_all(self):
        return await self.q("SELECT si.signal_id, i.type, i.value FROM signal_indicator si JOIN indicator i ON i.id=si.indicator_id ORDER BY si.signal_id")

    async def reporter_signals_last_hour(self, reporter_id: str) -> int:
        return await self.val("SELECT COUNT(*) FROM signal WHERE reporter_id=? AND ts>=?", (reporter_id, now() - 3600), 0)

    async def get_signal(self, sid: int):
        return await self.q1("SELECT * FROM signal WHERE id=?", (sid,))

    # ---- campaigns
    async def create_campaign(self, row: dict) -> int:
        cols = ",".join(row)
        return await self.x(f"INSERT INTO campaign({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))

    async def update_campaign(self, cid: int, **fields) -> None:
        if fields:
            sets = ",".join(f"{k}=?" for k in fields)
            await self.x(f"UPDATE campaign SET {sets} WHERE id=?", (*fields.values(), cid))

    async def campaigns_all(self):
        return await self.q("SELECT * FROM campaign ORDER BY id")

    async def get_campaign(self, cid: int):
        return await self.q1("SELECT * FROM campaign WHERE id=?", (cid,))

    async def list_campaigns(self, scheme=None, status=None, verdict=None, source=None, sort="last",
                             q=None, limit=200, brands: list[str] | None = None):
        where, args = ["merged_into IS NULL"], []
        if scheme:
            where.append("scheme=?"); args.append(scheme)
        if status == "live":
            where.append("status IN ('new','active','resumed')")
        elif status:
            where.append("status=?"); args.append(status)
        if verdict:
            where.append("verdict=?"); args.append(verdict)
        if source:
            where.append("json_extract(sources, '$.' || ?) > 0"); args.append(source)
        if brands is not None:
            ph = ",".join("?" * len(brands)) or "''"
            where.append(f"EXISTS (SELECT 1 FROM signal s JOIN signal_indicator si ON si.signal_id=s.id JOIN indicator i ON i.id=si.indicator_id "
                         f"WHERE s.campaign_id=campaign.id AND i.type='brand' AND i.value IN ({ph}))")
            args.extend(brands)
        if q:
            where.append("(CAST(id AS TEXT)=? OR EXISTS (SELECT 1 FROM signal s JOIN signal_indicator si ON si.signal_id=s.id "
                         "JOIN indicator i ON i.id=si.indicator_id WHERE s.campaign_id=campaign.id AND i.value LIKE ?))")
            args.extend([q.strip("#"), f"%{q.lower()}%"])
        order = {"last": "last_signal_at DESC", "signals": "signal_count DESC", "growth": "growth_24h DESC, last_signal_at DESC",
                 "first": "first_signal_at DESC"}.get(sort, "last_signal_at DESC")
        return await self.q(f"SELECT * FROM campaign WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?", (*args, limit))

    async def campaign_indicators(self, cid: int):
        return await self.q(
            "SELECT i.id, i.type, i.value, i.in_feed, MIN(s.ts) first, MAX(s.ts) last, COUNT(DISTINCT s.id) n "
            "FROM signal s JOIN signal_indicator si ON si.signal_id=s.id JOIN indicator i ON i.id=si.indicator_id "
            "WHERE s.campaign_id=? GROUP BY i.id ORDER BY (i.type='brand'), n DESC, i.type", (cid,))

    async def campaign_signals(self, cid: int, limit: int = 60):
        return await self.q("SELECT id,source,channel,ts,raw_type,text_masked,lang,level,risk,scheme,reasons,meta,reporter_id "
                            "FROM signal WHERE campaign_id=? ORDER BY ts DESC LIMIT ?", (cid, limit))

    async def campaign_daily(self, cid: int):
        return await self.q("SELECT date(ts,'unixepoch') d, COUNT(*) n, SUM(level='C') c FROM signal WHERE campaign_id=? GROUP BY d ORDER BY d", (cid,))

    async def campaign_demography(self, cid: int) -> dict:
        rows = await self.q("SELECT DISTINCT r.id, r.age_group, r.gender, r.region FROM signal s JOIN reporter r ON r.id=s.reporter_id WHERE s.campaign_id=?", (cid,))
        return {"age": Counter(r["age_group"] for r in rows if r["age_group"]),
                "gender": Counter(r["gender"] for r in rows if r["gender"]),
                "region": Counter(r["region"] for r in rows if r["region"]),
                "reporters": len(rows)}

    async def campaign_contributions(self, cid: int) -> dict[str, float]:
        rows = await self.q("SELECT meta FROM signal WHERE campaign_id=? LIMIT 500", (cid,))
        acc: Counter = Counter()
        for r in rows:
            m = json.loads(r["meta"] or "{}")
            for k, v in (m.get("contributions") or {}).items():
                acc[k] += v
        n = max(1, len(rows))
        return {k: round(v / n, 3) for k, v in acc.most_common()}

    async def graph(self, cid: int, limit: int = 150):
        sigs = await self.q("SELECT id,source,level,lang,ts FROM signal WHERE campaign_id=? ORDER BY ts DESC LIMIT ?", (cid, limit))
        ids = [s["id"] for s in sigs]
        if not ids:
            return sigs, []
        ph = ",".join("?" * len(ids))
        edges = await self.q(f"SELECT si.signal_id, i.id iid, i.type, i.value FROM signal_indicator si JOIN indicator i ON i.id=si.indicator_id "
                             f"WHERE si.signal_id IN ({ph}) AND i.type!='brand'", ids)
        return sigs, edges

    async def merge_campaign_rows(self, drop: int, keep: int) -> None:
        await self.x("UPDATE campaign SET merged_into=? WHERE id=?", (keep, drop))
        await self.x("UPDATE signal SET campaign_id=? WHERE campaign_id=?", (keep, drop))

    async def add_split_block(self, sid: int, cid: int) -> None:
        await self.x("INSERT OR IGNORE INTO split_block(signal_id,campaign_id) VALUES (?,?)", (sid, cid))

    async def split_blocks(self):
        return await self.q("SELECT signal_id, campaign_id FROM split_block")

    # ---- channel posts
    async def post_exists(self, channel: str, post_id: int) -> bool:
        return await self.q1("SELECT 1 FROM channel_post WHERE channel=? AND post_id=?", (channel, post_id)) is not None

    async def insert_post(self, channel, post_id, ts, text, url, quote, signal_id) -> None:
        await self.x("INSERT OR IGNORE INTO channel_post(channel,post_id,ts,text,url,quote,signal_id) VALUES (?,?,?,?,?,?,?)",
                     (channel, post_id, ts, text, url, quote, signal_id))

    async def max_post_id(self, channel: str) -> int:
        return await self.val("SELECT MAX(post_id) FROM channel_post WHERE channel=?", (channel,), 0)

    async def min_post_id(self, channel: str) -> int:
        return await self.val("SELECT MIN(post_id) FROM channel_post WHERE channel=?", (channel,), 0)

    # ---- reporters / subscribers
    async def get_reporter(self, rid: str):
        return await self.q1("SELECT * FROM reporter WHERE id=?", (rid,))

    async def ensure_reporter(self, rid: str, lang: str | None = None):
        r = await self.get_reporter(rid)
        if r is None:
            await self.x("INSERT OR IGNORE INTO reporter(id,lang,created_at) VALUES (?,?,?)", (rid, lang, now()))
            r = await self.get_reporter(rid)
        return r

    async def set_reporter(self, rid: str, **fields) -> None:
        await self.ensure_reporter(rid)
        sets = ",".join(f"{k}=?" for k in fields)
        await self.x(f"UPDATE reporter SET {sets} WHERE id=?", (*fields.values(), rid))

    async def subscribe(self, rid: str, chat_id: int, lang: str) -> None:
        await self.set_reporter(rid, subscribed=1)
        await self.x("INSERT INTO subscriber(reporter_id,chat_id,lang,since) VALUES (?,?,?,?) ON CONFLICT(reporter_id) DO UPDATE SET chat_id=excluded.chat_id, lang=excluded.lang",
                     (rid, chat_id, lang, now()))

    async def unsubscribe(self, rid: str) -> None:
        await self.x("DELETE FROM subscriber WHERE reporter_id=?", (rid,))
        await self.x("UPDATE reporter SET subscribed=0 WHERE id=?", (rid,))

    async def unsubscribe_chat(self, chat_id: int) -> None:
        r = await self.q1("SELECT reporter_id FROM subscriber WHERE chat_id=?", (chat_id,))
        if r:
            await self.unsubscribe(r[0])

    async def subscribers(self):
        return await self.q("SELECT chat_id, lang FROM subscriber")

    # ---- warnings
    async def create_warning(self, cid: int, text_ru: str, text_uz: str, mode: str, state: str, actor: str, generator: str) -> int:
        return await self.x("INSERT INTO warning(campaign_id,text_ru,text_uz,mode,state,created_at,actor,generator) VALUES (?,?,?,?,?,?,?,?)",
                            (cid, text_ru, text_uz, mode, state, now(), actor, generator))

    async def get_warning(self, wid: int):
        return await self.q1("SELECT * FROM warning WHERE id=?", (wid,))

    async def last_warning(self, cid: int):
        return await self.q1("SELECT * FROM warning WHERE campaign_id=? ORDER BY id DESC LIMIT 1", (cid,))

    async def update_warning(self, wid: int, **fields) -> None:
        sets = ",".join(f"{k}=?" for k in fields)
        await self.x(f"UPDATE warning SET {sets} WHERE id=?", (*fields.values(), wid))

    async def warnings_list(self, states: tuple[str, ...]):
        ph = ",".join("?" * len(states))
        return await self.q(f"SELECT w.*, c.scheme, c.signal_count, c.reporter_count, c.share_c, c.malicious, c.status, c.verdict "
                            f"FROM warning w JOIN campaign c ON c.id=w.campaign_id WHERE w.state IN ({ph}) ORDER BY w.id DESC LIMIT 200", states)

    async def add_recipients(self, wid: int, rows: list[tuple[int, str]]) -> None:
        await self.xmany("INSERT OR IGNORE INTO warning_recipient(warning_id,chat_id,lang) VALUES (?,?,?)", [(wid, c, l) for c, l in rows])

    async def recipients(self, wid: int):
        return await self.q("SELECT chat_id, lang FROM warning_recipient WHERE warning_id=?", (wid,))

    # ---- panel users / orgs
    async def get_user(self, login: str):
        return await self.q1("SELECT u.*, o.kind org_kind, o.name org_name, o.brands org_brands FROM panel_user u "
                             "LEFT JOIN organization o ON o.id=u.org_id WHERE u.login=?", (login,))

    async def ensure_org(self, name: str, kind: str, brands: list[str] | None = None) -> int:
        r = await self.q1("SELECT id FROM organization WHERE name=?", (name,))
        if r:
            return r[0]
        return await self.x("INSERT INTO organization(name,kind,brands) VALUES (?,?,?)", (name, kind, dumps(brands or [])))

    async def upsert_user(self, login: str, pw_hash: str, org_id: int, role: str) -> None:
        await self.x("INSERT INTO panel_user(login,pw_hash,org_id,role) VALUES (?,?,?,?) ON CONFLICT(login) DO UPDATE SET "
                     "pw_hash=excluded.pw_hash, org_id=excluded.org_id, role=excluded.role", (login, pw_hash, org_id, role))

    async def queued_count(self, brands: list[str] | None = None) -> int:
        """Queued warnings; brands limit it to a bank's campaigns (None = everything)."""
        if brands is None:
            return await self.val("SELECT COUNT(*) FROM warning WHERE state='queued'", (), 0)
        if not brands:
            return 0
        ph = ",".join("?" * len(brands))
        return await self.val("SELECT COUNT(*) FROM warning w JOIN campaign c ON c.id=w.campaign_id WHERE w.state='queued' "
                              f"AND EXISTS (SELECT 1 FROM json_each(COALESCE(c.brands, '[]')) j WHERE j.value IN ({ph}))",
                              tuple(brands), 0)

    async def action_log_rows(self, org_id: int | None = None, limit: int = 200):
        """The whole log for the operator; an organisation with a scope sees only what its own people did."""
        if org_id is None:
            return await self.q("SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (limit,))
        return await self.q("SELECT * FROM action_log WHERE org_id=? OR actor IN (SELECT login FROM panel_user WHERE org_id=?) "
                            "ORDER BY id DESC LIMIT ?", (org_id, org_id, limit))

    # ---- stats
    async def counts(self) -> dict:
        r = await self.q1("SELECT COUNT(*) n, SUM(counted=1 AND level IN ('B','C')) elig, SUM(source='citizen') citizen, "
                          "SUM(source='channel') channel, SUM(source='dataset') dataset, SUM(source='synthetic') synthetic FROM signal")
        c = await self.q1("SELECT COUNT(*) n, SUM(status IN ('new','active','resumed')) live FROM campaign WHERE merged_into IS NULL")
        in_c = await self.val("SELECT COUNT(*) FROM signal WHERE campaign_id IS NOT NULL", (), 0)
        return {"signals": r["n"] or 0, "eligible": r["elig"] or 0, "citizen": r["citizen"] or 0, "channel": r["channel"] or 0,
                "dataset": r["dataset"] or 0, "synthetic": r["synthetic"] or 0, "campaigns": c["n"] or 0,
                "live_campaigns": c["live"] or 0, "in_campaigns": in_c}

    async def region_signals(self):
        return await self.q("SELECT r.region, COUNT(s.id) n, COUNT(DISTINCT r.id) reporters FROM signal s JOIN reporter r ON r.id=s.reporter_id "
                            "WHERE r.region IS NOT NULL GROUP BY r.region")

    async def aggregates(self):
        return await self.q(
            "SELECT s.scheme, r.region, strftime('%Y-%W', s.ts, 'unixepoch') week, r.age_group, r.gender, COUNT(DISTINCT r.id) n "
            "FROM signal s JOIN reporter r ON r.id=s.reporter_id WHERE s.source='citizen' GROUP BY 1,2,3,4,5")

    async def kv_get(self, k: str, default=None):
        return await self.val("SELECT v FROM kv WHERE k=?", (k,), default)

    async def kv_set(self, k: str, v: str) -> None:
        await self.x("INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    # ---- one-time bot login links (10 min, single use)
    async def create_login_link(self, login: str, ttl: int = 600) -> str:
        token = secrets.token_urlsafe(24)
        t = now()
        await self.x("INSERT INTO bot_login_link(token,login,created_at,expires_at) VALUES (?,?,?,?)",
                     (token, login, t, t + ttl))
        return token

    async def consume_login_link(self, token: str) -> str | None:
        if not token or len(token) > 200:
            return None
        t = now()
        async with self.lock:
            async with self.db.execute(
                "SELECT login FROM bot_login_link WHERE token=? AND used_at IS NULL AND expires_at>=?", (token, t)
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return None
            await self.db.execute("UPDATE bot_login_link SET used_at=? WHERE token=? AND used_at IS NULL", (t, token))
            await self.db.commit()
        return row["login"]

    # ---- scheme catalog (9 CB categories)
    async def ensure_scheme_catalog(self) -> None:
        from app.core.schemes_catalog import DEFAULT_SCHEMES
        cnt = await self.val("SELECT COUNT(*) FROM scheme_catalog", (), 0)
        if cnt:
            return
        t = now()
        async with self.lock:
            for item in DEFAULT_SCHEMES:
                await self.db.execute(
                    "INSERT OR IGNORE INTO scheme_catalog(id,code,title,summary,description,signs_json,advice_json,updated_at,published) "
                    "VALUES (?,?,?,?,?,?,?,?,1)",
                    (item["id"], item["code"], item["title"], item["summary"], item["description"],
                     dumps(item["signs"]), dumps(item["advice"]), t),
                )
            await self.db.commit()

    async def list_schemes(self, q: str | None = None, only_published: bool = True) -> list:
        rows = await self.q("SELECT * FROM scheme_catalog" + (" WHERE published=1" if only_published else "") + " ORDER BY id ASC")
        needle = " ".join((q or "").split()).casefold()
        if not needle:
            return rows
        # SQLite LOWER/LIKE fold ASCII only («Установка» never matched «установка»); the catalogue is nine rows
        return [r for r in rows if any(needle in (r[k] or "").casefold() for k in ("title", "summary", "description", "signs_json"))]

    async def scheme_report_counts(self) -> dict[str, int]:
        """Citizen reports per scheme code: counted checks rated B or C. Demo, dataset and channel posts are not reports."""
        rows = await self.q("SELECT scheme, COUNT(*) n FROM signal WHERE source='citizen' AND counted=1 "
                            "AND level IN ('B','C') GROUP BY scheme")
        return {r["scheme"]: r["n"] for r in rows}

    async def get_scheme(self, id_or_code: int | str):
        if isinstance(id_or_code, int) or str(id_or_code).isdigit():
            return await self.q1("SELECT * FROM scheme_catalog WHERE id=?", (int(id_or_code),))
        return await self.q1("SELECT * FROM scheme_catalog WHERE code=?", (str(id_or_code),))

    async def update_scheme(self, sid: int, title: str, summary: str, description: str,
                            signs: list[str], advice: list[str], published: int = 1) -> None:
        await self.x(
            "UPDATE scheme_catalog SET title=?, summary=?, description=?, signs_json=?, advice_json=?, updated_at=?, published=? WHERE id=?",
            (title.strip(), summary.strip(), description.strip(), dumps(signs), dumps(advice), now(), int(bool(published)), sid),
        )
