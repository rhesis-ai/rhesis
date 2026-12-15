"""Keep what a deleted user made in organizations that stay

delete_user_and_organization_data deleted every row in another organization that
pointed at the deleted user through a NOT NULL key, so links and experiments the
user had made there went with them. Those rows now pass to the organization's
owner, or its creator if the owner is deleted too. The user's own tokens,
subscriptions and Architect sessions are still deleted.

Revision ID: 5c9e2b7d4a13
Revises: e7c4a1b82f09
Create Date: 2026-12-15
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "5c9e2b7d4a13"
down_revision: Union[str, None] = "e7c4a1b82f09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Mirrored in alembic/delete_user_and_organization_data.sql.
PROCEDURE = """
CREATE OR REPLACE PROCEDURE public.delete_user_and_organization_data(target_email text)
LANGUAGE plpgsql
AS $$
DECLARE
    target_user_id uuid;
    org_ids uuid[];
    user_ids uuid[];
    t record;
    fk record;
    deleted bigint;
    -- Tables whose rows are the user's own (credentials, chats): they never pass to anyone.
    personal text[] := ARRAY['architect_session', 'subscription', 'token'];
BEGIN
    SELECT id INTO target_user_id FROM public."user" WHERE email = target_email;
    IF target_user_id IS NULL THEN
        RAISE NOTICE 'User not found, exiting.';
        RETURN;
    END IF;

    SELECT coalesce(array_agg(id), '{}') INTO org_ids FROM public.organization
    WHERE user_id = target_user_id OR owner_id = target_user_id;
    SELECT array_agg(id) INTO user_ids FROM public."user"
    WHERE id = target_user_id OR organization_id = ANY(org_ids);

    -- Each table that loses rows, with the condition picking them ($1 org_ids, $2 user_ids).
    DROP TABLE IF EXISTS pg_temp.doomed_table, pg_temp.doomed_ref, pg_temp.heir;
    CREATE TEMP TABLE doomed_table ON COMMIT DROP AS
    SELECT c.oid::regclass AS rel, c.relname::text AS name,
           CASE WHEN c.relname IN ('organization', 'user') THEN 'id'
                ELSE 'organization_id' END AS key_col,
           CASE c.relname WHEN 'organization' THEN 'id = ANY($1)'
                          WHEN 'user' THEN 'id = ANY($2)'
                          ELSE 'organization_id = ANY($1)' END AS pred
    FROM pg_class c
    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
      AND NOT c.relispartition
      AND (c.relname = 'organization' OR EXISTS (
          SELECT 1 FROM pg_attribute a
          WHERE a.attrelid = c.oid AND a.attname = 'organization_id' AND NOT a.attisdropped
      ));

    IF EXISTS (SELECT 1 FROM doomed_table WHERE row_security_active(rel)) THEN
        RAISE EXCEPTION 'Row-level security applies to %, so it sees one tenant at most', current_user;
    END IF;

    CREATE TEMP TABLE doomed_ref ON COMMIT DROP AS
    SELECT k.oid, k.conrelid::regclass AS src, a.attname AS col,
           k.confrelid::regclass AS target, ta.attname AS target_col,
           k.confdeltype IN ('a', 'r') AS blocks, cardinality(k.conkey) = 1 AS single,
           cardinality(k.conkey) = 1 AND NOT a.attnotnull AS nullable
    FROM pg_constraint k
    JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
    JOIN pg_attribute ta ON ta.attrelid = k.confrelid AND ta.attnum = k.confkey[1]
    WHERE k.contype = 'f' AND k.conparentid = 0
      AND k.confrelid IN (SELECT rel FROM doomed_table);

    -- In an org that stays, what a deleted user made through a NOT NULL key passes to the org's
    -- owner, or its creator if the owner goes too.
    CREATE TEMP TABLE heir ON COMMIT DROP AS
    SELECT id AS organization_id,
           CASE WHEN owner_id <> ALL(user_ids) THEN owner_id
                WHEN user_id <> ALL(user_ids) THEN user_id END AS user_id
    FROM public.organization
    WHERE id <> ALL(org_ids);

    -- uq_experiment_private_name is the only unique index holding a key moved below: rename the
    -- private experiments that would clash with the heir's (the id keeps the new name unique).
    UPDATE public.experiment e SET name = e.name || ' (' || e.id || ')'
    FROM pg_temp.heir h
    WHERE h.organization_id = e.organization_id AND h.user_id IS NOT NULL
      AND e.owner_user_id = ANY(user_ids) AND e.visibility = 'private' AND e.deleted_at IS NULL
      AND EXISTS (
          SELECT 1 FROM public.experiment o
          WHERE o.id <> e.id AND o.project_id = e.project_id AND o.name = e.name
            AND o.visibility = 'private' AND o.deleted_at IS NULL
            AND (o.owner_user_id = h.user_id OR o.owner_user_id = ANY(user_ids))
      );

    FOR fk IN
        SELECT r.src, r.col
        FROM doomed_ref r
        JOIN doomed_table tt ON tt.rel = r.target
        JOIN doomed_table s ON s.rel = r.src
        WHERE tt.name = 'user' AND r.blocks AND r.single AND NOT r.nullable
          AND s.key_col = 'organization_id' AND s.name <> ALL(personal)
    LOOP
        EXECUTE format(
            'UPDATE %1$s t SET %2$I = h.user_id FROM pg_temp.heir h'
            || ' WHERE h.organization_id = t.organization_id AND h.user_id IS NOT NULL'
            || ' AND t.%2$I = ANY($2)',
            fk.src, fk.col
        ) USING org_ids, user_ids;
    END LOOP;

    -- Rows that stay drop their references to rows that go: nullable keys are set to NULL, and
    -- the user's personal rows in other orgs (and any row with no heir) go with the user.
    FOR fk IN
        SELECT r.src, r.col, r.target, r.target_col, r.nullable, tt.pred AS target_pred,
               coalesce(s.pred, 'false') AS src_pred
        FROM doomed_ref r
        JOIN doomed_table tt ON tt.rel = r.target
        LEFT JOIN doomed_table s ON s.rel = r.src
        WHERE r.blocks AND r.single AND (r.nullable OR tt.name = 'user')
    LOOP
        EXECUTE format(
            CASE WHEN fk.nullable THEN 'UPDATE %1$s SET %2$I = NULL' ELSE 'DELETE FROM %1$s' END
            || ' WHERE %2$I IN (SELECT %3$I FROM %4$s WHERE %5$s) AND (%6$s) IS NOT TRUE',
            fk.src, fk.col, fk.target_col, fk.target, fk.target_pred, fk.src_pred
        ) USING org_ids, user_ids;
    END LOOP;

    -- Delete each table once no remaining table points at it (self-references go in one statement).
    LOOP
        EXIT WHEN NOT EXISTS (SELECT 1 FROM doomed_table);

        FOR t IN
            SELECT d.* FROM doomed_table d
            WHERE NOT EXISTS (
                SELECT 1 FROM doomed_ref r JOIN doomed_table s ON s.rel = r.src
                WHERE r.target = d.rel AND r.src <> d.rel
            )
        LOOP
            -- Lets append-only tables (audit_event) be purged along with their org.
            PERFORM set_config('rhesis.purging', t.name, true);
            EXECUTE format('DELETE FROM %s WHERE %s', t.rel, t.pred) USING org_ids, user_ids;
            GET DIAGNOSTICS deleted = ROW_COUNT;
            IF deleted > 0 THEN
                RAISE NOTICE 'Deleted % rows from %', deleted, t.rel;
            END IF;
            DELETE FROM doomed_table d WHERE d.rel = t.rel;
        END LOOP;
        CONTINUE WHEN FOUND;

        -- A cycle (project <-> status, user <-> organization). CASCADE and SET NULL keys stop
        -- mattering once nothing else blocks; then NULL the nullable keys on the rows that go,
        -- except the key that picks those rows.
        DELETE FROM doomed_ref WHERE NOT blocks;
        CONTINUE WHEN FOUND;
        FOR fk IN
            SELECT r.oid, r.src, r.col, s.pred
            FROM doomed_ref r
            JOIN doomed_table s ON s.rel = r.src
            JOIN doomed_table tt ON tt.rel = r.target
            WHERE r.nullable AND r.src <> r.target AND r.col <> s.key_col
        LOOP
            EXECUTE format('UPDATE %s SET %I = NULL WHERE %s', fk.src, fk.col, fk.pred)
                USING org_ids, user_ids;
            DELETE FROM doomed_ref WHERE oid = fk.oid;
        END LOOP;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Cannot order the deletes, a NOT NULL key cycle runs through %',
                (SELECT array_agg(rel) FROM doomed_table);
        END IF;
    END LOOP;
    PERFORM set_config('rhesis.purging', '', true);

    RAISE NOTICE 'User % and all related data have been deleted', target_email;
END;
$$
"""


def previous_migration():
    spec = importlib.util.spec_from_file_location(
        "previous_org_deletion",
        Path(__file__).parent / "926f479a7454_derive_org_deletion_from_catalog.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    op.execute(PROCEDURE)


def downgrade() -> None:
    op.execute(previous_migration().PROCEDURE)
