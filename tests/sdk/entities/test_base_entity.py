import json
import logging
import os
from enum import Enum
from typing import ClassVar, Optional
from unittest.mock import MagicMock, patch

import pytest
from requests.exceptions import HTTPError

from rhesis.sdk.clients import HTTPStatus
from rhesis.sdk.config import DEFAULT_API_TIMEOUT, backend_headers
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.errors import RhesisAPIError

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


class TestEndpoint(Enum):
    __test__ = False
    TEST = "test"


class TestEntity(BaseEntity):
    __test__ = False
    endpoint: ClassVar[TestEndpoint] = TestEndpoint.TEST

    name: str
    description: str
    id: Optional[int] = None


@pytest.fixture
def test_entity():
    return TestEntity(name="Test", description="Test", id=1)


@pytest.fixture
def test_entity_without_id():
    return TestEntity(name="Test", description="Test", id=None)


@patch("requests.request")
def test_delete_by_id(mock_request, test_entity):
    record_id = 1
    test_entity = test_entity
    test_entity._delete(record_id)
    mock_request.assert_called_once_with(
        method="DELETE",
        url="http://test:8000/test/1",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json=None,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Mock not found error response
    mock_response = MagicMock()
    mock_response.status_code = HTTPStatus.NOT_FOUND

    http_error = HTTPError("404 Not Found")
    http_error.response = mock_response
    mock_request.side_effect = http_error

    record_id = 1
    entity = TestEntity(name="Test", description="Test", id=1)
    result = entity._delete(record_id)
    assert result is False


@patch("requests.request")
def test_push_with_id(mock_request, test_entity):
    """id addresses the resource in the URL and is left out of the body — the backend owns it."""
    test_entity.push()
    mock_request.assert_called_once_with(
        method="PUT",
        url="http://test:8000/test/1",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json={"name": "Test", "description": "Test"},
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )


@patch("requests.request")
def test_push_without_id(mock_request, test_entity_without_id):
    test_entity_without_id.push()
    mock_request.assert_called_once_with(
        method="POST",
        url="http://test:8000/test",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json={"name": "Test", "description": "Test"},
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )


@patch("requests.request")
def test_pull_by_id(mock_request, test_entity):
    mock_request.return_value.json.return_value = {
        "id": 1,
        "name": "Test",
        "description": "Test",
    }
    test_entity._pull(1)
    mock_request.assert_called_once_with(
        method="GET",
        url="http://test:8000/test/1",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json=None,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )


class TestHandleHttpErrorsSecurity:
    """Verify that handle_http_errors never leaks credentials."""

    API_KEY = "rh-SUPER_SECRET_KEY_12345"

    def _make_http_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.content = b"Internal Server Error"
        mock_response.request = MagicMock()
        mock_response.request.url = "http://test:8000/test/1"
        mock_response.request.method = "POST"
        mock_response.request.headers = {
            **backend_headers(f"{self.API_KEY}"),
            "Content-Type": "application/json",
        }
        mock_response.request.body = b'{"auth_token": "secret-token-value"}'
        error = HTTPError("500 Server Error", response=mock_response)
        return error

    def test_no_api_key_in_logs(self, caplog):
        """Authorization header must never appear in log output."""

        @handle_http_errors
        def failing_method(self_arg):
            raise self._make_http_error()

        with caplog.at_level(logging.ERROR, logger="rhesis.sdk.entities.base_entity"):
            with pytest.raises(RhesisAPIError):
                failing_method(None)

        full_log = caplog.text
        assert self.API_KEY not in full_log, "API key was leaked in log output"
        assert "Bearer" not in full_log, "Authorization header was leaked in log output"
        assert "auth_token" not in full_log, "Request body was leaked in log output"

    def test_raises_rhesis_api_error(self):
        """handle_http_errors must raise RhesisAPIError, not return None."""

        @handle_http_errors
        def failing_method(self_arg):
            raise self._make_http_error()

        with pytest.raises(RhesisAPIError) as exc_info:
            failing_method(None)

        assert exc_info.value.status_code == 500
        assert exc_info.value.response_content == "Internal Server Error"

    def test_a_refusal_says_why_and_what_to_do(self):
        error = self._make_http_error()
        detail = {"code": "kept_in_file", "message": "Kept in plans.yaml.", "fix": "Edit it."}
        error.response.content = json.dumps({"detail": detail}).encode()

        @handle_http_errors
        def failing_method(self_arg):
            raise error

        with pytest.raises(RhesisAPIError, match="Kept in plans.yaml. Edit it."):
            failing_method(None)

    def test_preserves_original_exception(self):
        """RhesisAPIError must chain from the original HTTPError."""

        @handle_http_errors
        def failing_method(self_arg):
            raise self._make_http_error()

        with pytest.raises(RhesisAPIError) as exc_info:
            failing_method(None)

        assert isinstance(exc_info.value.__cause__, HTTPError)


class TestHandleHttpErrorsProjectHint:
    """A 403 on a request scoped to a project says where the project came from."""

    PROJECT_ID = "6f1a3c2e-0000-4000-8000-000000000001"

    def _raise(self, status_code: int, detail: str, project_id: Optional[str] = None):
        mock_response = MagicMock()
        mock_response.status_code = status_code
        mock_response.content = f'{{"detail": "{detail}"}}'.encode()
        mock_response.request = MagicMock()
        mock_response.request.headers = {"X-Project-Id": project_id} if project_id else {}

        @handle_http_errors
        def failing_method(self_arg):
            raise HTTPError(f"{status_code} Client Error", response=mock_response)

        with pytest.raises(RhesisAPIError) as exc_info:
            failing_method(None)
        return str(exc_info.value)

    def test_forbidden_names_the_project_setting(self):
        message = self._raise(
            403, f"User is not a member of project {self.PROJECT_ID}", self.PROJECT_ID
        )

        assert f"User is not a member of project {self.PROJECT_ID}" in message
        assert "RHESIS_PROJECT_ID" in message

    def test_forbidden_without_a_project_has_no_hint(self):
        assert "RHESIS_PROJECT_ID" not in self._raise(403, "Forbidden")

    def test_other_errors_have_no_hint(self):
        assert "RHESIS_PROJECT_ID" not in self._raise(404, "Not found", self.PROJECT_ID)

    def test_names_the_project_the_request_sent(self, monkeypatch):
        # Config can differ from what a request was built with; the hint follows the request.
        monkeypatch.setenv("RHESIS_PROJECT_ID", "some-other-project")

        assert self.PROJECT_ID in self._raise(403, "Forbidden", self.PROJECT_ID)


class CsvEntity(BaseEntity):
    name: str
    description: Optional[str] = None


def test_from_csv_reads_utf8_bom(tmp_path):
    """Excel saves "CSV UTF-8" files with a byte order mark."""
    path = tmp_path / "entity.csv"
    path.write_text("name,description\nJosé,café\n", encoding="utf-8-sig")

    entity = CsvEntity.from_csv(str(path))

    assert entity.name == "José"
    assert entity.description == "café"


def test_csv_round_trip_keeps_non_ascii_text(tmp_path):
    path = tmp_path / "entity.csv"
    entity = CsvEntity(name="José", description="日本語")

    entity.to_csv(str(path))

    assert path.read_bytes().decode("utf-8").splitlines()[1] == "José,日本語"
    assert CsvEntity.from_csv(str(path)) == entity
