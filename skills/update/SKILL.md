---
name: update
description: >-
  Bring the developer's Rhesis setup up to date: the rhesis-sdk their agent
  code uses, the Rhesis MCP server, an old self-hosted RHESIS_MCP_URL setup,
  and the sign-in. Use when the Rhesis MCP server fails to start, a Rhesis
  tool is missing, Rhesis refuses an old SDK or connector, or `rhesis mcp`
  reports a leftover RHESIS_MCP_URL.
---

# Update the Rhesis setup

Work through the steps in order and skip the ones that don't apply. Use the project's own tools.
Before a command that installs a package or changes a file, show it to the developer. When a step
fails, stop and report what it said.

`rhesis` below means `uvx --python 3.12 --from rhesis-sdk@latest rhesis` when the command is not
on the PATH. It needs `uv`; when `uv` is missing, ask the developer to install it and stop.

## 1. Read the versions

1. The newest SDK: `rhesis --version`.
2. The instance: `rhesis init --show` prints the repo's settings as JSON; `api_url` is the
   instance. `curl -s <api_url>/` answers with its `version`. The SDK and the platform are
   released together under the same version number.
3. The SDK the agent code uses. Run it with the project's own environment:

   | The repo has | Command |
   |---|---|
   | `uv.lock` | `uv pip show rhesis-sdk` |
   | `poetry.lock` | `poetry run pip show rhesis-sdk` |
   | anything else | `python -m pip show rhesis-sdk` in the project's virtual environment |

   No `rhesis-sdk` there means the agent doesn't use the SDK yet. Skip step 2.

The agent's SDK is current when it is at least the instance's version. On Rhesis cloud that is
the newest release.

## 2. Upgrade the SDK in the agent's project

Upgrade only `rhesis-sdk`, and keep the extras the project already names, such as
`rhesis-sdk[telemetry]`:

| The repo has | Command |
|---|---|
| `uv.lock` | `uv lock --upgrade-package rhesis-sdk && uv sync` |
| `poetry.lock` | `poetry update rhesis-sdk` |
| a pinned `requirements*.txt` | raise the pin, then `python -m pip install -r <that file>` |
| anything else | `python -m pip install -U rhesis-sdk` in the project's virtual environment |

When a version constraint in `pyproject.toml` or `requirements*.txt` holds the SDK back, raise
that constraint and run the command again. For a self-hosted instance older than the newest
release, upgrade to the instance's version (`rhesis-sdk==<version>`), not past it.

Then restart the agent. Its connector registers when it starts, so a running agent keeps the old
SDK.

## 3. Refresh the MCP server

The Claude Code plugin starts `rhesis-sdk@latest`, so a restart of the coding agent picks up a new
release. Ask the developer to restart it, or to reconnect the server from `/mcp`.

The plugin itself doesn't update on its own, because auto-update is off for marketplaces outside
Anthropic's. To update it, run `claude plugin update rhesis@rhesis-ai` in a shell, then ask the
developer to run `/reload-plugins` or restart.

Other agents run the command from their own MCP configuration. When it reads
`--from rhesis-sdk` without `@latest`, show the developer the line to change and let them change
it.

## 4. Move an old RHESIS_MCP_URL setup

`rhesis mcp` no longer reads `RHESIS_MCP_URL`. It takes the instance from the repo's settings.

1. Take the URL without its trailing `/mcp/`. That is the instance's API URL, for example
   `http://localhost:8080`.
2. In the repo, run `rhesis init --local --url <API URL>`.
3. Ask the developer to remove `RHESIS_MCP_URL` from where they set it: the shell profile, or the
   `env` block of `~/.claude/settings.json`. Don't edit those files yourself.
4. A key for that instance in `RHESIS_API_KEY` is sent only to `RHESIS_BASE_URL`, or to Rhesis
   cloud when that is unset. Signing in with `rhesis login` (step 5) needs neither.

## 5. Sign in

Run `rhesis whoami`. When it says the instance is not signed in, run `rhesis login` yourself. It
opens the developer's browser for one click. Do not look for a key anywhere else.

## 6. Confirm

Run `rhesis whoami` again. When the agent uses the SDK, call `check_agent` from the MCP tools, or
run `rhesis check`. Tell the developer which versions you found, what you changed, and what they
still need to do, such as restarting the coding agent.

## What this skill never does

- Print or read a `.env` file, a key, or the environment (`env`, `printenv`).
- Upgrade any package other than `rhesis-sdk`, or run a lock upgrade of every package.
- Edit shell profiles, global agent settings or MCP configuration files. It shows the change and
  the developer makes it. Updating the plugin with `claude plugin update` is the one exception.
- Switch the repo between Rhesis cloud and a local instance. Step 4 keeps the instance the
  developer already used.
- Commit or push.
