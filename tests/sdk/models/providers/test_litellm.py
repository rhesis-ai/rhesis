import asyncio
from unittest.mock import AsyncMock, Mock, patch

import litellm
import pytest
from pydantic import BaseModel, ValidationError

from rhesis.sdk.config import DEFAULT_LLM_TIMEOUT
from rhesis.sdk.models import LiteLLM
from rhesis.sdk.models.providers.litellm import LiteLLMEmbedder
from rhesis.sdk.models.request_timeout import scoped_request_timeout


class TestLiteLLM:
    def test_init_without_api_key(self):
        model_name = "provider/model"
        llm = LiteLLM(model_name)
        assert llm.model_name == model_name
        assert llm.api_key is None

    def test_init_with_api_key(self):
        api_key = "test_api_key"
        model_name = "provider/model"
        llm = LiteLLM(model_name, api_key=api_key)
        assert llm.model_name == model_name
        assert llm.api_key == api_key

    def test_init_without_name(self):
        with pytest.raises(ValueError):
            LiteLLM(None)

    def test_init_with_empty_string(self):
        with pytest.raises(ValueError):
            LiteLLM("")

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_without_schema_without_api_key(self, mock_completion):
        """Test generate method without schema returns string response"""
        # Mock the completion response
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Hello, this is a test response"
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompt = "Hello, how are you?"

        result = llm.generate(prompt)

        assert result == "Hello, this is a test response"
        mock_completion.assert_called_once_with(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_without_schema_with_api_key(self, mock_completion):
        """Test generate method without schema returns string response"""
        # Mock the completion response
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Hello, this is a test response"
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        api_key = "test_api_key"
        llm = LiteLLM(model_name, api_key=api_key)
        prompt = "Hello, how are you?"

        result = llm.generate(prompt)

        assert result == "Hello, this is a test response"
        mock_completion.assert_called_once_with(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format=None,
            api_key=api_key,
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_with_schema_without_api_key(self, mock_completion):
        """Test generate method with schema returns validated dict response"""

        # Define a test schema
        class TestSchema(BaseModel):
            name: str
            age: int
            city: str

        # Mock the completion response with JSON string
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = '{"name": "John", "age": 30, "city": "New York"}'
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        llm = LiteLLM(model_name=model_name)
        prompt = "Generate a person's information"

        result = llm.generate(prompt, schema=TestSchema)

        assert isinstance(result, dict)
        assert result["name"] == "John"
        assert result["age"] == 30
        assert result["city"] == "New York"

        mock_completion.assert_called_once_with(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format=TestSchema,
            api_key=None,
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_with_schema_with_api_key(self, mock_completion):
        """Test generate method with schema returns validated dict response"""

        # Define a test schema
        class TestSchema(BaseModel):
            name: str
            age: int
            city: str

        # Mock the completion response with JSON string
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = '{"name": "John", "age": 30, "city": "New York"}'
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        api_key = "test_api_key"
        llm = LiteLLM(model_name=model_name, api_key=api_key)
        prompt = "Generate a person's information"

        result = llm.generate(prompt, schema=TestSchema)

        assert isinstance(result, dict)
        assert result["name"] == "John"
        assert result["age"] == 30
        assert result["city"] == "New York"

        mock_completion.assert_called_once_with(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format=TestSchema,
            api_key=api_key,
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_with_schema_invalid_response(self, mock_completion):
        """Test generate method with schema raises error for invalid response"""

        # Define a test schema
        class TestSchema(BaseModel):
            name: str
            age: int

        # Mock the completion response with invalid JSON
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = '{"name": "John"}'  # Missing age field
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        llm = LiteLLM(model_name=model_name)
        prompt = "Generate a person's information"

        with pytest.raises(ValidationError):  # Should raise validation error
            llm.generate(prompt, schema=TestSchema)

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_with_additional_kwargs(self, mock_completion):
        """Test generate method passes additional kwargs to completion"""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Test response"
        mock_completion.return_value = mock_response

        model_name = "provider/model"
        llm = LiteLLM(model_name=model_name)
        prompt = "Test prompt"

        llm.generate(prompt, temperature=0.7, max_tokens=100)

        mock_completion.assert_called_once_with(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
            temperature=0.7,
            max_tokens=100,
        )

    # Tests for generate_batch method

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_without_schema(self, mock_batch_completion):
        """Test generate_batch method without schema returns list of string responses"""
        # Mock the batch completion response
        mock_response1 = Mock()
        mock_response1.choices = [Mock()]
        mock_response1.choices[0].message.content = "Response 1"

        mock_response2 = Mock()
        mock_response2.choices = [Mock()]
        mock_response2.choices[0].message.content = "Response 2"

        mock_batch_completion.return_value = [mock_response1, mock_response2]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Prompt 1", "Prompt 2"]

        result = llm.generate_batch(prompts)

        assert result == ["Response 1", "Response 2"]
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[
                [{"role": "user", "content": "Prompt 1"}],
                [{"role": "user", "content": "Prompt 2"}],
            ],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_api_key(self, mock_batch_completion):
        """Test generate_batch method passes api_key correctly"""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Response"
        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        api_key = "test_api_key"
        llm = LiteLLM(model_name, api_key=api_key)
        prompts = ["Test prompt"]

        result = llm.generate_batch(prompts)

        assert result == ["Response"]
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[[{"role": "user", "content": "Test prompt"}]],
            response_format=None,
            api_key=api_key,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_system_prompt(self, mock_batch_completion):
        """Test generate_batch method with system prompt"""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Response"
        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["User prompt"]
        system_prompt = "You are a helpful assistant."

        result = llm.generate_batch(prompts, system_prompt=system_prompt)

        assert result == ["Response"]
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[
                [
                    {"role": "system", "content": "You are a helpful assistant."},
                    {"role": "user", "content": "User prompt"},
                ]
            ],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_schema(self, mock_batch_completion):
        """Test generate_batch method with schema returns list of validated dicts"""

        class TestSchema(BaseModel):
            name: str
            value: int

        mock_response1 = Mock()
        mock_response1.choices = [Mock()]
        mock_response1.choices[0].message.content = '{"name": "Alice", "value": 10}'

        mock_response2 = Mock()
        mock_response2.choices = [Mock()]
        mock_response2.choices[0].message.content = '{"name": "Bob", "value": 20}'

        mock_batch_completion.return_value = [mock_response1, mock_response2]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Generate Alice", "Generate Bob"]

        result = llm.generate_batch(prompts, schema=TestSchema)

        assert len(result) == 2
        assert result[0] == {"name": "Alice", "value": 10}
        assert result[1] == {"name": "Bob", "value": 20}

        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[
                [{"role": "user", "content": "Generate Alice"}],
                [{"role": "user", "content": "Generate Bob"}],
            ],
            response_format=TestSchema,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_n_greater_than_one(self, mock_batch_completion):
        """Test generate_batch method with n > 1 returns multiple responses per prompt"""
        # Each response has multiple choices when n > 1
        mock_response = Mock()
        mock_choice1 = Mock()
        mock_choice1.message.content = "Response A"
        mock_choice2 = Mock()
        mock_choice2.message.content = "Response B"
        mock_response.choices = [mock_choice1, mock_choice2]

        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Test prompt"]

        result = llm.generate_batch(prompts, n=2)

        assert len(result) == 2
        assert result == ["Response A", "Response B"]
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[[{"role": "user", "content": "Test prompt"}]],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            n=2,
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_multiple_prompts_with_n(self, mock_batch_completion):
        """Test generate_batch with multiple prompts and n > 1"""
        mock_response1 = Mock()
        mock_choice1a = Mock()
        mock_choice1a.message.content = "Response 1a"
        mock_choice1b = Mock()
        mock_choice1b.message.content = "Response 1b"
        mock_response1.choices = [mock_choice1a, mock_choice1b]

        mock_response2 = Mock()
        mock_choice2a = Mock()
        mock_choice2a.message.content = "Response 2a"
        mock_choice2b = Mock()
        mock_choice2b.message.content = "Response 2b"
        mock_response2.choices = [mock_choice2a, mock_choice2b]

        mock_batch_completion.return_value = [mock_response1, mock_response2]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Prompt 1", "Prompt 2"]

        result = llm.generate_batch(prompts, n=2)

        # Should have 2 prompts * 2 responses each = 4 total responses
        assert len(result) == 4
        assert result == ["Response 1a", "Response 1b", "Response 2a", "Response 2b"]

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_schema_invalid_response(self, mock_batch_completion):
        """Test generate_batch with schema raises error for invalid response"""

        class TestSchema(BaseModel):
            name: str
            value: int

        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = '{"name": "Alice"}'  # Missing value

        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Generate data"]

        with pytest.raises(ValidationError):  # Should raise validation error
            llm.generate_batch(prompts, schema=TestSchema)

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_additional_kwargs(self, mock_batch_completion):
        """Test generate_batch method passes additional kwargs to batch_completion"""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Response"
        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Test prompt"]

        llm.generate_batch(prompts, temperature=0.7, max_tokens=100)

        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[[{"role": "user", "content": "Test prompt"}]],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
            temperature=0.7,
            max_tokens=100,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_empty_prompts(self, mock_batch_completion):
        """Test generate_batch with empty prompts list"""
        mock_batch_completion.return_value = []

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = []

        result = llm.generate_batch(prompts)

        assert result == []
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[],
            response_format=None,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )

    # Tests for Connection: close injection in async paths

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_injects_connection_close(self, mock_acompletion):
        """a_generate must always include Connection: close in extra_headers."""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "ok"
        mock_acompletion.return_value = mock_response

        llm = LiteLLM("provider/model")
        await llm.a_generate(prompt="hello")

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("extra_headers", {}).get("Connection") == "close"

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_preserves_caller_extra_headers(self, mock_acompletion):
        """Caller-supplied extra_headers survive alongside the injected Connection header."""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "ok"
        mock_acompletion.return_value = mock_response

        llm = LiteLLM("provider/model")
        await llm.a_generate(prompt="hello", extra_headers={"X-Custom": "value"})

        _, kwargs = mock_acompletion.call_args
        headers = kwargs.get("extra_headers", {})
        assert headers.get("Connection") == "close"
        assert headers.get("X-Custom") == "value"

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_stream_injects_connection_close(self, mock_acompletion):
        """_a_generate_stream (streaming path) must include Connection: close."""

        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))])

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("provider/model")
        chunks = []
        async for chunk in await llm.a_generate(prompt="hello", stream=True):
            chunks.append(chunk)

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("extra_headers", {}).get("Connection") == "close"

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_stream_requests_usage_by_default(self, mock_acompletion):
        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))], usage=None)

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("provider/model")
        async for _ in await llm.a_generate(prompt="hello", stream=True):
            pass

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("stream_options") == {"include_usage": True}

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_stream_caller_stream_options_not_overwritten(self, mock_acompletion):
        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))], usage=None)

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("provider/model")
        async for _ in await llm.a_generate(
            prompt="hello", stream=True, stream_options={"include_usage": False}
        ):
            pass

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("stream_options") == {"include_usage": False}

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_stream_emits_usage_from_the_final_chunk(self, mock_acompletion):
        """Regression: streaming never called _emit_usage at all, so a fully
        wired hosted model still reported zero MODEL_TOKENS when the caller
        streamed (test-config generation, explorer suggestions)."""
        emitted = []
        usage_chunk = Mock(choices=[])
        usage_chunk.usage = {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}

        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))], usage=None)
            yield usage_chunk

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("provider/model")
        llm.on_usage = emitted.append
        chunks = [c async for c in await llm.a_generate(prompt="hello", stream=True)]

        assert chunks == ["tok"]
        assert emitted == [{"input_tokens": 5, "output_tokens": 7, "total_tokens": 12}]

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_stream_skips_the_choiceless_usage_chunk(self, mock_acompletion):
        """The final usage-carrying chunk has no choices and must not raise
        IndexError, and must not yield an empty/garbage token."""
        usage_chunk = Mock(choices=[])
        usage_chunk.usage = {"total_tokens": 1}

        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))], usage=None)
            yield usage_chunk

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("provider/model")
        chunks = [c async for c in await llm.a_generate(prompt="hello", stream=True)]

        assert chunks == ["tok"]

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_a_generate_caller_connection_header_not_overwritten(self, mock_acompletion):
        """A caller-supplied Connection header value is kept unchanged (setdefault semantics)."""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "ok"
        mock_acompletion.return_value = mock_response

        llm = LiteLLM("provider/model")
        await llm.a_generate(prompt="hello", extra_headers={"Connection": "keep-alive"})

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("extra_headers", {}).get("Connection") == "keep-alive"

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_schema_and_system_prompt(self, mock_batch_completion):
        """Test generate_batch with both schema and system prompt"""

        class TestSchema(BaseModel):
            result: str

        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = '{"result": "success"}'
        mock_batch_completion.return_value = [mock_response]

        model_name = "provider/model"
        llm = LiteLLM(model_name)
        prompts = ["Do something"]
        system_prompt = "You are an assistant."

        result = llm.generate_batch(prompts, system_prompt=system_prompt, schema=TestSchema)

        assert result == [{"result": "success"}]
        mock_batch_completion.assert_called_once_with(
            model=model_name,
            messages=[
                [
                    {"role": "system", "content": "You are an assistant."},
                    {"role": "user", "content": "Do something"},
                ]
            ],
            response_format=TestSchema,
            api_key=None,
            api_base=None,
            api_version=None,
            n=1,
            timeout=300,
        )


