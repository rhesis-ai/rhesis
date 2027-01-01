# Rhesis Agent Skill

Design, run, and analyze AI test suites on the [Rhesis](https://rhesis.ai) platform — from within Claude Code, Cursor, Codex, or [any compatible AI interface](https://github.com/vercel-labs/skills#supported-agents).

This skill teaches your agent how to explore an AI endpoint's capabilities, design a test suite, create requirements and metrics, generate tests, execute them, and analyze the results. All platform operations run through the Rhesis MCP server.

**Skill layout:** `SKILL.md` is a thin router. Deep guidance lives under `references/` — start with `workflow-index.md`. Spec plans should match the fictional golden example in `use-case-bracketfeld.md` (City of Bracketfeld PermitDesk — not a real product).

> **Note:** This is different from Rhesis's inbound MCP connector (where the platform consumes tools like Notion or GitHub). Here, an external AI agent calls *into* Rhesis to drive the testing platform.

---

## Prerequisites

- A Rhesis account at [app.rhesis.ai](https://app.rhesis.ai), or a self-hosted Rhesis

---

## Install in Claude Code

The plugin carries both skills and the connection to the Rhesis MCP server, so it is the only
install step. **Do not also run `npx skills add`.** That installs the skill a second time from a
different source, and one copy silently shadows the other.

```
/plugin marketplace add rhesis-ai/skills
/plugin install rhesis@rhesis-ai
```

The install asks for the **Rhesis address**. Leave it as is for Rhesis cloud. For a self-hosted
Rhesis, enter its API address without a trailing slash, for example `http://localhost:8080`. To
change it later, open `/config`, set **Rhesis address** under the `rhesis` plugin, and run
`/reload-plugins`.

To sign in, run `/mcp`, select `plugin:rhesis:rhesis` and choose **Authenticate**. Your browser
opens, and you allow the sign-in with one click. Run `/mcp` again to check the server:

```
plugin:rhesis:rhesis · ✔ connected · 52 tools
```

That line is the only confirmation that matters. Every operation the skill performs is a call to
this server.

Type `/rhesis` to start the skill. The plugin also ships `/rhesis-update`. Run it when the MCP
server is not connected or Rhesis says the SDK is too old. It upgrades the `rhesis-sdk` your agent
code uses, moves an older MCP setup (a server with an API key, or the `rhesis mcp` server of
an earlier plugin version) to the plugin, updates the plugin and signs you
in. Claude Code also accepts `/rhesis:rhesis` and `/rhesis:rhesis-update`.

---

## Install in other agents

For Cursor, Codex, Gemini CLI, and 40+ other AI interfaces, the skill and the MCP server are two
separate steps.

**Step 1: the skill.** The CLI detects which agents you have and asks where to place it. Use `-g`
for a global install, or omit it for project-level.

```bash
npx skills add rhesis-ai/skills -g

# Install to specific agents only
npx skills add rhesis-ai/skills -a cursor -a codex -g

# See where it would be installed without installing
npx skills add rhesis-ai/skills --list
```

The skills run as `/rhesis` and `/rhesis-update`, or when you ask for them by name.

**Step 2: the MCP server.** `npx skills` installs the skill instructions only. Add the hosted
server at `https://api.rhesis.ai/mcp/` (for a self-hosted Rhesis, `<API address>/mcp/`) and sign
in through your agent's OAuth prompt. The config holds no key. Cursor and Gemini CLI run
`rhesis mcp` instead, as described below.

---

## Connect the MCP server

### Cursor

**One click.** The badge adds the MCP server to Cursor:

[![Install in Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](cursor://anysphere.cursor-deeplink/mcp/install?name=rhesis&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLXB5dGhvbiIsIjMuMTIiLCItLWZyb20iLCJyaGVzaXMtc2RrQGxhdGVzdCIsInJoZXNpcyIsIm1jcCJdfQ==)

**Or paste manually** into `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "rhesis": {
      "command": "uvx",
      "args": ["--python", "3.12", "--from", "rhesis-sdk@latest", "rhesis", "mcp"]
    }
  }
}
```

Cursor uses `rhesis mcp` because Cursor's MCP sign-in doesn't yet support how Rhesis registers
clients. It needs `uv`, uses the sign-in from `rhesis login` and reads the instance from each
repo's `.rhesis/` settings, so a self-hosted Rhesis is set with `rhesis init --local --url <API URL>`
(see [below](#agents-without-mcp-sign-in)). The Rhesis plugin for Cursor runs the same command.

### Codex

```bash
codex mcp add rhesis --url https://api.rhesis.ai/mcp/
codex mcp login rhesis
```

### Gemini CLI

```bash
uvx --python 3.12 --from rhesis-sdk@latest rhesis login
gemini mcp add -s user rhesis uvx -- --python 3.12 --from rhesis-sdk@latest rhesis mcp
```

Gemini CLI runs `rhesis mcp`, which uses the sign-in from `rhesis login`. Run `/mcp` in Gemini CLI to
check that the server is connected. For a self-hosted Rhesis, see
[below](#agents-without-mcp-sign-in).

### Agents without MCP sign-in

An agent whose MCP client can't sign in with OAuth runs `rhesis mcp`, a stdio server in
`rhesis-sdk`. It needs `uv`, reads the instance and project from the repo's `.rhesis/` settings
(`rhesis init`) and uses the sign-in from `rhesis login`:

```bash
uvx --python 3.12 --from rhesis-sdk@latest rhesis login
uvx --python 3.12 --from rhesis-sdk@latest rhesis mcp   # the server command for your MCP config
```

The same server lets you switch between Rhesis cloud and a local instance per repo
(`rhesis init --cloud` or `rhesis init --local --url <API URL>`), in any agent. In Claude Code,
add it with `claude mcp add --scope local rhesis-local -- uvx --python 3.12 --from rhesis-sdk@latest rhesis mcp`
and disable the plugin's server in `/mcp` for that repo.

### Agents without skills support

Paste this into the repo's `AGENTS.md` (or the file your agent reads) so it finds the workflow:

```markdown
## Testing and changing the agent with Rhesis

To test, fix or measure a change to the agent in this repo, follow
https://github.com/rhesis-ai/skills/blob/main/skills/rhesis/references/dev-cycle.md
with the `rhesis` CLI (`uv tool install rhesis-sdk`, then `rhesis --help`). Tell the developer
the plan, and the cost `rhesis run` prints for each run.
```

---

## Usage

Once installed, start a conversation naturally:

```
"I want to test my travel chatbot. The endpoint is called 'travel-agent-v2'."
```

For an endpoint on the platform, the skill guides the full workflow:

1. **Discover** — explores what your endpoint can do (Quick or Comprehensive mode)
2. **Plan** — proposes a test suite with requirements, test sets, and metrics
3. **Review** — you review the suite before it is created
4. **Create** — builds the entities on the platform
5. **Execute** — runs the tests when you're ready
6. **Analyze** — presents pass/fail summary, failure patterns, and links

For an agent whose code is in the repo, the skill runs the whole development cycle with the
`rhesis` CLI: it reads the code, tells you the checks it plans and starts, writes the tests to
`.rhesis/test-sets/` in your repo, runs the tests on your machine (`rhesis run` starts the agent, stops it afterwards and prints the failures and the verdict
against the last run), changes the code and runs again. There is nothing to approve or name. It
tells you what each run costs as it goes.

```
"The refund flow sometimes refunds twice. Fix it, and show me the evidence."
```

You can also use it for direct operations without the full workflow:

```
"List my existing test sets"
"Improve the Safety Compliance metric — make the threshold stricter"
"Compare my last two test runs for the chatbot"
"Link the Accuracy metric to the Provides Accurate Information requirement"
```

---

## What's in this repository

| Path | Purpose |
|------|---------|
| `skills/rhesis/SKILL.md` | Skill instructions — loaded by all compatible agents |
| `skills/rhesis-update/SKILL.md` | The `rhesis-update` skill, which keeps the SDK, the plugin and the sign-in current |
| `skills/rhesis/.mcp.json` | MCP server config bundled with the Claude Code plugin |
| `mcp.json` | MCP server config bundled with the Cursor plugin |
| `skills/rhesis/references/workflow-index.md` | Router — read first, points at everything below |
| `skills/rhesis/references/dev-cycle.md` | Build or change an agent from its code, with the `rhesis` CLI |
| `skills/rhesis/references/tool-catalog.md` | Every MCP tool with parameters and common mistakes |
| `skills/rhesis/references/odata-patterns.md` | `$filter`, `$select`, navigation properties, batched lookups |
| `skills/rhesis/references/exploration-strategies.md` | Domain probing, capability mapping, boundary discovery |
| `skills/rhesis/references/result-analysis.md` | Single-run summaries, run comparison, failure patterns |
| `.claude-plugin/`, `.cursor-plugin/` | Generated plugin manifests — see `CONTRIBUTING.md` |

---

## Relationship to the native Architect

The Rhesis platform has a built-in Architect agent with a WebSocket chat UI. This skill is a complement, not a replacement:

| | Native Architect | This Skill |
|---|---|---|
| **Access** | Rhesis web UI | Your existing AI interface |
| **Plan tracking** | Structured plan with progress bar | Conversational, host agent's context |
| **Confirmation guard** | Accept/Change UI, auto-approve toggle | Host agent's native confirmation |
| **Write guard** | Plan-level, structural enforcement | Instructional guidance only |
| **Mode transitions** | Formal phases with WebSocket events | Informal, guided by skill instructions |

Use the native Architect when you want maximum structural control. Use this skill when you want to work within your existing AI environment without switching context.

---

## Troubleshooting

**The MCP server is not connected, or Rhesis says the SDK or connector is too old:**
- Run `/rhesis-update`.
- In Claude Code, `/mcp` should show `plugin:rhesis:rhesis` signed in. If it asks for
  authentication, authenticate it there.
- Check the plugin's **Rhesis address** in `/config`.
- In Cursor, restart the IDE after editing `.cursor/mcp.json`

**Claude Code offers a claude.ai connector named "Rhesis AI":**
- It is not the plugin's server. Don't authenticate it.
- Run `/mcp` and look for `plugin:rhesis:rhesis`. Missing entirely means the plugin isn't
  installed or enabled, so check `claude plugin list`. Listed but not connected means it needs
  you to authenticate it, or the address in `/config` is wrong.

**`rhesis` appears twice in Claude Code, or skill edits have no effect:**
- The skill is installed from two sources, usually because `npx skills add` was run alongside the plugin. One shadows the other and they update through different channels.
- Remove the standalone copy with `rm ~/.claude/skills/rhesis` and keep the plugin. This leaves `~/.agents/skills/rhesis` in place, so Cursor and Codex keep working.

**Skill not activating (other agents):**
- Run `npx skills list` to verify the skill is installed and shows the correct path
- In Cursor, verify `~/.cursor/skills/rhesis/SKILL.md` exists
- Try invoking it explicitly by typing `/rhesis`

**Tool-name collisions:**
- If you have other MCP servers with generic tool names (e.g., `list_test_runs`), they may conflict. In Claude Code, Rhesis tools are prefixed by server name; in Cursor, check `.cursor/mcp.json` for conflicts.
