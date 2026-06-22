"""Persist rendered diagrams to Azure Blob Storage and return a shareable URL.

Two credential paths are supported:

* **Managed identity** (production / Container Apps): set ``STORAGE_ACCOUNT_URL``
  (e.g. ``https://acct.blob.core.windows.net``). We authenticate with
  :class:`~azure.identity.DefaultAzureCredential` and mint a short-lived
  **user-delegation SAS** so the returned URL is directly viewable.
* **Connection string** (local dev): set ``AZURE_STORAGE_CONNECTION_STRING``.
  We sign the URL with an **account-key SAS**.

Blob persistence is optional. If no storage is configured the server still works
and simply returns the diagram inline; :func:`upload_diagram` returns ``None``.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from dataclasses import dataclass

CONTAINER_ENV = "BLOB_CONTAINER"
ACCOUNT_URL_ENV = "STORAGE_ACCOUNT_URL"
CONNECTION_STRING_ENV = "AZURE_STORAGE_CONNECTION_STRING"
DEFAULT_CONTAINER = "diagrams"
SAS_TTL = dt.timedelta(days=7)


@dataclass
class StorageConfig:
    container: str
    account_url: str | None
    connection_string: str | None

    @property
    def enabled(self) -> bool:
        return bool(self.account_url or self.connection_string)


def load_config() -> StorageConfig:
    return StorageConfig(
        container=os.environ.get(CONTAINER_ENV, DEFAULT_CONTAINER),
        account_url=os.environ.get(ACCOUNT_URL_ENV) or None,
        connection_string=os.environ.get(CONNECTION_STRING_ENV) or None,
    )


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


_CONTENT_TYPES = {
    "png": "image/png",
    "svg": "image/svg+xml",
    "vsdx": "application/vnd.ms-visio.drawing",
}


def _blob_name(filename: str, ext: str = "png") -> str:
    ext = ext.lstrip(".").lower()
    stem = (filename or "diagram").strip().replace("\\", "/").split("/")[-1]
    if stem.lower().endswith(f".{ext}"):
        stem = stem[: -(len(ext) + 1)]
    # Prefix with a short unique token to avoid collisions / overwrites.
    return f"{_utcnow():%Y/%m/%d}/{uuid.uuid4().hex[:8]}-{stem}.{ext}"


def _ensure_container(blob_service, container: str) -> None:
    try:
        blob_service.create_container(container)
    except Exception:
        # Already exists (or insufficient perms to create); ignore and proceed.
        pass


def upload_artifact(
    data: bytes,
    filename: str,
    ext: str,
    config: StorageConfig | None = None,
) -> str | None:
    """Upload ``data`` as ``filename.ext`` and return a SAS-signed URL.

    Returns ``None`` when storage is not configured. Any storage failure is
    surfaced as an exception so the caller can decide whether to degrade
    gracefully. Supported extensions: ``png``, ``svg``, ``vsdx``.
    """

    config = config or load_config()
    if not config.enabled:
        return None

    from azure.storage.blob import BlobServiceClient

    blob_name = _blob_name(filename, ext)
    content_type = _CONTENT_TYPES.get(ext.lstrip(".").lower(), "application/octet-stream")

    if config.connection_string:
        return _upload_with_connection_string(
            BlobServiceClient.from_connection_string(config.connection_string),
            config.container,
            blob_name,
            data,
            content_type,
        )

    from azure.identity import DefaultAzureCredential

    credential = DefaultAzureCredential()
    service = BlobServiceClient(
        account_url=config.account_url, credential=credential
    )
    return _upload_with_managed_identity(
        service, config.container, blob_name, data, content_type
    )


def upload_diagram(
    png_bytes: bytes,
    filename: str,
    config: StorageConfig | None = None,
) -> str | None:
    """Backwards-compatible PNG upload used by the Graphviz pipeline."""

    return upload_artifact(png_bytes, filename, "png", config)


def _upload_blob(
    blob_service, container: str, blob_name: str, data: bytes, content_type: str
):
    from azure.storage.blob import ContentSettings

    _ensure_container(blob_service, container)
    blob_client = blob_service.get_blob_client(container=container, blob=blob_name)
    blob_client.upload_blob(
        data,
        overwrite=True,
        content_settings=ContentSettings(content_type=content_type),
    )
    return blob_client


def _upload_with_connection_string(
    blob_service, container: str, blob_name: str, data: bytes, content_type: str
) -> str:
    from azure.storage.blob import BlobSasPermissions, generate_blob_sas

    blob_client = _upload_blob(blob_service, container, blob_name, data, content_type)

    sas = generate_blob_sas(
        account_name=blob_service.account_name,
        container_name=container,
        blob_name=blob_name,
        account_key=blob_service.credential.account_key,
        permission=BlobSasPermissions(read=True),
        expiry=_utcnow() + SAS_TTL,
    )
    return f"{blob_client.url}?{sas}"


def _upload_with_managed_identity(
    blob_service, container: str, blob_name: str, data: bytes, content_type: str
) -> str:
    from azure.storage.blob import BlobSasPermissions, generate_blob_sas

    blob_client = _upload_blob(blob_service, container, blob_name, data, content_type)

    start = _utcnow()
    expiry = start + SAS_TTL
    delegation_key = blob_service.get_user_delegation_key(start, expiry)

    sas = generate_blob_sas(
        account_name=blob_service.account_name,
        container_name=container,
        blob_name=blob_name,
        user_delegation_key=delegation_key,
        permission=BlobSasPermissions(read=True),
        expiry=expiry,
        start=start,
    )
    return f"{blob_client.url}?{sas}"
