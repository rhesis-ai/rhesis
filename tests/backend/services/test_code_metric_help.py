"""What people and models are told about a code metric matches what its code really gets."""

import re
import tomllib
from pathlib import Path

import pytest

from rhesis.backend.app.services.code_metric import generate
from rhesis.backend.app.services.code_metric.preview import example_trace
from rhesis.sdk.metrics.providers.native.code_metric import code_unit

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / "apps/code-runner"

#: Import names that differ from the package's name.
IMPORT_NAMES = {
    "beautifulsoup4": "bs4",
    "jsonpath-ng": "jsonpath_ng",
    "markdown-it-py": "markdown_it",
    "python-dateutil": "dateutil",
}


def _text(path: str) -> str:
    return (ROOT / path).read_text()


def _mcp() -> str:
    text = _text("apps/backend/src/rhesis/backend/app/mcp_server/mcp_tools.yaml")
    return text[text.index("      CODE. For") : text.index("      RULES. A rule")]


TOLD = {
    "prompt": lambda: generate._PROMPT + " ".join(generate.PACKAGES),
    "form": lambda: _text("apps/frontend/src/app/(protected)/metrics/components/CodeContract.tsx"),
    "docs": lambda: _text("docs/content/docs/metrics/code-metrics.mdx"),
    "mcp": _mcp,
}


def _names(text: str) -> set[str]:
    return set(re.findall(r"\w+", text))


def test_the_packages_are_the_runners():
    groups = tomllib.loads((RUNNER / "pyproject.toml").read_text())["dependency-groups"]
    packages = [pin.split("==")[0] for pin in groups["guest"]]
    assert {IMPORT_NAMES.get(name, name) for name in packages} == set(generate.PACKAGES)


@pytest.mark.parametrize("place", TOLD)
def test_every_place_names_the_packages_and_parameters(place):
    needed = {*generate.PACKAGES, "input", "output", "trace", "expectations"}
    assert needed - _names(TOLD[place]()) == set()


def test_the_limits_are_the_runners():
    limits = (RUNNER / "src/rhesis/code_runner/limits.py").read_text()
    assert f"UNIT_SECONDS = {generate.UNIT_SECONDS}.0" in limits
    assert f"MAX_DETAILS_CHARS = {generate.MAX_DETAILS_CHARS:_}" in limits
    for place in ("form", "docs", "mcp"):
        assert f"{generate.UNIT_SECONDS} seconds" in TOLD[place]()


@pytest.mark.parametrize("place", ["prompt", "docs"])
def test_every_field_the_code_gets_is_named(place):
    trace = example_trace()
    unit = code_unit(trace.input, trace.output, trace, None)
    fields = {
        *unit["trace"],
        *unit["trace"]["spans"][0],
        *unit["trace"]["tool_calls"][0],
        *unit["trace"]["messages"][0],
        *unit["expectations"],
    }
    assert fields - _names(TOLD[place]()) == set()