class TestLiteLLMTimeout:
    """A hung upstream call must not block a worker thread forever: every LiteLLM call
    carries a request timeout (default DEFAULT_LLM_TIMEOUT), overridable per instance
    and per call."""

    def test_default_timeout(self):
        assert LiteLLM("provider/model").timeout == DEFAULT_LLM_TIMEOUT

    def test_explicit_instance_timeout(self):
        assert LiteLLM("provider/model", timeout=5).timeout == 5

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_default_timeout_passed_to_acompletion(self, mock_completion):
        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        LiteLLM("provider/model").generate("hi")
        assert mock_completion.call_args.kwargs["timeout"] == DEFAULT_LLM_TIMEOUT

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_instance_timeout_passed_to_acompletion(self, mock_completion):
        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        LiteLLM("provider/model", timeout=7).generate("hi")
        assert mock_completion.call_args.kwargs["timeout"] == 7

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_per_call_timeout_overrides_instance(self, mock_completion):
        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        LiteLLM("provider/model", timeout=7).generate("hi", timeout=1)
        assert mock_completion.call_args.kwargs["timeout"] == 1

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_timeout_passed_to_batch_completion(self, mock_batch):
        mock_batch.return_value = [Mock(choices=[Mock(message=Mock(content="ok"))])]
        LiteLLM("provider/model", timeout=8).generate_batch(["hi"])
        assert mock_batch.call_args.kwargs["timeout"] == 8

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_subclass_enforces_default_timeout(self, mock_completion):
        """Thin LiteLLM subclasses (OpenAI, Gemini, …) inherit the default timeout on
        every call, so a hung upstream call can never block indefinitely."""
        from rhesis.sdk.models.providers.openai import OpenAILLM

        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        OpenAILLM("gpt-4o", api_key="x").generate("hi")
        assert mock_completion.call_args.kwargs["timeout"] == DEFAULT_LLM_TIMEOUT

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_subclass_per_call_timeout_override(self, mock_completion):
        """A per-call timeout overrides the default on any provider, including subclasses."""
        from rhesis.sdk.models.providers.openai import OpenAILLM

        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        OpenAILLM("gpt-4o", api_key="x").generate("hi", timeout=2)
        assert mock_completion.call_args.kwargs["timeout"] == 2

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_scoped_timeout_passed_to_acompletion(self, mock_completion):
        """Scoped timeout overrides the instance timeout and is restored afterward."""
        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        llm = LiteLLM("provider/model", timeout=300)

        with scoped_request_timeout(lambda: 150.0):
            llm.generate("hi")
            assert mock_completion.call_args.kwargs["timeout"] == 150.0

        llm.generate("hi")
        assert mock_completion.call_args.kwargs["timeout"] == 300

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_scoped_timeout_passed_to_async_completion(self, mock_completion):
        """Scoped timeout is propagated during asynchronous generation."""
        mock_completion.return_value = Mock(choices=[Mock(message=Mock(content="ok"))])
        llm = LiteLLM("provider/model", timeout=300)

        with scoped_request_timeout(lambda: 150.0):
            await llm.a_generate("hi")

        assert mock_completion.call_args.kwargs["timeout"] == 150.0

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_scoped_timeout_passed_to_streaming_completion(self, mock_completion):
        """Scoped timeout is propagated during streaming generation."""

        async def _fake_stream():
            yield Mock(choices=[Mock(delta=Mock(content="tok"))], usage=None)

        mock_completion.return_value = _fake_stream()
        llm = LiteLLM("provider/model", timeout=300)

        with scoped_request_timeout(lambda: 150.0):
            async for _ in await llm.a_generate("hi", stream=True):
                pass

        assert mock_completion.call_args.kwargs["timeout"] == 150.0

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_scoped_timeout_passed_to_batch_completion(self, mock_batch):
        """Scoped timeout is propagated during batch generation."""
        mock_batch.return_value = [Mock(choices=[Mock(message=Mock(content="ok"))])]
        llm = LiteLLM("provider/model", timeout=300)

        with scoped_request_timeout(lambda: 150.0):
            llm.generate_batch(["hi"])

        assert mock_batch.call_args.kwargs["timeout"] == 150.0


