"""19cc6211b55c moves each tuning case's payload into its turns."""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models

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

    def make(payload, metric_id=metric.id, turns=None):
        row = models.Test(
            test_parameters=payload,
            turns=turns or [{"input": "stale", "reply": "stale"}],
            metric_id=metric_id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        db.add(row)
        db.flush()
        return row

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
def test_a_conversation_keeps_its_turns_through_a_downgrade_and_upgrade(make_case):
    db, make = make_case
    turns = [{"input": "Hi", "reply": "Hello"}, {"input": "Refund?", "reply": "Yes"}]
    case = make({"reference_answer": "Within 30 days"}, turns=turns)

    assert _migration.revert(db.connection()) == 1
    assert _migration.migrate(db.connection()) == 1
    assert _stored(db, case) == (turns, {"reference_answer": "Within 30 days"})
