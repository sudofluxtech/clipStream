"""Create the database, blob container and queues in the local emulators:  python -m app.init_local

Azure does not use this: there, infra/foundation.bicep creates everything.
"""
import asyncio
import time

from .config import get_settings
from .jobqueue import JobQueue
from .storage import BlobStorage
from .store import Store


async def main(patience_seconds: float = 120) -> None:
    settings = get_settings()
    if not settings.cosmos_emulator:
        raise SystemExit("Refusing to run: COSMOS_EMULATOR is not set, so this may be a real account.")
    deadline = time.monotonic() + patience_seconds
    while True:  # the emulators need some time to start
        store, storage, queue = Store(settings), BlobStorage(settings), JobQueue(settings)
        try:
            await store.open()
            await store.create_containers()
            await storage.create_container(settings.cors_origins)
            await queue.create_queues()
            print("Local database, blob container and queues are ready.")
            return
        except Exception as exc:
            if time.monotonic() > deadline:
                raise
            print(f"Waiting for the emulators ({type(exc).__name__})...", flush=True)
            await asyncio.sleep(3)
        finally:
            for client in (queue, storage, store):
                await client.close()


if __name__ == "__main__":
    asyncio.run(main())
