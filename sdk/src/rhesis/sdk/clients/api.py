from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import requests

from rhesis.sdk.config import (
    DEFAULT_API_TIMEOUT,
    backend_headers,
    get_api_key,
    get_base_url,
    get_project_id,
)


class HTTPStatus:
    """HTTP status codes for consistent testing.
    See tests/backend/routes/endpoints.py for definitions
    """

    OK = 200
    CREATED = 201
    BAD_REQUEST = 400
    UNAUTHORIZED = 401
    FORBIDDEN = 403
    NOT_FOUND = 404
    GONE = 410
    UNPROCESSABLE_ENTITY = 422
    INTERNAL_SERVER_ERROR = 500


class Endpoints(Enum):
    REQUIREMENTS = "requirements"
    METRICS = "metrics"
    SAVED_TARGETS = "saved_targets"
    HEALTH = "health"
    CATEGORIES = "categories"
    PROJECTS = "projects"
    STATUSES = "statuses"
    TEST_SETS = "test_sets"
    TESTS = "tests"
    TOPICS = "topics"
    PROMPTS = "prompts"
    ENDPOINTS = "endpoints"
    TEST_RESULTS = "test_results"
    TEST_RUNS = "test_runs"
    TEST_CONFIGURATIONS = "test_configurations"
    TEST_RUN_SCHEDULES = "test_run_schedules"
    MODELS = "models"
    TYPE_LOOKUPS = "type_lookups"
    USERS = "users"
    FILES = "files"
    EXPERIMENTS = "experiments"
    PREFLIGHT_CHECKS = "preflight-checks"
    INSIGHTS = "insights"
    TELEMETRY_TRACES = "telemetry/traces"
    TELEMETRY_SPANS = "telemetry/spans"
    TELEMETRY_PROVIDERS = "telemetry/providers"
    TELEMETRY_ATTRIBUTES = "telemetry/attributes"
    METRIC_TARGET_PREVIEW = "metrics/targets/preview"
    METRIC_TARGET_DESCRIBE = "metrics/targets/describe"
    TELEMETRY_RESCORE = "telemetry/rescore"
    ANNOTATIONS = "annotations"


class Methods(Enum):
    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    DELETE = "DELETE"
    PATCH = "PATCH"


class APIClient:
    """
    HTTP client for Rhesis SDK operations.

    Used internally by SDK entities (Requirements, TestSets, Endpoints, etc.)
    to communicate with the Rhesis backend API.

    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        """
        Initialize the internal API client.

        Args:
            api_key: Optional API key. If not provided, will try to get it from
                    module level variable or environment variable.
            base_url: Optional base URL. If not provided, will try to get it from
                     module level variable or environment variable.
        """
        self.api_key = api_key if api_key is not None else get_api_key()
        self._base_url = base_url if base_url is not None else get_base_url()
        self.headers = {**self._auth_headers(), "Content-Type": "application/json"}

    def _auth_headers(self) -> Dict[str, str]:
        # An org-level key has no project of its own; without this header the backend only
        # returns org-level rows, so project-scoped entities 404.
        headers = backend_headers(self.api_key)
        project_id = get_project_id()
        if project_id:
            headers["X-Project-Id"] = project_id
        return headers

    @property
    def base_url(self) -> str:
        """Get the base URL with trailing slash removed."""
        return self._base_url.rstrip("/")

    def get_url(self, endpoint: str) -> str:
        """
        Construct a URL by combining base_url and endpoint.

        Args:
            endpoint: The API endpoint path.

        Returns:
            str: The complete URL with proper formatting.
        """
        # Remove leading slash from endpoint if present
        endpoint = endpoint.lstrip("/")
        return f"{self.base_url}/{endpoint}"

    def send_request(
        self,
        endpoint: Endpoints,
        method: Methods,
        data: Optional[dict] = None,
        params: Optional[dict] = None,
        url_params: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> dict:
        """
        Send a request to the API.

        Args:
            endpoint: The API endpoint path.
            method: The HTTP method to use.
            data: The data to send in the request body.
            params: Query parameters.
            url_params: Additional URL path parameters.
            timeout: Seconds to wait for the answer; DEFAULT_API_TIMEOUT when None.

        Returns:
            dict: The JSON response from the API.

        Raises:
            requests.exceptions.HTTPError: If the request fails.
        """
        url = self.get_url(endpoint.value)
        if url_params is not None:
            url = f"{url}/{url_params}"
        response = requests.request(
            method=method.value,
            url=url,
            headers=self.headers,
            json=data,
            params=params,
            timeout=timeout or DEFAULT_API_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def send_file_upload(
        self,
        endpoint: Endpoints,
        files: List[Tuple[str, Any]],
        params: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """Upload files via multipart form-data.

        Args:
            endpoint: The API endpoint.
            files: List of (field_name, (filename, file_obj, content_type)) tuples.
            params: Query parameters (e.g. entity_id, entity_type).

        Returns:
            List of file metadata dicts from the API response.
        """
        url = self.get_url(endpoint.value)
        # No Content-Type: requests sets it for multipart
        headers = self._auth_headers()
        response = requests.post(
            url=url, headers=headers, files=files, params=params, timeout=DEFAULT_API_TIMEOUT
        )
        response.raise_for_status()
        return response.json()

    def send_raw_request(
        self,
        endpoint: Endpoints,
        method: Methods = Methods.GET,
        url_params: Optional[str] = None,
    ) -> requests.Response:
        """Send a request and return the raw Response (for binary downloads).

        Args:
            endpoint: The API endpoint.
            method: The HTTP method to use.
            url_params: Additional URL path parameters.

        Returns:
            The raw requests.Response object.
        """
        url = self.get_url(endpoint.value)
        if url_params is not None:
            url = f"{url}/{url_params}"
        headers = self._auth_headers()
        response = requests.request(
            method=method.value, url=url, headers=headers, timeout=DEFAULT_API_TIMEOUT
        )
        response.raise_for_status()
        return response
