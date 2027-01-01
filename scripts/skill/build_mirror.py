#!/usr/bin/env python3
"""
Build the contents of the rhesis-ai/skills mirror from skills/ in this monorepo.

Every folder under skills/ with a SKILL.md is one skill of the `rhesis` plugin, so
skills/rhesis-update/ becomes `/rhesis-update` in Claude Code. The main skill, skills/rhesis/,
also holds the plugin's README, LICENSE and .mcp.json.

The mirror is a read-only distribution artifact: each skill body is copied verbatim and
every manifest at its root is generated here. No manifest carries a `version` field —
Claude Code then falls back to the source commit SHA, so users receive an update on every
sync without anyone bumping anything.

Usage (from repo root):
    python scripts/skill/build_mirror.py --out build/skills-mirror
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

SOURCE_REPO = "rhesis-ai/rhesis"
MIRROR_REPO = "rhesis-ai/skills"

MAIN_SKILL = "rhesis"

AUTHOR = {"name": "Rhesis AI", "url": "https://rhesis.ai"}
HOMEPAGE = "https://rhesis.ai"
PRIVACY_POLICY_URL = "https://rhesis.ai/privacy-policy"
LICENSE = "MIT"
KEYWORDS = ["ai-testing", "mcp", "evaluation", "llm-testing", "rhesis"]
DESCRIPTION = (
    "Design, run, and analyze AI test suites on Rhesis — explore endpoints, build test "
    "foundations from requirements, and drive the full workflow via MCP."
)

BANNER = f"""> [!NOTE]
> **This is a read-only mirror.** The skill is developed in
> [`{SOURCE_REPO}`](https://github.com/{SOURCE_REPO}/tree/main/skills) and synced here
> automatically. Pull requests opened here cannot be merged — please open them against the
> source repo instead.

"""

SOURCE_URL = f"https://github.com/{SOURCE_REPO}"

CLOUD_API_URL = "https://api.rhesis.ai"
# The app's favicon at 1024 px. Claude Code finds it at .claude-plugin/icon.png on its own.
ICON = Path(__file__).with_name("icon.png")
# Cursor finds mcp.json at the plugin root; Claude Code reads .mcp.json, so they don't clash.
CURSOR_MCP_FILE = "mcp.json"
# Claude Code only, declared in its plugin.json. Not hooks/hooks.json, which Cursor would also load.
HOOKS_DIR = Path(__file__).with_name("hooks")
SECRET_HOOK = "block_secret_reads.py"
CLAUDE_HOOKS_FILE = "hooks/claude-code.json"

CONTRIBUTING = f"""# Contributing

This repository is a **read-only mirror**. Its contents are generated from
[`{SOURCE_REPO}`]({SOURCE_URL}) and refreshed on every platform release.

Direct pushes to `main` are blocked — only the sync bot can write here, and any content that
did land out of band would be reverted by the next sync.

## Where to make changes

All paths below are in [`{SOURCE_REPO}`]({SOURCE_URL}).

| Change | Where |
|---|---|
| Skill instructions, references, MCP guidance | `skills/<skill>/` |
| Plugin manifests, README banner, this file | `scripts/skill/build_mirror.py` |
| Plugin hooks | `scripts/skill/hooks/` |
| Bug reports, feature requests | [Open an issue]({SOURCE_URL}/issues) |

## Local development

Clone the source repo and point your agent at `skills/<skill>/` directly — no need to wait
for a sync.
"""


def build_claude_plugin() -> dict:
    """Claude Code plugin manifest. No `version`: see module docstring."""
    return {
        "name": "rhesis",
        "description": DESCRIPTION,
        "author": AUTHOR,
        "homepage": HOMEPAGE,
        "repository": f"https://github.com/{MIRROR_REPO}",
        "license": LICENSE,
        "keywords": KEYWORDS,
        # Read by Anthropic's plugin directory listing; Claude Code ignores it.
        "privacyPolicyUrl": PRIVACY_POLICY_URL,
        # skills/ at the plugin root is scanned by default, so no `skills` field is needed.
        # .mcp.json is not at the plugin root, so that one must be declared.
        "mcpServers": f"./skills/{MAIN_SKILL}/.mcp.json",
        "hooks": f"./{CLAUDE_HOOKS_FILE}",
        # The address .mcp.json connects to. Sign-in is OAuth through /mcp, so no key is asked.
        "userConfig": {
            "rhesis_url": {
                "type": "string",
                "title": "Rhesis address",
                "description": (
                    "Leave as is for Rhesis cloud. For a self-hosted Rhesis, enter its API "
                    "address without a trailing slash, such as https://rhesis-api.example.com."
                ),
                "default": CLOUD_API_URL,
            }
        },
    }


def build_claude_hooks() -> dict:
    """Refuse reads of .env and key files from the first tool call, before any skill loads."""
    # `|| true`: Python exits with 2 when the file is missing, which would block every tool call.
    command = f'python3 "${{CLAUDE_PLUGIN_ROOT}}/hooks/{SECRET_HOOK}" || true'
    return {
        "description": "Keep .env and key files out of the chat",
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Read|Grep|Bash",
                    "hooks": [{"type": "command", "command": command, "timeout": 10}],
                }
            ]
        },
    }


def build_marketplace() -> dict:
    return {
        "name": "rhesis-ai",
        "owner": AUTHOR,
        "metadata": {"description": "Rhesis AI plugin marketplace — AI testing tools and skills"},
        "plugins": [
            {
                "name": "rhesis",
                "source": "./",
                "description": "Design, run, and analyze AI test suites on the Rhesis platform",
                "category": "testing",
                "tags": ["ai-testing", "mcp", "evaluation", "llm-testing"],
            }
        ],
    }


def build_cursor_plugin() -> dict:
    return {
        "name": "rhesis",
        "displayName": "Rhesis",
        "description": DESCRIPTION,
        "author": AUTHOR,
        "homepage": HOMEPAGE,
        "repository": f"https://github.com/{MIRROR_REPO}",
        "license": LICENSE,
        "keywords": KEYWORDS,
        "category": "developer-tools",
        "skills": "./skills/",
        "mcpServers": f"./{CURSOR_MCP_FILE}",
    }


def build_cursor_mcp() -> dict:
    """Cursor runs `rhesis mcp`: its MCP sign-in needs dynamic client registration, and Rhesis
    identifies clients by metadata document (CIMD) instead."""
    return {
        "mcpServers": {
            "rhesis": {
                "command": "uvx",
                "args": ["--python", "3.12", "--from", "rhesis-sdk@latest", "rhesis", "mcp"],
            }
        }
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def skill_dirs(skills_dir: Path) -> list[Path]:
    return sorted(p.parent for p in skills_dir.glob("*/SKILL.md"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", default=Path("skills"), type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Directory to build into")
    args = parser.parse_args()

    skills_dir: Path = args.skills_dir
    out: Path = args.out
    main_skill = skills_dir / MAIN_SKILL

    if not main_skill.is_dir():
        print(f"error: {main_skill} is not a directory", file=sys.stderr)
        return 2

    # Rebuild from scratch so deletions in the source propagate to the mirror.
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    for skill_dir in skill_dirs(skills_dir):
        shutil.copytree(skill_dir, out / "skills" / skill_dir.name)

    write_json(out / ".claude-plugin" / "plugin.json", build_claude_plugin())
    write_json(out / ".claude-plugin" / "marketplace.json", build_marketplace())
    shutil.copyfile(ICON, out / ".claude-plugin" / "icon.png")
    write_json(out / CLAUDE_HOOKS_FILE, build_claude_hooks())
    shutil.copyfile(HOOKS_DIR / SECRET_HOOK, out / "hooks" / SECRET_HOOK)
    write_json(out / ".cursor-plugin" / "plugin.json", build_cursor_plugin())
    write_json(out / CURSOR_MCP_FILE, build_cursor_mcp())

    (out / "README.md").write_text(BANNER + (main_skill / "README.md").read_text())
    (out / "CONTRIBUTING.md").write_text(CONTRIBUTING)
    shutil.copyfile(main_skill / "LICENSE", out / "LICENSE")

    print(f"Built mirror contents in {out}")
    for path in sorted(out.rglob("*")):
        if path.is_file():
            print(f"  {path.relative_to(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
