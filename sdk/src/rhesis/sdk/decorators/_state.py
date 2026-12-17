"""Internal module for managing the default client state."""

import contextvars
import os
import threading
import warnings
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:
    from rhesis.sdk.clients import Client
    from rhesis.sdk.models.parameters import ResolvedParameters

# Module-level default client (managed transparently)
_default_client: Optional["Client"] = None
_create_lock = threading.Lock()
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


def require_default_client(decorator: str) -> "Client":
    """The default client, made once from the environment when the code created none.

    Same as the code calling ``RhesisClient.from_environment()`` itself before the decorator.

    Raises:
        RuntimeError: No client exists and RHESIS_API_KEY is not set.
    """
    with _create_lock:
        if _default_client is None:
            _client_from_environment(decorator)
    assert _default_client is not None
    return _default_client


def _client_from_environment(decorator: str) -> None:
    from rhesis.sdk.clients.rhesis import CONNECTOR_DISABLED, RhesisClient

    # from_environment() quietly returns a no-op client without a key; a decorator would
    # then register nothing, so say what is missing instead.
    if not CONNECTOR_DISABLED and not os.getenv("RHESIS_API_KEY"):
        raise RuntimeError(
            f"@{decorator} needs a Rhesis client, and RHESIS_API_KEY is not set. "
            "Run `rhesis connect` to write the key to .env and start the agent with "
            "`rhesis serve module:function`, or set RHESIS_API_KEY (and RHESIS_BASE_URL "
            "for a server other than localhost:8080), or create a RhesisClient first."
        )
    RhesisClient.from_environment()  # registers itself as the default


def is_client_disabled() -> bool:
    """
    Check if the default client is disabled (RHESIS_CONNECTOR_DISABLED enabled).

    This is a convenience function for decorators and other SDK components
    to quickly check if they should bypass their functionality.

    Accepts: true, 1, yes, on (case-insensitive)

    Returns:
        True if client is disabled or not initialized, False otherwise
    """
    if _default_client is None:
        return False  # No client means we'll raise an error elsewhere
    return getattr(_default_client, "is_disabled", False)
