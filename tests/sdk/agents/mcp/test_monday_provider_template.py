import pytest

from rhesis.sdk.agents.mcp.client import MCPClientFactory


@pytest.mark.parametrize(
    "token",
    [
        "monday_test_token_123",
        'token"with\\slashes\nand-newlines',
    ],
    ids=["plain-token", "json-sensitive-token"],
)
def test_monday_provider_template_renders_valid_config(token):
    factory = MCPClientFactory.from_provider("monday", {"MONDAY_TOKEN": token})

    assert factory.config_dict is not None
    server = factory.config_dict["mcpServers"]["monday"]
    assert server["transport"] == "stdio"
    assert server["command"] == "npx"
    assert server["args"] == ["-y", "@mondaydotcomorg/monday-api-mcp@3.3.1"]
    # The server reads each option from MONDAY_<NAME>; imports never need to write.
    assert server["env"] == {"MONDAY_TOKEN": token, "MONDAY_READONLYMODE": "true"}
