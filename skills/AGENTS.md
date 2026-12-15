# Published Skill Rules

This directory is the **source** of the public Rhesis plugin. Each folder with a `SKILL.md` is one
skill: `rhesis/` is the main skill, and `rhesis-update/` keeps a user's setup current. They are
mirrored to [`rhesis-ai/skills`](https://github.com/rhesis-ai/skills) by
`.github/workflows/sync-skill.yml` when a platform release is published (or when someone runs the
workflow by hand). See root `AGENTS.md` for repo-wide rules.

## What this means when you edit here

- **Everything in a skill folder ships publicly.** Treat it as customer-facing documentation, not
  internal notes. This file and `CLAUDE.md` sit outside the skill folders and are not published.
- **A skill is invoked by its folder name.** `skills/rhesis-update/` is `/rhesis-update` in
  Claude Code (also `/rhesis:rhesis-update`) and in Cursor. The frontmatter `name` must match the
  folder. Start every name with `rhesis` so the short form doesn't clash with other plugins.
- **Nothing outside a skill's own folder comes with it.** A relative link to
  `../../apps/backend/...`, or from one skill into another, works locally and 404s for users.
  `scripts/skill/validate.py` fails the PR on this.
- **Plugin-level files live in `rhesis/`.** Its `README.md`, `LICENSE` and `.mcp.json` become the
  mirror's README, LICENSE and the Claude Code plugin's MCP server. That server is the hosted
  `/mcp/` with OAuth sign-in, at the address in the plugin's `rhesis_url` setting.
- **Don't add plugin manifests.** `.claude-plugin/`, `.cursor-plugin/` and Cursor's root
  `mcp.json` are generated at sync time by `scripts/skill/build_mirror.py`. Edit that script to
  change them. A `${user_config.KEY}` in `.mcp.json` needs a matching `userConfig` entry there.
- **Don't add a `version` field anywhere.** Claude Code falls back to the source commit SHA, so
  users get an update on every sync. Adding a version pins them until someone bumps it by hand.
- **Skills ship with the release they describe.** The plugin calls the released backend, so a
  skill may name a tool or command from the same release.

## Keeping the tool catalog honest

`rhesis/references/tool-catalog.md` is hand-maintained against the MCP server's tool definitions
in `apps/backend/src/rhesis/backend/app/mcp_server/mcp_tools.yaml`. There is no generator.
`tests/backend/services/test_mcp_tools_yaml.py` fails when a tool has no `### \`name\`` heading in
the catalog, so add, rename or remove the entry in the same PR as the tool.

## Checking your work

```bash
python scripts/skill/validate.py
python scripts/skill/build_mirror.py --out /tmp/skills-mirror   # preview what users receive
```
