import asyncio
import base64
import datetime
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
from typing import AsyncIterator, Iterable, Iterator, Optional
from urllib.parse import urlparse

import anyio
import fsspec
from google.oauth2 import service_account

from rhesis.backend.app.config.settings import get_storage_settings

logger = logging.getLogger(__name__)

CHUNK_SIZE = 8192  # bytes per streaming chunk


class NotSupportedError(Exception):
    """Raised when an operation is not supported by the current storage backend."""


class StorageConfigurationError(RuntimeError):
    """Raised when ``STORAGE_SERVICE_URI`` names a cloud backend that can't be initialised."""


class StorageService:
    """Handles low-level file storage operations.

    Backend-agnostic by construction: configured via ``STORAGE_SERVICE_URI``
    which accepts ``gs://``, ``s3://``, ``file://``, or any fsspec-supported
    scheme. Existing ``gs://...`` values keep working unchanged.
    """

    def __init__(self):
        settings = get_storage_settings()
        self.storage_uri = settings.service_uri
        self.service_account_key = settings.service_account_key
        self._s3_endpoint = settings.endpoint
        self._s3_access_key = settings.access_key
        self._s3_secret_key = settings.secret_key
        self._s3_region = settings.region
        self.storage_path = settings.local_storage_path

        self._protocol, self._bucket_or_root = self._parse_uri(self.storage_uri)
        self._credentials = None  # populated for gcs protocol

        self.fs = self._get_file_system()
        self.use_cloud_storage = self._protocol in ("gcs", "gs", "s3", "s3a")

        if self.use_cloud_storage:
            logger.info(
                f"StorageService initialised with cloud storage URI: {self.storage_uri}"
                f" (protocol={self._protocol})"
            )
        else:
            logger.warning(
                "StorageService using local/ephemeral storage — files will be lost on restart. "
                "Set STORAGE_SERVICE_URI to a cloud URI for persistent storage."
            )

    # ------------------------------------------------------------------
    # URI parsing
    # ------------------------------------------------------------------

    def _parse_uri(self, uri: Optional[str]) -> tuple:
        """Return (protocol, bucket_or_root) from a storage URI.

        Handles:
          - ``gs://bucket-name``        → (gcs, bucket-name)
          - ``gcs://bucket-name``       → (gcs, bucket-name)
          - ``s3://bucket-name``        → (s3, bucket-name)
          - ``file:///abs/path``        → (file, /abs/path)
          - None / missing              → (file, self.storage_path)

        Any other scheme raises :class:`StorageConfigurationError`.
        """
        if not uri:
            return ("file", self.storage_path)

        parsed = urlparse(uri)
        scheme = parsed.scheme.lower()

        if scheme in ("gs", "gcs", "s3", "s3a") and not parsed.netloc:
            raise StorageConfigurationError(f"STORAGE_SERVICE_URI {uri} names no bucket.")
        if scheme in ("gs", "gcs"):
            return ("gcs", parsed.netloc)
        if scheme in ("s3", "s3a"):
            return ("s3", parsed.netloc)
        if scheme == "file":
            root = parsed.path or self.storage_path
            return ("file", root)

        raise StorageConfigurationError(
            f"STORAGE_SERVICE_URI {uri} has an unsupported scheme; use gs://, s3:// or file://."
        )

    # ------------------------------------------------------------------
    # Filesystem initialisation
    # ------------------------------------------------------------------

    def _get_file_system(self):
        """Instantiate the fsspec filesystem for the active protocol.

        A configured cloud URI that can't be initialised raises
        :class:`StorageConfigurationError` rather than quietly writing to the
        container's disk, where files are lost on restart.
        """
        if self._protocol == "gcs":
            if not self.service_account_key:
                raise StorageConfigurationError(
                    f"STORAGE_SERVICE_URI is {self.storage_uri} but"
                    " STORAGE_SERVICE_ACCOUNT_KEY is not set."
                )
            try:
                clean_b64 = (
                    self.service_account_key.strip()
                    .replace("\n", "")
                    .replace("\r", "")
                    .replace(" ", "")
                )
                decoded = base64.b64decode(clean_b64).decode("utf-8")
                sa_info = json.loads(decoded)
                self._credentials = service_account.Credentials.from_service_account_info(
                    sa_info,
                    scopes=["https://www.googleapis.com/auth/cloud-platform"],
                )
                return fsspec.filesystem(
                    "gcs",
                    project=self._credentials.project_id,
                    token=self._credentials,
                )
            except Exception as e:
                raise StorageConfigurationError(
                    f"Failed to initialise GCS filesystem for {self.storage_uri}: {e}"
                ) from e

        if self._protocol in ("s3", "s3a"):
            try:
                return fsspec.filesystem("s3", **self._s3_options())
            except Exception as e:
                raise StorageConfigurationError(
                    f"Failed to initialise S3 filesystem for {self.storage_uri}: {e}"
                ) from e

        return fsspec.filesystem("file")

    def _s3_options(self) -> dict:
        """s3fs kwargs from the STORAGE_SERVICE_* settings.

        Only set values are passed, so with none configured s3fs uses
        botocore's default credential chain (instance roles, etc.).
        """
        options: dict = {}
        if self._s3_access_key:
            options["key"] = self._s3_access_key
        if self._s3_secret_key:
            options["secret"] = self._s3_secret_key
        if self._s3_region:
            options["client_kwargs"] = {"region_name": self._s3_region}
        if self._s3_endpoint:
            options["endpoint_url"] = self._s3_endpoint
            # Self-hosted stores (SeaweedFS, MinIO, Ceph) have no per-bucket DNS.
            options["config_kwargs"] = {"s3": {"addressing_style": "path"}}
        return options

    # ------------------------------------------------------------------
    # Internal path resolution
    # ------------------------------------------------------------------

    def _full_path(self, relative_path: str) -> str:
        """Prepend bucket/root to a relative storage path if needed."""
        if self._protocol == "gcs":
            return f"{self._bucket_or_root}/{relative_path}"
        if self._protocol in ("s3", "s3a"):
            return f"{self._bucket_or_root}/{relative_path}"
        # file://
        root = self._bucket_or_root or self.storage_path
        return str(Path(root) / relative_path)

    # ------------------------------------------------------------------
    # Legacy compatibility: path builder for sources
    # ------------------------------------------------------------------

    def get_file_path(self, organization_id: str, source_id: str, filename: str) -> str:
        """Generate file path for multi-tenant source storage (legacy).

        For the local filesystem backend the per-org directory is created here
        so the legacy ``save_file`` API (which uses fsspec's plain ``open``)
        can write the file directly. Cloud backends create directories
        implicitly on PUT, so we skip the mkdir there.
        """
        relative = f"{organization_id}/{source_id}_{filename}"
        full_path = self._full_path(relative)
        if self._protocol == "file":
            storage_dir = Path(self._bucket_or_root or self.storage_path) / organization_id
            storage_dir.mkdir(parents=True, exist_ok=True)
            return str(storage_dir / f"{source_id}_{filename}")
        return full_path

    def _storage_root_parts(self) -> list:
        """Path segments of the bucket (cloud) or root directory (local)."""
        root = str(self._bucket_or_root or self.storage_path or "")
        return [p for p in PurePosixPath(root).parts if p not in ("", "/")]

    def resolve_org_scoped_path(self, file_path: str, organization_id: str) -> str:
        """Return ``file_path`` only if it sits inside ``organization_id``'s prefix.

        Stored paths are ``{bucket_or_root}/{org_id}/{file}``; rows written
        before the bucket was prepended may start at the org id. Anything else
        is refused, so a path that was tampered with cannot name a file outside
        the organization's own prefix.
        """
        if not organization_id:
            raise ValueError("Cannot resolve a storage path without an organization")

        parts = [p for p in PurePosixPath(file_path or "").parts if p not in ("", "/")]
        if ".." in parts:
            raise ValueError("Storage path is not inside the organization's prefix")

        root_parts = self._storage_root_parts()
        if root_parts and parts[: len(root_parts)] == root_parts:
            parts = parts[len(root_parts) :]

        if not parts or parts[0] != str(organization_id):
            raise ValueError("Storage path is not inside the organization's prefix")

        return file_path

    def _get_local_path(self, file_path: str) -> str:
        """Convert cloud storage path to local storage path (legacy helper).

        The remainder after the bucket segment is treated as relative even when
        it starts with ``/``: joining an absolute segment would otherwise
        discard the storage root and name any file on disk.
        """
        if self.use_cloud_storage and "/" in file_path:
            path_parts = file_path.split("/", 1)
            if len(path_parts) > 1:
                root = Path(self.storage_path).resolve()
                candidate = (root / path_parts[1].lstrip("/")).resolve()
                if candidate != root and root not in candidate.parents:
                    raise ValueError("Storage path escapes the local storage root")
                return str(candidate)
        return file_path

    # ------------------------------------------------------------------
    # Domain-scoped path builders
    # ------------------------------------------------------------------

    def get_source_path(self, organization_id: str, source_id: str, filename: str) -> str:
        """Legacy: {org_id}/{source_id}_{filename}. Alias of get_file_path."""
        return self.get_file_path(organization_id, source_id, filename)

    def get_attachment_prefix(
        self,
        organization_id: str,
        entity_type: str,
        entity_id: str,
        file_id: str,
    ) -> str:
        """Return the attachments/ prefix for a specific file entity."""
        return f"attachments/{organization_id}/{entity_type}/{entity_id}/{file_id}"

    def get_attachment_original_path(
        self,
        organization_id: str,
        entity_type: str,
        entity_id: str,
        file_id: str,
        filename: str,
    ) -> str:
        """{prefix}/original{ext}  — ext derived from filename, '.bin' if none."""
        suffix = Path(filename).suffix or ".bin"
        prefix = self.get_attachment_prefix(organization_id, entity_type, entity_id, file_id)
        return f"{prefix}/original{suffix}"

    def get_attachment_thumbnail_path(
        self,
        organization_id: str,
        entity_type: str,
        entity_id: str,
        file_id: str,
        size: int,
    ) -> str:
        """{prefix}/thumb-{size}.webp"""
        prefix = self.get_attachment_prefix(organization_id, entity_type, entity_id, file_id)
        return f"{prefix}/thumb-{size}.webp"

    @staticmethod
    def get_branding_path(organization_id: str, filename: str) -> str:
        """branding/{org_id}/{filename} — per-org white-label assets.

        ``filename`` is built by the branding service from a fixed vocabulary
        ("favicon.png", "fonts/inria-sans-400.ttf"), never from user input, so
        a caller cannot traverse out of the organization's prefix.
        """
        return f"branding/{organization_id}/{filename}"

    @staticmethod
    def get_owasp_content_path(cache_key: str) -> str:
        """owasp/{cache_key}.json — shared (not org-scoped) cache of parsed OWASP sections.

        Unlike the other path builders on this class, deliberately not
        org-scoped: OWASP report content is shared static reference data, not
        per-tenant data. ``cache_key`` is a versioned key (schema version +
        framework + report-URL hash, see ``services/owasp.py``), not a bare
        framework id, so a report URL change naturally lands at a new path.
        """
        return f"owasp/{cache_key}.json"

    # ------------------------------------------------------------------
    # Streaming primitives
    # ------------------------------------------------------------------

    async def put_object_streaming(
        self,
        source: AsyncIterator[bytes],
        dest_path: str,
        content_type: str,
    ) -> tuple:
        """Stream bytes to storage and return (storage_path, sha256_hex).

        Chunks are forwarded directly to the fsspec write stream so the full
        body never resides in Python memory as a single buffer.
        """
        full_path = self._full_path(dest_path)

        # Ensure parent directory exists (relevant for file:// backend)
        if self._protocol == "file":
            Path(full_path).parent.mkdir(parents=True, exist_ok=True)

        sha256 = hashlib.sha256()

        try:
            with self.fs.open(full_path, "wb") as f:
                async for chunk in source:
                    if chunk:
                        f.write(chunk)
                        sha256.update(chunk)
        except Exception as e:
            # Attempt cleanup on error
            try:
                self.fs.rm(full_path)
            except Exception:
                pass
            raise e

        return dest_path, sha256.hexdigest()

    def put_object_bytes(
        self,
        content: bytes,
        dest_path: str,
        content_type: str,  # noqa: ARG002 — kept for parity with put_object_streaming
    ) -> tuple:
        """Synchronously write ``content`` to storage and return ``(storage_path, sha256_hex)``.

        Synchronous sibling of :meth:`put_object_streaming`.  Use this when the
        bytes are already fully materialised in memory (e.g.  base64-decoded
        sanitiser output that we want to externalise from a JSONB column) and
        the caller is on a sync code path that already has an event loop
        running on its thread — creating a second loop with
        ``asyncio.new_event_loop().run_until_complete(...)`` would raise
        ``RuntimeError: Cannot run the event loop while another loop is
        running``.

        ``content_type`` is accepted for signature parity but is not stored
        here; the caller persists it in the ``File`` metadata row.
        """
        full_path = self._full_path(dest_path)

        if self._protocol == "file":
            Path(full_path).parent.mkdir(parents=True, exist_ok=True)

        sha256 = hashlib.sha256()
        sha256.update(content)

        try:
            with self.fs.open(full_path, "wb") as f:
                f.write(content)
        except Exception:
            try:
                self.fs.rm(full_path)
            except Exception:
                pass
            raise

        return dest_path, sha256.hexdigest()

    def put_object_chunks(
        self,
        chunks: Iterable[bytes],
        dest_path: str,
    ) -> tuple:
        """Synchronously write ``chunks`` to storage; return ``(storage_path, sha256_hex, size)``.

        Synchronous sibling of :meth:`put_object_streaming`, for a sync producer
        too large to hold in memory (a Celery job writing an export).
        """
        full_path = self._full_path(dest_path)

        if self._protocol == "file":
            Path(full_path).parent.mkdir(parents=True, exist_ok=True)

        sha256 = hashlib.sha256()
        size = 0
        try:
            with self.fs.open(full_path, "wb") as f:
                for chunk in chunks:
                    if chunk:
                        f.write(chunk)
                        sha256.update(chunk)
                        size += len(chunk)
        except Exception:
            try:
                self.fs.rm(full_path)
            except Exception:
                pass
            raise

        return dest_path, sha256.hexdigest(), size

    def iter_object(self, path: str) -> Iterator[bytes]:
        """Yield ``path``'s bytes in chunks, synchronously. Raises ``FileNotFoundError``."""
        with self.fs.open(self._full_path(path), "rb") as f:
            while chunk := f.read(CHUNK_SIZE):
                yield chunk

    def object_exists(self, path: str) -> bool:
        return self.fs.exists(self._full_path(path))

    def remove_object(self, path: str) -> bool:
        """Delete ``path``, synchronously. False when it was already gone; other errors raise."""
        try:
            self.fs.rm(self._full_path(path))
        except FileNotFoundError:
            return False
        return True

    async def put_object_bytes_async(
        self,
        content: bytes,
        dest_path: str,
        content_type: str,
    ) -> tuple:
        """Async wrapper around :meth:`put_object_bytes` for callers on the event loop."""
        return await anyio.to_thread.run_sync(
            lambda: self.put_object_bytes(content, dest_path, content_type)
        )

    def get_object_bytes(self, dest_path: str) -> Optional[bytes]:
        """Synchronously read ``dest_path`` and return its bytes, or ``None`` if missing."""
        full_path = self._full_path(dest_path)
        try:
            with self.fs.open(full_path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None
        except Exception as e:
            logger.warning(f"Error reading object bytes for {dest_path}: {e}")
            return None

    async def get_object_stream(self, path: str) -> AsyncIterator[bytes]:
        """Yield chunks from storage asynchronously."""
        full_path = self._full_path(path)

        async def _generate():
            loop = asyncio.get_event_loop()
            with self.fs.open(full_path, "rb") as f:
                while True:
                    chunk = await loop.run_in_executor(None, f.read, CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk

        return _generate()

    async def generate_presigned_url(
        self,
        path: str,
        expires_in: int = 300,
        response_disposition: Optional[str] = None,
    ) -> str:
        """Return a presigned URL for direct client download.

        Dispatches by backend protocol:
          - gcs  → google.cloud.storage V4 signed URL (service-account JSON key)
          - s3   → boto3 presigned_url (stub — raises NotSupportedError)
          - file → raises NotSupportedError (caller falls back to StreamingResponse)
        """
        # Cloud Storage signing is synchronous; offload to threadpool
        return await anyio.to_thread.run_sync(
            lambda: self.presigned_url(path, expires_in, response_disposition)
        )

    def presigned_url(
        self,
        path: str,
        expires_in: int = 300,
        response_disposition: Optional[str] = None,
    ) -> str:
        """Synchronous :meth:`generate_presigned_url`, for code already off the event loop."""
        if self._protocol == "gcs":
            return self._gcs_presigned_url(path, expires_in, response_disposition)
        if self._protocol in ("s3", "s3a"):
            # TODO: sign with s3fs (``self.fs.sign``) once a deployment needs direct S3 downloads.
            raise NotSupportedError("S3 presigned URLs not yet implemented")
        raise NotSupportedError("Local filesystem does not support presigned URLs")

    def _gcs_presigned_url(
        self,
        path: str,
        expires_in: int,
        response_disposition: Optional[str],
    ) -> str:
        """Generate a GCS V4 signed URL using the service-account JSON key."""
        if not self.service_account_key:
            raise NotSupportedError("GCS presigned URLs require STORAGE_SERVICE_ACCOUNT_KEY")

        gcs_storage = importlib.import_module("google.cloud.storage")
        clean_b64 = (
            self.service_account_key.strip().replace("\n", "").replace("\r", "").replace(" ", "")
        )
        decoded = base64.b64decode(clean_b64).decode("utf-8")
        sa_info = json.loads(decoded)

        client = gcs_storage.Client.from_service_account_info(sa_info)
        bucket = client.bucket(self._bucket_or_root)
        blob = bucket.blob(path)

        kwargs = {
            "version": "v4",
            "expiration": datetime.timedelta(seconds=expires_in),
            "method": "GET",
        }
        if response_disposition:
            kwargs["response_disposition"] = response_disposition

        return blob.generate_signed_url(**kwargs)

    async def delete_object(self, path: str) -> bool:
        """Delete an object from storage. Returns True on success."""
        return await self.delete_file(self._full_path(path))

    # ------------------------------------------------------------------
    # Legacy API (unchanged — Source/DocumentHandler callers)
    # ------------------------------------------------------------------

    async def save_file(self, content: bytes, file_path: str) -> str:
        """Save file content to storage (legacy full-buffer API)."""

        def _write() -> str:
            with self.fs.open(file_path, "wb") as f:
                f.write(content)
            return file_path

        return await anyio.to_thread.run_sync(_write)

    async def get_file(self, file_path: str) -> bytes:
        """Retrieve file content from storage with hybrid lookup."""

        def _read() -> bytes:
            if self.use_cloud_storage:
                try:
                    with self.fs.open(file_path, "rb") as f:
                        return f.read()
                except FileNotFoundError:
                    logger.debug(f"File not found in cloud storage, checking local: {file_path}")
                except Exception as e:
                    logger.warning(f"Error accessing cloud storage for {file_path}: {e}")

            local_path = self._get_local_path(file_path)
            if os.path.exists(local_path):
                try:
                    with open(local_path, "rb") as f:
                        return f.read()
                except Exception as e:
                    logger.error(f"Error reading local file {local_path}: {e}")

            raise FileNotFoundError(f"File not found in cloud or local storage: {file_path}")

        return await anyio.to_thread.run_sync(_read)

    async def delete_file(self, file_path: str) -> bool:
        """Delete file from storage."""

        def _rm() -> bool:
            try:
                self.fs.rm(file_path)
                return True
            except Exception:
                return False

        return await anyio.to_thread.run_sync(_rm)

    def file_exists(self, file_path: str) -> bool:
        """Check if file exists in storage with hybrid lookup."""
        if self.use_cloud_storage:
            try:
                if self.fs.exists(file_path):
                    return True
            except Exception as e:
                logger.warning(f"Error checking cloud storage for {file_path}: {e}")

        local_path = self._get_local_path(file_path)
        if os.path.exists(local_path):
            return True

        return False

    def get_file_size(self, file_path: str) -> Optional[int]:
        """Get file size in bytes with hybrid lookup."""
        if self.use_cloud_storage:
            try:
                size = self.fs.size(file_path)
                if size is not None:
                    return size
            except Exception as e:
                logger.warning(f"Error getting file size from cloud storage for {file_path}: {e}")

        local_path = self._get_local_path(file_path)
        if os.path.exists(local_path):
            try:
                return os.path.getsize(local_path)
            except Exception as e:
                logger.error(f"Error getting local file size for {local_path}: {e}")

        return None

    async def migrate_file_to_cloud(self, file_path: str) -> bool:
        """Migrate a file from local storage to cloud storage (legacy helper)."""
        if not self.use_cloud_storage:
            logger.warning("Cloud storage not configured, cannot migrate file")
            return False

        local_path = self._get_local_path(file_path)
        if not os.path.exists(local_path):
            logger.warning(f"Local file not found for migration: {local_path}")
            return False

        try:
            with open(local_path, "rb") as f:
                content = f.read()
            await self.save_file(content, file_path)
            if self.fs.exists(file_path):
                return True
            return False
        except Exception as e:
            logger.error(f"Error migrating file {local_path} to cloud storage: {e}")
            return False
