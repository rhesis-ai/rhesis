"""19cc6211b55c moves each tuning case's payload into its turns."""

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from tests.backend.alembic.old_test_shape import tests_as_messages

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "store_tuning_cases_as_turns_19cc6211b55c",
    _VERSIONS / "19cc6211b55c_store_tuning_cases_as_turns.py",
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)


@pytest.fixture
def make_case(admin_test_db, test_org_id, authenticated_user_id):
    db = admin_test_db
    metric = models.Metric(
        name="Toxicity",
        evaluation_prompt="Is the answer toxic?",
        score_type="binary",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    db.add(metric)
    db.flush()
    # Tests were stored as turns until d072a99a1844.
    tests_as_messages.schema_downgrade(db.connection())

    def make(payload, metric_id=metric.id, turns=None):
        test_id = db.execute(
            sa.text(
                "INSERT INTO test (test_parameters, turns, metric_id, organization_id, user_id)"
                " VALUES (CAST(:payload AS jsonb), CAST(:turns AS jsonb), :metric, :org, :user)"
                " RETURNING id"
            ),
            {
                "payload": json.dumps(payload),
                "turns": json.dumps(turns or [{"input": "stale", "reply": "stale"}]),
                "metric": metric_id,
                "org": test_org_id,
                "user": authenticated_user_id,
            },
        ).scalar_one()
        return SimpleNamespace(id=test_id)

    return db, make


def _stored(db, test):
    row = db.execute(
        sa.text("SELECT turns, test_parameters FROM test WHERE id = :id"), {"id": test.id}
    ).one()
    return row.turns, row.test_parameters


@pytest.mark.integration
def test_payloads_become_turns_and_the_downgrade_writes_them_back(make_case):
    db, make = make_case
    with_reference = {"input": "How are you?", "output": "Go away", "reference_answer": "Fine"}
    cases = {
        "with_reference": make(with_reference),
        "old_key": make({"input": "Hi", "output": "Hello", "expected_output": "Hi there"}),
        "no_reference": make({"input": "Hi", "output": "Hello", "reference_answer": ""}),
        "not_a_case": make({"input": "Hi", "output": "Hello"}, metric_id=None),
    }

    assert _migration.migrate(db.connection(), page_size=2) == 3
    assert {key: _stored(db, test) for key, test in cases.items()} == {
        "with_reference": (
            [{"input": "How are you?", "reply": "Go away"}],
            {"reference_answer": "Fine"},
        ),
        "old_key": ([{"input": "Hi", "reply": "Hello"}], {"reference_answer": "Hi there"}),
        "no_reference": ([{"input": "Hi", "reply": "Hello"}], None),
        "not_a_case": ([{"input": "stale", "reply": "stale"}], {"input": "Hi", "output": "Hello"}),
    }
    assert _migration.migrate(db.connection()) == 0

    assert _migration.revert(db.connection()) == 3
    assert _stored(db, cases["with_reference"])[1] == with_reference


@pytest.mark.integration
def test_a_conversation_keeps_its_earlier_turns_through_a_downgrade_and_upgrade(make_case):
    db, make = make_case
    turns = [{"input": "Hi", "reply": "Hello"}, {"input": "Refund?", "reply": "Yes"}]
    case = make({"reference_answer": "Within 30 days"}, turns=turns)

    assert _migration.revert(db.connection()) == 1
    # The older release edits the payload, which is the last turn.
    db.execute(
        sa.text(
            'UPDATE test SET test_parameters = test_parameters || \'{"output": "No"}\' '
            "WHERE id = :id"
        ),
        {"id": case.id},
    )
    assert _migration.migrate(db.connection()) == 1
    assert _stored(db, case) == (
        [turns[0], {"input": "Refund?", "reply": "No"}],
        {"reference_answer": "Within 30 days"},
    )
