"""Errors reported inside a normal response body, not raised."""

import uuid
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from rhesis.backend.app import models
from rhesis.backend.app.error_handlers import public_message
from rhesis.backend.app.quota.enforcement import stream_error_message
from rhesis.backend.app.services import recycle as recycle_service
from rhesis.backend.app.services import test as test_service
from rhesis.backend.app.services import test_set as test_set_service
from rhesis.backend.app.services.explorer.invocation import EndpointInvoker
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError

APP = "rhesis.backend.app"
SQL = "INSERT INTO test_test_set (secret_column)"
DB_ERRORS = [
    OperationalError(SQL, {"p": "secret-param"}, Exception("server closed")),
    IntegrityError(SQL, {"p": "secret-param"}, Exception("duplicate key")),
]


@pytest.mark.parametrize("error", DB_ERRORS)
def test_database_error_becomes_the_generic_message(error):
    assert stream_error_message(error) == public_message(500)


def test_provider_error_keeps_its_text():
    assert stream_error_message(RuntimeError("invalid API key")) == "invalid API key"


@pytest.mark.parametrize("error", DB_ERRORS)
@pytest.mark.parametrize(
    "function",
    [
        test_service.create_test_set_associations,
        test_service.remove_test_set_associations,
        test_set_service.create_test_set_associations,
        test_set_service.remove_test_set_associations,
    ],
)
def test_association_failure_hides_the_database_error(function, error):
    ids = [str(uuid.uuid4()) for _ in range(4)]
    db = Mock(**{"query.side_effect": error})
    result = function(db, ids[0], [ids[1]], ids[2], ids[3])
    assert result["success"] is False
    assert "secret" not in str(result)
    assert SQL not in str(result)


@pytest.mark.parametrize("error", DB_ERRORS)
def test_bulk_restore_hides_the_database_error(error):
    item_id = uuid.uuid4()
    with patch.object(recycle_service, "restore_item_with_cascade", side_effect=error):
        result = recycle_service.bulk_restore_with_cascade(None, models.TestRun, [item_id])
    assert result["failed"] == [{"id": str(item_id), "error": public_message(500)}]


@pytest.mark.parametrize(
    "method,suffix,body",
    [
        ("post", "/parse", {"mapping": {}, "test_type": "Single-Turn"}),
        ("get", "/preview", None),
        ("post", "/confirm", {"name": "x"}),
        ("post", "/remap", None),
        ("delete", "", None),
    ],
)
def test_import_routes_take_only_a_uuid(authenticated_client, method, suffix, body):
    url = "/import/{}" + suffix
    client = authenticated_client
    assert client.request(method, url.format("not-a-uuid"), json=body).status_code == 422
    assert client.request(method, url.format(uuid.uuid4()), json=body).status_code == 404


def _wrapped(error, outer):
    try:
        raise outer from error
    except Exception as e:  # noqa: BLE001
        return e


@pytest.mark.parametrize("error", DB_ERRORS)
def test_wrapped_database_error_becomes_the_generic_message(error):
    wrapped = _wrapped(error, RuntimeError(f"Failed to create tests: {error}"))
    assert stream_error_message(wrapped) == public_message(500)


def test_failed_bulk_create_keeps_its_cause():
    """The generation job relies on it to recognise a database error."""
    cache = Mock(**{"get_or_create_status.side_effect": DB_ERRORS[0]})
    with (
        patch.object(test_service, "_BulkEntityCache", return_value=cache),
        pytest.raises(Exception, match="Failed to create tests") as caught,
    ):
        test_service.bulk_create_tests(Mock(), [], str(uuid.uuid4()), str(uuid.uuid4()))
    assert stream_error_message(caught.value) == public_message(500)


@pytest.mark.parametrize(
    "error_type,expected",
    [("internal_error", public_message(500)), ("network_error", "connection refused")],
)
async def test_explorer_shows_endpoint_errors_but_not_ours(error_type, expected):
    error = EndpointInvocationError("connection refused", error_type=error_type)
    service = Mock(invoke_endpoint=AsyncMock(side_effect=error))
    with (
        patch(f"{APP}.dependencies.get_endpoint_service", return_value=service),
        patch(f"{APP}.database.get_db_with_tenant_variables", MagicMock()),
    ):
        invoker = EndpointInvoker(Mock(info={}), "e", "o", "u", max_concurrency=1)
        assert await invoker.invoke("hi") == ("", expected)
