"""Metrics rendering from one templates directory share its Jinja environment, so a template
is compiled once per process, not once per metric."""

from pathlib import Path

from rhesis.sdk.metrics.providers.native.shared_utils import setup_jinja_environment

TEMPLATES = (
    Path(__file__).resolve().parents[5] / "sdk/src/rhesis/sdk/metrics/providers/native/templates"
)


def test_one_environment_per_directory(tmp_path):
    first = setup_jinja_environment(TEMPLATES)

    assert setup_jinja_environment(TEMPLATES) is first
    assert setup_jinja_environment(tmp_path) is not first


def test_a_template_is_compiled_once():
    env = setup_jinja_environment(TEMPLATES)

    assert env.get_template("prompt_metric.jinja") is env.get_template("prompt_metric.jinja")
