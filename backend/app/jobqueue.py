"""Azure Queue Storage: the buffer between the API and the worker (queue-based load levelling).

Delivery is at-least-once. A received message is hidden, not removed; if the worker dies, the message
reappears after the visibility timeout. Every job must therefore be safe to run twice.
"""
import json

from azure.core.exceptions import ResourceExistsError
from azure.storage.queue.aio import QueueServiceClient

from .config import Settings
from .observability import request_id


class JobQueue:
    def __init__(self, settings: Settings):
        self.credential = None
        if settings.azure_storage_connection_string:
            self.service = QueueServiceClient.from_connection_string(settings.azure_storage_connection_string)
        else:
            from azure.identity.aio import DefaultAzureCredential

            self.credential = DefaultAzureCredential()
            url = f"https://{settings.azure_storage_account_name}.queue.core.windows.net"
            self.service = QueueServiceClient(url, credential=self.credential)
        self.names = (settings.jobs_queue, f"{settings.jobs_queue}-poison")
        self.jobs, self.poison = (self.service.get_queue_client(name) for name in self.names)
        self.visibility = settings.job_visibility_seconds

    async def close(self) -> None:
        await self.service.close()
        if self.credential:
            await self.credential.close()

    async def create_queues(self) -> None:
        """Local and CI only; Bicep does this in Azure."""
        for name in self.names:
            try:
                await self.service.create_queue(name)
            except ResourceExistsError:
                pass

    async def send(self, kind: str, **job) -> None:
        """The correlation ID travels with the job, linking the API request to the worker's logs."""
        await self.jobs.send_message(json.dumps({"kind": kind, "request_id": request_id.get(), **job}))

    async def receive(self):
        return await self.jobs.receive_message(visibility_timeout=self.visibility)

    async def complete(self, message) -> None:
        await self.jobs.delete_message(message)

    async def retry_later(self, message, seconds: int) -> None:
        await self.jobs.update_message(message, visibility_timeout=seconds)

    async def move_to_poison(self, message) -> None:
        """Copy first, then delete: a crash in between causes a duplicate, never a lost message."""
        await self.poison.send_message(message.content)
        await self.jobs.delete_message(message)
