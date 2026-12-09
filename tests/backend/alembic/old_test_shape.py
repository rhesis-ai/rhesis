"""The migrations that drop the old test shape and the prompt_template table. Tests of older
migrations step them back first, since the tables and columns they seed are gone at head."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


drop_prompt_template = _load("8d847ef9c1a7_drop_prompt_template")
_drop_old_shape = _load("c017dee8a566_drop_the_old_test_shape")


def _upgrade() -> None:
    _drop_old_shape.upgrade()
    drop_prompt_template.upgrade()


def _downgrade() -> None:
    drop_prompt_template.downgrade()
    _drop_old_shape.downgrade()


old_test_shape = SimpleNamespace(upgrade=_upgrade, downgrade=_downgrade)
