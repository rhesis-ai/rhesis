import os
from importlib.metadata import PackageNotFoundError, version
from typing import Dict, Optional, TypeVar

# Default values
DEFAULT_BASE_URL = "https://api.rhesis.ai"

DEFAULT_LLM_TIMEOUT = 300

# Backend REST calls, not model calls. `requests` applies this per socket operation,
# so a slow-but-progressing download is not cut off — only a stalled one.
DEFAULT_API_TIMEOUT = 30
# Saving a code metric waits for a model to review the code (up to 30 s) and for one run of it.
METRIC_SAVE_TIMEOUT = 120
# A test set sync can review up to ten new code metrics, one after another.
TEST_SET_SYNC_TIMEOUT = 600

# Endpoint.invoke() waits the endpoint's timeout plus INVOKE_RESPONSE_MARGIN, so it never
# gives up before the backend does. When the timeout isn't known (an Endpoint built from just
# an id), it waits the longest the backend allows by default; the backend still answers when
# the endpoint does.
MAX_ENDPOINT_TIMEOUT = 7200
INVOKE_RESPONSE_MARGIN = 30

# Module level variables
api_key: Optional[str] = None
base_url: Optional[str] = None
project_id: Optional[str] = None

T = TypeVar("T")


def _get_config_value(
    var_name: str,
    module_var: Optional[T],
    env_var_name: str,
    default_value: Optional[T] = None,
    required: bool = False,
) -> T:
    """
    Generic function to get configuration values from various sources.

    Args:
        var_name: The variable name in the SDK
        module_var: The current module-level variable value
        env_var_name: The environment variable name to check
        default_value: Default value to return if no value is found
        required: Whether the value is required (raises ValueError if not found)

    Returns:
        The configuration value

    Raises:
        ValueError: If the value is required but not found
    """
    global api_key, base_url, project_id

    # Use the correct global variable based on var_name
    if var_name in ("api_key", "base_url", "project_id"):
        global_var_ref = var_name
    else:
        global_var_ref = None

    # First check module level variable
    if module_var is not None:
        return module_var

    # Then check if it was set at the SDK level
    try:
        import rhesis.sdk

        if hasattr(rhesis.sdk, var_name) and getattr(rhesis.sdk, var_name) is not None:
            # Update our module level variable to match
            value = getattr(rhesis.sdk, var_name)
            if global_var_ref:
                # Update the module-level variable
                if global_var_ref == "api_key":
                    api_key = value
                elif global_var_ref == "base_url":
                    base_url = value
                elif global_var_ref == "project_id":
                    project_id = value
            return value
    except (ImportError, AttributeError):
        pass

    # Then check environment variable
    env_value = os.getenv(env_var_name)
    if env_value:
        return env_value

    # Return default or raise error
    if default_value is not None or not required:
        return default_value
    else:
        raise ValueError(
            f"No {var_name} found. Set it using rhesis.sdk.{var_name} = 'your-value' "
            f"or set the environment variable {env_var_name}"
        )


def get_api_key() -> str:
    """
    Get the API key from module level variable or environment variable.
    Raises ValueError if no API key is found.
    """
    return _get_config_value("api_key", api_key, "RHESIS_API_KEY", required=False)


def get_base_url() -> str:
    """
    Get the base URL from module level variable or environment variable.
    Falls back to default if neither is set.
    """
    return _get_config_value("base_url", base_url, "RHESIS_BASE_URL", DEFAULT_BASE_URL)


def get_project_id() -> Optional[str]:
    """
    Get the project to scope backend requests to, from module level variable or environment
    variable. None leaves scoping to the API key (a project-scoped key carries its own).
    """
    return _get_config_value("project_id", project_id, "RHESIS_PROJECT_ID")


try:
    SDK_VERSION = version("rhesis-sdk")
except PackageNotFoundError:
    SDK_VERSION = "0.0.0"  # fallback for development

#: Identifies the SDK to the backend, whose audit log shows calls as coming from it.
USER_AGENT = f"rhesis-sdk/{SDK_VERSION}"


def backend_headers(api_key: Optional[str]) -> Dict[str, str]:
    """Authorization plus the headers that identify the SDK to the Rhesis backend."""
    return {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": USER_AGENT,
        "X-Rhesis-Client": "sdk",
    }
