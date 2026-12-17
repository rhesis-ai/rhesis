"""The oldest SDK a connector may register with: refused below it, and shown on the endpoint."""

import uuid
from unittest.mock import AsyncMock, Mock, patch

import pytest

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.schemas.endpoint import Endpoint
from rhesis.backend.app.services.connector.manager import (
    ConnectionManager,
    RegistrationRejected,
)
from rhesis.backend.app.services.connector.schemas import WebSocketConnectionContext
from rhesis.backend.app.services.connector.sdk_version import needs_sdk_update, sdk_update_reason


@pytest.mark.parametrize(
    "version, needs_update",
    [
        ("0.23.1", True),
        ("0.4.2", True),  # what every SDK sent before it reported its own version
        (None, True),
        (42, True),
        ("not-a-version", True),
        (MIN_TURN_STAMP_SDK_VERSION, False),
        ("0.24.0", True),  # released before tests ran as turns
        ("0.25.1", False),
        ("0.25.0rc1", False),
        ("1.0.0", False),
    ],
)
def test_needs_sdk_update(version, needs_update):
    assert needs_sdk_update(version) is needs_update


def test_the_reason_names_the_version_to_install_and_fits_a_close_frame():
    reason = sdk_update_reason("0.23.1")

    assert "rhesis-sdk 0.23.1" in reason
    assert f"rhesis-sdk {MIN_TURN_STAMP_SDK_VERSION} or later" in reason
    assert "pip install -U rhesis-sdk" in reason
    for odd in ("9" * 200, "é" * 40, "\U0001f600" * 40, None, ["0.24.0"]):
        assert len(sdk_update_reason(odd).encode()) <= 123


@pytest.mark.parametrize("placeholder", ["0.4.2", "0.0.0"])
def test_a_placeholder_version_is_not_named(placeholder):
    assert sdk_update_reason(placeholder).startswith("This rhesis-sdk is too old.")


@pytest.fixture
def manager():
    return ConnectionManager()


@pytest.mark.parametrize("sent", ["0.23.1", None])
@pytest.mark.asyncio
async def test_an_old_sdk_is_refused_at_registration(manager, sample_register_message, sent):
    context = WebSocketConnectionContext(
        connection_id="conn-old",
        user_id=str(uuid.uuid4()),
        organization_id=str(uuid.uuid4()),
        token_project_id=str(uuid.uuid4()),
    )
    manager._contexts[context.connection_id] = context
    manager._connection_projects[context.connection_id] = set()
    message = {**sample_register_message, "project_id": None, "sdk_version": sent}

    with (
        patch("rhesis.backend.app.services.connector.manager.message_handler") as handler,
        patch.object(manager, "_authorize_registration", new_callable=AsyncMock),
        pytest.raises(RegistrationRejected, match=f"{MIN_TURN_STAMP_SDK_VERSION} or later"),
    ):
        handler.handle_register_message = AsyncMock()
        await manager.handle_message(
            connection_id=context.connection_id,
            message=message,
            db=Mock(),
            organization_id=context.organization_id,
            user_id=context.user_id,
        )

    handler.handle_register_message.assert_not_awaited()
    assert manager._routes.routes_of(context.connection_id) == set()


_UNSET = object()


def _endpoint(connection_type: str, sdk_version=_UNSET, **extra) -> Endpoint:
    connection = {"function_name": "chat"}
    if sdk_version is not _UNSET:
        connection["sdk_version"] = sdk_version
    return Endpoint.model_validate(
        {
            "id": str(uuid.uuid4()),
            "name": "agent",
            "connection_type": connection_type,
            "endpoint_metadata": {"sdk_connection": connection},
            **extra,
        }
    )


@pytest.mark.parametrize(
    "connection_type, sdk_version, update_to",
    [
        ("SDK", "0.23.1", MIN_TURN_STAMP_SDK_VERSION),
        ("SDK", None, MIN_TURN_STAMP_SDK_VERSION),  # an older SDK that sent a placeholder
        ("SDK", MIN_TURN_STAMP_SDK_VERSION, None),
        ("REST", _UNSET, None),
    ],
)
def test_an_sdk_endpoint_names_the_version_to_update_to(connection_type, sdk_version, update_to):
    assert _endpoint(connection_type, sdk_version).sdk_update_to == update_to


def test_an_endpoint_no_app_registered_with_asks_for_no_update():
    endpoint = Endpoint.model_validate(
        {"id": str(uuid.uuid4()), "name": "agent", "connection_type": "SDK"}
    )
    assert endpoint.sdk_update_to is None


def test_a_stale_update_sent_back_is_recomputed():
    endpoint = _endpoint("SDK", "0.30.0", sdk_update_to=MIN_TURN_STAMP_SDK_VERSION)
    assert endpoint.sdk_update_to is None
