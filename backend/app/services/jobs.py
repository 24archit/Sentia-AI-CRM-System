"""A database-backed job queue: no Redis or Kafka bill for a small business.

Several workers can run at once. A claim is a conditional UPDATE, so only one
wins; on PostgreSQL SKIP LOCKED also stops them queueing behind each other. A
crashed worker's job returns to the queue when its lease runs out, so handlers
must be safe to run twice.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import now, session_scope
from ..models import Job, RateCounter

log = logging.getLogger("sentia.jobs")
LEASE = timedelta(minutes=10)
HEARTBEAT_SECONDS = 120
HANDLERS: dict[str, Callable[[str | None, dict], Awaitable[None]]] = {}


class PermanentError(Exception):
    """Retrying will not help (bad file, missing record)."""


def handler(name: str):
    def register(fn):
        HANDLERS[name] = fn
        return fn

    return register


async def enqueue(
    db: AsyncSession, type_: str, org_id: str | None, payload: dict | None = None,
    *, delay: float = 0, dedupe: str | None = None, max_attempts: int = 5,
) -> None:  # fmt: skip
    """Add a job in the caller's transaction: it exists only if the caller commits."""
    job = Job(
        type=type_, org_id=org_id, payload=payload or {}, max_attempts=max_attempts,
        run_at=now() + timedelta(seconds=delay), dedupe_key=dedupe,
    )  # fmt: skip
    if not dedupe:
        db.add(job)
        return
    try:
        async with db.begin_nested():
            db.add(job)
    except IntegrityError:
        pass  # the same work is already waiting


async def claim() -> Job | None:
    async with session_scope(system=True) as db:
        t = now()
        ready = or_(
            and_(Job.status == "queued", Job.run_at <= t),
            and_(Job.status == "running", Job.locked_until < t),
        )
        picked = await db.scalar(
            select(Job.id).where(ready).order_by(Job.run_at).limit(1)
            .with_for_update(skip_locked=True)
        )  # fmt: skip
        if not picked:
            return None
        won = await db.execute(
            update(Job).where(Job.id == picked, ready)
            .values(status="running", locked_until=t + LEASE, attempts=Job.attempts + 1,
                    dedupe_key=None)
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        await db.commit()
        if won.rowcount != 1:
            return None
        return await db.get(Job, picked, populate_existing=True)


async def _extend_lease(job_id: str, attempt: int):
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        async with session_scope(system=True) as db:
            await db.execute(
                update(Job).where(Job.id == job_id, Job.attempts == attempt)
                .values(locked_until=now() + LEASE)
            )  # fmt: skip
            await db.commit()


async def _finish(job: Job, **values):
    async with session_scope(system=True) as db:
        # The attempt number fences off a worker that lost its lease.
        await db.execute(
            update(Job).where(Job.id == job.id, Job.attempts == job.attempts)
            .values(locked_until=None, **values)
        )  # fmt: skip
        await db.commit()


async def run_one(job: Job) -> None:
    heartbeat = asyncio.create_task(_extend_lease(job.id, job.attempts))
    try:
        if job.attempts > job.max_attempts:
            raise PermanentError("Worker stopped repeatedly while running this job")
        await HANDLERS[job.type](job.org_id, job.payload)
        await _finish(job, status="done", last_error=None)
    except Exception as exc:
        permanent = isinstance(exc, PermanentError) or job.attempts >= job.max_attempts
        log.warning("job %s (%s) attempt %s failed: %s", job.id, job.type, job.attempts, exc,
                    exc_info=not isinstance(exc, PermanentError))  # fmt: skip
        if permanent:
            await _finish(job, status="failed", last_error=str(exc)[:2000])
        else:
            wait = min(3600, 10 * 3 ** (job.attempts - 1)) * random.uniform(0.8, 1.2)
            await _finish(job, status="queued", run_at=now() + timedelta(seconds=wait),
                          last_error=str(exc)[:2000])  # fmt: skip
    finally:
        heartbeat.cancel()


async def drain(limit: int = 200) -> int:
    """Run everything that is due now. Used by tests and one-off commands."""
    done = 0
    while done < limit and (job := await claim()):
        await run_one(job)
        done += 1
    return done


async def _loop(stop: asyncio.Event):
    while not stop.is_set():
        try:
            job = await claim()
            if job:
                await run_one(job)
                continue
        except Exception:
            log.exception("worker loop error")
        try:
            await asyncio.wait_for(stop.wait(), timeout=random.uniform(0.7, 1.3))
        except TimeoutError:
            pass


async def _scheduler(stop: asyncio.Event):
    while not stop.is_set():
        try:
            async with session_scope(system=True) as db:
                await enqueue(db, "tick", None, dedupe="tick", max_attempts=1)
                await db.execute(
                    delete(Job).where(Job.status == "done", Job.updated_at < now() - timedelta(days=3))
                )
                day = int(now().timestamp()) - 86400
                await db.execute(delete(RateCounter).where(RateCounter.window < day))
                await db.commit()
        except Exception:
            log.exception("scheduler error")
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except TimeoutError:
            pass


async def run_worker(stop: asyncio.Event, concurrency: int) -> None:
    await asyncio.gather(_scheduler(stop), *(_loop(stop) for _ in range(concurrency)))
