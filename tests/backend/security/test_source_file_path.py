"""A Source's stored file path cannot name a file outside its organization.

``source_metadata`` is free-form JSON, and ``file_path`` inside it decides
which object ``GET /sources/{id}/file`` and ``POST /sources/{id}/extract``
read. These tests cover the three places that keep it honest: the create and
update routes drop a client-supplied ``file_path``, the read path refuses a
stored path outside the caller's own prefix, and the local-disk fallback
cannot be joined out of the storage root.

``StorageService`` is built without ``__init__`` so the path rules are
exercised on their own, with no settings or fsspec filesystem involved.
"""

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app import schemas
from rhesis.backend.app.services.source import (
    drop_storage_owned_metadata,
    validate_source_for_extraction,
)
from rhesis.backend.app.services.storage_service import StorageService

ORG = "11111111-1111-1111-1111-111111111111"
OTHER_ORG = "22222222-2222-2222-2222-222222222222"


def _storage(protocol: str, bucket_or_root: str, local_path: str = "/var/lib/rhesis/storage"):
    """A StorageService with only the attributes the path rules read."""
    service = object.__new__(StorageService)
    service._protocol = protocol
    service._bucket_or_root = bucket_or_root
    service.storage_path = local_path
    service.use_cloud_storage = protocol in ("gcs", "gs", "s3", "s3a")
    return service


class TestResolveOrgScopedPath:
    """Only paths inside the organization's own prefix survive."""

    def test_accepts_bucket_prefixed_path(self):
        service = _storage("gcs", "rhesis-bucket")
        path = f"rhesis-bucket/{ORG}/{uuid.uuid4()}_report.pdf"
        assert service.resolve_org_scoped_path(path, ORG) == path

    def test_accepts_local_absolute_path(self):
        service = _storage("file", "/var/lib/rhesis/storage")
        path = f"/var/lib/rhesis/storage/{ORG}/{uuid.uuid4()}_report.pdf"
        assert service.resolve_org_scoped_path(path, ORG) == path

    def test_accepts_legacy_path_without_bucket(self):
        """Rows written before the bucket was prepended start at the org id."""
        service = _storage("gcs", "rhesis-bucket")
        path = f"{ORG}/{uuid.uuid4()}_report.pdf"
        assert service.resolve_org_scoped_path(path, ORG) == path

    @pytest.mark.parametrize(
        "path",
        [
            "x//proc/self/environ",
            "rhesis-bucket//etc/passwd",
            "/etc/passwd",
            "/proc/self/environ",
            f"rhesis-bucket/{ORG}/../../etc/passwd",
            f"{ORG}/../{OTHER_ORG}/secret.pdf",
            f"rhesis-bucket/{OTHER_ORG}/secret.pdf",
            f"{OTHER_ORG}/secret.pdf",
            "",
        ],
    )
    def test_refuses_path_outside_the_organization(self, path):
        service = _storage("gcs", "rhesis-bucket")
        with pytest.raises(ValueError):
            service.resolve_org_scoped_path(path, ORG)

    def test_refuses_without_an_organization(self):
        service = _storage("gcs", "rhesis-bucket")
        with pytest.raises(ValueError):
            service.resolve_org_scoped_path(f"rhesis-bucket/{ORG}/f.pdf", "")


class TestLocalFallbackPath:
    """The hybrid local lookup stays under the local storage root."""

    def test_strips_bucket_and_joins_under_root(self, tmp_path):
        service = _storage("gcs", "rhesis-bucket", str(tmp_path))
        local = service._get_local_path(f"rhesis-bucket/{ORG}/report.pdf")
        assert local == str(tmp_path.resolve() / ORG / "report.pdf")

    @pytest.mark.parametrize(
        "path",
        [
            "x//proc/self/environ",
            "rhesis-bucket//etc/passwd",
            "rhesis-bucket//proc/self/environ",
        ],
    )
    def test_an_absolute_segment_stays_under_the_root(self, tmp_path, path):
        """Joining an absolute segment would otherwise name any file on disk."""
        service = _storage("gcs", "rhesis-bucket", str(tmp_path))
        local = Path(service._get_local_path(path))
        assert tmp_path.resolve() in local.parents

    @pytest.mark.parametrize(
        "path",
        [
            "rhesis-bucket/../../../etc/passwd",
            f"rhesis-bucket/{ORG}/../../../../etc/passwd",
        ],
    )
    def test_refuses_to_climb_out_of_the_storage_root(self, tmp_path, path):
        service = _storage("gcs", "rhesis-bucket", str(tmp_path))
        with pytest.raises(ValueError):
            service._get_local_path(path)


