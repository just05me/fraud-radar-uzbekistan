"""Process state: DB, in-memory indexes, analyzer, engine, warnings, slow-phase worker."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque

from app.analysis import embed
from app.analysis.feeds import feeds
from app.analysis.service import Analyzer
from app.analysis.similar import VectorStore
from app.campaigns.engine import Engine
from app.config import settings
from app.core.types import AnalysisResult, SignalInput
from app.db.repo import Repo
from app.warnings.service import Warnings

log = logging.getLogger("state")


class State:
    def __init__(self) -> None:
        self.repo: Repo | None = None
        self.store: VectorStore | None = None
        self.engine: Engine | None = None
        self.analyzer: Analyzer | None = None
        self.warnings: Warnings | None = None
        self.queue: asyncio.Queue | None = None
        self.bot = None
        self.bot_username: str | None = None
        self.started = time.time()
        self._hits: dict[str, deque] = defaultdict(deque)
        self.ready = False

    async def init(self, db_path=None) -> None:
        t0 = time.time()
        feeds.load()
        self.repo = Repo(db_path or settings.db_path)
        await self.repo.connect()
        self.store = VectorStore(embed.get().dim)
        self.engine = Engine(self.repo, self.store)
        await self.engine.load()
        self.analyzer = Analyzer(self.store, self.engine)
        self.warnings = Warnings(self.repo, self.engine)
        self.engine.on_update = self.warnings.evaluate
        self.queue = asyncio.Queue(maxsize=10000)
        self.ready = True
        log.info("state ready in %.1fs", time.time() - t0)

    async def close(self) -> None:
        if self.repo:
            await self.repo.close()

    # ---- rate limit (decision 15.14): over the limit the signal is stored with counted=0
    def counted(self, reporter_id: str | None) -> int:
        if not reporter_id:
            return 1
        now = time.time()
        dq = self._hits[reporter_id]
        while dq and dq[0] < now - 3600:
            dq.popleft()
        dq.append(now)
        return 1 if len(dq) <= settings.c("limits", "signals_per_hour", 20) else 0

    async def check(self, inp: SignalInput) -> tuple[AnalysisResult, int]:
        """Fast phase for citizens: analyze and answer; storage and campaigns go to the worker."""
        res = await self.analyzer.analyze(inp)
        counted = self.counted(inp.reporter_id)
        if inp.reporter_id:
            await self.repo.ensure_reporter(inp.reporter_id, inp.ui_lang)
        if res.status != "failed" or res.extracted_text:
            try:
                self.queue.put_nowait((inp, res, counted))
            except asyncio.QueueFull:
                log.error("slow-phase queue full, signal dropped")
        return res, counted

    async def process(self, inp: SignalInput, res: AnalysisResult, counted: int = 1) -> int:
        """Slow phase: store, glue into campaigns, evaluate warnings."""
        sid = await self.repo.insert_signal(inp, res, counted)
        try:
            await self.engine.add(sid, res, inp.source, inp.channel, inp.reporter_id, counted, inp.ts)
        except Exception as e:  # noqa: BLE001 - answer already sent; mark and continue
            log.exception("campaign step failed for signal %s", sid)
            await self.repo.x("UPDATE signal SET processing_error=? WHERE id=?", (type(e).__name__, sid))
        return sid

    async def ingest(self, inp: SignalInput) -> tuple[int | None, AnalysisResult]:
        """Channel posts / datasets / demo: same pipeline, no citizen answer."""
        if inp.ext_ref and await self.repo.ext_exists(inp.ext_ref):
            return None, AnalysisResult(status="failed", extracted_text="", error="duplicate")
        res = await self.analyzer.analyze(inp)
        sid = await self.process(inp, res, 1)
        return sid, res

    async def worker(self) -> None:
        while True:
            inp, res, counted = await self.queue.get()
            try:
                await self.process(inp, res, counted)
            except Exception:  # noqa: BLE001
                log.exception("slow phase failed")
            finally:
                self.queue.task_done()


state = State()
