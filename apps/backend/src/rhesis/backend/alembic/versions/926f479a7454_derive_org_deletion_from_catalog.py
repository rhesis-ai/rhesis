"""Derive delete_user_and_organization_data's tables from the catalog

The procedure listed its tables by hand and fell behind the schema: it deleted the
org's other users while rows in tables it never cleared still referenced them, so it
failed on its first real delete. It now reads pg_constraint at call time, clears
references from rows that stay, then deletes the org's rows from every table with
``organization_id`` in foreign key order. It refuses roles that row-level security
applies to, since they would delete one tenant's share and miss the rest.

Revision ID: 926f479a7454
Revises: a7c3e9f1b2d4
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op

revision: str = "926f479a7454"
down_revision: Union[str, None] = "a7c3e9f1b2d4"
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
    DROP TABLE IF EXISTS pg_temp.doomed_table, pg_temp.doomed_ref;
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

    -- Rows that stay drop their references to rows that go: nullable keys are set to NULL, and
    -- rows another org holds only through a deleted user (their tokens, links) go with the user.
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

# The body 491519fd3010 installed, schema-qualified so it replaces the procedure in public.
PREVIOUS_PROCEDURE = """
CREATE OR REPLACE PROCEDURE public.delete_user_and_organization_data(target_email text)
LANGUAGE plpgsql
AS $$
DECLARE
    target_user_id UUID;
    org_ids UUID[];
BEGIN
    -- Step 1: Get the user ID
    SELECT id INTO target_user_id FROM "user" WHERE email = target_email;

    IF target_user_id IS NULL THEN
        RAISE NOTICE 'User not found, exiting.';
        RETURN;
    END IF;

    -- Step 2: Collect organization IDs
    SELECT ARRAY_AGG(id) INTO org_ids
    FROM organization
    WHERE user_id = target_user_id OR owner_id = target_user_id;

    -- Step 3: Delete all org-related data
    IF org_ids IS NOT NULL AND array_length(org_ids, 1) IS NOT NULL THEN

        -- Delete other users in those organizations
        DELETE FROM "user"
        WHERE organization_id = ANY(org_ids)
          AND id <> target_user_id;

        -- Detach the target user from any org
        UPDATE "user"
        SET organization_id = NULL
        WHERE id = target_user_id;

        -- Delete dependent entities
        DELETE FROM test_result
        WHERE test_configuration_id IN (
            SELECT id FROM test_configuration
            WHERE organization_id = ANY(org_ids)
        );

        DELETE FROM test_run
        WHERE test_configuration_id IN (
            SELECT id FROM test_configuration
            WHERE organization_id = ANY(org_ids)
        );

        DELETE FROM test_configuration WHERE organization_id = ANY(org_ids);
        DELETE FROM test_test_set WHERE test_set_id IN (SELECT id FROM test_set WHERE organization_id = ANY(org_ids));
        DELETE FROM test_context WHERE test_id IN (SELECT id FROM test WHERE organization_id = ANY(org_ids));
        DELETE FROM test WHERE organization_id = ANY(org_ids);
        DELETE FROM test_set WHERE organization_id = ANY(org_ids);
        DELETE FROM endpoint WHERE project_id IN (SELECT id FROM project WHERE organization_id = ANY(org_ids));
        DELETE FROM endpoint WHERE organization_id = ANY(org_ids);
        DELETE FROM project WHERE organization_id = ANY(org_ids);
        DELETE FROM prompt_use_case WHERE organization_id = ANY(org_ids);
        DELETE FROM prompt WHERE organization_id = ANY(org_ids);
        DELETE FROM prompt_template WHERE organization_id = ANY(org_ids);
        DELETE FROM risk_use_case WHERE organization_id = ANY(org_ids);
        DELETE FROM risk WHERE organization_id = ANY(org_ids);
        DELETE FROM use_case WHERE organization_id = ANY(org_ids);
        DELETE FROM requirement_metric WHERE organization_id = ANY(org_ids);
        DELETE FROM requirement WHERE organization_id = ANY(org_ids);
        DELETE FROM category WHERE organization_id = ANY(org_ids);
        DELETE FROM demographic WHERE organization_id = ANY(org_ids);
        DELETE FROM dimension WHERE organization_id = ANY(org_ids);
        DELETE FROM topic WHERE organization_id = ANY(org_ids);
        DELETE FROM subscription WHERE organization_id = ANY(org_ids);
        DELETE FROM metric WHERE organization_id = ANY(org_ids);
        DELETE FROM status WHERE organization_id = ANY(org_ids);
        DELETE FROM token WHERE organization_id = ANY(org_ids);
        DELETE FROM type_lookup WHERE organization_id = ANY(org_ids);
        DELETE FROM tagged_item WHERE organization_id = ANY(org_ids);
        DELETE FROM tag WHERE organization_id = ANY(org_ids);

        UPDATE organization
        SET is_onboarding_complete = false,
            user_id = NULL,
            owner_id = NULL
        WHERE id = ANY(org_ids);

        -- Finally, delete the organizations
        DELETE FROM organization WHERE id = ANY(org_ids);
    END IF;

    -- Step 4: Clean up test runs owned by this user
    DELETE FROM test_run WHERE user_id = target_user_id;

    -- Step 5: Delete the user itself
    DELETE FROM "user" WHERE id = target_user_id;

    RAISE NOTICE 'User % and all related data have been deleted', target_email;
END;
$$
"""


def upgrade() -> None:
    op.execute(PROCEDURE)


def downgrade() -> None:
    op.execute(PREVIOUS_PROCEDURE)
