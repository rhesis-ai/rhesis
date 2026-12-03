"""The executor runs a set's tests in the grid's column order.

The verdict grid's columns come from the metric plan's ``test_order``
snapshot, which is ``ORDER BY Test.id``. ``test_set.tests`` comes back in
whatever order the join produced, so without a sort the live strip fills in
scattered positions instead of sweeping across, even though every cell is
painted at the moment its own test really ran.
"""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.jobs.execution import orchestration


class _Captured:
    def __init__(self):
        self.tests = None


@pytest.fixture
def captured(monkeypatch):
    out = _Captured()

    monkeypatch.setattr(
        orchestration,
        "get_test_set",
        lambda *a, **k: SimpleNamespace(id="ts-1", name="set", tests=[]),
    )
    monkeypatch.setattr(orchestration, "tagged_test_filter", lambda *a, **k: ())
    monkeypatch.setattr(orchestration, "tagged_test_match", lambda *a, **k: None)
    monkeypatch.setattr(orchestration, "count_test_set_tests", lambda *a, **k: 3)
    monkeypatch.setattr(
        orchestration, "get_execution_mode", lambda *a, **k: orchestration.ExecutionMode.PARALLEL
    )

    def _batch(session, test_config, test_run, tests, **kwargs):
        out.tests = list(tests)
        return {}

    monkeypatch.setattr(orchestration, "execute_tests_as_batch", _batch)
    return out


def _run(monkeypatch, captured, tests):
    monkeypatch.setattr(orchestration, "filter_tests_by_tags", lambda *a, **k: tests)
    orchestration.execute_test_cases(
        session=None,
        test_config=SimpleNamespace(
            id="tc-1", test_set_id="ts-1", organization_id="org-1", attributes={}
        ),
        test_run=SimpleNamespace(id="tr-1"),
    )
    return captured.tests


def test_runs_tests_in_id_order(monkeypatch, captured):
    ids = [uuid.UUID(int=n) for n in (7, 2, 9, 4)]
    shuffled = [SimpleNamespace(id=ids[2]), SimpleNamespace(id=ids[0]), SimpleNamespace(id=ids[1])]

    ran = _run(monkeypatch, captured, shuffled)

    assert [str(t.id) for t in ran] == sorted(str(t.id) for t in shuffled)


def test_order_does_not_depend_on_the_join_order(monkeypatch, captured):
    ids = [uuid.UUID(int=n) for n in (11, 3, 5)]
    forwards = [SimpleNamespace(id=i) for i in ids]
    backwards = [SimpleNamespace(id=i) for i in reversed(ids)]

    first = [str(t.id) for t in _run(monkeypatch, captured, forwards)]
    second = [str(t.id) for t in _run(monkeypatch, captured, backwards)]

    assert first == second
