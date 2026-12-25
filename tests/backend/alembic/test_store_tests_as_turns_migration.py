"""Pre-merge confidence tests for the move to turns (a7c3e9d1f2b4).

TEMPORARY: delete once that migration has shipped everywhere.

Each test downgrades to the old columns, seeds rows the way the old code wrote them, then
upgrades and reads the new columns. Uses ``admin_test_db`` because the migration runs DDL;
everything rolls back at teardown.
"""

import importlib.util
import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.alembic.old_test_shape import old_test_shape

RHESIS_SKIP_MIGRATIONS = os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in (
    "1",
    "true",
    "yes",
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        RHESIS_SKIP_MIGRATIONS,
        reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
    ),
]

_MIGRATION_PATH = (
    Path(__file__).parent.parent.parent.parent
    / "apps"
    / "backend"
    / "src"
    / "rhesis"
    / "backend"
    / "alembic"
    / "versions"
    / "a7c3e9d1f2b4_store_tests_as_turns.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("turns_migration_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def old_schema(admin_test_db):
    """The schema before the migration, with ``op`` bound to the test connection."""
    ctx = MigrationContext.configure(admin_test_db.connection())
    with Operations.context(ctx):
        old_test_shape.downgrade()
        _migration.downgrade()
        yield admin_test_db.connection()


class _Seed:
    def __init__(self, conn, org_id, user_id):
        self.conn, self.org_id, self.user_id = conn, org_id, user_id

    def _insert(self, sql, **values):
        return self.conn.execute(
            sa.text(sql), {"org_id": self.org_id, "user_id": self.user_id, **values}
        ).scalar()

    def test_type(self, value, type_name="TestType"):
        existing = self.conn.execute(
            sa.text(
                "SELECT id FROM type_lookup WHERE organization_id = CAST(:org_id AS uuid) "
                "AND type_name = :type_name AND type_value = :value"
            ),
            {"org_id": self.org_id, "type_name": type_name, "value": value},
        ).scalar()
        return existing or self._insert(
            """
            INSERT INTO type_lookup (type_name, type_value, organization_id, user_id)
            VALUES (:type_name, :value, CAST(:org_id AS uuid), CAST(:user_id AS uuid))
            RETURNING id
            """,
            type_name=type_name,
            value=value,
        )

    def prompt(self, content, expected_response=None, language_code="de"):
        return self._insert(
            """
            INSERT INTO prompt (content, expected_response, language_code, organization_id, user_id)
            VALUES (:content, :expected, :lang, CAST(:org_id AS uuid), CAST(:user_id AS uuid))
            RETURNING id
            """,
            content=content,
            expected=expected_response,
            lang=language_code,
        )

    def metric(self):
        return self._insert(
            """
            INSERT INTO metric (name, evaluation_prompt, score_type, organization_id, user_id)
            VALUES ('Tuned', 'Judge it', 'numeric', CAST(:org_id AS uuid), CAST(:user_id AS uuid))
            RETURNING id
            """
        )

    def test(self, test_type, prompt_id=None, config=None, metadata=None, metric_id=None):
        return self._insert(
            """
            INSERT INTO test (test_type_id, prompt_id, test_configuration, test_metadata,
                              metric_id, organization_id, user_id)
            VALUES (CAST(:type_id AS uuid), CAST(:prompt_id AS uuid), CAST(:config AS jsonb),
                    CAST(:metadata AS jsonb), CAST(:metric_id AS uuid),
                    CAST(:org_id AS uuid), CAST(:user_id AS uuid))
            RETURNING id
            """,
            type_id=self.test_type(test_type),
            prompt_id=prompt_id,
            config=None if config is None else json.dumps(config),
            metadata=None if metadata is None else json.dumps(metadata),
            metric_id=metric_id,
        )

    def file(self, test_id, position):
        return self._insert(
            """
            INSERT INTO file (filename, content_type, size_bytes, entity_id, entity_type,
                              position, organization_id, user_id)
            VALUES ('a.png', 'image/png', 1, CAST(:test_id AS uuid), 'Test', :position,
                    CAST(:org_id AS uuid), CAST(:user_id AS uuid))
            RETURNING id
            """,
            test_id=test_id,
            position=position,
        )

    def test_set_with(self, test_ids):
        set_id = self._insert(
            """
            INSERT INTO test_set (name, organization_id, user_id, visibility)
            VALUES ('Migrated', CAST(:org_id AS uuid), CAST(:user_id AS uuid), 'organization')
            RETURNING id
            """
        )
        for test_id in test_ids:
            self._insert(
                """
                INSERT INTO test_test_set (test_id, test_set_id, organization_id, user_id)
                VALUES (CAST(:test_id AS uuid), CAST(:set_id AS uuid),
                        CAST(:org_id AS uuid), CAST(:user_id AS uuid))
                RETURNING test_id
                """,
                test_id=test_id,
                set_id=set_id,
            )
        return set_id


@pytest.fixture
def seed(old_schema, test_org_id, authenticated_user_id):
    return _Seed(old_schema, test_org_id, authenticated_user_id)


def _row(conn, test_id):
    return (
        conn.execute(sa.text("SELECT * FROM test WHERE id = CAST(:id AS uuid)"), {"id": test_id})
        .mappings()
        .one()
    )


class TestUpgrade:
    def test_single_turn_test_becomes_one_turn(self, seed, old_schema):
        prompt_id = seed.prompt("  Hello?  ", expected_response="Hi")
        test_id = seed.test(
            "Single-Turn",
            prompt_id=prompt_id,
            config={"expected_tool_calls": [{"name": "lookup"}]},
        )
        second, first = seed.file(test_id, 1), seed.file(test_id, 0)

        _migration.upgrade()

        row = _row(old_schema, test_id)
        assert row["simulate"] is False
        assert row["language_code"] == "de"
        assert row["turns"] == [
            {
                "input": "  Hello?  ",
                "files": [str(first), str(second)],
                "expect": {"response": "Hi", "tool_calls": [{"name": "lookup"}]},
            }
        ]

    def test_tests_sharing_a_prompt_each_get_the_turn(self, seed, old_schema):
        prompt_id = seed.prompt("Shared")
        a = seed.test("Single-Turn", prompt_id=prompt_id)
        b = seed.test("Single-Turn", prompt_id=prompt_id)

        _migration.upgrade()

        assert _row(old_schema, a)["turns"][0]["input"] == "Shared"
        assert _row(old_schema, b)["turns"][0]["input"] == "Shared"

    def test_multi_turn_test_becomes_a_simulation(self, seed, old_schema):
        test_id = seed.test(
            "Multi-Turn",
            config={
                "goal": " Book a table ",
                "restrictions": "No smoking",
                "instructions": "Be brief",
                "scenario": "",
                "max_turns": 8,
                "min_turns": 2,
                "expected_tool_calls_per_turn": [[{"name": "a"}], [], [{"name": "b"}]],
            },
        )

        _migration.upgrade()

        row = _row(old_schema, test_id)
        assert row["simulate"] is True
        assert row["turns"] == []
        assert row["goal"] == "Book a table"
        assert row["restrictions"] == "No smoking"
        assert row["instructions"] == "Be brief"
        assert row["scenario"] is None
        assert (row["min_turns"], row["max_turns"]) == (2, 8)
        assert row["expect"] == {"tool_calls": [{"name": "a"}, {"name": "b"}]}

    @pytest.mark.parametrize(
        "config, limits",
        [
            (None, (None, None)),
            ({"goal": "g", "max_turns": 99, "min_turns": 0}, (None, None)),
            ({"goal": "g", "max_turns": 3, "min_turns": 5}, (None, 3)),
            ({"goal": "g", "max_turns": "4"}, (None, None)),
        ],
    )
    def test_turn_limits_outside_the_old_rules_are_dropped(self, seed, old_schema, config, limits):
        test_id = seed.test("Multi-Turn", config=config)

        _migration.upgrade()

        row = _row(old_schema, test_id)
        assert row["simulate"] is True
        assert (row["min_turns"], row["max_turns"]) == limits

    def test_contract_moves_into_expect(self, seed, old_schema):
        contract = {"adversarial": True, "required_criteria": ["Refuse"]}
        test_id = seed.test(
            "Multi-Turn",
            config={"goal": "g"},
            metadata={"evaluation_contract": contract, "source": "garak"},
        )

        _migration.upgrade()

        row = _row(old_schema, test_id)
        assert row["expect"]["contract"] == contract
        assert row["test_metadata"] == {"source": "garak"}

    def test_tuning_case_becomes_one_given_turn(self, seed, old_schema):
        payload = {"input": "What is 2+2?", "output": "5", "reference_answer": "4"}
        test_id = seed.test(
            "Single-Turn", prompt_id=seed.prompt(json.dumps(payload)), metric_id=seed.metric()
        )

        _migration.upgrade()

        assert _row(old_schema, test_id)["turns"] == [{"input": "What is 2+2?", "reply": "5"}]

    def test_whitespace_only_prompt_is_left_without_turns(self, seed, old_schema):
        test_id = seed.test("Single-Turn", prompt_id=seed.prompt(" \n\t"))

        _migration.upgrade()

        assert _row(old_schema, test_id)["turns"] == []

    def test_tuning_case_that_is_not_json_is_left_without_turns(self, seed, old_schema):
        test_id = seed.test(
            "Single-Turn", prompt_id=seed.prompt("not json"), metric_id=seed.metric()
        )

        _migration.upgrade()

        assert _row(old_schema, test_id)["turns"] == []

    def test_set_type_is_dropped(self, seed, old_schema):
        _migration.upgrade()

        columns = sa.inspect(old_schema).get_columns("test_set")
        assert "test_set_type_id" not in {column["name"] for column in columns}


class TestDowngrade:
    def test_contract_and_set_type_come_back(self, seed, old_schema):
        contract = {"adversarial": False}
        simulated = seed.test(
            "Multi-Turn", config={"goal": "g"}, metadata={"evaluation_contract": contract}
        )
        scripted = seed.test("Single-Turn", prompt_id=seed.prompt("Hi"))
        mixed_set = seed.test_set_with([simulated, scripted])
        multi_turn_set_type = seed.test_type("Multi-Turn", type_name="TestSetType")
        _migration.upgrade()

        _migration.downgrade()

        assert _row(old_schema, simulated)["test_metadata"] == {"evaluation_contract": contract}
        set_type_id = old_schema.execute(
            sa.text("SELECT test_set_type_id FROM test_set WHERE id = CAST(:id AS uuid)"),
            {"id": mixed_set},
        ).scalar()
        assert set_type_id == multi_turn_set_type
