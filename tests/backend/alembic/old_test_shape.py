"""The migration that drops the old test shape. Tests of older migrations step it back first,
since the tables and columns they seed are gone at head."""

import importlib.util
from pathlib import Path

_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/c017dee8a566_drop_the_old_test_shape.py"
)
_spec = importlib.util.spec_from_file_location("drop_the_old_test_shape", _PATH)
old_test_shape = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(old_test_shape)