class TestLiteLLMEmbedderTimeout:
    def test_default_timeout(self):
        assert LiteLLMEmbedder("provider/embed").timeout == DEFAULT_LLM_TIMEOUT

    @patch("rhesis.sdk.models.providers.litellm.embedding")
    def test_timeout_passed_to_embedding(self, mock_embedding):
        mock_embedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}
        LiteLLMEmbedder("provider/embed", timeout=9).generate_batch(["hi"])
        assert mock_embedding.call_args.kwargs["timeout"] == 9

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.aembedding", new_callable=AsyncMock)
    async def test_timeout_passed_to_aembedding(self, mock_aembedding):
        mock_aembedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}
        await LiteLLMEmbedder("provider/embed", timeout=4).a_generate("hi")
        assert mock_aembedding.call_args.kwargs["timeout"] == 4


class TestLiteLLMUsageEmission:
    """Token usage must reach ``on_usage`` for every LiteLLM-backed provider.

    Only the Rhesis-native and Polyphemus providers emitted before, so a
    deployment whose default model is e.g. ``vertex_ai/gemini-2.5-flash``
    (VertexAILLM subclasses LiteLLM) never reported any token usage.
    """

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_emits_normalized_usage(self, mock_completion):
        emitted = []
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "hi"
        mock_response.usage = {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        }
        mock_completion.return_value = mock_response

        llm = LiteLLM("vertex_ai/gemini-2.5-flash")
        llm.on_usage = emitted.append  # what get_model() does after construction
        llm.generate("hello")

        assert emitted == [{"input_tokens": 10, "output_tokens": 20, "total_tokens": 30}]

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_without_callback_is_a_noop(self, mock_completion):
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "hi"
        mock_response.usage = {"total_tokens": 30}
        mock_completion.return_value = mock_response

        assert LiteLLM("provider/model").generate("hello") == "hi"

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_tolerates_a_response_without_usage(self, mock_completion):
        emitted = []
        mock_response = Mock(spec=["choices"])
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "hi"
        mock_completion.return_value = mock_response

        llm = LiteLLM("provider/model")
        llm.on_usage = emitted.append
        llm.generate("hello")

        assert emitted == []

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_emits_one_summed_callback(self, mock_batch_completion):
        """One accrual per batch, not per prompt: the callback queues a
        durable write. Bulk test generation runs through this path."""
        emitted = []

        def _resp(content, total):
            r = Mock()
            choice = Mock()
            choice.message.content = content
            r.choices = [choice]
            r.usage = {"prompt_tokens": 1, "completion_tokens": total - 1}
            return r

        mock_batch_completion.return_value = [_resp("a", 30), _resp("b", 70)]

        llm = LiteLLM("vertex_ai/gemini-2.5-flash")
        llm.on_usage = emitted.append
        results = llm.generate_batch(["p1", "p2"])

        assert results == ["a", "b"]
        assert len(emitted) == 1
        assert emitted[0]["total_tokens"] == 100


