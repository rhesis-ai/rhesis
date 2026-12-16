---
name: rhesis-update
description: >-
  Bring the developer's Rhesis setup up to date: the rhesis-sdk their agent
  code uses, an older Rhesis MCP setup that the plugin replaces, the plugin
  itself and the sign-in. Use when Rhesis refuses an old SDK or connector, a
  Rhesis tool is missing, the Rhesis MCP server is not connected, or `rhesis
  mcp` reports a leftover RHESIS_MCP_URL.
---

# Update the Rhesis setup

Work through the steps in order and skip the ones that don't apply. Before a command that
installs a package or changes a file, show it to the developer. When a step fails, stop and report
what it said.

## 1. Upgrade the SDK in the agent's code

1. The instance: in Claude Code the plugin connects to `${user_config.rhesis_url}`. Elsewhere,
   take the URL in the Rhesis MCP config without its trailing `/mcp/`. `curl -s <that URL>/`
   answers with the instance's `version`.
2. The SDK the agent code uses, read with the project's own environment:

   | The repo has | Read | Upgrade |
   |---|---|---|
   | `uv.lock` | `uv pip show rhesis-sdk` | `uv lock --upgrade-package rhesis-sdk && uv sync` |
   | `poetry.lock` | `poetry run pip show rhesis-sdk` | `poetry update rhesis-sdk` |
   | a pinned `requirements*.txt` | `python -m pip show rhesis-sdk` | raise the pin, then `python -m pip install -r <that file>` |
   | anything else | `python -m pip show rhesis-sdk` in its virtual environment | `python -m pip install -U rhesis-sdk` there |

No `rhesis-sdk` there means the agent doesn't use the SDK. Skip to step 2. The SDK is current when
it is at least the instance's version. Otherwise upgrade only `rhesis-sdk`, keep the extras the
project names (such as `rhesis-sdk[telemetry]`), and raise a constraint in `pyproject.toml` or
`requirements*.txt` that holds it back. For a self-hosted instance older than the newest release,
install the instance's version (`rhesis-sdk==<version>`), not a newer one. Then ask the developer
to restart the agent, because a running agent keeps the old SDK.

## 2. Move an older MCP setup to the plugin

In Claude Code, run `claude mcp list`. Look for a Rhesis server other than `plugin:rhesis:rhesis`:

- one that runs `uvx ... rhesis mcp`, from an older plugin or added by hand;
- one with a Rhesis URL and an `Authorization` header holding an API key;
- `RHESIS_MCP_URL`, set in the shell profile or the `env` block of `~/.claude/settings.json`.

Ask before moving a `rhesis mcp` entry: some developers keep it on purpose, to switch between
cloud and a local instance per repo with `rhesis init`. For each one to move, show the developer
where it is and ask them to remove it (`claude mcp remove <name>`
with the scope `claude mcp get <name>` shows, or by deleting the line). Don't edit those files
yourself. When one of them pointed at a self-hosted instance, the plugin needs that address: ask
the developer to open `/config` and set the Rhesis plugin's **Rhesis address** to the URL without
`/mcp/`, then run `/reload-plugins`.

Other coding agents keep their own MCP config. When the client supports OAuth, the entry needs only
the URL, such as `{"url": "https://api.rhesis.ai/mcp/"}`. Show the developer the change.

## 3. Update the plugin

Plugins from the `rhesis-ai` marketplace don't update on their own. Ask the developer to run
`claude plugin update rhesis@rhesis-ai` in a shell, or open `/plugin`, pick **rhesis** on the
**Installed** tab and choose **Update now**. Then run `/reload-plugins`.

## 4. Sign in

Ask the developer to run `/mcp`, select `plugin:rhesis:rhesis` and choose to authenticate. It
opens their browser for one click. Never ask for a key, and never look for one.

## 5. Confirm

Call `list_projects`. When the agent uses the SDK, run `rhesis check` in its repository. Tell the developer which
versions you found, what changed and what they still need to do, such as restarting the agent.

## What this skill never does

- Print or read a `.env` file, a key, or the environment (`env`, `printenv`).
- Upgrade any package other than `rhesis-sdk`, or run a lock upgrade of every package.
- Edit shell profiles, global agent settings or MCP configuration. It shows the change and the
  developer makes it.
- Commit or push.