class TestDropStorageOwnedMetadata:
    """Create and update never take a file path from the caller."""

    def test_drops_file_path_from_create(self):
        source = schemas.SourceCreate(
            title="t", source_metadata={"file_path": "x//proc/self/environ", "url": "u"}
        )
        cleaned = drop_storage_owned_metadata(source)
        assert "file_path" not in cleaned.source_metadata

    def test_keeps_the_rest_of_the_metadata(self):
        """The app sends source_metadata={'url': ...} when adding a source."""
        source = schemas.SourceCreate(
            title="t", source_metadata={"file_path": "/etc/passwd", "url": "https://example.com"}
        )
        cleaned = drop_storage_owned_metadata(source)
        assert cleaned.source_metadata == {"url": "https://example.com"}

    def test_drops_file_path_from_update(self):
        source = schemas.SourceUpdate(source_metadata={"file_path": "/etc/passwd"})
        assert drop_storage_owned_metadata(source).source_metadata == {}

    @pytest.mark.parametrize("metadata", [None, {}, {"url": "https://example.com"}])
    def test_leaves_untouched_metadata_alone(self, metadata):
        source = schemas.SourceCreate(title="t", source_metadata=metadata)
        assert drop_storage_owned_metadata(source).source_metadata == metadata


class TestDeleteSourceIsOrgScoped:
    """Removing a stored file checks its owner, as reading one does."""

    def _handler(self):
        from rhesis.backend.app.services.handlers.document import DocumentHandler

        handler = DocumentHandler()
        handler.storage_service = _storage("gcs", "rhesis-bucket")
        handler.storage_service.delete_file = AsyncMock(return_value=True)
        return handler

    @pytest.mark.asyncio
    async def test_deletes_a_file_inside_the_organization(self):
        handler = self._handler()
        path = f"rhesis-bucket/{ORG}/report.pdf"
        assert await handler.delete_source(path, ORG) is True
        handler.storage_service.delete_file.assert_awaited_once_with(path)

    @pytest.mark.parametrize(
        "path",
        [
            "x//proc/self/environ",
            f"rhesis-bucket/{OTHER_ORG}/secret.pdf",
            "/etc/passwd",
        ],
    )
    @pytest.mark.asyncio
    async def test_refuses_a_file_outside_the_organization(self, path):
        handler = self._handler()
        with pytest.raises(ValueError):
            await handler.delete_source(path, ORG)
        handler.storage_service.delete_file.assert_not_awaited()


class TestValidateSourceForExtraction:
    """The read path refuses a stored path that is not this org's."""

    def _source(self, file_path):
        source = MagicMock()
        source.source_type_id = uuid.uuid4()
        source.source_metadata = {"file_path": file_path}
        return source

    def _run(self, file_path):
        db_source = self._source(file_path)
        with (
            patch(
                "rhesis.backend.app.services.source.source_crud.get_source",
                return_value=db_source,
            ),
            patch(
                "rhesis.backend.app.services.source.type_lookup_crud.get_type_lookup",
                return_value=MagicMock(type_value="Document"),
            ),
            patch(
                "rhesis.backend.app.services.source.StorageService",
                return_value=_storage("gcs", "rhesis-bucket"),
            ),
        ):
            return validate_source_for_extraction(MagicMock(), uuid.uuid4(), ORG, str(uuid.uuid4()))

    def test_returns_a_path_inside_the_organization(self):
        path = f"rhesis-bucket/{ORG}/report.pdf"
        _, resolved = self._run(path)
        assert resolved == path

    @pytest.mark.parametrize(
        "path",
        [
            "x//proc/self/environ",
            f"rhesis-bucket/{OTHER_ORG}/secret.pdf",
            "/etc/passwd",
        ],
    )
    def test_refuses_a_path_outside_the_organization(self, path):
        with pytest.raises(ValueError):
            self._run(path)