class TestLiteLLMPromptCacheMarks:
    @pytest.mark.parametrize(
        "model_name, expected",
        [
            ("anthropic/claude-sonnet-4-5", True),
            ("gemini/gemini-2.5-flash", True),
            ("vertex_ai/gemini-3.1-flash-lite", True),
            ("vertex_ai/claude-sonnet-4-5", True),
            ("openai/gpt-4o", False),
            ("vertex_ai/meta/llama-3", False),
            ("litellm_proxy/gemini-2.5-flash", False),
        ],
    )
    def test_routes_that_honour_cache_marks(self, model_name, expected):
        assert LiteLLM(model_name=model_name).caches_marked_prompts is expected


class TestLiteLLMRefusal:
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_returns_refusal_when_content_is_none(self, mock_completion):
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = None
        mock_response.choices[0].message.refusal = "I cannot assist with that request."
        mock_completion.return_value = mock_response

        result = LiteLLM("openai/gpt-4o").generate("restricted prompt")

        assert result == "I cannot assist with that request."

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_with_schema_raises_value_error_on_refusal(self, mock_completion):
        class TestSchema(BaseModel):
            answer: str

        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = None
        mock_response.choices[0].message.refusal = "I cannot comply with this request."
        mock_completion.return_value = mock_response

        with pytest.raises(ValueError, match="I cannot comply with this request."):
            LiteLLM("openai/gpt-4o").generate("restricted prompt", schema=TestSchema)

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_returns_refusal_when_content_is_none(self, mock_batch_completion):
        ok_resp = Mock()
        ok_choice = Mock()
        ok_choice.message.content = "ok"
        ok_choice.message.refusal = None
        ok_resp.choices = [ok_choice]
        ok_resp.usage = None

        refusal_resp = Mock()
        refusal_choice = Mock()
        refusal_choice.message.content = None
        refusal_choice.message.refusal = "Cannot answer."
        refusal_resp.choices = [refusal_choice]
        refusal_resp.usage = None

        mock_batch_completion.return_value = [ok_resp, refusal_resp]

        results = LiteLLM("openai/gpt-4o").generate_batch(["p1", "p2"])

        assert results == ["ok", "Cannot answer."]

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_with_schema_raises_value_error_on_refusal(self, mock_batch_completion):
        class TestSchema(BaseModel):
            answer: str

        refusal_resp = Mock()
        refusal_choice = Mock()
        refusal_choice.message.content = None
        refusal_choice.message.refusal = "Blocked by safety policy."
        refusal_resp.choices = [refusal_choice]
        refusal_resp.usage = None

        mock_batch_completion.return_value = [refusal_resp]

        with pytest.raises(ValueError, match="Blocked by safety policy."):
            LiteLLM("openai/gpt-4o").generate_batch(["restricted prompt"], schema=TestSchema)

    @pytest.mark.parametrize("choices", [[], None])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_raises_value_error_on_empty_choices(self, mock_completion, choices):
        mock_response = Mock()
        mock_response.choices = choices
        mock_response.usage = None
        mock_completion.return_value = mock_response

        with pytest.raises(ValueError, match="returned no choices"):
            LiteLLM("openai/gpt-4o").generate("restricted prompt")

    @pytest.mark.parametrize("choices", [[], None])
    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_raises_value_error_on_empty_choices(
        self, mock_batch_completion, choices
    ):
        mock_response = Mock()
        mock_response.choices = choices
        mock_response.usage = None
        mock_batch_completion.return_value = [mock_response]

        with pytest.raises(ValueError, match="returned no choices"):
            LiteLLM("openai/gpt-4o").generate_batch(["restricted prompt"])

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_raises_the_provider_error(self, mock_batch_completion):
        """batch_completion returns a failed request's exception instead of raising it."""
        error = litellm.RateLimitError(
            message="Rate limit reached", llm_provider="openai", model="gpt-4o"
        )
        mock_batch_completion.return_value = [error]

        with pytest.raises(litellm.RateLimitError, match="Rate limit reached"):
            LiteLLM("openai/gpt-4o").generate_batch(["prompt"])


