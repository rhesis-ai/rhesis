"""
What the last release had and this one doesn't, found by comparing the code, without a model.

It sees what was removed or renamed. It can't see that something still there behaves differently.
"""

import ast
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Set, Tuple

GRIFFE = "griffe==2.5.0"
# One removal shifts every positional parameter after it, and a base class can move up a level.
NOT_A_BREAK = ("Positional parameter was moved", "Base class was removed")

# component -> (module, where to import it from) whose public names readers use
PYTHON_API: Dict[str, List[Tuple[str, str]]] = {
    "sdk": [("rhesis.sdk", "sdk/src")],
    "backend": [("rhesis.backend.app.schemas", "apps/backend/src")],
}
ROUTERS = "apps/backend/src/rhesis/backend/app/routers"
MCP_TOOLS = "apps/backend/src/rhesis/backend/app/mcp_server/mcp_tools.yaml"
ENV_FILE = ".env.example"
CHART_VALUES = "charts/rhesis/values.yaml"
METHODS = {"get", "post", "put", "patch", "delete", "websocket"}


@dataclass
class Break:
    """Something readers used that is gone or no longer works as it did."""

    # What an entry has to name to tell readers about it, such as `metric_scope`
    name: str
    what: str
    # Everywhere it happened, such as `NumericJudge.metric_scope`
    places: List[str] = field(default_factory=list)

    def __str__(self) -> str:
        shown = ", ".join(self.places[:5])
        more = f" and {len(self.places) - 5} more" if len(self.places) > 5 else ""
        return f"{self.name}: {self.what} ({shown}{more})"


def _at(repo_root: Path, ref: str, path: str) -> str:
    result = subprocess.run(
        ["git", "show", f"{ref}:{path}"], cwd=repo_root, capture_output=True, text=True
    )
    return result.stdout if result.returncode == 0 else ""


def _group(found: List[Tuple[str, str, str]]) -> List[Break]:
    """One Break per name and kind: a parameter dropped from forty classes is one change."""
    places: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for name, what, place in found:
        if place not in places[(name, what)]:
            places[(name, what)].append(place)
    return [Break(name, what, where) for (name, what), where in places.items()]


