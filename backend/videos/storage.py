"""Azure Blob Storage access using the *Valet Key* pattern.

The API never streams video bytes. Instead it hands the browser a short-lived
Shared Access Signature (SAS) URL that allows exactly one operation on exactly
one blob. The browser uploads/downloads directly to/from Blob Storage, so the
API tier stays small, fast and horizontally scalable.

Two authentication modes are supported:
* Connection string (account key) - used locally with Azurite and as a simple
  cloud option. SAS tokens are signed locally with the account key.
* Account name only - uses Managed Identity (DefaultAzureCredential) and signs
  *user-delegation* SAS tokens. No storage key is stored anywhere (preferred).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import quote

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import BlobSasPermissions, BlobServiceClient, CorsRule, generate_blob_sas
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class BlobStorage:
    def __init__(self) -> None:
        if settings.AZURE_STORAGE_CONNECTION_STRING:
            self.client = BlobServiceClient.from_connection_string(settings.AZURE_STORAGE_CONNECTION_STRING)
            self.account_key = self.client.credential.account_key
        elif settings.AZURE_STORAGE_ACCOUNT_NAME:
            from azure.identity import DefaultAzureCredential

            self.client = BlobServiceClient(
                f"https://{settings.AZURE_STORAGE_ACCOUNT_NAME}.blob.core.windows.net",
                credential=DefaultAzureCredential(),
            )
            self.account_key = None
        else:
            raise ImproperlyConfigured(
                "Set AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_NAME for media storage."
            )
        self.account_name = self.client.account_name
        self.container = settings.AZURE_STORAGE_CONTAINER
        self.public_base = (settings.AZURE_STORAGE_PUBLIC_URL or self.client.url).rstrip("/")
        self._delegation_key = None
        self._delegation_key_expiry: datetime | None = None
        self._lock = threading.Lock()

    # --- SAS generation -------------------------------------------------------
    def _user_delegation_key(self):
        """Cached: fetching a delegation key is a network call to Entra ID."""
        now = datetime.now(timezone.utc)
        with self._lock:
            if self._delegation_key is None or self._delegation_key_expiry < now + timedelta(hours=3):
                expiry = now + timedelta(hours=24)
                self._delegation_key = self.client.get_user_delegation_key(now - timedelta(minutes=75), expiry)
                self._delegation_key_expiry = expiry
            return self._delegation_key

    def _sas(self, blob_name: str, permission: BlobSasPermissions, start: datetime, expiry: datetime) -> str:
        kwargs = {
            "account_name": self.account_name,
            "container_name": self.container,
            "blob_name": blob_name,
            "permission": permission,
            "start": start,
            "expiry": expiry,
        }
        if self.account_key:
            kwargs["account_key"] = self.account_key
        else:
            kwargs["user_delegation_key"] = self._user_delegation_key()
        return generate_blob_sas(**kwargs)

    def _url(self, blob_name: str, sas: str) -> str:
        return f"{self.public_base}/{self.container}/{quote(blob_name)}?{sas}"

    def upload_url(self, blob_name: str) -> str:
        """Write-only URL for one new blob, valid for SAS_UPLOAD_MINUTES."""
        now = datetime.now(timezone.utc)
        sas = self._sas(
            blob_name,
            BlobSasPermissions(create=True, write=True),
            start=now - timedelta(minutes=5),
            expiry=now + timedelta(minutes=settings.SAS_UPLOAD_MINUTES),
        )
        return self._url(blob_name, sas)

    def read_url(self, blob_name: str) -> str:
        """Read-only URL. Start/expiry are aligned to the hour so the URL is
        identical for every request within that hour - browsers (and a CDN) can
        then cache the video instead of re-downloading it on every feed load."""
        bucket = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        sas = self._sas(
            blob_name,
            BlobSasPermissions(read=True),
            start=bucket - timedelta(minutes=5),
            expiry=bucket + timedelta(hours=2),
        )
        return self._url(blob_name, sas)

    # --- Blob operations --------------------------------------------------------
    def get_properties(self, blob_name: str) -> dict | None:
        try:
            props = self.client.get_blob_client(self.container, blob_name).get_blob_properties()
        except ResourceNotFoundError:
            return None
        return {"size": props.size, "content_type": props.content_settings.content_type or ""}

    def download_bytes(self, blob_name: str) -> bytes:
        return self.client.get_blob_client(self.container, blob_name).download_blob().readall()

    def delete(self, blob_name: str) -> None:
        try:
            self.client.get_blob_client(self.container, blob_name).delete_blob(delete_snapshots="include")
        except ResourceNotFoundError:
            pass

    # --- Setup ------------------------------------------------------------------
    def ensure_container(self) -> None:
        try:
            self.client.create_container(self.container)  # private: no public access
            logger.info("Created blob container %s", self.container)
        except ResourceExistsError:
            pass

    def set_cors(self, origins: list[str]) -> None:
        """Browsers need CORS on the storage account to PUT/GET blobs directly."""
        rule = CorsRule(
            allowed_origins=origins,
            allowed_methods=["GET", "HEAD", "PUT", "OPTIONS"],
            allowed_headers=["*"],
            exposed_headers=["*"],
            max_age_in_seconds=3600,
        )
        self.client.set_service_properties(cors=[rule])


@lru_cache(maxsize=1)
def get_storage() -> BlobStorage:
    """One client per process (connection pooling, cached delegation key)."""
    return BlobStorage()
