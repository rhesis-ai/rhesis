import os
from enum import Enum
from unittest.mock import MagicMock, patch

import pytest
from requests.exceptions import HTTPError

from rhesis.sdk.clients import HTTPStatus
from rhesis.sdk.config import DEFAULT_API_TIMEOUT, backend_headers
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


class TestEndpoint(Enum):
    __test__ = False
    TEST = "test"


class MockEntity(BaseEntity):
    """Mock entity for testing pull method."""

    id: str
    name: str


class TestBaseCollection(BaseCollection):
    endpoint = TestEndpoint.TEST
    entity_class = MockEntity


def _route(records, pages=True):
    """A list route over ``records``; ``pages=False`` returns them all, whatever is asked."""

    def request(params, **_):
        start = params["skip"] if pages else 0
        end = start + params["limit"] if pages else None
        response = MagicMock()
        response.json.return_value = records[start:end]
        return response

    return request


def _records(count):
    return [{"id": str(n), "name": f"n{n}"} for n in range(count)]


@pytest.mark.parametrize("count, requests_sent", [(0, 1), (99, 1), (100, 2), (250, 3)])
def test_all_reads_every_page(count, requests_sent):
    with patch("requests.request", side_effect=_route(_records(count))) as mock_request:
        found = TestBaseCollection.all()

    assert [entity.id for entity in found] == [str(n) for n in range(count)]
    assert mock_request.call_count == requests_sent


def test_all_sends_the_filter_with_each_page():
    with patch("requests.request", side_effect=_route(_records(150))) as mock_request:
        TestBaseCollection.all(filter="name ne 'x'")

    assert [call.kwargs["params"] for call in mock_request.call_args_list] == [
        {"$filter": "name ne 'x'", "skip": skip, "limit": 100} for skip in (0, 100)
    ]


def test_all_stops_at_the_limit():
    with patch("requests.request", side_effect=_route(_records(500))) as mock_request:
        assert len(TestBaseCollection.all(limit=120)) == 120
        assert mock_request.call_count == 2
        assert len(TestBaseCollection.all(limit=1)) == 1


def test_all_when_records_are_created_while_reading():
    """100 or more new records push already read ones onto the next page."""
    route = _route(_records(250))
    shifted = _route([{"id": f"new{n}", "name": "new"} for n in range(120)] + _records(250))
    responses = [route, shifted, shifted, shifted]
    with patch("requests.request", side_effect=lambda **kw: responses.pop(0)(**kw)):
        found = {entity.id for entity in TestBaseCollection.all()}
    assert {str(n) for n in range(250)} <= found


def test_all_with_a_route_that_does_not_page():
    with patch("requests.request", side_effect=_route(_records(130), pages=False)) as mock_request:
        assert len(TestBaseCollection.all()) == 130
    assert mock_request.call_count == 2


@patch("requests.request")
def test_exists(mock_request):
    TestBaseCollection.exists(10)

    mock_request.assert_called_once_with(
        method="GET",
        url="http://test:8000/test/10",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json=None,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )

    """Test exists method returns False for nonexistent entity."""
    # Mock unprocessable entity error response
    mock_response = MagicMock()
    mock_response.status_code = HTTPStatus.NOT_FOUND

    http_error = HTTPError("404 Not Found")
    http_error.response = mock_response
    mock_request.side_effect = http_error

    result = TestBaseCollection.exists(10)

    assert result is False


def test_pull_raises_error_when_no_id_or_name():
    """Test pull method raises ValueError when neither id nor name is provided."""
    with pytest.raises(ValueError, match="Either id or name must be provided"):
        TestBaseCollection.pull()


@patch("requests.request")
def test_pull_with_name(mock_request):
    """Test pull method makes correct request when name is provided."""
    mock_response = MagicMock()
    mock_response.json.return_value = [{"id": "123", "name": "test-entity"}]
    mock_response.raise_for_status = MagicMock()
    mock_request.return_value = mock_response

    TestBaseCollection.pull(name="test-entity")

    mock_request.assert_called_once_with(
        method="GET",
        url="http://test:8000/test",
        headers={**backend_headers("rh-test-token"), "Content-Type": "application/json"},
        json=None,
        params={"$filter": "tolower(name) eq 'test-entity'"},
        timeout=DEFAULT_API_TIMEOUT,
    )
