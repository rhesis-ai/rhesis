#!/usr/bin/env python3
"""
PreToolUse hook of the Rhesis Claude Code plugin: refuse tool calls that would put a secret
file's contents into the chat.

The skill tells the agent never to read `.env` or key files, but an agent can read one before
the skill loads. A plugin hook runs on every tool call once the plugin is enabled, so this
closes that gap.

Covers the Read and Grep tools, and Bash commands that read a file (cat, grep, source, ...)
or print the environment. Template files such as `.env.example` stay readable. Standard
library only; any error lets the call through, so a broken hook never blocks the agent.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import sys

TEMPLATE_SUFFIXES = {"example", "sample", "template", "dist", "defaults"}
KEY_NAMES = {
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    ".envrc",
    ".netrc",
    ".pgpass",
    "credentials.json",
}
KEY_EXTENSIONS = (".pem", ".key", ".p12", ".pfx")

# Commands that print a file's contents, or run it in the shell.
READERS = {
    "cat", "tac", "less", "more", "head", "tail", "nl", "bat", "batcat", "strings",
    "xxd", "od", "hexdump", "base64", "cut", "sort", "uniq", "awk", "gawk", "sed",
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "jq", "yq", "diff", "source", ".",
    "dotenv", "column", "paste", "tr", "openssl",
}  # fmt: skip
ENV_PRINTERS = {"env", "printenv", "export", "declare", "typeset", "set"}
SEGMENT_SPLIT = re.compile(r"\|\||&&|[|;&\n()]")
# Names a glob is tried against: one aimed at secrets matches some, a broad `*` is let through.
SECRET_SAMPLES = (".env", ".env.local", ".env.production", "app.env", "id_rsa", "server.pem")
BROAD_GLOBS = {"*", "**", "**/*"}

MESSAGE = (
    "Blocked by the Rhesis plugin: {what} can hold keys, and its contents would land in this "
    "chat. Don't read it another way. To see whether the agent's Rhesis key works, run "
    "`rhesis check`. If a key or setting is missing, tell the developer which one."
)


def is_secret_file(path: str) -> bool:
    name = os.path.basename(path.strip().strip("\"'").rstrip("/"))
    if not name:
        return False
    lower = name.lower()
    if lower == ".env" or lower.endswith(".env"):
        return True
    if lower.startswith(".env."):
        return lower.rsplit(".", 1)[-1] not in TEMPLATE_SUFFIXES
    return lower in KEY_NAMES or lower.endswith(KEY_EXTENSIONS)


def _words(segment: str) -> list[str]:
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return segment.split()


def _command_word(words: list[str]) -> tuple[str, list[str]]:
    """The command a segment runs, after `sudo`, `VAR=value` prefixes and paths."""
    rest = list(words)
    while rest and (rest[0] == "sudo" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", rest[0])):
        rest = rest[1:]
    if not rest:
        return "", []
    return os.path.basename(rest[0]), rest[1:]


def bash_reason(command: str) -> str | None:
    for segment in SEGMENT_SPLIT.split(command):
        words = _words(segment)
        if not words:
            continue
        # `< .env` feeds the file to whatever runs.
        for i, word in enumerate(words):
            target = word[1:] if word.startswith("<") and len(word) > 1 else None
            if word == "<" and i + 1 < len(words):
                target = words[i + 1]
            if target and is_secret_file(target):
                return f"`{os.path.basename(target)}`"
        name, args = _command_word(words)
        if name in READERS:
            for arg in args:
                if is_secret_file(arg):
                    return f"`{os.path.basename(arg)}`"
        if name in ENV_PRINTERS and _prints_environment(name, args):
            return "the environment"
    return None


def _prints_environment(name: str, args: list[str]) -> bool:
    if name == "printenv":
        return True
    operands = [a for a in args if not a.startswith("-")]
    if name == "env":
        # `env FOO=1 cmd` runs cmd; bare `env` (or with only flags) prints everything.
        return all("=" in a for a in operands)
    if name in ("declare", "typeset"):
        # `declare -x` lists exported variables; any `p` flag prints the named ones.
        flags = "".join(a[1:] for a in args if a.startswith("-"))
        return not operands or "p" in flags
    if name == "export":
        return not operands
    # `set` with no arguments prints every variable; `set -e` and the like don't.
    return not args


def reason_for(tool_name: str, tool_input: dict) -> str | None:
    if tool_name == "Read":
        path = tool_input.get("file_path") or ""
        return f"`{os.path.basename(path)}`" if is_secret_file(path) else None
    if tool_name == "Grep":
        path = tool_input.get("path") or ""
        if path and is_secret_file(path):
            return f"`{os.path.basename(path)}`"
        glob = os.path.basename((tool_input.get("glob") or "").rstrip("/"))
        if glob not in BROAD_GLOBS and any(fnmatch.fnmatch(s, glob) for s in SECRET_SAMPLES):
            return f"files matching `{glob}`"
        return None
    if tool_name == "Bash":
        return bash_reason(tool_input.get("command") or "")
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
        what = reason_for(event.get("tool_name", ""), event.get("tool_input") or {})
    except Exception:
        return 0
    if what:
        decision = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": MESSAGE.format(what=what),
            }
        }
        print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
