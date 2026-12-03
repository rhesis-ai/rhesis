"""Move run settings onto the run and schedules into their own table

A test run used to point at a ``test_configuration`` row for its endpoint, test set and
settings, and a schedule was that row plus ``attributes.schedule``. Now:

- ``test_run`` carries ``endpoint_id``, ``test_set_id``, ``schedule_id`` and ``run_config``
  (the settings the worker reads), copied from its configuration. A run's own
  ``attributes.run_config`` snapshot wins over the configuration, which schedules kept
  rewriting.
- ``test_run_schedule`` holds each schedule under its configuration's id, so links and
  stored references keep working.
- The stats views read the run's columns instead of joining the configuration.
- ``test_configuration``, ``test_run.test_configuration_id`` and
  ``test_result.test_configuration_id`` go, and ``test_configuration:*`` capabilities are
  retired for ``test_run_schedule:*`` ones; custom roles get the schedule capability for
  each ``test_run:*`` one they hold, which is what schedules were gated by.

Revision ID: 16aa4bacd2e3
Revises: c3d9e1f7a2b4
Create Date: 2026-12-03
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.models.guid import GUID

revision: str = "16aa4bacd2e3"
down_revision: Union[str, None] = "c3d9e1f7a2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "test_run_schedule"
_VIEWS = ("v_test_run_stats", "v_test_result_stats", "v_metric_stats", "v_metric_unit_stats")

# Configuration keys that were routing and bookkeeping; every other key is a run setting,
# since execution options were stored as sent.
_ROUTING_KEYS = [
    "schedule",
    "batch_set_tag",
    "batch_id",
    "batch_size",
    "batch_index",
    "batch_skipped",
    "batch_experiments",
    "group_run_settings",
    "configuration_id",
    "schedule_id",
    "trigger",
    "scheduled_for",
]

_TENANT_ISOLATION = f"""
    CREATE POLICY tenant_isolation ON {_TABLE} AS PERMISSIVE FOR ALL TO public
        USING (organization_id = (SELECT NULLIF(
            current_setting('app.current_organization', true), '')::uuid))
"""
_PROJECT_ISOLATION = f"""
    CREATE POLICY project_isolation ON {_TABLE}
        AS RESTRICTIVE
        FOR ALL
        USING (
            project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
            OR project_id IS NULL
            OR (SELECT current_setting('app.current_organization', true)) = ''
        )
"""

_IN_SCOPE = """
    {t}.organization_id = CAST(:org_id AS uuid)
    AND {t}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

_SETTINGS_OF = """
    (SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb)
     FROM jsonb_each(COALESCE(tc.attributes, '{}'::jsonb))
     WHERE NOT (key = ANY(:routing_keys)))
"""

_COPY_SCHEDULES = sa.text(f"""
    INSERT INTO test_run_schedule (
        id, created_at, updated_at, organization_id, project_id, endpoint_id,
        test_set_id, test_set_tag, user_id, status, timetable, run_config
    )
    SELECT tc.id, tc.created_at, tc.updated_at, tc.organization_id, tc.project_id,
           tc.endpoint_id, tc.test_set_id,
           CASE WHEN tc.test_set_id IS NULL THEN tc.attributes ->> 'batch_set_tag' END,
           tc.user_id, COALESCE(s.name, 'Paused'), tc.attributes -> 'schedule',
           {_SETTINGS_OF}
    FROM test_configuration tc
    LEFT JOIN status s ON s.id = tc.status_id
    WHERE tc.attributes ? 'schedule'
      AND tc.deleted_at IS NULL
      AND (tc.test_set_id IS NOT NULL OR tc.attributes ->> 'batch_set_tag' IS NOT NULL)
      AND {_IN_SCOPE.format(t="tc")}
""")