def python_breaks(repo_root: Path, last_tag: str, module: str, source: str) -> List[Break]:
    """Public classes, functions, fields and parameters that were removed or changed."""
    result = subprocess.run(
        ["uvx", GRIFFE, "check", module, "-a", last_tag, "-s", source, "-f", "oneline"]
        + ["--no-color"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    found, read = [], 0
    # It exits with 1 when it finds something, and prints that to stderr.
    for line in (result.stdout + result.stderr).splitlines():
        match = re.match(r"^\S+?:\d+: (.+?): (.+)$", line)
        read += bool(match)
        if not match or match.group(2).startswith(NOT_A_BREAK):
            continue
        place, what = match.groups()
        parameter = re.search(r"\((\w+)\)$", place)
        name = parameter.group(1) if parameter else place.rsplit(".", 1)[-1]
        if name.startswith("__"):
            continue  # Python calls these itself, and inherits them when a class drops its own
        # "Public object was removed" and "Parameter was removed" are one change to a reader
        kind = "removed" if what.endswith("was removed") else what[0].lower() + what[1:]
        found.append((name, kind, place))
    if module.endswith(".schemas"):
        # Callers send and receive fields. The functions that check them are ours.
        found = [f for f in found if not _is_function(repo_root, last_tag, source, f[0])]
    if result.returncode != 0 and not read:
        raise RuntimeError(f"griffe could not compare {module}: {result.stderr[-500:]}")
    return _group(found)


def _is_function(repo_root: Path, ref: str, source: str, name: str) -> bool:
    result = subprocess.run(
        ["git", "grep", "-q", "-E", rf"^ *(async )?def {name}\(", ref, "--", source],
        cwd=repo_root,
    )
    return result.returncode == 0


def _routes(repo_root: Path, ref: str) -> Set[str]:
    """`METHOD /prefix/path` of every route the routers declare."""
    listed = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", ref, ROUTERS],
        cwd=repo_root,
        capture_output=True,
        text=True,
    ).stdout.split()
    routes = set()
    for path in listed:
        if not path.endswith(".py"):
            continue
        tree = ast.parse(_at(repo_root, ref, path))
        prefixes = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                called = ast.unparse(node.value.func)
                if called.endswith("Router") and isinstance(node.targets[0], ast.Name):
                    given = {k.arg: k.value for k in node.value.keywords}
                    prefix = given.get("prefix")
                    prefixes[node.targets[0].id] = (
                        prefix.value if isinstance(prefix, ast.Constant) else ""
                    )
        for node in ast.walk(tree):
            for call in getattr(node, "decorator_list", []):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                    continue
                router = ast.unparse(call.func.value)
                first = call.args[0] if call.args else None
                if call.func.attr in METHODS and router in prefixes:
                    if isinstance(first, ast.Constant):
                        # A renamed path parameter changes nothing for a caller
                        route = re.sub(r"\{[^}]*\}", "{}", prefixes[router] + first.value)
                        routes.add(f"{call.func.attr.upper()} {route}")
    return routes


def _mcp_tools(repo_root: Path, ref: str) -> Set[str]:
    return set(re.findall(r"(?m)^  - name: (\w+)", _at(repo_root, ref, MCP_TOOLS)))


def _env_settings(repo_root: Path, ref: str) -> Set[str]:
    return set(re.findall(r"(?m)^#? ?([A-Z][A-Z0-9_]{2,})=", _at(repo_root, ref, ENV_FILE)))


def _chart_values(repo_root: Path, ref: str) -> Set[str]:
    """The dotted path of every key in values.yaml, list items left out."""
    found, parents = set(), []
    for line in _at(repo_root, ref, CHART_VALUES).splitlines():
        match = re.match(r"^( *)([\w-]+):(?: |$)", line)
        if not match:
            continue
        depth = len(match.group(1))
        parents = [(d, key) for d, key in parents if d < depth] + [(depth, match.group(2))]
        found.add(".".join(key for _, key in parents))
    return found


def _gone(
    repo_root: Path, last_tag: str, read: Callable[[Path, str], Set[str]], what: str
) -> List[Break]:
    gone = sorted(read(repo_root, last_tag) - read(repo_root, "HEAD"))
    # Of a removed block, only its top: its keys went with it
    tops = [g for g in gone if not any(g.startswith(f"{other}.") for other in gone)]
    return [Break(name, what, [name]) for name in tops]


def component_breaks(repo_root: Path, component: str, last_tag: str) -> List[Break]:
    """What readers of one component's changelog lost since `last_tag`."""
    found = []
    for module, source in PYTHON_API.get(component, []):
        found += python_breaks(repo_root, last_tag, module, source)
    if component == "backend":
        found += _gone(repo_root, last_tag, _routes, "API route removed")
        found += _gone(repo_root, last_tag, _mcp_tools, "MCP tool removed")
    return found


def deployment_breaks(repo_root: Path, last_tag: str) -> List[Break]:
    """The settings a self-hosted deployment may still set that nothing documents any more."""
    return _gone(repo_root, last_tag, _env_settings, "setting removed") + _gone(
        repo_root, last_tag, _chart_values, "Helm value removed"
    )


def untold(found: List[Break], notes: str) -> List[Break]:
    """The breaks the notes don't name."""
    notes = re.sub(r"\{[^}]*\}", "{}", notes)

    def told(item: Break) -> bool:
        name = item.name.split(" ")[-1]
        if "/" in name:
            return name in notes
        # Of a dotted setting, the last part is how people write it
        return re.search(rf"(?<!\w){re.escape(name.split('.')[-1])}(?!\w)", notes) is not None

    return [item for item in found if not told(item)]
