"""Repair job, run on a schedule:  python -m app.reconcile

Cosmos DB and Queue Storage cannot share a transaction, so two gaps are possible and are closed here:
1. an item was saved but its queue message was lost   -> send the message again
2. a file was uploaded but never registered as a video -> delete the file after 24 hours
"""
import asyncio
from datetime import timedelta
from pathlib import PurePosixPath

from .config import get_settings
from .jobqueue import JobQueue
from .observability import configure_observability, log
from .storage import BlobStorage
from .store import Store


async def reconcile(settings, store, storage, queue) -> dict:
    stale = await store.stale_work(settings.stale_after_minutes)
    for item in stale:
        if item["type"] == "video":
            await queue.send("video", video_id=item["id"])
        else:
            await queue.send("comment", video_id=item["videoId"], comment_id=item["id"])
    orphans = 0
    async for name in storage.list_older_than("videos/", timedelta(hours=24)):
        if await store.get_video(PurePosixPath(name).stem) is None:
            await storage.delete(name)
            orphans += 1
    return {"requeued": len(stale), "orphans_deleted": orphans}


async def main() -> None:
    configure_observability()
    settings = get_settings()
    store, storage, queue = Store(settings), BlobStorage(settings), JobQueue(settings)
    await store.open()
    try:
        log("reconciled", **await reconcile(settings, store, storage, queue))
    finally:
        for client in (queue, storage, store):
            await client.close()


if __name__ == "__main__":
    asyncio.run(main())
