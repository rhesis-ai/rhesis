import os
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import aiohttp
import pytest
import tenacity
from pydantic import BaseModel

from rhesis.sdk.models.providers.native import (
    DEFAULT_LANGUAGE_MODEL_NAME,
    DEFAULT_REQUEST_TIMEOUT,
    RhesisEmbedder,
    RhesisLLM,
)
from rhesis.sdk.models.request_timeout import scoped_request_timeout


class Capital(BaseModel):
    name_of_capital: str
    population: int


class Continent(BaseModel):
    name_of_continent: str
    capitals: list[Capital]


def _mock_aiohttp_session(response_json=None, status=200, raise_for_status=None, headers=None):
    """Build a mock aiohttp.ClientSession for use with ``async with``.

    aiohttp's session.post() returns a context manager synchronously,
    so we use MagicMock for the call and AsyncMock for __aenter__/__aexit__.

    ``headers`` defaults to an empty real dict (not a MagicMock) so
    ``response.headers.get("X-Rhesis-Usage")`` cleanly returns ``None`` for
    tests that don't care about usage forwarding, rather than a truthy
    MagicMock instance that would trip the ``if usage_header:`` check.
    """
    mock_response = MagicMock()
    mock_response.status = status
    mock_response.json = AsyncMock(return_value=response_json)
    mock_response.text = AsyncMock(return_value="mock error body")
    mock_response.headers = headers if headers is not None else {}
    if raise_for_status:
        mock_response.raise_for_status.side_effect = raise_for_status
    else:
        mock_response.raise_for_status = MagicMock()

    mock_post_ctx = MagicMock()
    mock_post_ctx.__aenter__ = AsyncMock(return_value=mock_response)
    mock_post_ctx.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.post = MagicMock(return_value=mock_post_ctx)

    mock_session_ctx = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=False)

    return mock_session_ctx, mock_session, mock_response


