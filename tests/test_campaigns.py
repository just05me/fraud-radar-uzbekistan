"""Campaign engine and warning rules (tz-dev 16.2)."""
import time

from app.analysis.service import Analyzer
from app.analysis.similar import VectorStore
from app.campaigns.engine import Engine
from app.core.types import SignalInput
from app.db.repo import Repo
from app.warnings.service import Warnings


async def _setup(db_path):
    repo = Repo(db_path)
    await repo.connect()
    store = VectorStore(384)
    engine = Engine(repo, store)
    await engine.load()
    analyzer = Analyzer(store, engine)
    warnings = Warnings(repo, engine)
    sent = []

    async def sender(chat_id, text):
        sent.append((chat_id, text))
        return True
    warnings.sender = sender
    engine.on_update = warnings.evaluate
    return repo, engine, analyzer, warnings, sent


async def _add(repo, engine, analyzer, text, rid, ts, source="citizen"):
    inp = SignalInput(source=source, channel="test", ts=ts, raw_type="text", text=text, reporter_id=rid)
    res = analyzer.analyze_text(text, source)
    sid = await repo.insert_signal(inp, res, 1)
    await engine.add(sid, res, source, "test", rid, 1, ts)
    return sid, res


def test_two_clusters_joined_by_third_signal(run, db_path):
    async def go():
        repo, engine, an, _, _ = await _setup(db_path)
        now = int(time.time())
        a = [await _add(repo, engine, an, f"Payme xavfsizlik xizmati: kartangiz bloklandi, kodni ayting https://payme-uz.click v{i}",
                        f"r{i}", now - 3000 + i) for i in range(3)]
        b = [await _add(repo, engine, an, f"Срочно позвоните в службу безопасности, карта заблокирована +998 90 123 45 6{i} q{i}",
                        f"s{i}", now - 2000 + i) for i in range(1)]
        b += [await _add(repo, engine, an, f"Служба безопасности: карта заблокирована, звоните +998 90 123 45 60 w{i}", f"t{i}", now - 1900 + i)
              for i in range(2)]
        ra, rb = engine.cluster_of[a[0][0]], engine.cluster_of[b[0][0]]
        assert ra != rb
        joiner = await _add(repo, engine, an, "Kartangiz bloklandi! https://payme-uz.click yoki qo'ng'iroq qiling +998 90 123 45 60",
                            "j", now - 100)
        assert engine.cluster_of[a[0][0]] == engine.cluster_of[b[0][0]] == engine.cluster_of[joiner[0]]
        cid = engine.campaign_of(joiner[0])
        assert cid is not None  # 6 eligible signals in 72 h -> campaign card
        await repo.close()
    run(go())


def test_split_signal_is_not_merged_back(run, db_path):
    async def go():
        repo, engine, an, _, _ = await _setup(db_path)
        now = int(time.time())
        sids = [(await _add(repo, engine, an, f"Akkauntingiz o'chiriladi, tasdiqlang https://tg-vote.top/login {i}", f"u{i}", now - 900 + i))[0]
                for i in range(6)]
        cid = engine.campaign_of(sids[0])
        assert cid is not None
        assert await engine.split(sids[2], "tester")
        assert engine.campaign_of(sids[2]) != cid
        # a new signal with the same indicator joins the campaign, the split one stays out
        new, _ = await _add(repo, engine, an, "Akkauntingiz o'chiriladi https://tg-vote.top/login yangi", "u9", now - 10)
        assert engine.campaign_of(new) == cid
        assert engine.campaign_of(sids[2]) != cid
        await repo.close()
    run(go())


def test_no_auto_warning_for_official_brand_domain(run, db_path):
    async def go():
        repo, engine, an, warnings, sent = await _setup(db_path)
        now = int(time.time())
        await repo.subscribe("sub1", 111, "ru")
        for i in range(12):
            await _add(repo, engine, an, f"Срочно оплатите задолженность, иначе карта будет заблокирована: https://payme.uz/pay {i}",
                       f"x{i}", now - 5000 + i * 60)
        rows = await repo.q("SELECT mode, state FROM warning")
        assert all(r["mode"] != "auto" for r in rows)
        assert not sent
        await repo.close()
    run(go())


def test_auto_warning_with_malicious_indicator_and_many_reporters(run, db_path):
    async def go():
        repo, engine, an, warnings, sent = await _setup(db_path)
        now = int(time.time())
        await repo.subscribe("sub1", 111, "ru")
        for i in range(12):
            await _add(repo, engine, an, f"Payme xavfsizlik xizmati: kartangiz bloklanadi, SMS kodni ayting https://payme-uz.click/{i}",
                       f"y{i}", now - 5000 + i * 60)
        rows = await repo.q("SELECT mode, state FROM warning")
        assert any(r["mode"] == "auto" and r["state"] == "sent" for r in rows)
        assert sent and not any(ch.isdigit() and len(ch) > 3 for ch in sent[0][1].split())
        await repo.close()
    run(go())


def test_synthetic_wave_never_sends_a_warning_by_itself(run, db_path):
    async def go():
        repo, engine, an, warnings, sent = await _setup(db_path)
        now = int(time.time())
        await repo.subscribe("sub1", 111, "ru")
        for i in range(12):
            await _add(repo, engine, an, f"Payme xavfsizlik xizmati: kartangiz bloklanadi, SMS kodni ayting https://payme-uz.click/{i}",
                       f"demo:{i}", now - 5000 + i * 60, source="synthetic")
        rows = await repo.q("SELECT mode, state FROM warning")
        assert rows and all(r["mode"] == "analyst" and r["state"] == "queued" for r in rows)
        assert not sent
        await repo.close()
    run(go())


def test_hint_counts_only_real_people(run, db_path):
    """«Уже сообщили N чел.» counts citizens: demo, dataset and channel signals are not people."""
    async def go():
        repo, engine, an, warnings, sent = await _setup(db_path)
        now = int(time.time())
        for i in range(6):
            await _add(repo, engine, an, f"Payme xavfsizlik xizmati: kartangiz bloklanadi, SMS kodni ayting https://payme-uz.click/{i}",
                       f"demo:{i}", now - 5000 + i * 60, source="synthetic")
        res = an.analyze_text("Kartangiz bloklandi, SMS kodni ayting https://payme-uz.click/x", "citizen")
        assert res.campaign_hint and res.campaign_hint["reporters"] == 0
        for i in range(3):
            await _add(repo, engine, an, f"Payme: kartangiz bloklanadi, SMS kodni ayting https://payme-uz.click/c{i}", f"person{i}",
                       now - 100 + i)
        res = an.analyze_text("Kartangiz bloklandi, SMS kodni ayting https://payme-uz.click/y", "citizen")
        assert res.campaign_hint and res.campaign_hint["reporters"] == 3
        await repo.close()
    run(go())
