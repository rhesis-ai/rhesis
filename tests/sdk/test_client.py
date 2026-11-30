from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.config import DEFAULT_API_TIMEOUT, backend_headers


@pytest.fixture
def mock_client():
    return Mock(spec=APIClient)


@pytest.fixture(autouse=True)
def no_project_from_the_environment(monkeypatch):
    """A project set where the suite runs would add X-Project-Id to every header dict below."""
    import rhesis.sdk
    import rhesis.sdk.config as config

    monkeypatch.delenv("RHESIS_PROJECT_ID", raising=False)
    monkeypatch.setattr(rhesis.sdk, "project_id", None)
    monkeypatch.setattr(config, "project_id", None)


def test_client_init():
    client = APIClient(api_key="test_api_key", base_url="https://test.example.com")
    assert client.api_key == "test_api_key"
    assert client.base_url == "https://test.example.com"
    assert client.headers == {**backend_headers("test_api_key"), "Content-Type": "application/json"}


def test_client_uses_env_api_key(monkeypatch):
    """Test that APIClient uses API key from environment variable."""
    # Set environment variable
    monkeypatch.setenv("RHESIS_API_KEY", "env_test_key")
    monkeypatch.setenv("RHESIS_BASE_URL", "https://test.example.com")

    # Create client without explicit API key
    client = APIClient()

    # Should use the environment variable
    assert client.api_key == "env_test_key"
    assert client.base_url == "https://test.example.com"
    assert client.headers == {**backend_headers("env_test_key"), "Content-Type": "application/json"}


PROJECT_ID = "6f1a3c2e-0000-4000-8000-000000000001"


@patch("requests.post")
@patch("requests.request")
def test_project_id_from_env_scopes_every_request(mock_request, mock_post, monkeypatch):
    """An org-level key sees only org-level rows unless the request names a project."""
    monkeypatch.setenv("RHESIS_PROJECT_ID", PROJECT_ID)
    client = APIClient(api_key="k", base_url="https://test.example.com")

    client.send_request(Endpoints.ENDPOINTS, Methods.GET, url_params="e1")
    client.send_raw_request(Endpoints.ENDPOINTS, url_params="e1")
    client.send_file_upload(Endpoints.FILES, files=[])

    for call in (*mock_request.call_args_list, mock_post.call_args):
        assert call.kwargs["headers"]["X-Project-Id"] == PROJECT_ID


def test_project_id_set_on_the_sdk_module(monkeypatch):
    import rhesis.sdk

    monkeypatch.setattr(rhesis.sdk, "project_id", PROJECT_ID)

    client = APIClient(api_key="k", base_url="https://test.example.com")

    assert client.headers["X-Project-Id"] == PROJECT_ID


def test_no_project_id_leaves_scoping_to_the_key():
    client = APIClient(api_key="k", base_url="https://test.example.com")

    assert "X-Project-Id" not in client.headers


def test_base_url():
    client = APIClient(base_url="https://test.example.com/")
    assert client.base_url == "https://test.example.com"


def test_get_url():
    client = APIClient(base_url="https://test.example.com/")
    assert client.get_url("requirements") == "https://test.example.com/requirements"
    assert client.get_url("/requirements") == "https://test.example.com/requirements"
    assert client.get_url("requirements/1") == "https://test.example.com/requirements/1"
    assert client.get_url("/requirements/1") == "https://test.example.com/requirements/1"


