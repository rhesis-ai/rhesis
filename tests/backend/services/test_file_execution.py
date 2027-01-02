"""Files in a test run: a test's own are sent to the endpoint, the endpoint's are stored."""

import base64
from unittest.mock import MagicMock, patch
from uuid import uuid4

from rhesis.backend.app.services.endpoint.files import load_test_files
from rhesis.backend.jobs.execution.executors.results import (
    _is_safe_attachment_storage_path,
    _store_output_files,
)


class TestOutputFileCapture:
    """Test that output files from endpoint responses are stored."""

    @staticmethod
    def _patched_storage(monkeypatch_target: str = "StorageService"):
        """Yield a mock StorageService whose put_object_bytes is a sync MagicMock.

        Returning a sync mock for ``put_object_bytes`` is the regression
        guard for the old bug: if anyone ever swaps this back to
        ``put_object_streaming`` we'd see an unexpected coroutine here.
        """
        mock_storage = MagicMock()
        mock_storage.put_object_bytes = MagicMock(return_value=("safe/path.bin", "abc123"))
        mock_storage.get_attachment_original_path = MagicMock(return_value="safe/path.bin")
        return mock_storage

    def test_extract_and_store_output_files(self):
        """Path B (base64 bytes) calls sync put_object_bytes and creates a File row."""
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        user_id = str(uuid4())

        file_content = b"generated output content"
        output_files = [
            {
                "filename": "output.txt",
                "content_type": "application/octet-stream",
                "data": base64.b64encode(file_content).decode("ascii"),
            }
        ]

        mock_storage = self._patched_storage()

        with (
            patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud,
            patch(
                "rhesis.backend.app.services.storage_service.StorageService",
                return_value=mock_storage,
            ),
        ):
            _store_output_files(db, result_id, output_files, org_id, user_id)

            mock_storage.put_object_bytes.assert_called_once()
            stored = mock_storage.put_object_bytes.call_args.kwargs
            assert stored["content"] == file_content
            assert stored["content_type"] == "application/octet-stream"
            mock_file_crud.create_file.assert_called_once()
            call_args = mock_file_crud.create_file.call_args
            file_create = call_args[0][1]
            assert file_create.filename == "output.txt"
            assert file_create.entity_id == result_id
            assert file_create.entity_type == "TestResult"
            assert file_create.size_bytes == len(file_content)
            # The sync sibling carries (path, hash) straight back into the
            # File row — the test would have crashed under the old code
            # because it created a second event loop.
            assert file_create.storage_path == "safe/path.bin"
            assert file_create.content_hash == "abc123"

    def test_no_output_files_noop(self):
        """When processed_result has no 'output_files', no File records created."""
        db = MagicMock()

        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            # Empty list
            _store_output_files(db, uuid4(), [], str(uuid4()), str(uuid4()))
            mock_file_crud.create_file.assert_not_called()

    def test_output_files_invalid_base64_skipped(self):
        """Invalid base64 in output_files is skipped gracefully."""
        db = MagicMock()

        output_files = [
            {
                "filename": "bad.txt",
                "data": "not-valid-base64!!!",
            }
        ]

        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            # Should not raise
            _store_output_files(db, uuid4(), output_files, str(uuid4()), str(uuid4()))
            mock_file_crud.create_file.assert_not_called()

    def test_output_files_not_list_skipped(self):
        """Non-list output_files value is skipped."""
        db = MagicMock()

        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            _store_output_files(db, uuid4(), "not a list", str(uuid4()), str(uuid4()))
            mock_file_crud.create_file.assert_not_called()


# ---------------------------------------------------------------------------
# Path A security: caller-controlled storage_path must be validated
# ---------------------------------------------------------------------------


class TestIsSafeAttachmentStoragePath:
    """``_is_safe_attachment_storage_path`` is the trust boundary between
    endpoint-supplied ``storage_path`` and what ``/files/{id}/content`` will
    later sign with backend credentials. Tighten these tests carefully; a
    regression here is a cross-tenant disclosure bug.
    """

    ORG = "11111111-1111-1111-1111-111111111111"
    TR = uuid4()

    def _expected_prefix(self) -> str:
        return f"attachments/{self.ORG}/TestResult/{self.TR}/"

    def test_accepts_path_under_expected_prefix(self):
        good = self._expected_prefix() + "abcd/original.bin"
        assert _is_safe_attachment_storage_path(good, self.ORG, self.TR) is True

    def test_rejects_none_or_non_string(self):
        assert _is_safe_attachment_storage_path(None, self.ORG, self.TR) is False
        assert _is_safe_attachment_storage_path(123, self.ORG, self.TR) is False  # type: ignore[arg-type]

    def test_rejects_when_organization_id_missing(self):
        good = "attachments/x/TestResult/y/abcd/original.bin"
        assert _is_safe_attachment_storage_path(good, None, self.TR) is False
        assert _is_safe_attachment_storage_path(good, "", self.TR) is False

    def test_rejects_absolute_paths(self):
        assert _is_safe_attachment_storage_path("/etc/passwd", self.ORG, self.TR) is False

    def test_rejects_backslashes(self):
        bad = self._expected_prefix().replace("/", "\\") + "abcd\\original.bin"
        assert _is_safe_attachment_storage_path(bad, self.ORG, self.TR) is False

    def test_rejects_scheme_qualified_uri(self):
        for u in (
            "file:///etc/passwd",
            "gs://bucket/object",
            "s3://bucket/object",
            "https://evil.example.com/x",
        ):
            assert _is_safe_attachment_storage_path(u, self.ORG, self.TR) is False, u

    def test_rejects_traversal_segments(self):
        traversals = [
            self._expected_prefix() + "../other-org/secret.bin",
            self._expected_prefix() + "./shady.bin",
            self._expected_prefix() + "x//double-slash.bin",
        ]
        for p in traversals:
            assert _is_safe_attachment_storage_path(p, self.ORG, self.TR) is False, p

    def test_rejects_other_org_or_entity_prefix(self):
        bad_org = f"attachments/{uuid4()}/TestResult/{self.TR}/abcd/original.bin"
        bad_entity = f"attachments/{self.ORG}/TestResult/{uuid4()}/abcd/original.bin"
        bad_kind = f"attachments/{self.ORG}/Test/{self.TR}/abcd/original.bin"
        for p in (bad_org, bad_entity, bad_kind):
            assert _is_safe_attachment_storage_path(p, self.ORG, self.TR) is False, p


