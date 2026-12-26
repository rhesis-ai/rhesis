"""Migrations keep the logging of the code they call.

``fileConfig`` disables every logger that already exists unless told otherwise, and
``env.py`` imports the app's models before it configures logging. Left at the default, a
warning raised by app code during a data migration goes nowhere and nothing says it was
dropped. That is not hypothetical: a backfill failing once per trace produced no output at
all while the database logged every failure.
"""

import ast
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

_BACKEND = Path(__file__).parents[3] / "apps/backend"
_ENV_PY = _BACKEND / "src/rhesis/backend/alembic/env.py"

pytestmark = pytest.mark.unit


def _file_config_call() -> ast.Call:
    tree = ast.parse(_ENV_PY.read_text(), filename=str(_ENV_PY))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "fileConfig"
    ]
    assert len(calls) == 1, f"expected one fileConfig call, found {len(calls)}"
    return calls[0]


def test_env_py_keeps_the_loggers_it_already_imported():
    keyword = {k.arg: k.value for k in _file_config_call().keywords}

    assert "disable_existing_loggers" in keyword, (
        "env.py imports app code before configuring logging, so fileConfig must be told "
        "not to disable those loggers"
    )
    value = keyword["disable_existing_loggers"]
    assert isinstance(value, ast.Constant) and value.value is False


def test_the_default_really_would_silence_an_app_logger():
    """Why the keyword is needed, rather than taking it on trust.

    Run out of process: fileConfig rewrites global logging state, which would follow the
    rest of the suite.
    """
    script = textwrap.dedent("""
        import logging
        from logging.config import fileConfig

        name = "rhesis.probe.created.before.config"
        logging.getLogger(name).info("exists now")

        fileConfig(
            "src/rhesis/backend/alembic.ini",
            disable_existing_loggers=__import__("sys").argv[1] == "true",
        )
        print("disabled:", logging.getLogger(name).disabled)
    """)

    def disabled_with(flag: str) -> str:
        done = subprocess.run(
            [sys.executable, "-c", script, flag],
            cwd=_BACKEND,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    assert disabled_with("true") == "disabled: True"
    assert disabled_with("false") == "disabled: False"


def test_a_migration_helper_logging_progress_is_not_dropped():
    """The backfill logs where its time goes. Root sits at WARN, so without its own logger
    entry that output vanishes and a slow migration looks like a hang."""
    script = textwrap.dedent("""
        import logging
        from logging.config import fileConfig

        fileConfig("src/rhesis/backend/alembic.ini", disable_existing_loggers=False)
        logger = logging.getLogger(
            "rhesis.backend.alembic.utils.metric_result_backfill"
        )
        logger.info("backfill progress line")
    """)
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=_BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "backfill progress line" in done.stderr, (
        "a migration helper's INFO output never reached the console; "
        f"stderr was {done.stderr!r}"
    )
