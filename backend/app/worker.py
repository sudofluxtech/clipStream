"""Queue worker (competing consumers): run as many copies as the queue length requires.

    python -m app.worker

Failure handling: a failed job is hidden for a growing delay and tried again. After JOB_MAX_ATTEMPTS it
moves to the "<queue>-poison" queue, so one bad message cannot block or loop for ever.
"""
import asyncio
import json
import logging
import signal
import time

from .config import get_settings
from .jobqueue import JobQueue
from .jobs import Jobs
from .observability import CosmosUsage, configure_observability, cosmos_usage, log, request_id
from .storage import BlobStorage
from .store import Store


async def handle_message(message, queue, jobs: Jobs, max_attempts: int) -> str:
    """Process one message and return the outcome: done, retry or poison."""
    usage = CosmosUsage()
    cosmos_usage.set(usage)
    started, outcome, job = time.perf_counter(), "done", {}
    try:
        job = json.loads(message.content)
        request_id.set(str(job.get("request_id", "-")))
        if message.dequeue_count > max_attempts:  # an earlier attempt crashed before it could be recorded
            raise RuntimeError("attempts exhausted")
        await jobs.run(job)
        await queue.complete(message)
    except Exception as exc:
        final = message.dequeue_count >= max_attempts or not job
        outcome = "poison" if final else "retry"
        log("job failed", logging.ERROR, outcome=outcome, error=f"{type(exc).__name__}: {exc}"[:300])
        if final:
            try:
                await jobs.give_up(job)
            finally:
                await queue.move_to_poison(message)
        else:
            await queue.retry_later(message, seconds=5 * 2**message.dequeue_count)
    log(
        "job",
        kind=job.get("kind"),
        video_id=job.get("video_id"),
        outcome=outcome,
        attempt=message.dequeue_count,
        duration_ms=round((time.perf_counter() - started) * 1000),
        ru=round(usage.charge, 2),
    )
    return outcome


async def main() -> None:
    configure_observability()
    settings = get_settings()
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):  # scale-in: finish the current job, then exit
        asyncio.get_running_loop().add_signal_handler(name, stop.set)

    store, storage, queue = Store(settings), BlobStorage(settings), JobQueue(settings)
    await store.open()
    jobs = Jobs(settings, store, storage)
    log("worker started")
    try:
        while not stop.is_set():
            try:
                message = await queue.receive()
                if message is not None:
                    await handle_message(message, queue, jobs, settings.job_max_attempts)
                    continue
            except Exception as exc:  # e.g. storage briefly unavailable; the message will reappear
                log("worker loop error", logging.ERROR, error=f"{type(exc).__name__}: {exc}"[:300])
            try:
                await asyncio.wait_for(stop.wait(), settings.job_poll_seconds)
            except TimeoutError:
                pass
    finally:
        for client in (queue, storage, store):
            await client.close()
        log("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