@patch("requests.request")
def test_send_request_get(mock_request):
    """Test send_request with GET method."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "success", "data": []}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")
    result = client.send_request(Endpoints.REQUIREMENTS, Methods.GET)

    # Verify the request was made correctly
    mock_request.assert_called_once_with(
        method="GET",
        url="https://test.example.com/requirements",
        headers=client.headers,
        json=None,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Verify the response
    assert result == {"status": "success", "data": []}


@patch("requests.request")
def test_send_request_post_with_data(mock_request):
    """Test send_request with POST method and data."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "created", "id": 123}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")
    data = {"name": "test_requirement", "type": "custom"}
    result = client.send_request(Endpoints.REQUIREMENTS, Methods.POST, data=data)

    # Verify the request was made correctly
    mock_request.assert_called_once_with(
        method="POST",
        url="https://test.example.com/requirements",
        headers=client.headers,
        json=data,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Verify the response
    assert result == {"status": "created", "id": 123}


@patch("requests.request")
def test_send_request_with_params(mock_request):
    """Test send_request with query parameters."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "success", "data": []}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")
    params = {"limit": 10, "offset": 0}
    result = client.send_request(Endpoints.METRICS, Methods.GET, params=params)

    # Verify the request was made correctly
    mock_request.assert_called_once_with(
        method="GET",
        url="https://test.example.com/metrics",
        headers=client.headers,
        json=None,
        params=params,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Verify the response
    assert result == {"status": "success", "data": []}


@patch("requests.request")
def test_send_request_with_url_params(mock_request):
    """Test send_request with URL parameters."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "success", "id": 123}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")
    result = client.send_request(Endpoints.REQUIREMENTS, Methods.GET, url_params="123")

    # Verify the request was made correctly
    mock_request.assert_called_once_with(
        method="GET",
        url="https://test.example.com/requirements/123",
        headers=client.headers,
        json=None,
        params=None,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Verify the response
    assert result == {"status": "success", "id": 123}


@patch("requests.request")
def test_send_request_put_with_all_params(mock_request):
    """Test send_request with PUT method and all parameters."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "updated", "id": 123}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")
    data = {"name": "updated_requirement"}
    params = {"version": "1.0"}
    result = client.send_request(
        Endpoints.REQUIREMENTS, Methods.PUT, data=data, params=params, url_params="123"
    )

    # Verify the request was made correctly
    mock_request.assert_called_once_with(
        method="PUT",
        url="https://test.example.com/requirements/123",
        headers=client.headers,
        json=data,
        params=params,
        timeout=DEFAULT_API_TIMEOUT,
    )

    # Verify the response
    assert result == {"status": "updated", "id": 123}


@patch("requests.request")
def test_send_request_http_error(mock_request):
    """Test send_request raises HTTPError for bad status codes."""
    # Mock response with HTTP error
    mock_response = Mock()
    mock_response.raise_for_status.side_effect = requests.HTTPError("404 Not Found")
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")

    with pytest.raises(requests.HTTPError, match="404 Not Found"):
        client.send_request(Endpoints.REQUIREMENTS, Methods.GET)


@patch("requests.request")
def test_send_request_all_endpoints(mock_request):
    """Test send_request works with all endpoint types."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "success"}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")

    # Test all endpoints
    for endpoint in Endpoints:
        result = client.send_request(endpoint, Methods.GET)
        assert result == {"status": "success"}

    # Should have been called for each endpoint
    assert mock_request.call_count == len(Endpoints)


@patch("requests.request")
def test_send_request_all_methods(mock_request):
    """Test send_request works with all HTTP methods."""
    # Mock response
    mock_response = Mock()
    mock_response.json.return_value = {"status": "success"}
    mock_response.raise_for_status.return_value = None
    mock_request.return_value = mock_response

    client = APIClient(api_key="test_key", base_url="https://test.example.com")

    # Test all methods
    for method in Methods:
        result = client.send_request(Endpoints.REQUIREMENTS, method)
        assert result == {"status": "success"}

    # Should have been called for each method
    assert mock_request.call_count == len(Methods)


def test_disabled_client(monkeypatch):
    """Test that RHESIS_CONNECTOR_DISABLED=true creates a DisabledClient via from_environment()."""
    monkeypatch.setenv("RHESIS_CONNECTOR_DISABLED", "true")

    import importlib

    import rhesis.sdk.clients.rhesis

    importlib.reload(rhesis.sdk.clients.rhesis)
    from rhesis.sdk.clients.rhesis import RhesisClient

    client = RhesisClient.from_environment()

    assert client.__class__.__name__ == "DisabledClient"
    assert client.is_disabled is True
    assert client.base_url == ""
    assert client.project_id is None
    assert client.environment == ""
    assert client.some_method() is None
    assert client.register_endpoint("test", lambda: None, {}) is None

    monkeypatch.delenv("RHESIS_CONNECTOR_DISABLED")
    importlib.reload(rhesis.sdk.clients.rhesis)