def _sampling_response(content="ok"):
    response = Mock()
    response.choices = [Mock()]
    response.choices[0].message.content = content
    return response


CLAUDE_WITHOUT_SAMPLING = [
    "anthropic/claude-haiku-5-5",
    "anthropic/claude-opus-4-7-20260416",
    "azure_ai/claude-haiku-5-5",
    "bedrock/us.anthropic.claude-haiku-5-5",
    "bedrock/converse/global.anthropic.claude-opus-5-6",
    "vertex_ai/claude-haiku-5-5",
    "vertex_ai/claude-haiku-5-5@default",
]

MODELS_THAT_KEEP_SAMPLING = [
    "anthropic/claude-haiku-4-5",
    "azure_ai/claude-haiku-4-5",
    "bedrock/us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "vertex_ai/claude-haiku-4-5@20251001",
    "anthropic/a-claude-model-litellm-does-not-know",
    "an-unknown-route/claude-haiku-5-5",
    "openrouter/anthropic/claude-haiku-5.5",
    # refuses temperature=0.0 too, but takes it with reasoning off (see OpenAILLM)
    "openai/gpt-6-luna",
    "gemini/gemini-3.1-flash-lite",
]


class TestRefusedClaudeSamplingIsLeftOut:
    """Claude Opus 4.7 and the models after it take no top_p and no temperature other than 1."""

    @pytest.mark.parametrize("model_id", CLAUDE_WITHOUT_SAMPLING)
    @pytest.mark.parametrize("temperature", [0.0, 0.7])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_leaves_out_temperature(self, mock_completion, temperature, model_id):
        mock_completion.return_value = _sampling_response()

        LiteLLM(model_id).generate("Rate this answer", temperature=temperature, max_tokens=100)

        sent = mock_completion.call_args.kwargs
        assert "temperature" not in sent
        assert sent["max_tokens"] == 100

    @pytest.mark.parametrize("model_id", CLAUDE_WITHOUT_SAMPLING)
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_leaves_out_top_p(self, mock_completion, model_id):
        mock_completion.return_value = _sampling_response()

        LiteLLM(model_id).generate("Hi", top_p=0.9)

        assert "top_p" not in mock_completion.call_args.kwargs

    @pytest.mark.parametrize("model_id", CLAUDE_WITHOUT_SAMPLING)
    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_leaves_out_temperature(self, mock_batch_completion, model_id):
        mock_batch_completion.return_value = [_sampling_response()]

        LiteLLM(model_id).generate_batch(["Rate this answer"], temperature=0.0)

        assert "temperature" not in mock_batch_completion.call_args.kwargs

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_stream_leaves_out_temperature(self, mock_completion):
        async def chunks():
            return
            yield

        mock_completion.return_value = chunks()

        async def consume():
            stream = await LiteLLM("anthropic/claude-haiku-5-5").a_generate(
                "Hi", stream=True, temperature=0.0
            )
            return [chunk async for chunk in stream]

        asyncio.run(consume())

        sent = mock_completion.call_args.kwargs
        assert sent["stream"] is True
        assert "temperature" not in sent

    @pytest.mark.parametrize("kwargs", [{}, {"temperature": 1}, {"top_k": 5}])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_other_calls_are_left_as_they_are(self, mock_completion, kwargs):
        mock_completion.return_value = _sampling_response()

        LiteLLM("anthropic/claude-haiku-5-5").generate("Hi", **kwargs)

        sent = mock_completion.call_args.kwargs
        assert {k: sent[k] for k in ("temperature", "top_p", "top_k") if k in sent} == kwargs

    @pytest.mark.parametrize("model_id", MODELS_THAT_KEEP_SAMPLING)
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_other_models_keep_their_sampling_parameters(self, mock_completion, model_id):
        mock_completion.return_value = _sampling_response()

        LiteLLM(model_id).generate("Hi", temperature=0.0, top_p=0.9)

        sent = mock_completion.call_args.kwargs
        assert (sent["temperature"], sent["top_p"]) == (0.0, 0.9)

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_provider_classes_leave_out_temperature(self, mock_completion):
        from rhesis.sdk.models.providers.azure_ai import AzureAILLM
        from rhesis.sdk.models.providers.bedrock import BedrockLLM

        mock_completion.return_value = _sampling_response()
        models = [
            AzureAILLM("claude-haiku-5-5", api_key="test_key", api_base="https://example.test"),
            BedrockLLM("us.anthropic.claude-haiku-5-5", api_key="test_key"),
        ]

        for model in models:
            model.generate("Rate this answer", temperature=0.0)
            assert "temperature" not in mock_completion.call_args.kwargs

    @patch("rhesis.sdk.models.providers.litellm.get_optional_params")
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_litellm_is_not_asked_without_a_sampling_parameter(self, mock_completion, mock_check):
        mock_completion.return_value = _sampling_response()

        LiteLLM("anthropic/claude-haiku-5-5").generate("Hi", max_tokens=100)
        LiteLLM("openai/gpt-6-luna").generate("Hi", temperature=0.0)

        mock_check.assert_not_called()

    @pytest.mark.parametrize("model_id", CLAUDE_WITHOUT_SAMPLING)
    def test_litellm_refuses_the_judge_temperature(self, model_id):
        from litellm.utils import get_optional_params

        provider, _, model = model_id.partition("/")

        # litellm's own check, without making a call. If it stops refusing, the code under
        # test is no longer needed.
        with pytest.raises(litellm.UnsupportedParamsError):
            get_optional_params(model=model, custom_llm_provider=provider, temperature=0.0)


