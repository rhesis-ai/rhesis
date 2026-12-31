"""Internal module for managing the default client state."""

import contextvars
import logging
import os
import threading
import warnings
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:
    from rhesis.sdk.clients import Client
    from rhesis.sdk.models.parameters import ResolvedParameters

logger = logging.getLogger(__name__)

API_KEY_ENV = "RHESIS_API_KEY"

# Module-level default client (managed transparently)
_default_client: Optional["Client"] = None
_create_lock = threading.Lock()
_no_key_said = False
_parameters_context: contextvars.ContextVar[Optional["ResolvedParameters"]] = (
    contextvars.ContextVar("rhesis_parameters", default=None)
)
_test_parameters_context: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "test_parameters", default=None
)


def get_experiment_parameters() -> Optional["ResolvedParameters"]:
    """Get the currently resolved experiment parameters (populated during remote test execution)."""
    return _parameters_context.get()


def get_parameters() -> Optional["ResolvedParameters"]:
    """Get the currently resolved parameters (populated during remote test execution).

    .. deprecated:: 0.16.0
        Use :func:`get_experiment_parameters` instead.
    """
    warnings.warn(
        "get_parameters() is deprecated, use get_experiment_parameters() instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return _parameters_context.get()


def get_test_parameters() -> Dict[str, Any]:
    """Get the per-test parameters (populated during remote test execution)."""
    return _test_parameters_context.get() or {}


def _register_default_client(client: "Client") -> None:  # pyright: ignore[reportUnusedFunction]
    """
    Internal: Automatically register client (called from Client.__init__).

    Args:
        client: Client instance to register
    """
    global _default_client
    _default_client = client


def get_default_client() -> Optional["Client"]:
    """
    Get the currently registered default client.

    Returns:
        The default client instance, or None if not registered
    """
    return _default_client


def decorator_client(decorator: str) -> Optional["Client"]:
    """The client a decorator registers with, made once from the environment when the code
    created none. None when the connector is disabled or there is no key: the decorator then
    leaves the function as it is, so an agent with Rhesis decorators runs anywhere."""
    return _client_or_none(f"@{decorator}")


def _client_or_none(what: str) -> Optional["Client"]:
    from rhesis.sdk.clients.rhesis import CONNECTOR_DISABLED, RhesisClient

    with _create_lock:
        if _default_client is None:
            if not CONNECTOR_DISABLED and not os.getenv(API_KEY_ENV):
                _say_no_key(what)
                return None
            RhesisClient.from_environment()  # registers itself as the default
    return None if is_client_disabled() else _default_client


def instrumentation_client() -> Optional["Client"]:
    """The client ``auto_instrument`` sends its spans with; made like a decorator's."""
    return _client_or_none("auto_instrument()")


def _say_no_key(what: str) -> None:
    """Once per process: a missing key is normal in the agent's own tests, and a mistake in a
    service that Rhesis should reach."""
    global _no_key_said
    if _no_key_said:
        return
    _no_key_said = True
    logger.warning(
        "RHESIS_API_KEY is not set, so %s and the Rhesis decorators do nothing here. "
        "`rhesis run module:function` and `rhesis serve module:function` set it. "
        "Elsewhere, set it, or create a RhesisClient before the first decorator.",
        what,
    )


def tracing_client() -> Optional["Client"]:
    """The client @observe records with, or None without a key, when nothing is recorded.

    Raises:
        RuntimeError: There is a key, but the code created no client.
    """
    if _default_client is None and os.getenv(API_KEY_ENV):
        raise RuntimeError(
            "RhesisClient not initialized. Create a RhesisClient instance "
            "before using @observe decorator.\n\n"
            "Example:\n"
            "    from rhesis.sdk import RhesisClient\n"
            "    client = RhesisClient(api_key='...')\n"
        )
    return _default_client


def is_client_disabled() -> bool:
    """
    Check if the default client is disabled (RHESIS_CONNECTOR_DISABLED enabled).

    This is a convenience function for decorators and other SDK components
    to quickly check if they should bypass their functionality.

    Accepts: true, 1, yes, on (case-insensitive)

    Returns:
        True if the client is disabled, False otherwise or without one
    """
    if _default_client is None:
        return False
    return getattr(_default_client, "is_disabled", False)