# Scoped by the configuration's project: older runs have none of their own, and RLS
# shows a NULL-project run in every scope of its org but the configuration only in its own.
_COPY_RUNS = sa.text(f"""
    UPDATE test_run tr
    SET endpoint_id = tc.endpoint_id,
        test_set_id = tc.test_set_id,
        project_id = COALESCE(tr.project_id, tc.project_id),
        schedule_id = COALESCE(
            (SELECT trs.id FROM test_run_schedule trs WHERE trs.id = tc.id),
            (SELECT trs.id FROM test_run_schedule trs
             WHERE trs.id::text = tr.attributes ->> 'schedule_id')
        ),
        run_config = {_SETTINGS_OF} || COALESCE(tr.attributes -> 'run_config', '{{}}'::jsonb),
        attributes = tr.attributes - ARRAY['run_config', 'configuration_id', 'schedule_id']
    FROM test_configuration tc
    WHERE tc.id = tr.test_configuration_id
      AND tr.run_config IS NULL
      AND tr.organization_id = CAST(:org_id AS uuid)
      AND tc.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")

_PROCEDURE = "delete_user_and_organization_data(text)"
_PROCEDURE_OLD_DELETES = """DELETE FROM test_result
        WHERE test_configuration_id IN (
            SELECT id FROM test_configuration
            WHERE organization_id = ANY(org_ids)
        );

        DELETE FROM test_run
        WHERE test_configuration_id IN (
            SELECT id FROM test_configuration
            WHERE organization_id = ANY(org_ids)
        );

        DELETE FROM test_configuration WHERE organization_id = ANY(org_ids);"""
_PROCEDURE_NEW_DELETES = """DELETE FROM test_result
        WHERE test_run_id IN (
            SELECT id FROM test_run
            WHERE organization_id = ANY(org_ids)
        );

        DELETE FROM test_run WHERE organization_id = ANY(org_ids);

        DELETE FROM test_run_schedule WHERE organization_id = ANY(org_ids);"""

_TC_JOIN = re.compile(r"\n\s*LEFT JOIN test_configuration tc ON [^\n]*")


def _views(conn) -> dict[str, str]:
    return {
        view: conn.execute(sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")).scalar()
        for view in _VIEWS
    }


def _swap_procedure_deletes(conn, old: str, new: str) -> None:
    """Rewrite the org-deletion procedure's run deletes; a hand-edited body is left alone."""
    oid = conn.execute(sa.text(f"SELECT to_regprocedure('{_PROCEDURE}')::oid")).scalar()
    if oid is None:
        return
    body = conn.execute(sa.text("SELECT pg_get_functiondef(:oid)"), {"oid": oid}).scalar()
    if old in body:
        conn.execute(sa.text(body.replace(old, new)))


def _replace_view(conn, view: str, body: str) -> None:
    conn.execute(sa.text(f"CREATE OR REPLACE VIEW {view} WITH (security_invoker = true) AS {body}"))


def upgrade() -> None:
    _create_schedule_table()
    op.add_column("test_run", sa.Column("endpoint_id", GUID(), nullable=True))
    op.add_column("test_run", sa.Column("test_set_id", GUID(), nullable=True))
    op.add_column("test_run", sa.Column("schedule_id", GUID(), nullable=True))
    op.add_column("test_run", sa.Column("run_config", postgresql.JSONB(), nullable=True))
    op.create_foreign_key(None, "test_run", "endpoint", ["endpoint_id"], ["id"])
    op.create_foreign_key(None, "test_run", "test_set", ["test_set_id"], ["id"])
    op.create_foreign_key(None, "test_run", _TABLE, ["schedule_id"], ["id"], ondelete="SET NULL")
    for column in ("endpoint_id", "test_set_id"):
        op.create_index(f"ix_test_run_{column}", "test_run", [column])
    op.create_index("ix_test_run_by_schedule", "test_run", ["schedule_id"])

    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        params = {"org_id": org_id, "project_id": project_id, "routing_keys": _ROUTING_KEYS}
        conn.execute(_COPY_SCHEDULES, params)
        conn.execute(_COPY_RUNS, params)

    # The views read the run's own columns now; their output columns don't change.
    for view, body in _views(conn).items():
        body = _TC_JOIN.sub("", body).replace("tc.test_set_id", "tr.test_set_id")
        body = body.replace("tc.endpoint_id", "tr.endpoint_id")
        if re.search(r"\btc\.", body):
            raise RuntimeError(f"{view} still reads test_configuration")
        _replace_view(conn, view, body)

    _swap_procedure_deletes(conn, _PROCEDURE_OLD_DELETES, _PROCEDURE_NEW_DELETES)
    op.drop_column("test_result", "test_configuration_id")
    op.drop_index("ix_test_run_test_configuration_id", table_name="test_run")
    op.drop_column("test_run", "test_configuration_id")
    op.drop_table("test_configuration")
    _swap_capabilities()


def _create_schedule_table() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", GUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("nano_id", sa.String(), nullable=True, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", GUID(), sa.ForeignKey("organization.id"), nullable=True),
        sa.Column("project_id", GUID(), sa.ForeignKey("project.id"), nullable=True),
        sa.Column("endpoint_id", GUID(), sa.ForeignKey("endpoint.id"), nullable=False),
        sa.Column("test_set_id", GUID(), sa.ForeignKey("test_set.id"), nullable=True),
        sa.Column("test_set_tag", sa.String(), nullable=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("status", sa.String(), server_default="Scheduled", nullable=False),
        sa.Column("timetable", postgresql.JSONB(), nullable=False),
        sa.Column("run_config", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(
            "(test_set_id IS NULL) <> (test_set_tag IS NULL)",
            name="ck_test_run_schedule_one_target",
        ),
    )
    for column in (
        "id",
        "deleted_at",
        "organization_id",
        "project_id",
        "endpoint_id",
        "test_set_id",
        "user_id",
    ):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])
    op.create_index(
        "ix_test_run_schedule_scheduled",
        _TABLE,
        ["id"],
        postgresql_where=sa.text("status = 'Scheduled' AND deleted_at IS NULL"),
    )
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(_TENANT_ISOLATION)
    op.execute(_PROJECT_ISOLATION)