class TestResponseFormatOnRoutesWithoutIt:
    """A route that takes no ``response_format`` (Cohere) refuses the call, so the schema is
    asked for in the prompt instead and the reply is parsed tolerantly."""

    @staticmethod
    def _schema():
        class Answer(BaseModel):
            text: str

        return Answer

    @staticmethod
    def _response(content):
        response = Mock()
        response.choices = [Mock()]
        response.choices[0].message.content = content
        response.usage = None
        return response

    def test_litellm_refuses_response_format_for_cohere(self):
        """litellm's own answer, without making a call. If Cohere starts accepting the
        parameter the fallback below is no longer needed."""
        assert (
            litellm.supports_response_schema(model="command-r-plus", custom_llm_provider="cohere")
            is False
        )
        supported = litellm.get_supported_openai_params(
            model="command-r-plus", custom_llm_provider="cohere"
        )
        assert supported is not None
        assert "response_format" not in supported

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_cohere_schema_asks_for_the_json_in_the_prompt(self, mock_completion):
        mock_completion.return_value = self._response('Here you go: {"text": "hi"}')

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        result = llm.generate("Say hi", schema=self._schema())

        assert result == {"text": "hi"}
        kwargs = mock_completion.call_args.kwargs
        assert kwargs["response_format"] is None
        assert kwargs["messages"][1] == {"role": "user", "content": "Say hi"}
        system = kwargs["messages"][0]
        assert system["role"] == "system"
        assert "JSON object matching this JSON schema" in system["content"]
        assert '"text"' in system["content"]

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_caller_system_prompt_is_kept_and_extended(self, mock_completion):
        mock_completion.return_value = self._response('{"text": "hi"}')

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        llm.generate("Say hi", system_prompt="You are terse.", schema=self._schema())

        messages = mock_completion.call_args.kwargs["messages"]
        assert len(messages) == 2
        assert messages[0]["content"].startswith("You are terse.")
        assert "JSON object matching this JSON schema" in messages[0]["content"]
        assert messages[1] == {"role": "user", "content": "Say hi"}

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_a_route_with_response_format_keeps_it(self, mock_completion):
        """The control: a provider that accepts the parameter is untouched."""
        mock_completion.return_value = self._response('{"text": "hi"}')
        schema = self._schema()

        llm = LiteLLM("openai/gpt-4o", api_key="test_key")
        result = llm.generate("Say hi", system_prompt="You are terse.", schema=schema)

        assert result == {"text": "hi"}
        kwargs = mock_completion.call_args.kwargs
        assert kwargs["response_format"] is schema
        assert kwargs["messages"] == [
            {"role": "system", "content": "You are terse."},
            {"role": "user", "content": "Say hi"},
        ]

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_no_schema_leaves_a_refusing_route_alone(self, mock_completion):
        mock_completion.return_value = self._response("hi")

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        assert llm.generate("Say hi") == "hi"

        kwargs = mock_completion.call_args.kwargs
        assert kwargs["response_format"] is None
        assert kwargs["messages"] == [{"role": "user", "content": "Say hi"}]

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_a_reply_with_no_json_names_the_model(self, mock_completion):
        mock_completion.return_value = self._response("I cannot help with that.")

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        with pytest.raises(ValueError, match="takes no response_format"):
            llm.generate("Say hi", schema=self._schema())

    @pytest.mark.asyncio
    @patch("rhesis.sdk.models.providers.litellm.acompletion", new_callable=AsyncMock)
    async def test_streaming_sends_no_response_format_either(self, mock_acompletion):
        async def _fake_stream(*args, **kwargs):
            yield Mock(choices=[Mock(delta=Mock(content="tok"))])

        mock_acompletion.return_value = _fake_stream()

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        async for _ in await llm.a_generate(prompt="hi", schema=self._schema(), stream=True):
            pass

        _, kwargs = mock_acompletion.call_args
        assert kwargs.get("response_format") is None

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_batch_on_a_refusing_route_asks_for_the_json_too(self, mock_batch):
        mock_batch.return_value = [
            self._response('{"text": "one"}'),
            self._response('{"text": "two"}'),
        ]

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        result = llm.generate_batch(["first", "second"], schema=self._schema())

        assert result == [{"text": "one"}, {"text": "two"}]
        kwargs = mock_batch.call_args.kwargs
        assert kwargs["response_format"] is None
        first_messages = kwargs["messages"][0]
        assert [message["role"] for message in first_messages] == ["system", "user"]
        assert "JSON object matching this JSON schema" in first_messages[0]["content"]
        assert first_messages[1] == {"role": "user", "content": "first"}

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_batch_on_a_route_with_response_format_keeps_it(self, mock_batch):
        """The control for the batch path."""
        mock_batch.return_value = [self._response('{"text": "one"}')]
        schema = self._schema()

        llm = LiteLLM("openai/gpt-4o", api_key="test_key")
        result = llm.generate_batch(["first"], system_prompt="You are terse.", schema=schema)

        assert result == [{"text": "one"}]
        kwargs = mock_batch.call_args.kwargs
        assert kwargs["response_format"] is schema
        assert kwargs["messages"][0][0] == {"role": "system", "content": "You are terse."}

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_the_last_json_object_is_the_answer(self, mock_completion):
        """A reply that shows an example first still yields the real answer."""
        mock_completion.return_value = self._response(
            'For example {"text": "example"} and here is yours: {"text": "real"}'
        )

        llm = LiteLLM("cohere/command-r-plus", api_key="test_key")
        assert llm.generate("Say hi", schema=self._schema()) == {"text": "real"}