class TestStoreOutputFilesPathA:
    """Path A trust-boundary tests: signed_url + storage_path must come from us."""

    def _good_payload(self, org_id: str, tr_id) -> dict:
        return {
            "filename": "spec.pdf",
            "content_type": "application/pdf",
            "size_bytes": 1234,
            "content_hash": "deadbeef" * 8,
            "signed_url": "https://signed.example.test/x",
            "storage_path": (f"attachments/{org_id}/TestResult/{tr_id}/abcd/original.pdf"),
        }

    def test_accepts_safe_storage_path(self):
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        user_id = str(uuid4())

        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            _store_output_files(
                db,
                result_id,
                [self._good_payload(org_id, result_id)],
                org_id,
                user_id,
            )

            mock_file_crud.create_file.assert_called_once()
            file_create = mock_file_crud.create_file.call_args[0][1]
            assert file_create.storage_path == self._good_payload(org_id, result_id)["storage_path"]
            assert file_create.content_hash == "deadbeef" * 8

    def test_rejects_cross_org_storage_path(self):
        """The classic disclosure attempt — an endpoint registers a path
        in a different org. Must be dropped without ``create_file``."""
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        other_org = str(uuid4())
        user_id = str(uuid4())

        payload = self._good_payload(other_org, result_id)
        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            _store_output_files(db, result_id, [payload], org_id, user_id)
            mock_file_crud.create_file.assert_not_called()

    def test_rejects_traversal_storage_path(self):
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        user_id = str(uuid4())

        payload = self._good_payload(org_id, result_id)
        payload["storage_path"] = (
            f"attachments/{org_id}/TestResult/{result_id}/../../other-org/private.bin"
        )
        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            _store_output_files(db, result_id, [payload], org_id, user_id)
            mock_file_crud.create_file.assert_not_called()

    def test_rejects_absolute_storage_path(self):
        db = MagicMock()
        result_id = uuid4()
        org_id = str(uuid4())
        user_id = str(uuid4())

        payload = self._good_payload(org_id, result_id)
        payload["storage_path"] = "/etc/passwd"
        with patch("rhesis.backend.jobs.execution.executors.results.file_crud") as mock_file_crud:
            _store_output_files(db, result_id, [payload], org_id, user_id)
            mock_file_crud.create_file.assert_not_called()


# ---------------------------------------------------------------------------
# load_test_files
# ---------------------------------------------------------------------------


class TestLoadTestFiles:
    """It reads ``File`` rows only: the text was extracted at upload."""

    def _make_db_file(
        self,
        *,
        filename="deck.pdf",
        content_type="application/pdf",
        storage_path="attachments/abc",
        extracted_text="hi",
    ):
        f = MagicMock()
        f.id = uuid4()
        f.filename = filename
        f.content_type = content_type
        f.size_bytes = 1234
        f.content_hash = "deadbeef" * 8
        f.storage_path = storage_path
        f.extracted_text = extracted_text
        f.position = 0
        return f

    def _load(self, **files):
        with patch("rhesis.backend.app.services.endpoint.files.get_files_for_entity", **files):
            return load_test_files(MagicMock(), uuid4(), str(uuid4()))

    def test_returns_file_references_with_extracted_text(self):
        (file,) = self._load(return_value=[self._make_db_file(extracted_text="Hello world")])

        assert file.extracted_text == "Hello world"
        assert file.filename == "deck.pdf"
        assert file.storage_path == "attachments/abc"

    def test_skips_files_without_storage_path(self):
        """Legacy rows that never made it to object storage are skipped."""
        files = self._load(
            return_value=[
                self._make_db_file(filename="migrated.pdf"),
                self._make_db_file(filename="legacy.pdf", storage_path=None),
            ]
        )

        assert [f.filename for f in files] == ["migrated.pdf"]

    def test_db_failure_returns_empty_list(self):
        """The test still runs, without its files."""
        assert self._load(side_effect=RuntimeError("connection lost")) == []
