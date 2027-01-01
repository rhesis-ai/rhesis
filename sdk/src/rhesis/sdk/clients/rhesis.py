import asyncio
import os
from typing import Any, Optional, Union

# Check if connector should be disabled
# Accept common truthy values: true, 1, yes, on (case-insensitive)
CONNECTOR_DISABLED = os.getenv("RHESIS_CONNECTOR_DISABLED", "false").lower() in (
    "true",
    "1",
    "yes",
    "on",
)


class DisabledClient:
    """
    No-op client implementation used when RHESIS_CONNECTOR_DISABLED is enabled.

    This client accepts all initialization parameters and method calls but
    performs no actual operations. It's used to allow code to run without
    connector/observability overhead in test and CI environments.

    Enabled with: RHESIS_CONNECTOR_DISABLED=true|1|yes|on (case-insensitive)

    When DisabledClient is active:
    - @endpoint and @observe decorators return the original function unmodified
    - No telemetry initialization occurs
    - No connector manager is created
    - All method calls are no-ops
    """

    def __init__(self, *args, **kwargs):
        """Accept any initialization parameters and register as default client."""
        from rhesis.sdk import decorators

        decorators._register_default_client(self)
        import logging

        logger = logging.getLogger(__name__)
        logger.info("✅ DisabledClient initialized successfully")

    @property
    def is_disabled(self) -> bool:
        """Return True to indicate this is a disabled client."""
        return True

    def __getattr__(self, name):
        """
        Handle any method call as a no-op.

        This ensures all Client methods work without needing to explicitly
        implement each one in DisabledClient.

        Returns:
            A function that accepts any arguments and returns None
        """

        def noop(*args, **kwargs):
            return None

        return noop

    @property
    def base_url(self) -> str:
        """Return empty string for base_url property."""
        return ""

    @property
    def project_id(self) -> Optional[str]:
        """Return None for project_id property."""
        return None

    @property
    def environment(self) -> str:
        """Return empty string for environment property."""
        return ""

    def connect(self) -> None:
        """No-op when connector is disabled; returns immediately."""
        return


def default_environment() -> str:
    """RHESIS_ENVIRONMENT when set; else this checkout's environment, so an agent started in a
    checkout `rhesis connect` set up registers where its runs look; else "development"."""
    from rhesis.sdk.repo_settings import checkout_environment_here

    return os.getenv("RHESIS_ENVIRONMENT") or checkout_environment_here() or "development"


