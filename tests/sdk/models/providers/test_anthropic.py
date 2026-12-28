from unittest.mock import Mock, patch

from rhesis.sdk.models.providers.anthropic import DEFAULT_MODEL, AnthropicLLM


def _response(content="ok"):
    response = Mock()
    response.choices = [Mock()]
    response.choices[0].message.content = content
    return response


def test_anthropic_defaults():
    assert AnthropicLLM.PROVIDER == "anthropic"
    assert DEFAULT_MODEL == "anthropic/claude-haiku-5-5"
    assert AnthropicLLM(api_key="test_key").model_name == "anthropic/claude-haiku-5-5"


@patch("rhesis.sdk.models.providers.litellm.acompletion")
def test_judge_temperature_is_left_out_for_the_default_model(mock_completion):
    mock_completion.return_value = _response()

    AnthropicLLM(api_key="test_key").generate("Rate this answer", temperature=0.0)

    assert "temperature" not in mock_completion.call_args.kwargs