def test_normal_client_when_connector_enabled(monkeypatch):
    """Test that RhesisClient is created when connector is not disabled and credentials provided."""
    monkeypatch.delenv("RHESIS_CONNECTOR_DISABLED", raising=False)
    # Set required environment variables for RhesisClient
    monkeypatch.setenv("RHESIS_API_KEY", "test_key")
    monkeypatch.setenv("RHESIS_BASE_URL", "https://test.example.com")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "test_project")

    # Need to reload the module to pick up the new environment variable
    import importlib

    import rhesis.sdk.clients.rhesis

    importlib.reload(rhesis.sdk.clients.rhesis)
    from rhesis.sdk.clients import DisabledClient, RhesisClient

    # Create client via from_environment() - should return RhesisClient
    client = RhesisClient.from_environment()

    # Verify it's NOT a DisabledClient
    assert not isinstance(client, DisabledClient)
    assert isinstance(client, RhesisClient)
    assert client.project_id == "test_project"
    assert client.environment == "development"

    # Clean up
    importlib.reload(rhesis.sdk.clients.rhesis)


@pytest.mark.parametrize(
    "env",
    [
        pytest.param({}, id="both-missing"),
        pytest.param({"RHESIS_PROJECT_ID": "test_project"}, id="api-key-missing"),
        pytest.param({"RHESIS_API_KEY": "", "RHESIS_PROJECT_ID": ""}, id="both-empty"),
    ],
)
def test_disabled_client_when_credentials_missing(monkeypatch, env):
    """from_environment() returns a DisabledClient when the API key is unset or empty.

    Gating happens before construction: RhesisClient.__init__ installs the OTEL
    provider and starts exporting, so a missing key would ship "Bearer None".
    """
    monkeypatch.delenv("RHESIS_CONNECTOR_DISABLED", raising=False)
    for name in ("RHESIS_API_KEY", "RHESIS_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    import importlib

    import rhesis.sdk.clients.rhesis

    importlib.reload(rhesis.sdk.clients.rhesis)
    from rhesis.sdk.clients.rhesis import DisabledClient, RhesisClient

    client = RhesisClient.from_environment()

    assert isinstance(client, DisabledClient)
    assert client.is_disabled is True

    importlib.reload(rhesis.sdk.clients.rhesis)


@pytest.mark.asyncio
async def test_connect_raises_when_event_loop_running(monkeypatch):
    """connect() raises RuntimeError when called from a context with a running event loop."""
    import importlib

    import rhesis.sdk.clients.rhesis

    monkeypatch.setenv("RHESIS_API_KEY", "test_key")
    monkeypatch.setenv("RHESIS_BASE_URL", "http://localhost:8080")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "test_project")
    importlib.reload(rhesis.sdk.clients.rhesis)

    from rhesis.sdk.clients.rhesis import RhesisClient

    client = RhesisClient.from_environment()
    assert client.__class__.__name__ == "RhesisClient"

    with pytest.raises(RuntimeError, match="connect.*sync scripts only"):
        client.connect()

    importlib.reload(rhesis.sdk.clients.rhesis)


@pytest.mark.asyncio
async def test_start_connector_connects_inside_running_loop(monkeypatch):
    """start_connector() dials the socket from a loop that already exists.

    This is the call a web app makes from its startup hook, after @endpoint registered at import
    time with no loop available.
    """
    import importlib

    import rhesis.sdk.clients.rhesis

    monkeypatch.setenv("RHESIS_API_KEY", "test_key")
    monkeypatch.setenv("RHESIS_BASE_URL", "http://localhost:8080")
    monkeypatch.setenv("RHESIS_PROJECT_ID", "test_project")
    importlib.reload(rhesis.sdk.clients.rhesis)

    from rhesis.sdk.clients.rhesis import RhesisClient

    client = RhesisClient.from_environment()

    manager = MagicMock()
    client._connector_manager = manager

    client.start_connector()
    manager._ensure_connection.assert_called_once()

    # Idempotent: the manager's own guard is what suppresses a second dial, so the client must
    # keep delegating rather than tracking state itself.
    client.start_connector()
    assert manager._ensure_connection.call_count == 2

    importlib.reload(rhesis.sdk.clients.rhesis)


