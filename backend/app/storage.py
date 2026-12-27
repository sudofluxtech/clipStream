"""Azure Blob Storage using the Valet Key pattern.

The API never handles video bytes. It gives the browser a short-lived Shared Access Signature (SAS) that
allows one operation on one blob, so upload and playback traffic never uses API CPU or bandwidth.

In Azure the SAS is signed with a user-delegation key obtained through the managed identity, so no
storage account key exists in the configuration. Locally, a connection string (Azurite) is used.
"""
import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobSasPermissions, ContentSettings, CorsRule, generate_blob_sas
from azure.storage.blob.aio import BlobServiceClient

from .config import Settings


def thumbnail_name(author_id: str, video_id: str) -> str:
    return f"thumbnails/{author_id}/{video_id}.jpg"


class BlobStorage:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.credential = None
        if settings.azure_storage_connection_string:
            self.client = BlobServiceClient.from_connection_string(settings.azure_storage_connection_string)
            self.account_key = self.client.credential.account_key
        elif settings.azure_storage_account_name:
            from azure.identity.aio import DefaultAzureCredential

            self.credential = DefaultAzureCredential()
            url = f"https://{settings.azure_storage_account_name}.blob.core.windows.net"
            self.client = BlobServiceClient(url, credential=self.credential)
            self.account_key = None
        else:
            raise RuntimeError("Set AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_NAME.")
        self.container = settings.azure_storage_container
        self.public_base = (settings.azure_storage_public_url or self.client.url).rstrip("/")
        self._key = None
        self._key_expiry = datetime.min.replace(tzinfo=UTC)
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        await self.client.close()
        if self.credential:
            await self.credential.close()

    def _blob(self, name: str):
        return self.client.get_blob_client(self.container, name)

    # --- Signed URLs ----------------------------------------------------------------
    async def _signing_key(self) -> dict:
        if self.account_key:
            return {"account_key": self.account_key}
        async with self._lock:  # cached, because fetching the key is a network call
            now = datetime.now(UTC)
            if self._key_expiry < now + timedelta(hours=3):
                expiry = now + timedelta(hours=24)
                self._key = await self.client.get_user_delegation_key(now - timedelta(minutes=75), expiry)
                self._key_expiry = expiry
            return {"user_delegation_key": self._key}

    async def _signed_url(self, name: str, permission: BlobSasPermissions, start: datetime, expiry: datetime) -> str:
        sas = generate_blob_sas(
            account_name=self.client.account_name,
            container_name=self.container,
            blob_name=name,
            permission=permission,
            start=start,
            expiry=expiry,
            **await self._signing_key(),
        )
        return f"{self.public_base}/{self.container}/{quote(name)}?{sas}"

    async def upload_url(self, name: str) -> str:
        """Create-only: it cannot read, list, delete, or replace the file after we have checked it."""
        now = datetime.now(UTC)
        expiry = now + timedelta(minutes=self.settings.sas_upload_minutes)
        return await self._signed_url(name, BlobSasPermissions(create=True), now - timedelta(minutes=5), expiry)

    async def read_url(self, name: str) -> str:
        """Aligned to the hour, so the URL stays the same within that hour and browsers can cache the video."""
        hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        return await self._signed_url(
            name, BlobSasPermissions(read=True), hour - timedelta(minutes=5), hour + timedelta(hours=2)
        )

    # --- Blobs ------------------------------------------------------------------------
    async def get_properties(self, name: str) -> dict | None:
        try:
            properties = await self._blob(name).get_blob_properties()
        except ResourceNotFoundError:
            return None
        return {"size": properties.size, "content_type": properties.content_settings.content_type or ""}

    async def download_to(self, name: str, path: Path) -> bool:
        """Stream to disk, so a 100 MB video never has to fit in memory. False if the blob is missing."""
        try:
            stream = await self._blob(name).download_blob()
        except ResourceNotFoundError:
            return False
        with path.open("wb") as file:
            async for chunk in stream.chunks():
                await asyncio.to_thread(file.write, chunk)
        return True

    async def upload_bytes(self, name: str, data: bytes, content_type: str) -> None:
        await self._blob(name).upload_blob(
            data, overwrite=True, content_settings=ContentSettings(content_type=content_type)
        )

    async def delete(self, name: str) -> None:
        try:
            await self._blob(name).delete_blob(delete_snapshots="include")
        except ResourceNotFoundError:
            pass

    async def list_older_than(self, prefix: str, age: timedelta) -> AsyncIterator[str]:
        cutoff = datetime.now(UTC) - age
        async for blob in self.client.get_container_client(self.container).list_blobs(name_starts_with=prefix):
            if blob.creation_time and blob.creation_time < cutoff:
                yield blob.name

    async def create_container(self, origins: list[str]) -> None:
        """Local and CI only; Bicep does this in Azure."""
        try:
            await self.client.create_container(self.container)
        except ResourceExistsError:
            pass
        rule = CorsRule(
            allowed_origins=origins,
            allowed_methods=["GET", "HEAD", "PUT", "OPTIONS"],
            allowed_headers=["*"],
            exposed_headers=["*"],
            max_age_in_seconds=3600,
        )
        await self.client.set_service_properties(cors=[rule])
