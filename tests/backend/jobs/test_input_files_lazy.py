"""Input files are looked up only for tests prefetch did not mark as having none."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.engine.play import load_input_files_lazy

_LOAD = "rhesis.backend.jobs.execution.executors.data.load_test_files"


def _ctx(input_files=None):
    ctx = MagicMock()
    ctx.input_files = dict(input_files or {})
    ctx.organization_id, ctx.user_id, ctx.project_id = "org", "user", "project"
    return ctx


@pytest.mark.unit
class TestLoadInputFilesLazy:
    def test_a_test_without_files_opens_no_session(self):
        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as session,
            patch(_LOAD) as load,
        ):
            assert asyncio.run(load_input_files_lazy(_ctx({"t1": []}), "t1")) is None
        session.assert_not_called()
        load.assert_not_called()

    def test_a_test_with_files_is_looked_up(self):
        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables"),
            patch(_LOAD, return_value=["file"]) as load,
        ):
            ctx = _ctx()
            assert asyncio.run(load_input_files_lazy(ctx, "t1")) == ["file"]
        load.assert_called_once()
        assert ctx.input_files["t1"] == ["file"]

    def test_no_files_is_remembered(self):
        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables"),
            patch(_LOAD, return_value=[]) as load,
        ):
            ctx = _ctx()
            assert asyncio.run(load_input_files_lazy(ctx, "t1")) is None
            assert asyncio.run(load_input_files_lazy(ctx, "t1")) is None
        load.assert_called_once()