def test_start_connector_is_noop_on_disabled_client():
    """DisabledClient absorbs start_connector() via __getattr__, so apps need no guard."""
    from rhesis.sdk.clients.rhesis import DisabledClient

    client = DisabledClient()
    assert client.start_connector() is None


def test_disabled_client_connect_returns_immediately():
    """DisabledClient.connect() returns immediately without blocking."""
    from rhesis.sdk.clients.rhesis import DisabledClient

    client = DisabledClient()
    # Should return immediately (no-op)
    result = client.connect()
    assert result is None


def test_telemetry_setup_error_does_not_blame_connectivity():
    """Setup sends no request, so its error must point at the dependency, not the network."""
    from rhesis.sdk.clients.rhesis import RhesisClient

    cause = AttributeError("'OTLPSpanExporter' object has no attribute '_session'")
    with patch("rhesis.telemetry.provider.get_tracer_provider", side_effect=cause):
        with pytest.raises(RuntimeError) as exc_info:
            RhesisClient(api_key="test_key", base_url="http://localhost:8080", project_id="p")

    message = str(exc_info.value).lower()
    assert "connectivity" not in message
    assert "network" not in message
    assert "opentelemetry" in message
    assert exc_info.value.__cause__ is cause


def _token_lookup(project_id=None, error=None):
    """Patch the client's ``GET /tokens/current`` lookup."""
    response = Mock()
    response.json.return_value = {"project_id": project_id, "organization_id": "org"}
    response.raise_for_status.side_effect = error
    return patch("requests.get", return_value=response)


def _reload_client_module():
    import importlib

    import rhesis.sdk.clients.rhesis

    importlib.reload(rhesis.sdk.clients.rhesis)
    return rhesis.sdk.clients.rhesis


def test_from_environment_needs_only_the_api_key(monkeypatch):
    """The project comes from the key, so RHESIS_PROJECT_ID is not required."""
    monkeypatch.delenv("RHESIS_CONNECTOR_DISABLED", raising=False)
    monkeypatch.setenv("RHESIS_API_KEY", "test_key")
    module = _reload_client_module()

    with _token_lookup(project_id="key-project") as lookup:
        client = module.RhesisClient.from_environment()

    assert isinstance(client, module.RhesisClient)
    assert client.project_id == "key-project"
    assert lookup.call_args.args[0].endswith("/tokens/current")
    _reload_client_module()


def test_failed_token_lookup_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("RHESIS_API_KEY", "test_key")
    module = _reload_client_module()

    with _token_lookup(error=requests.HTTPError("503")), caplog.at_level("WARNING"):
        client = module.RhesisClient(api_key="test_key", base_url="https://test.example.com")

    assert client.project_id is None
    assert "Could not look up the API key's project" in caplog.text
    _reload_client_module()


def test_key_without_a_project_is_logged(monkeypatch, caplog):
    module = _reload_client_module()

    with _token_lookup(project_id=None), caplog.at_level("WARNING"):
        module.RhesisClient(api_key="test_key", base_url="https://test.example.com")

    assert "This API key has no project" in caplog.text
    _reload_client_module()


def test_explicit_project_skips_the_lookup():
    module = _reload_client_module()

    with _token_lookup(project_id="key-project") as lookup:
        client = module.RhesisClient(
            api_key="test_key", base_url="https://test.example.com", project_id="mine"
        )

    lookup.assert_not_called()
    assert client.project_id == "mine"
    _reload_client_module()


def test_endpoint_and_metric_register_with_only_an_api_key():
    """Neither @endpoint nor @metric needs a project on the client."""
    module = _reload_client_module()

    with _token_lookup(error=requests.ConnectionError("down")):
        client = module.RhesisClient(api_key="test_key", base_url="https://test.example.com")

    with patch("rhesis.sdk.connector.manager.ConnectorManager") as manager_cls:
        client.register_endpoint("chat", lambda input: input, {})
        client.register_metric("score", lambda output: 1.0, {})

    assert manager_cls.call_args.kwargs["project_id"] is None
    manager_cls.return_value.register_function.assert_called_once()
    manager_cls.return_value.register_metric.assert_called_once()
    _reload_client_module()
