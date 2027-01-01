#!/usr/bin/env python3
"""
PreToolUse hook of the Rhesis Claude Code plugin: refuse tool calls that would put a secret
file's contents into the chat.

The skill tells the agent never to read `.env` or key files, but an agent can read one before
the skill loads. A plugin hook runs on every tool call once the plugin is enabled, so this
closes that gap.

Covers the Read and Grep tools, and Bash commands that read a file (cat, grep, source, ...)
or print the environment. Left alone are text that the shell doesn't run, such as quoted code
or the body of a heredoc, and commands that only write to such a file. Template files such as
`.env.example` stay readable. Runs on whatever `python3` the developer has, so standard library
only and nothing newer than Python 3.9. Any error lets the call through, so a broken hook never
blocks the agent.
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
    "column", "paste", "tr", "openssl",
}  # fmt: skip
ENV_PRINTERS = {"env", "printenv", "export", "declare", "typeset", "set"}
# The first argument of these is what to look for or do, not a file, unless `-e` or `-f` gives it.
PATTERN_FIRST = {
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "jq", "yq", "sed", "awk", "gawk",
}  # fmt: skip
PATTERN_FLAG = re.compile(r"-[a-zA-Z]*[ef]|--(regexp|file|from-file|expression)(=.*)?")
# Flags whose value is a file to leave out or to write.
NOT_READ = {"--exclude", "--exclude-dir", "-out", "-keyout"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# Words that can stand before a command.
PREFIXES = {
    "if", "elif", "while", "until", "then", "do", "else", "!", "{", "time", "command",
    "builtin", "exec", "nohup",
}  # fmt: skip
# Commands that run another one: their options that take a value, and how many words of
# their own come before it, such as the seconds of `timeout` or the container of `exec`.
RUNNERS = {
    "sudo": ({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"}, 0),
    "env": ({"-u", "-C", "-S", "-P", "--unset", "--chdir"}, 0),
    "dotenv": ({"-e", "-f", "--file", "-c", "-v"}, 0),
    "nice": ({"-n"}, 0),
    "xargs": ({"-a", "-d", "-E", "-I", "-J", "-L", "-n", "-P", "-R", "-s"}, 0),
    "timeout": ({"-k", "-s"}, 1),
    "ssh": (set("-" + flag for flag in "BbcDEeFIiJLlmOoPpQRSWw"), 1),
    "docker exec": (
        {"-c", "-e", "-n", "-u", "-w", "--env", "--env-file", "--index", "--user", "--workdir",
         "--container", "--namespace"}, 1,
    ),
    "docker run": (
        {"-e", "-l", "-p", "-u", "-v", "-w", "--entrypoint", "--env", "--env-file", "--mount",
         "--name", "--network", "--platform", "--user", "--volume", "--workdir"}, 1,
    ),
}  # fmt: skip
CONTAINER_TOOLS = {"docker", "docker-compose", "podman", "kubectl"}
# Options of a search whose value is not what it looks for.
SEARCH_VALUE = {
    "rg": re.compile(r"-[a-zA-Z]*[ABCdgjmMrtT]|--(glob|iglob|type|type-not|max-count|context)"),
    "jq": re.compile(r"--indent"),
    "yq": re.compile(r"-[oIp]|--(output-format|input-format|indent)"),
}
GREP_VALUE = re.compile(r"-[a-zA-Z]*[ABCdDm]|--(include|exclude-dir|max-count|context)")
JQ_NAMED_VALUE = {"--arg", "--argjson", "--slurpfile", "--rawfile"}
HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([^\s;&|<>()'\"]+))")
ANSI_QUOTED = re.compile(r"\$'(?:\\.|[^'\\])*'", re.S)
WORD = re.compile(r"""[ \t]*((?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s;&|<>()'"\\])*)""", re.S)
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


def _may_read_secret(arg: str) -> bool:
    """Also for what the shell expands, such as `.env*` or `{.env,.env.local}`."""
    braces = re.search(r"\{([^{}]*,[^{}]*)\}", arg)
    if braces:
        before, after = arg[: braces.start()], arg[braces.end() :]
        return any(_may_read_secret(before + part + after) for part in braces[1].split(","))
    return is_secret_file(re.sub(r"[*?]", "", arg).rstrip("."))


class Shell:
    """Splits a command line into the simple commands that the shell would run.

    Each is its text without redirects, plus the files that `<` feeds to it.
    """

    def __init__(self, text: str, quoted: bool = False) -> None:
        self.text = text
        self.commands: list[tuple[str, list[str]]] = []
        self.heredocs: list[tuple[str, bool, bool, str]] = []
        if quoted:
            self._quoted(0, "")
        else:
            self._read(0, "")

    def _read(self, i: int, end: str) -> int:
        """Read up to *end*, and return where to go on."""
        text, command, inputs = self.text, "", []
        while i < len(text):
            char, pair = text[i], text[i : i + 2]
            if char == end:
                i += 1
                break
            if char == "\\":
                command += "" if pair == "\\\n" else pair
                i += 2
            elif pair == "$'":
                close = ANSI_QUOTED.match(text, i)
                i = close.end() if close else i + 2
                command += "$"
            elif char == "'":
                close = text.find("'", i + 1)
                close = len(text) if close < 0 else close
                command += text[i : close + 1]
                i = close + 1
            elif char == '"':
                start, i = i, self._quoted(i + 1, '"')
                command += text[start:i]
            elif pair == "$(" or char == "`":
                i = self._read(i + 1, "`") if char == "`" else self._read(i + 2, ")")
                command += "$"
            elif char == "#" and (not command or command[-1].isspace()):
                newline = text.find("\n", i)
                i = len(text) if newline < 0 else newline
            elif pair == "<<" and text[i + 2 : i + 3] != "<" and (here := HEREDOC.match(text, i)):
                dash, single, double, bare = here.groups()
                quoted = bare is None or text[here.end() - len(bare) - 1] == "\\"
                self.heredocs.append((single or double or bare, bool(dash), quoted, command))
                i = here.end()
            elif pair == "<<":
                command += "<<<"
                i += 3
            elif char in "<>" and text[i + 1 : i + 2] != "(":
                i, target = self._redirect(i)
                command = re.sub(r"(^|\s)\d+$", r"\1", command)
                if char == "<" and target:
                    inputs.append(target)
            elif pair == "&>":
                i += 1
            elif char in "|;&\n()" and not (char in "|()" and _in_test(command)):
                if text[i : i + 2] == "()":  # a function named `env`
                    command, i = "", i + 2
                    continue
                if char == "(" and command.endswith("="):  # `names=(env set)`
                    count = len(self.commands)
                    i = self._read(i + 1, ")")
                    del self.commands[count:]
                    continue
                if char != ")":  # else a `case` branch, such as `env)`
                    self._add(command, inputs)
                command, inputs = "", []
                i += 1
                if char == "(":
                    i = self._read(i, ")")
                elif char == "\n":
                    i = self._skip_heredocs(i)
            else:
                command += char
                i += 1
        self._add(command, inputs)
        return i

    def _add(self, command: str, inputs: list[str]) -> None:
        if command.strip() or inputs:
            self.commands.append((command, inputs))

    def _quoted(self, i: int, end: str) -> int:
        """Skip text, but read the `$(commands)` in it, which the shell runs."""
        while i < len(self.text):
            if self.text[i] == end:
                return i + 1
            if self.text[i] == "\\":
                i += 2
            elif self.text.startswith("$(", i):
                i = self._read(i + 2, ")")
            elif self.text[i] == "`":
                i = self._read(i + 1, "`")
            else:
                i += 1
        return i

    def _redirect(self, i: int) -> tuple[int, str]:
        while i < len(self.text) and self.text[i] in "<>&|":
            i += 1
        word = WORD.match(self.text, i)
        return word.end(), word[1].strip("\"'")

    def _skip_heredocs(self, i: int) -> int:
        """Skip the bodies that start here. One fed to a shell is a script, so that is read."""
        while self.heredocs:
            word, dash, quoted, command = self.heredocs.pop(0)
            tabs = r"\t*" if dash else ""
            close = re.compile(f"^{tabs}{re.escape(word)}$", re.M).search(self.text, i)
            if not close:  # not a heredoc after all, such as `$((1 << 2))`
                continue
            body = self.text[i : close.start()]
            if any(os.path.basename(w) in SHELLS | {"ssh"} for w in _words(command)):
                self.commands += Shell(body).commands
            elif not quoted:
                self.commands += Shell(body, quoted=True).commands
            i = close.end()
        return i


def _in_test(command: str) -> bool:
    """Inside `[[ $x =~ ^(env|set)$ ]]`."""
    return "[[ " in command and "]]" not in command


def _words(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _command_word(words: list[str]) -> tuple[str, list[str]]:
    """The command a segment runs, after `VAR=value` and `if`, without its folder."""
    rest = list(words)
    while rest and (rest[0] in PREFIXES or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", rest[0])):
        rest = rest[1:]
    if not rest:
        return "", []
    return os.path.basename(rest[0]), rest[1:]


def bash_reason(command: str) -> str | None:
    before: list[str] = []
    for segment, inputs in Shell(command).commands:
        words = _words(segment)
        if reason := _reason(words, inputs, before):
            return reason
        before = words
    return None


def _reason(words: list[str], inputs: list[str], before: list[str]) -> str | None:
    """Why these words may not run. *before* is the command ahead of them, for `xargs`."""
    name, args = _command_word(words)
    files = list(inputs)
    if name in READERS and not _prints_nothing(name, args):
        files += _files_read(name, args)
    if name == "dotenv" and _after_options(name, args)[:1] in (["list"], ["get"]):
        files.append(".env")
    for file in files:
        if _may_read_secret(file):
            return f"`{os.path.basename(file)}`"
    if name in ENV_PRINTERS and _prints_environment(name, args):
        return "the environment"
    for script in _inner_scripts(name, args):
        if reason := bash_reason(script):
            return reason
    inner = _inner_command(name, args)
    if name == "xargs" and inner and before:
        inner = inner + _found(before[0], before[1:])
    return _reason(inner, [], []) if inner else None


def _inner_command(name: str, args: list[str]) -> list[str]:
    """What `sudo`, `timeout 5`, `docker exec app` or `find ... -exec` runs."""
    if name == "find":
        run = next((i for i, a in enumerate(args) if a in ("-exec", "-execdir", "-ok")), None)
        return [] if run is None else args[run + 1 :] + _found(name, args[:run])
    if name in CONTAINER_TOOLS:
        start = next((i for i, a in enumerate(args) if a in ("exec", "run")), None)
        if start is None:
            return []
        name, args = f"docker {args[start]}", args[start + 1 :]
    if name not in RUNNERS or name == "ssh":
        return []
    inner = _after_options(name, args)
    if name == "dotenv" and inner[:1] == ["run"]:
        inner = _after_options(name, inner[1:])
    return inner


def _after_options(name: str, args: list[str]) -> list[str]:
    value_flags, own_words = RUNNERS[name]
    i = 0
    while i < len(args):
        if args[i].startswith("-"):
            i += 2 if args[i] in value_flags else 1
        elif name == "env" and "=" in args[i]:
            i += 1
        elif own_words:
            own_words -= 1
            i += 1
        else:
            break
    return args[i:]


def _found(name: str, args: list[str]) -> list[str]:
    """The file names that `find`, `ls` or `echo` passes on, without those `find` skips."""
    if name in ("ls", "echo", "printf"):
        return [a for a in args if not a.startswith("-")]
    if name != "find":
        return []
    return [
        args[i + 1]
        for i, flag in enumerate(args[:-1])
        if flag in ("-name", "-iname", "-path", "-wholename")
        and args[i - 1 : i] not in (["!"], ["-not"])
        and args[i + 2 : i + 3] != ["-prune"]
    ]


def _inner_scripts(name: str, args: list[str]) -> list[str]:
    """The commands in `eval "..."`, `ssh host "..."`, `bash -c "..."` and `docker exec x sh -c`."""
    if name == "eval":
        return [" ".join(args)]
    if name == "ssh":
        return [" ".join(_after_options(name, args))]
    scripts, words = [], [name, *args]
    for i, word in enumerate(words):
        if os.path.basename(word) not in SHELLS:
            continue
        i += 1
        while i < len(words) and re.match(r"-[a-zA-Z-]", words[i]):
            if re.fullmatch(r"-[a-z]*c", words[i]):
                scripts += words[i + 1 : i + 2]
                break
            i += 2 if re.fullmatch(r"-[a-z]*o", words[i]) else 1
    return scripts


def _files_read(name: str, args: list[str]) -> list[str]:
    files, pattern_due = [], name in PATTERN_FIRST
    if any(PATTERN_FLAG.fullmatch(a) for a in args):
        pattern_due = False
    takes_value = SEARCH_VALUE.get(name, GREP_VALUE) if name not in ("sed", "awk", "gawk") else None
    previous, skip = "", 0
    for arg in args:
        if skip:
            skip -= 1
            # `--slurpfile name file` reads the file; `--arg name value` only names a value.
            if not skip and previous in ("--slurpfile", "--rawfile"):
                files.append(arg)
            continue
        if name == "jq" and arg in JQ_NAMED_VALUE:
            previous, skip = arg, 2
            continue
        if name == "yq" and pattern_due and arg in ("e", "ea", "eval", "eval-all"):
            continue
        option_value = bool(pattern_due and takes_value and takes_value.fullmatch(previous))
        is_pattern = pattern_due and not option_value and not arg.startswith("-")
        gives_pattern = name in PATTERN_FIRST and re.fullmatch(r"-[a-zA-Z]*e", previous)
        skipped = previous in NOT_READ or arg.startswith(("!", "--exclude=", "--exclude-dir="))
        if is_pattern:
            pattern_due = False
        elif not (gives_pattern or skipped):
            files.append(arg)
        previous = arg
    return files


def _prints_nothing(name: str, args: list[str]) -> bool:
    """`grep -q KEY .env` answers yes or no, `grep -l` names the file, `sed -i` changes it."""
    flags = [a for a in args if re.match(r"-[A-Za-z]|--", a)]
    if name in ("grep", "egrep", "fgrep", "rg"):
        return any(
            f in ("--quiet", "--count", "--files-with-matches")
            or re.fullmatch(r"-[a-zA-Z]*[qcl][a-zA-Z]*", f)
            for f in flags
        )
    if name == "openssl":  # a certificate is public
        return args[:1] == ["x509"] or ("-noout" in args and "-text" not in args)
    return name == "sed" and any(re.match(r"-[nErsz]*i|--in-place", f) for f in flags)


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