_SCHEDULE_CAPABILITIES = {
    # schedule capability: (display name, the test_run capability custom roles held for it)
    "test_run_schedule:read": ("Read test run schedule", "test_run:read"),
    "test_run_schedule:create": ("Create test run schedule", "test_run:execute"),
    "test_run_schedule:update": ("Update test run schedule", "test_run:update"),
    "test_run_schedule:delete": ("Delete test run schedule", "test_run:delete"),
    "test_run_schedule:delete:own": ("Delete own test run schedule", "test_run:delete:own"),
}


def _swap_capabilities() -> None:
    conn = op.get_bind()
    for name, (display_name, granted_by) in _SCHEDULE_CAPABILITIES.items():
        action = name.split(":", 1)[1]
        conn.execute(
            sa.text(
                "INSERT INTO permission "
                "(id, name, display_name, resource_type, action, scope, "
                "is_retired, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :name, :display_name, 'test_run_schedule', "
                ":action, 'project', false, now(), now()) "
                "ON CONFLICT (name) DO UPDATE SET is_retired = false"
            ),
            {"name": name, "display_name": display_name, "action": action},
        )
        conn.execute(
            sa.text("""
                INSERT INTO role_permission (id, role_id, permission_id, created_at, updated_at)
                SELECT gen_random_uuid(), rp.role_id, new_perm.id, now(), now()
                FROM role_permission rp
                JOIN permission old_perm ON old_perm.id = rp.permission_id
                                        AND old_perm.name = :old
                JOIN permission new_perm ON new_perm.name = :new
                JOIN role r ON r.id = rp.role_id AND r.is_built_in = false
                ON CONFLICT ON CONSTRAINT uq_role_permission DO NOTHING
            """),
            {"old": granted_by, "new": name},
        )
    conn.execute(
        sa.text("UPDATE permission SET is_retired = true WHERE name LIKE 'test_configuration:%'")
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("UPDATE permission SET is_retired = false WHERE name LIKE 'test_configuration:%'")
    )
    conn.execute(
        sa.text("UPDATE permission SET is_retired = true WHERE name LIKE 'test_run_schedule:%'")
    )
    op.create_table(
        "test_configuration",
        sa.Column("id", GUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("nano_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", GUID(), sa.ForeignKey("organization.id"), nullable=True),
        sa.Column("project_id", GUID(), sa.ForeignKey("project.id"), nullable=True),
        sa.Column("endpoint_id", GUID(), sa.ForeignKey("endpoint.id"), nullable=False),
        sa.Column("category_id", GUID(), sa.ForeignKey("category.id"), nullable=True),
        sa.Column("topic_id", GUID(), sa.ForeignKey("topic.id"), nullable=True),
        sa.Column("prompt_id", GUID(), sa.ForeignKey("prompt.id"), nullable=True),
        sa.Column("test_set_id", GUID(), sa.ForeignKey("test_set.id"), nullable=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("status_id", GUID(), sa.ForeignKey("status.id"), nullable=True),
        sa.Column("attributes", postgresql.JSONB(), nullable=True),
    )
    op.add_column("test_run", sa.Column("test_configuration_id", GUID(), nullable=True))
    op.add_column("test_result", sa.Column("test_configuration_id", GUID(), nullable=True))
    conn.execute(
        sa.text("""
        UPDATE test_run SET attributes = COALESCE(attributes, '{}'::jsonb)
            || jsonb_build_object('run_config', COALESCE(run_config, '{}'::jsonb))
            || CASE WHEN schedule_id IS NULL THEN '{}'::jsonb
                    ELSE jsonb_build_object('schedule_id', schedule_id::text) END
    """)
    )
    # Schedules come back as their configuration; every other run gets one of its own.
    conn.execute(
        sa.text("""
        INSERT INTO test_configuration (id, created_at, updated_at, organization_id, project_id,
            endpoint_id, test_set_id, user_id, status_id, attributes)
        SELECT trs.id, trs.created_at, trs.updated_at, trs.organization_id, trs.project_id,
            trs.endpoint_id, trs.test_set_id, trs.user_id,
            (SELECT s.id FROM status s JOIN type_lookup tl ON tl.id = s.entity_type_id
             WHERE s.name = trs.status AND s.organization_id = trs.organization_id
               AND tl.type_value = 'TestConfiguration' LIMIT 1),
            COALESCE(trs.run_config, '{}'::jsonb) || jsonb_build_object('schedule', trs.timetable)
            || CASE WHEN trs.test_set_tag IS NULL THEN '{}'::jsonb
                    ELSE jsonb_build_object('batch_set_tag', trs.test_set_tag) END
        FROM test_run_schedule trs WHERE trs.deleted_at IS NULL
    """)
    )
    conn.execute(
        sa.text("""
        UPDATE test_run SET test_configuration_id = schedule_id
        WHERE schedule_id IS NOT NULL AND test_set_id IS NOT NULL
          AND EXISTS (SELECT 1 FROM test_configuration tc WHERE tc.id = test_run.schedule_id
                      AND tc.test_set_id IS NOT NULL)
    """)
    )
    conn.execute(
        sa.text("""
        INSERT INTO test_configuration (id, organization_id, project_id, endpoint_id,
            test_set_id, user_id, attributes)
        SELECT id, organization_id, project_id, endpoint_id, test_set_id, user_id, run_config
        FROM test_run WHERE test_configuration_id IS NULL AND endpoint_id IS NOT NULL
    """)
    )
    conn.execute(
        sa.text("""
        UPDATE test_run SET test_configuration_id = id
        WHERE test_configuration_id IS NULL AND endpoint_id IS NOT NULL
    """)
    )
    conn.execute(
        sa.text("""
        UPDATE test_result trs SET test_configuration_id = tr.test_configuration_id
        FROM test_run tr WHERE tr.id = trs.test_run_id
    """)
    )
    op.create_foreign_key(None, "test_run", "test_configuration", ["test_configuration_id"], ["id"])
    op.create_foreign_key(
        None, "test_result", "test_configuration", ["test_configuration_id"], ["id"]
    )
    op.create_index("ix_test_run_test_configuration_id", "test_run", ["test_configuration_id"])
    _swap_procedure_deletes(conn, _PROCEDURE_NEW_DELETES, _PROCEDURE_OLD_DELETES)

    for view, body in _views(conn).items():
        body = body.replace("tr.test_set_id", "tc.test_set_id").replace(
            "tr.endpoint_id", "tc.endpoint_id"
        )
        org = (
            "mr"
            if "FROM metric_result mr" in body
            else "trs"
            if "FROM test_result" in body
            else "tr"
        )
        body = body.replace(
            "\n     LEFT JOIN test_set ts",
            "\n     LEFT JOIN test_configuration tc ON tr.test_configuration_id = tc.id"
            f" AND tc.organization_id = {org}.organization_id\n     LEFT JOIN test_set ts",
            1,
        )
        _replace_view(conn, view, body)

    for column in ("endpoint_id", "test_set_id", "schedule_id", "run_config"):
        op.drop_column("test_run", column)
    op.drop_table(_TABLE)
