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
    # The server takes its tools and read-only filter from the toolkit, at any version,
    # so both are pinned; the argument that ends the list is the server's command.
    assert server["args"] == [
        "-y",
        "-p",
        "@mondaydotcomorg/agent-toolkit@5.80.5",
        "-p",
        "@mondaydotcomorg/monday-api-mcp@3.3.1",
        "mcp-server-monday-api",
    ]
    # The server reads each option from MONDAY_<NAME>; imports never need to write.
    assert server["env"] == {"MONDAY_TOKEN": token, "MONDAY_READONLYMODE": "true"}
