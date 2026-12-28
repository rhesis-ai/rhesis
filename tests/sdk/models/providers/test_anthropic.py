from unittest.mock import Mock, patch

import pytest

from rhesis.sdk.models.providers.anthropic import DEFAULT_MODEL, DEFAULT_MODEL_NAME, AnthropicLLM


def _response(content="ok"):
    response = Mock()
    response.choices = [Mock()]
    response.choices[0].message.content = content
    return response


def test_anthropic_defaults():
    assert AnthropicLLM.PROVIDER == "anthropic"
    assert DEFAULT_MODEL == "anthropic/claude-haiku-5-5"
    assert AnthropicLLM(api_key="test_key").model_name == "anthropic/claude-haiku-5-5"


class TestRefusedSamplingIsLeftOut:
    """Claude Opus 4.7 and later models take no top_p and no temperature other than 1."""

    @pytest.mark.parametrize("temperature", [0.0, 0.7])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_leaves_out_temperature(self, mock_completion, temperature):
        mock_completion.return_value = _response()

        AnthropicLLM(api_key="test_key").generate("Rate this answer", temperature=temperature)

        mock_completion.assert_called_once_with(
            model=f"anthropic/{DEFAULT_MODEL_NAME}",
            messages=[{"role": "user", "content": "Rate this answer"}],
            response_format=None,
            api_key="test_key",
            api_base=None,
            api_version=None,
            extra_headers={"Connection": "close"},
            timeout=300,
        )

    @patch("rhesis.sdk.models.providers.litellm.batch_completion")
    def test_generate_batch_leaves_out_temperature(self, mock_batch_completion):
        mock_batch_completion.return_value = [_response()]

        AnthropicLLM(api_key="test_key").generate_batch(["Rate this answer"], temperature=0.0)

        assert "temperature" not in mock_batch_completion.call_args.kwargs

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_generate_leaves_out_top_p(self, mock_completion):
        mock_completion.return_value = _response()

        AnthropicLLM(api_key="test_key").generate("Hi", top_p=0.9, max_tokens=100)

        sent = mock_completion.call_args.kwargs
        assert "top_p" not in sent
        assert sent["max_tokens"] == 100

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_dated_model_name_is_recognised(self, mock_completion):
        mock_completion.return_value = _response()

        AnthropicLLM("claude-opus-4-7-20260416", api_key="test_key").generate("Hi", temperature=0.0)

        assert "temperature" not in mock_completion.call_args.kwargs

    @pytest.mark.parametrize("kwargs", [{}, {"temperature": 1}, {"top_k": 5}])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_other_calls_are_left_as_they_are(self, mock_completion, kwargs):
        mock_completion.return_value = _response()

        AnthropicLLM(api_key="test_key").generate("Hi", **kwargs)

        sent = mock_completion.call_args.kwargs
        assert {k: sent[k] for k in ("temperature", "top_p", "top_k") if k in sent} == kwargs

    @pytest.mark.parametrize("model_name", ["claude-haiku-4-5", "a-model-litellm-does-not-know"])
    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_model_that_takes_sampling_parameters_keeps_them(self, mock_completion, model_name):
        mock_completion.return_value = _response()

        AnthropicLLM(model_name, api_key="test_key").generate("Hi", temperature=0.0, top_p=0.9)

        sent = mock_completion.call_args.kwargs
        assert (sent["temperature"], sent["top_p"]) == (0.0, 0.9)

    @patch("rhesis.sdk.models.providers.litellm.acompletion")
    def test_judge_call_passes_litellm_parameter_check(self, mock_completion):
        from litellm import UnsupportedParamsError
        from litellm.utils import get_optional_params

        mock_completion.return_value = _response()
        AnthropicLLM(api_key="test_key").generate("Rate this answer", temperature=0.0)
        sent = mock_completion.call_args.kwargs

        # litellm's own check, without making a call: it refuses temperature=0.0 for this model.
        with pytest.raises(UnsupportedParamsError):
            get_optional_params(
                model=DEFAULT_MODEL_NAME, custom_llm_provider="anthropic", temperature=0.0
            )
        get_optional_params(
            model=DEFAULT_MODEL_NAME,
            custom_llm_provider="anthropic",
            **{k: sent[k] for k in ("temperature",) if k in sent},
        )