class TestRhesisLLM:
    """Test class for RhesisLLM."""

    @pytest.fixture
    def mock_env_vars(self):
        """Mock environment variables."""
        with patch.dict(
            os.environ,
            {
                "RHESIS_API_KEY": "test_api_key",
                "RHESIS_BASE_URL": "https://test.example.com",
            },
        ):
            yield

    @pytest.fixture
    def mock_client(self):
        """Mock APIClient class."""
        with patch("rhesis.sdk.models.providers.native.APIClient") as mock_client_class:
            mock_client = Mock()
            mock_client.api_key = "test_api_key"
            mock_client.get_url.return_value = "https://test.example.com/services/generate/content"
            mock_client_class.return_value = mock_client
            yield mock_client_class

    @pytest.fixture
    def service(self, mock_env_vars, mock_client):
        """Create a service instance with mocked dependencies."""
        svc = RhesisLLM()
        svc.a_generate.retry.wait = tenacity.wait_none()
        return svc

    def test_init_with_env_vars(self, mock_env_vars, mock_client):
        """Test initialization with environment variables."""
        service = RhesisLLM()
        assert service.api_key == "test_api_key"
        assert service.base_url == "https://test.example.com"
        assert service.model_name == DEFAULT_LANGUAGE_MODEL_NAME

    def test_init_with_explicit_params(self, mock_client):
        """Test initialization with explicit parameters."""
        service = RhesisLLM(
            model_name="custom-model",
            api_key="custom_key",
            base_url="https://custom.example.com",
        )
        assert service.api_key == "custom_key"
        assert service.base_url == "https://custom.example.com"
        assert service.model_name == "custom-model"

    def test_init_missing_api_key(self):
        """Test initialization fails without API key."""
        with patch.dict(os.environ, {}, clear=True):
            with pytest.raises(ValueError, match="RHESIS_API_KEY is not set"):
                RhesisLLM()

    def test_load_model(self, service, mock_client):
        """Test load_model method."""
        result = service.load_model()

        assert result == service
        assert hasattr(service, "client")
        assert hasattr(service, "headers")
        assert service.headers["Authorization"] == "Bearer test_api_key"
        assert service.headers["Content-Type"] == "application/json"

    @patch("aiohttp.ClientSession")
    def test_create_completion_success(self, mock_session_class, service):
        """Test successful completion creation."""
        session_ctx, mock_session, mock_response = _mock_aiohttp_session(
            response_json={"content": "Test response", "status": "success"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        result = service.generate(prompt="Test prompt", temperature=0.5, max_tokens=1000)

        assert result == {"content": "Test response", "status": "success"}

        mock_session.post.assert_called_once()
        call_args = mock_session.post.call_args
        assert call_args[0][0] == "https://test.example.com/services/generate/content"
        assert call_args[1]["json"]["prompt"] == "Test prompt"
        assert call_args[1]["json"]["temperature"] == 0.5
        assert call_args[1]["json"]["max_output_tokens"] == 1000

    @patch("aiohttp.ClientSession")
    def test_create_completion_http_error(self, mock_session_class, service):
        """Non-retryable HTTP errors propagate to the caller."""
        session_ctx, _, _ = _mock_aiohttp_session(
            status=404,
            raise_for_status=aiohttp.ClientResponseError(
                request_info=MagicMock(),
                history=(),
                status=404,
                message="Not Found",
            ),
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        with pytest.raises(aiohttp.ClientResponseError, match="Not Found"):
            service.generate(prompt="Test prompt")

    @patch("aiohttp.ClientSession")
    def test_generate_with_schema_success(self, mock_session_class, service):
        """Test generate method with schema on success."""
        response_data = {
            "content": (
                '{"name_of_continent": "Europe", '
                '"capitals": [{"name_of_capital": "London", "population": 9000000}]}'
            ),
            "status": "success",
        }
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json=response_data,
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        result = service.generate(prompt="Test prompt", schema=Continent)

        assert result == response_data

        call_args = mock_session.post.call_args
        schema_data = call_args[1]["json"]["schema"]
        assert schema_data["type"] == "json_schema"
        assert schema_data["json_schema"]["name"] == "Continent"
        assert "properties" in schema_data["json_schema"]["schema"]

    @patch("aiohttp.ClientSession")
    def test_generate_with_schema_error(self, mock_session_class, service):
        """Retryable 5xx errors are retried then raised to the caller."""
        session_ctx, _, _ = _mock_aiohttp_session(
            status=500,
            raise_for_status=aiohttp.ClientResponseError(
                request_info=MagicMock(),
                history=(),
                status=500,
                message="Internal Server Error",
            ),
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        with pytest.raises(aiohttp.ClientResponseError, match="Internal Server Error"):
            service.generate(prompt="Test prompt", schema=Continent)

    @patch("aiohttp.ClientSession")
    def test_platform_at_capacity_is_raised_once_with_its_message(
        self, mock_session_class, service
    ):
        """A 503 the platform marks as a refusal isn't retried, and keeps its message."""
        from rhesis.sdk.models.base import ModelCallRefused

        session_ctx, mock_session, mock_response = _mock_aiohttp_session(status=503)
        mock_response.text = AsyncMock(
            return_value='{"error": "hosted_model_at_capacity", "message": "Daily capacity."}'
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        with pytest.raises(ModelCallRefused, match="Daily capacity."):
            service.generate(prompt="Test prompt")
        assert mock_session.post.call_count == 1

    @patch("aiohttp.ClientSession")
    def test_a_relayed_429_is_throttled_with_its_retry_after(self, mock_session_class, service):
        from rhesis.sdk.models.base import ModelCallThrottled

        session_ctx, _, mock_response = _mock_aiohttp_session(
            status=429, headers={"Retry-After": "12"}
        )
        mock_response.text = AsyncMock(
            return_value='{"error": "hosted_model_throughput_limit", "message": "Busy."}'
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        service.a_generate.retry.stop = tenacity.stop_after_attempt(1)
        with pytest.raises(ModelCallThrottled, match="Busy.") as exc:
            service.generate(prompt="Test prompt")
        assert exc.value.retry_after_seconds() == 12

    @patch("aiohttp.ClientSession")
    def test_the_embedder_raises_a_refusal_too(
        self, mock_session_class, mock_env_vars, mock_client
    ):
        from rhesis.sdk.models.base import ModelCallRefused
        from rhesis.sdk.models.providers.native import RhesisEmbedder

        session_ctx, _, mock_response = _mock_aiohttp_session(status=503)
        mock_response.text = AsyncMock(
            return_value='{"error": "hosted_model_org_daily_limit", "message": "Org limit."}'
        )
        mock_session_class.return_value = session_ctx

        with pytest.raises(ModelCallRefused, match="Org limit."):
            RhesisEmbedder().generate("text")

    @patch("aiohttp.ClientSession")
    def test_a_refusal_carries_the_platform_code_and_status(self, mock_session_class, service):
        from rhesis.sdk.models.providers.native import PlatformRefusedCall

        session_ctx, _, mock_response = _mock_aiohttp_session(status=413)
        mock_response.text = AsyncMock(
            return_value='{"error": "hosted_model_request_too_large", "message": "Too large."}'
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        with pytest.raises(PlatformRefusedCall) as exc:
            service.generate(prompt="Test prompt")
        assert exc.value.error_code == "hosted_model_request_too_large"
        assert exc.value.http_status == 413
        assert exc.value.resets_daily is False
        assert not hasattr(exc.value, "status_code")

    def test_default_parameters(self, service, mock_client):
        """Test default parameter values."""
        assert service.model_name == DEFAULT_LANGUAGE_MODEL_NAME

    @patch("aiohttp.ClientSession")
    def test_create_completion_default_params(self, mock_session_class, service):
        """Test create_completion with default parameters."""
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        service.generate(prompt="Test")

        call_args = mock_session.post.call_args
        assert "temperature" not in call_args[1]["json"]
        assert call_args[1]["json"].keys().isdisjoint({"max_tokens", "max_output_tokens"})
        assert call_args[1]["json"]["schema"] is None

    @patch("aiohttp.ClientSession")
    def test_create_completion_custom_params(self, mock_session_class, service):
        """Test create_completion with custom parameters."""
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        service.generate(
            prompt="Test",
            temperature=0.0,
            max_tokens=2000,
            custom_param="value",
        )

        call_args = mock_session.post.call_args
        assert call_args[1]["json"]["temperature"] == 0.0
        assert call_args[1]["json"]["max_output_tokens"] == 2000
        assert call_args[1]["json"]["custom_param"] == "value"

    @patch("aiohttp.ClientSession")
    def test_generate_without_schema_success(self, mock_session_class, service):
        """Test generate method without schema on success."""
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={
                "content": "This is a test response without schema validation.",
                "status": "success",
            },
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        result = service.generate(prompt="Tell me a joke.")

        assert result == {
            "content": "This is a test response without schema validation.",
            "status": "success",
        }

        call_args = mock_session.post.call_args
        assert call_args[1]["json"]["schema"] is None
        assert call_args[1]["json"]["prompt"] == "Tell me a joke."

    @patch("aiohttp.ClientSession")
    def test_generate_without_schema_error(self, mock_session_class, service):
        """Retryable 5xx errors are retried then raised (no schema case)."""
        session_ctx, _, _ = _mock_aiohttp_session(
            status=500,
            raise_for_status=aiohttp.ClientResponseError(
                request_info=MagicMock(),
                history=(),
                status=500,
                message="Internal Server Error",
            ),
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        with pytest.raises(aiohttp.ClientResponseError, match="Internal Server Error"):
            service.generate(prompt="Tell me a joke.")

    @patch("aiohttp.ClientSession")
    def test_generate_retries_on_504_then_succeeds(self, mock_session_class, service):
        """A 504 Gateway Timeout triggers retry; success on the next attempt is returned."""
        call_count = 0

        def mock_post(url, **kwargs):
            nonlocal call_count
            call_count += 1

            resp = MagicMock()
            resp.headers = {}

            if call_count == 1:
                resp.status = 504
                resp.text = AsyncMock(return_value="504 Gateway Time-out")
                resp.raise_for_status.side_effect = aiohttp.ClientResponseError(
                    request_info=MagicMock(),
                    history=(),
                    status=504,
                    message="Gateway Time-out",
                )
            else:
                resp.status = 200
                resp.json = AsyncMock(return_value={"content": "success"})
                resp.raise_for_status = MagicMock()

            ctx = MagicMock()
            ctx.__aenter__ = AsyncMock(return_value=resp)
            ctx.__aexit__ = AsyncMock(return_value=False)
            return ctx

        mock_session = MagicMock()
        mock_session.post = mock_post

        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session_class.return_value = session_ctx

        service.load_model()
        result = service.generate(prompt="Test prompt")

        assert result == {"content": "success"}
        assert call_count == 2

    @patch("aiohttp.ClientSession")
    def test_generate_batch_concurrent(self, mock_session_class, service):
        """Test generate_batch runs prompts concurrently with a shared session."""
        responses = {
            "Prompt A": {"response": "Prompt A"},
            "Prompt B": {"response": "Prompt B"},
            "Prompt C": {"response": "Prompt C"},
        }
        post_calls = []

        def mock_post(url, **kwargs):
            post_calls.append(kwargs)
            prompt = kwargs["json"]["prompt"]
            resp = MagicMock()
            resp.status = 200
            resp.raise_for_status = MagicMock()
            resp.json = AsyncMock(return_value=responses[prompt])

            ctx = MagicMock()
            ctx.__aenter__ = AsyncMock(return_value=resp)
            ctx.__aexit__ = AsyncMock(return_value=False)
            return ctx

        mock_session = MagicMock()
        mock_session.post = mock_post

        session_ctx = MagicMock()
        session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
        session_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session_class.return_value = session_ctx

        service.load_model()
        results = service.generate_batch(
            prompts=["Prompt A", "Prompt B", "Prompt C"],
        )

        assert len(results) == 3
        assert results[0] == {"response": "Prompt A"}
        assert results[1] == {"response": "Prompt B"}
        assert results[2] == {"response": "Prompt C"}

        mock_session_class.assert_called_once()

        for call_kwargs in post_calls:
            assert "_session" not in call_kwargs["json"]

    @patch("aiohttp.ClientSession")
    def test_generate_uses_default_timeout(self, mock_session_class, service):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        service.generate(prompt="Test")

        assert mock_session.post.call_args.kwargs["timeout"].total == DEFAULT_REQUEST_TIMEOUT

    @patch("aiohttp.ClientSession")
    def test_generate_uses_configured_timeout(self, mock_session_class, mock_client):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service = RhesisLLM(api_key="test_key", timeout=150.0)
        service.load_model()
        service.generate(prompt="Test")

        assert mock_session.post.call_args.kwargs["timeout"].total == 150.0

    @patch("aiohttp.ClientSession")
    def test_generate_uses_explicit_timeout(self, mock_session_class, service):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()
        service.generate(prompt="Test", timeout=120.0)

        call_kwargs = mock_session.post.call_args.kwargs

        assert call_kwargs["timeout"].total == 120.0
        assert "timeout" not in call_kwargs["json"]

    @patch("aiohttp.ClientSession")
    def test_generate_respects_scoped_timeout(self, mock_session_class, service):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()

        with scoped_request_timeout(lambda: 75.0):
            service.generate(prompt="Test")

        assert mock_session.post.call_args.kwargs["timeout"].total == 75.0

    @pytest.mark.asyncio
    @patch("aiohttp.ClientSession")
    async def test_async_generate_respects_scoped_timeout(self, mock_session_class, service):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()

        with scoped_request_timeout(lambda: 60.0):
            await service.a_generate(prompt="Test")

        assert mock_session.post.call_args.kwargs["timeout"].total == 60.0

    @patch("aiohttp.ClientSession")
    def test_generate_batch_respects_scoped_timeout(self, mock_session_class, service):
        session_ctx, mock_session, _ = _mock_aiohttp_session(
            response_json={"content": "Test"},
        )
        mock_session_class.return_value = session_ctx

        service.load_model()

        with scoped_request_timeout(lambda: 45.0):
            results = service.generate_batch(["Prompt A", "Prompt B"])

        assert len(results) == 2
        assert mock_session.post.call_count == 2
        mock_session_class.assert_called_once()

        for call in mock_session.post.call_args_list:
            assert call.kwargs["timeout"].total == 45.0
            assert "timeout" not in call.kwargs["json"]


class TestRhesisEmbedder:
    """Timeout handling, mirroring the RhesisLLM tests above."""

    @pytest.fixture
    def mock_client(self):
        with patch("rhesis.sdk.models.providers.native.APIClient") as mock_client_class:
            mock_client = Mock()
            mock_client.api_key = "test_api_key"
            mock_client.get_url.return_value = (
                "https://test.example.com/services/generate/embedding"
            )
            mock_client_class.return_value = mock_client
            yield mock_client_class

    @patch("aiohttp.ClientSession")
    def test_generate_uses_default_timeout(self, mock_session_class, mock_client):
        session_ctx, _, _ = _mock_aiohttp_session(response_json=[0.1, 0.2])
        mock_session_class.return_value = session_ctx

        assert RhesisEmbedder(api_key="test_key").generate("hello") == [0.1, 0.2]
        assert mock_session_class.call_args.kwargs["timeout"].total == DEFAULT_REQUEST_TIMEOUT

    @patch("aiohttp.ClientSession")
    def test_generate_uses_configured_timeout(self, mock_session_class, mock_client):
        session_ctx, _, _ = _mock_aiohttp_session(response_json=[0.1, 0.2])
        mock_session_class.return_value = session_ctx

        embedder = RhesisEmbedder(api_key="test_key", timeout=150.0)
        assert embedder.timeout == 150.0
        embedder.generate("hello")

        assert mock_session_class.call_args.kwargs["timeout"].total == 150.0

    @patch("aiohttp.ClientSession")
    def test_generate_uses_explicit_timeout(self, mock_session_class, mock_client):
        session_ctx, _, _ = _mock_aiohttp_session(response_json=[0.1, 0.2])
        mock_session_class.return_value = session_ctx

        RhesisEmbedder(api_key="test_key", timeout=150.0).generate("hello", timeout=120.0)

        assert mock_session_class.call_args.kwargs["timeout"].total == 120.0

    @patch("aiohttp.ClientSession")
    def test_generate_respects_scoped_timeout(self, mock_session_class, mock_client):
        session_ctx, _, _ = _mock_aiohttp_session(response_json=[0.1, 0.2])
        mock_session_class.return_value = session_ctx

        with scoped_request_timeout(lambda: 75.0):
            RhesisEmbedder(api_key="test_key", timeout=150.0).generate("hello")

        assert mock_session_class.call_args.kwargs["timeout"].total == 75.0

    @patch("aiohttp.ClientSession")
    def test_get_model_forwards_timeout(self, mock_session_class, mock_client):
        from rhesis.sdk.models.factory import get_model

        session_ctx, _, _ = _mock_aiohttp_session(response_json=[0.1, 0.2])
        mock_session_class.return_value = session_ctx

        embedder = get_model("rhesis", model_type="embedding", api_key="test_key", timeout=99.0)
        assert isinstance(embedder, RhesisEmbedder)
        assert embedder.timeout == 99.0
        embedder.generate("hello")

        assert mock_session_class.call_args.kwargs["timeout"].total == 99.0


class TestRhesisLLMUsageHeaderForwarding:
    """`X-Rhesis-Usage` response header -- see
    `apps/backend/.../routers/services.py:generate_content_endpoint`'s
    docstring. The platform relay attaches this header (not a body field)
    when it captured usage from its own model call; `create_completion` is
    the one place with access to the raw response to read it.
    """

    @pytest.fixture
    def mock_env_vars(self):
        with patch.dict(
            os.environ,
            {
                "RHESIS_API_KEY": "test_api_key",
                "RHESIS_BASE_URL": "https://test.example.com",
            },
        ):
            yield

    @pytest.fixture
    def mock_client(self):
        with patch("rhesis.sdk.models.providers.native.APIClient") as mock_client_class:
            mock_client = Mock()
            mock_client.api_key = "test_api_key"
            mock_client.get_url.return_value = "https://test.example.com/services/generate/content"
            mock_client_class.return_value = mock_client
            yield mock_client_class

    @patch("aiohttp.ClientSession")
    def test_emits_usage_from_header(self, mock_session_class, mock_env_vars, mock_client):
        received = []
        service = RhesisLLM(on_usage=received.append)
        service.load_model()

        session_ctx, _, _ = _mock_aiohttp_session(
            response_json="hi there",
            headers={"X-Rhesis-Usage": '{"total_tokens": 42}'},
        )
        mock_session_class.return_value = session_ctx

        result = service.generate(prompt="Test prompt")

        assert result == "hi there"
        assert received == [{"input_tokens": 0, "output_tokens": 0, "total_tokens": 42}]

    @patch("aiohttp.ClientSession")
    def test_no_header_means_no_emission(self, mock_session_class, mock_env_vars, mock_client):
        received = []
        service = RhesisLLM(on_usage=received.append)
        service.load_model()

        session_ctx, _, _ = _mock_aiohttp_session(response_json="hi there")
        mock_session_class.return_value = session_ctx

        service.generate(prompt="Test prompt")

        assert received == []

    @patch("aiohttp.ClientSession")
    def test_malformed_header_is_ignored_not_raised(
        self, mock_session_class, mock_env_vars, mock_client
    ):
        received = []
        service = RhesisLLM(on_usage=received.append)
        service.load_model()

        session_ctx, _, _ = _mock_aiohttp_session(
            response_json="hi there",
            headers={"X-Rhesis-Usage": "not-valid-json"},
        )
        mock_session_class.return_value = session_ctx

        result = service.generate(prompt="Test prompt")

        assert result == "hi there"
        assert received == []

    @patch("aiohttp.ClientSession")
    def test_without_on_usage_configured_header_is_harmlessly_ignored(
        self, mock_session_class, mock_env_vars, mock_client
    ):
        service = RhesisLLM()
        service.load_model()

        session_ctx, _, _ = _mock_aiohttp_session(
            response_json="hi there",
            headers={"X-Rhesis-Usage": '{"total_tokens": 42}'},
        )
        mock_session_class.return_value = session_ctx

        result = service.generate(prompt="Test prompt")

        assert result == "hi there"