class RhesisClient:
    """
    Rhesis client with observability and telemetry capabilities.

    This is the main user-facing client for applications that need:
    - OpenTelemetry tracing (@observe decorator)
    - Remote function execution (@endpoint decorator)
    - Automatic instrumentation

    Users should create this via `RhesisClient.from_environment()` for
    automatic configuration from environment variables.

    Example:
        ```python
        from rhesis.sdk import RhesisClient

        # Recommended: environment-based initialization
        client = RhesisClient.from_environment()

        # Or explicit configuration; the project comes from the API key
        client = RhesisClient(api_key="your-key", environment="production")
        ```
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        project_id: Optional[str] = None,
        environment: Optional[str] = None,
        identity_override: Optional[Any] = None,
    ):
        """
        Initialize the Rhesis observability client.

        Args:
            api_key: Optional API key. If not provided, will try to get it from
                    module level variable or environment variable.
            base_url: Optional base URL. If not provided, will try to get it from
                     module level variable or environment variable.
            project_id: Optional project ID. The project is the API key's, so this
                       only confirms it: the connector is refused if it differs. If not
                       provided, read from RHESIS_PROJECT_ID, else looked up from the key.
            environment: Optional environment name. If not provided, RHESIS_ENVIRONMENT,
                        else this checkout's ``local-<checkout id>`` when `rhesis init` or
                        `rhesis connect` set it up, else "development".
            identity_override: Optional ``EndpointContext`` to use for
                connector-invoked endpoints in place of the org/user identity
                sent by the remote backend on connect. See
                ``ConnectorManager.__init__``.
        """
        from rhesis.sdk.config import get_api_key, get_base_url

        # API configuration
        self.api_key = api_key if api_key is not None else get_api_key()
        self._base_url = base_url if base_url is not None else get_base_url()

        # Observability configuration
        self.project_id = project_id or os.getenv("RHESIS_PROJECT_ID")
        self.environment = environment or default_environment()
        self._identity_override = identity_override

        if not self.project_id and self.api_key:
            self._resolve_project_from_token()

        # Lazy connector (not initialized yet)
        self._connector_manager = None

        # Initialize OpenTelemetry tracer provider for @observe decorator
        self._init_telemetry()

        # Create tracer instance for direct tracing
        self._init_tracer()

        # Automatically register as default client for decorators
        self._register_as_default()

    def _resolve_project_from_token(self) -> None:
        """Set project_id to the API key's project.

        The connector learns it on connect anyway, so a failed lookup only leaves
        ``project_id`` unset until then.
        """
        import logging

        logger = logging.getLogger(__name__)
        try:
            import requests

            from rhesis.sdk.config import backend_headers

            resp = requests.get(
                f"{self._base_url.rstrip('/')}/tokens/current",
                headers=backend_headers(self.api_key),
                timeout=2,
            )
            resp.raise_for_status()
            self.project_id = resp.json().get("project_id")
        except Exception as e:
            logger.warning(f"Could not look up the API key's project: {e}")
            return
        if not self.project_id:
            logger.warning(
                "This API key has no project, so @endpoint and @metric can't connect. "
                "Use a project-scoped API key."
            )

    @classmethod
    def from_environment(
        cls, identity_override: Optional[Any] = None
    ) -> Union["RhesisClient", DisabledClient]:
        """
        Create a RhesisClient from environment variables.

        This is the recommended way to initialize the client in applications.
        Returns a DisabledClient if RHESIS_CONNECTOR_DISABLED is set or
        RHESIS_API_KEY is missing.

        Environment Variables:
            RHESIS_CONNECTOR_DISABLED: Set to 'true' to disable the connector
            RHESIS_API_KEY: Required API key; its project is the client's project
            RHESIS_PROJECT_ID: Optional; must match the API key's project
            RHESIS_ENVIRONMENT: Optional, defaults to 'development'
            RHESIS_BASE_URL: Optional, defaults to 'http://localhost:8080'

        Args:
            identity_override: Optional ``EndpointContext``, see
                ``RhesisClient.__init__``.

        Returns:
            RhesisClient or DisabledClient instance
        """
        import logging

        logger = logging.getLogger(__name__)

        if CONNECTOR_DISABLED:
            logger.info("Connector explicitly disabled (RHESIS_CONNECTOR_DISABLED=true)")
            return DisabledClient()

        project_id = os.getenv("RHESIS_PROJECT_ID") or None
        api_key = os.getenv("RHESIS_API_KEY") or None

        # Gate before construction: __init__ eagerly installs the OTEL provider and
        # starts exporting, so a missing key would ship spans with "Bearer None".
        if not api_key:
            logger.info(
                "RHESIS_API_KEY not set; using DisabledClient. "
                "Traces will NOT be shipped to the backend."
            )
            return DisabledClient()

        return cls(
            project_id=project_id,
            api_key=api_key,
            environment=default_environment(),
            base_url=os.getenv("RHESIS_BASE_URL") or "http://localhost:8080",
            identity_override=identity_override,
        )

    def _init_telemetry(self) -> None:
        """
        Initialize OpenTelemetry tracer provider.

        Raises:
            RuntimeError: If telemetry initialization fails
        """
        import logging

        logger = logging.getLogger(__name__)

        try:
            from rhesis.telemetry.provider import get_tracer_provider

            # Initialize OTEL provider with current client config
            provider = get_tracer_provider(
                service_name="rhesis-sdk",
                api_key=self.api_key,
                base_url=self._base_url,
                project_id=self.project_id,
                environment=self.environment,
            )

            # Verify provider was initialized correctly
            if provider is None:
                raise RuntimeError("TracerProvider initialization returned None")

            # Log successful initialization
            logger.info(
                f"✅ Telemetry initialized successfully\n"
                f"   Project: {self.project_id or 'not set (will use token scope)'}\n"
                f"   Environment: {self.environment}\n"
                f"   Endpoint: {self._base_url}/telemetry/traces\n"
                f"   Note: Traces are batched and exported every 5 seconds"
            )

        except ImportError as e:
            logger.error(f"❌ Failed to import telemetry modules: {e}")
            raise RuntimeError(
                f"Telemetry initialization failed: Missing dependencies. "
                f"Make sure opentelemetry-sdk is installed. Error: {e}"
            ) from e

        except Exception as e:
            logger.error(
                f"❌ Failed to initialize telemetry: {e}\n"
                f"   API Key: {'SET' if self.api_key else 'NOT SET'}\n"
                f"   Base URL: {self._base_url}\n"
                f"   Project ID: {self.project_id or 'NOT SET'}"
            )
            # Setup builds the provider and exporter locally and sends no request,
            # so a failure here is a bug or a dependency mismatch, not the network.
            raise RuntimeError(
                f"Telemetry setup failed: {e}. This is likely a bug in the Rhesis SDK "
                f"or an incompatible opentelemetry version (opentelemetry-sdk, "
                f"opentelemetry-exporter-otlp-proto-http). See the chained exception "
                f"for the cause."
            ) from e

    def _init_tracer(self) -> None:
        """
        Initialize Tracer instance for direct tracing.

        This allows @endpoint decorated functions to be traced even when
        the connector manager is not active (e.g., direct HTTP calls).
        """
        from rhesis.sdk.telemetry import Tracer

        self._tracer = Tracer(
            api_key=self.api_key,
            project_id=self.project_id,
            environment=self.environment,
            base_url=self._base_url,
        )

    def _register_as_default(self) -> None:
        """Register this client as the default for decorators."""
        # Import here to avoid circular dependency
        from rhesis.sdk import decorators

        decorators._register_default_client(self)

    def _ensure_connector(self):
        """Lazy-initialize connector when first needed.

        The backend binds the connector to the API key's project, so
        ``project_id`` may still be unset here.
        """
        if self._connector_manager is None:
            from rhesis.sdk.connector.manager import ConnectorManager

            self._connector_manager = ConnectorManager(
                api_key=self.api_key,
                project_id=self.project_id,
                environment=self.environment,
                base_url=self._base_url,
                identity_override=self._identity_override,
            )
            self._connector_manager.initialize()
        return self._connector_manager

    def start_connector(self) -> None:
        """Start the connector's WebSocket from inside an already-running event loop.

        Registration normally dials out on its own, but only when a loop is already running.
        Under a web server it usually is not: uvicorn imports the app module from
        ``uvicorn.main.run`` -- before ``asyncio.run`` -- so the ``@endpoint`` decorators run
        with no loop and the connection is deferred. Call this from a startup hook (FastAPI
        ``lifespan``) to pick it up; without it the app never appears in the platform and the
        playground cannot reach it. Idempotent, and a no-op if no loop is running.
        """
        self._ensure_connector()._ensure_connection()

    def register_endpoint(self, name: str, func, metadata: dict) -> None:
        """
        Register a function as a remotely callable endpoint.

        Args:
            name: Endpoint function name
            func: Function callable
            metadata: Additional metadata
        """
        connector = self._ensure_connector()
        connector.register_function(name, func, metadata)

    def endpoint_names(self) -> list[str]:
        """The names of the functions registered with ``@endpoint``."""
        connector = self._connector_manager
        return connector.endpoint_names() if connector is not None else []

    def unknown_arguments(self, name: str) -> list[str]:
        """The arguments an endpoint's ``request_mapping`` names that its function doesn't take."""
        connector = self._connector_manager
        return connector.unknown_arguments(name) if connector is not None else []

    def register_metric(self, name: str, func, metadata: dict) -> None:
        """
        Register a function as an SDK-side metric.

        Args:
            name: Metric name
            func: Metric callable
            metadata: Additional metadata (score_type, description, etc.)
        """
        connector = self._ensure_connector()
        connector.register_metric(name, func, metadata)

    def register_probe(self, name: str, func, metadata: dict) -> None:
        """Register a function Rhesis calls before and after each test to read state."""
        connector = self._ensure_connector()
        connector.register_probe(name, func, metadata)

    async def _run_async(self) -> None:
        """
        Run the connector (WebSocket) and block until shutdown.

        Ensures the connector is initialized and the connection task is started,
        then waits indefinitely. On cancellation or interrupt, shuts down cleanly.
        """
        self._ensure_connector()
        _green = "\033[92m"
        _dim = "\033[2m"
        _reset = "\033[0m"
        print(f"{_green}Connector running.{_reset} {_dim}Press Ctrl+C to stop.{_reset}")
        self._connector_manager._ensure_connection()
        shutdown_event = asyncio.Event()
        try:
            await shutdown_event.wait()
        except asyncio.CancelledError:
            pass
        finally:
            await self._connector_manager.shutdown()

    def connect(self) -> None:
        """
        Block until interrupted (e.g. Ctrl+C); run the connector and receive
        execute-test messages over WebSocket.

        For sync scripts that only define endpoints and do not run a web server.
        Raises RuntimeError if called from a context that already has a running
        event loop (e.g. Jupyter); use an async entry point or run the connector
        as a task in that loop instead.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No running loop: safe to call asyncio.run()
            pass
        else:
            raise RuntimeError(
                "connect() is for sync scripts only. You already have a "
                "running event loop; run the connector as a task in that loop "
                "or use an async entry point instead."
            )
        try:
            asyncio.run(self._run_async())
        except KeyboardInterrupt:
            print("Stopped.")
            return
