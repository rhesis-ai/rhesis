"""Move the parameters a run resolved from its attributes into its run_config

A run copied what its ``parameters_ref`` resolved to (values, version, experiment, source,
schema) into ``attributes``. It is one of the run's settings, so it moves into ``run_config``
under the same keys, and the index the experiments page filters by moves with it.
``parameter_source_label``, the old name of ``parameter_source_environment``, is renamed on
the way.

Revision ID: 5d2b8e4f1a63
Revises: 3e6b1c9d4f20
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "5d2b8e4f1a63"
down_revision: Union[str, None] = "3e6b1c9d4f20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEYS = [
    "parameters",
    "parameter_version",
    "parameter_experiment_id",
    "parameter_source",
    "parameter_source_environment",
    "parameter_schema",
    "parameter_experiment_name",
    "parameter_experiment_visibility",
]
_LEGACY_ENVIRONMENT_KEY = "parameter_source_label"

_IN_SCOPE = """
    organization_id = CAST(:org_id AS uuid)
    AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

_TO_RUN_CONFIG = sa.text(f"""
    UPDATE test_run
    SET run_config = COALESCE(run_config, '{{}}'::jsonb)
            || (SELECT COALESCE(jsonb_object_agg(key, value), '{{}}'::jsonb)
                FROM jsonb_each(attributes) WHERE key = ANY(:keys))
            || CASE WHEN attributes ? '{_LEGACY_ENVIRONMENT_KEY}'
                         AND NOT attributes ? 'parameter_source_environment'
                    THEN jsonb_build_object('parameter_source_environment',
                                            attributes -> '{_LEGACY_ENVIRONMENT_KEY}')
                    ELSE '{{}}'::jsonb END,
        attributes = attributes - CAST(:keys AS text[]) - '{_LEGACY_ENVIRONMENT_KEY}'
    WHERE attributes ?| CAST(:all_keys AS text[])
      AND {_IN_SCOPE}
""")

_TO_ATTRIBUTES = sa.text(f"""
    UPDATE test_run
    SET attributes = CASE WHEN jsonb_typeof(attributes) = 'object'
                          THEN attributes ELSE '{{}}'::jsonb END
            || (SELECT COALESCE(jsonb_object_agg(key, value), '{{}}'::jsonb)
                FROM jsonb_each(run_config) WHERE key = ANY(:keys)),
        run_config = run_config - CAST(:keys AS text[])
    WHERE run_config ?| CAST(:keys AS text[])
      AND {_IN_SCOPE}
""")


def _move(statement, keys: list[str], all_keys: list[str]) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        conn.execute(
            statement,
            {"org_id": org_id, "project_id": project_id, "keys": keys, "all_keys": all_keys},
        )


def upgrade() -> None:
    _move(_TO_RUN_CONFIG, _KEYS, [*_KEYS, _LEGACY_ENVIRONMENT_KEY])
    op.execute("DROP INDEX IF EXISTS ix_test_run_attr_parameter_version")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_test_run_parameter_version ON test_run "
        "((run_config->>'parameter_version')) WHERE run_config ? 'parameter_version'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_test_run_parameter_version")
    _move(_TO_ATTRIBUTES, _KEYS, _KEYS)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_test_run_attr_parameter_version ON test_run "
        "((attributes->>'parameter_version')) WHERE attributes ? 'parameter_version'"
    )
