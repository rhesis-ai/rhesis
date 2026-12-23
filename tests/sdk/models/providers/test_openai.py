from unittest.mock import Mock, patch

import pytest

from rhesis.sdk.models.providers.openai import DEFAULT_MODEL, DEFAULT_MODEL_NAME, OpenAILLM


def _response(content="ok"):
    response = Mock()
    response.choices = [Mock()]
    response.choices[0].message.content = content
    return response


def test_openai_defaults():
    assert OpenAILLM.PROVIDER == "openai"
    assert DEFAULT_MODEL == "openai/gpt-6-luna"
    assert OpenAILLM(api_key="test_key").model_name == "openai/gpt-6-luna"


class TestReasoningOffForTemperature:
    """GPT-5.x and GPT-6 models take a temperature other than 1 only with reasoning off."""

    @pytest.mark.parametrize("temperature", [0.0, 0.7])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_sends_reasoning_effort_none(self, mock_completion, temperature):
        mock_completion.return_value = _response()

        OpenAILLM(api_key="test_key").generate("Rate this answer", temperature=temperature)

        mock_completion.assert_called_once_with(
            model=f"openai/{DEFAULT_MODEL_NAME}",
            messages=[{"role": "user", "content": "Rate this answer"}],
            response_format=None,
            api_key="test_key",
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
            temperature=temperature,
            reasoning_effort="none",
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_sends_reasoning_effort_none(self, mock_batch_completion):
        mock_batch_completion.return_value = [_response()]

        OpenAILLM(api_key="test_key").generate_batch(["Rate this answer"], temperature=0.0)

        sent = mock_batch_completion.call_args.kwargs
        assert sent["temperature"] == 0.0
        assert sent["reasoning_effort"] == "none"

    @pytest.mark.parametrize(
        "kwargs",
        [
            {},
            {"temperature": 1},
            {"temperature": 0.0, "reasoning_effort": "low"},
        ],
    )
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_other_calls_are_left_as_they_are(self, mock_completion, kwargs):
        mock_completion.return_value = _response()

        OpenAILLM(api_key="test_key").generate("Hi", **kwargs)

        sent = mock_completion.call_args.kwargs
        assert {k: sent[k] for k in ("temperature", "reasoning_effort") if k in sent} == kwargs
        assert sent.get("reasoning_effort") == kwargs.get("reasoning_effort")

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_model_without_reasoning_effort_none_is_left_as_it_is(self, mock_completion):
        mock_completion.return_value = _response()

        OpenAILLM("gpt-4o", api_key="test_key").generate("Hi", temperature=0.0)

        assert "reasoning_effort" not in mock_completion.call_args.kwargs

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_judge_call_passes_litellm_parameter_check(self, mock_completion):
        from litellm.utils import get_optional_params

        mock_completion.return_value = _response()
        OpenAILLM(api_key="test_key").generate("Rate this answer", temperature=0.0)
        sent = mock_completion.call_args.kwargs

        # litellm's own check, without making a call: it raises UnsupportedParamsError
        # for temperature=0.0 unless reasoning_effort="none" comes with it.
        get_optional_params(
            model=DEFAULT_MODEL_NAME,
            custom_llm_provider="openai",
            temperature=sent["temperature"],
            reasoning_effort=sent["reasoning_effort"],
        )
