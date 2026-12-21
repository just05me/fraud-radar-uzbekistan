"""FastAPI app: one process with the bot, panel, public API, worker and scheduler."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import asynccontextmanager

import orjson
from fastapi import FastAPI
from fastapi.responses import ORJSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import DATA, ROOT, settings
from app.state import state


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return orjson.dumps({"t": round(record.created, 3), "lvl": record.levelname, "log": record.name,
                             "msg": record.getMessage(), **({"exc": self.formatException(record.exc_info)} if record.exc_info else {})}).decode()


def setup_logging() -> None:
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[h], force=True)
    for noisy in ("httpx", "aiogram.event", "apscheduler.executors.default", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


log = logging.getLogger("main")


def backup_db() -> None:
    dest_dir = DATA / "backup"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"fraudradar-{time.strftime('%Y%m%d-%H%M')}.db"
    src = sqlite3.connect(settings.db_path)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    for old in sorted(dest_dir.glob("fraudradar-*.db"))[:-24]:
        old.unlink(missing_ok=True)


def start_scheduler():
    from datetime import datetime, timedelta, timezone

    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from app.analysis.feeds import feeds, refresh
    from app.ingest.channels import poll_new

    s = AsyncIOScheduler(timezone="UTC")
    # no next_run_time argument here: in APScheduler 3 next_run_time=None adds the job paused, and it never ran
    s.add_job(poll_new, "interval", minutes=settings.c("ingest", "interval_min", 3), args=[state], id="channels",
              max_instances=1, coalesce=True)
    s.add_job(state.engine.tick_statuses, "interval", minutes=settings.c("scheduler", "status_min", 10), id="statuses",
              max_instances=1, coalesce=True)
    feeds_h = settings.c("scheduler", "feeds_hours", 6)
    stale = feeds.age_hours() is None or feeds.age_hours() >= feeds_h  # restarts must not keep postponing the refresh
    first = {"next_run_time": datetime.now(timezone.utc) + timedelta(minutes=1)} if stale else {}
    s.add_job(refresh, "interval", hours=feeds_h, id="feeds", max_instances=1, coalesce=True, **first)
    s.add_job(asyncio.to_thread, "interval", args=[backup_db], minutes=settings.c("scheduler", "backup_min", 60), id="backup",
              max_instances=1, coalesce=True)
    s.start()
    return s


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    await state.init()
    worker = asyncio.create_task(state.worker())
    from app.bot import handlers as bot

    await bot.start(state)
    sched = app.state.scheduler = start_scheduler()
    await state.engine.tick_statuses()
    log.info("started: bot=%s gemini=%s domain=%s", settings.bot_mode, bool(settings.gemini_key), settings.domain or "-")
    try:
        yield
    finally:
        sched.shutdown(wait=False)
        await bot.stop()
        worker.cancel()
        await state.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, default_response_class=ORJSONResponse)
app.mount("/static", StaticFiles(directory=ROOT / "app" / "web" / "static"), name="static")

from app.web.routes_panel import router as panel_router  # noqa: E402
from app.web.routes_public import router as public_router  # noqa: E402

app.include_router(public_router)
app.include_router(panel_router)
