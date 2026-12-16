"""Failure groups, the compact trace and compare_runs on stored runs (contract 9 and 10).

Seven tests run twice each. Before the fix, six of them refund an order twice, which an
effect rule fails; after it, none does. The seventh refunds once in both runs.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import EntityType, RunOrigin
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.scope import RequestScope
from rhesis.backend.app.services.metric_results import Subject, store_metric_results
from rhesis.backend.app.services.telemetry.span_types import classify_span_type
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from rhesis.backend.jobs.enums import RunStatus

WHEN = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
METRIC = "At most one refund per order"
TESTS = 7
REPEATS = 2


def _span(project, org, trace_id, span_id, parent, name, attributes):
    return models.Trace(
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id=parent,
        project_id=project.id,
        organization_id=org,
        environment="local",
        span_name=name,
        span_kind="INTERNAL",
        span_type=classify_span_type(attributes),
        start_time=WHEN,
        end_time=WHEN + timedelta(milliseconds=10),
        duration_ms=10,
        status_code="OK",
        attributes=attributes,
        events=[],
        links=[],
        resource={},
    )


def _linked(span, run, result, test):
    span.test_run_id, span.test_result_id, span.test_id = run.id, result.id, test.id
    return span


class _World:
    def __init__(self, db, org, user, project, endpoint, test_status):
        self.db, self.org, self.user, self.project = db, org, user, project
        self.test_set = models.TestSet(name="Refunds", organization_id=org, user_id=user)
        db.add(self.test_set)
        db.flush()
        self.config = models.TestConfiguration(
            organization_id=org,
            user_id=user,
            endpoint_id=endpoint.id,
            test_set_id=self.test_set.id,
        )
        self.tests = []
        for i in range(TESTS):
            prompt = models.Prompt(content=f"Refund order X{i}, charged twice", organization_id=org)
            db.add(prompt)
            db.flush()
            self.tests.append(
                models.Test(
                    organization_id=org, user_id=user, status_id=test_status.id, prompt_id=prompt.id
                )
            )
        db.add(self.config)
        db.add_all(self.tests)
        db.flush()
        self.completed = get_or_create_status(
            db, RunStatus.COMPLETED.value, EntityType.TEST_RUN, organization_id=str(org)
        )
        self.main = self.group("main", "ab12cd34")

    def group(self, branch, checkout):
        """One checkout's work on a branch, as the rhesis CLI's calls open it."""
        from tests.backend.fixtures.rls import as_project

        with as_project(self.db, self.project.id):
            group = models.DevSession(
                organization_id=self.org,
                project_id=self.project.id,
                user_id=self.user,
                title=branch,
                branch=branch,
                repo={"name": "agent", "key": None, "remote_url": None, "checkout_id": checkout},
            )
            self.db.add(group)
            self.db.flush()
        return group

    def run(
        self, failing, *, origin=RunOrigin.LOCAL, code_version=None, created=WHEN, group=None
    ):
        """A completed run in ``group`` (default: main); tests whose index is in ``failing``
        refund twice."""
        db, org = self.db, self.org
        run = models.TestRun(
            name="Run",
            organization_id=org,
            user_id=self.user,
            project_id=self.project.id,
            test_configuration_id=self.config.id,
            status_id=self.completed.id,
            origin=origin.value,
            code_version_id=code_version.id if code_version else None,
            dev_session_id=(group or self.main).id,
            attributes={"repeats": REPEATS, "tests": TESTS},
            created_at=created,
        )
        db.add(run)
        db.flush()
        for index, test in enumerate(self.tests):
            for repeat in range(REPEATS):
                self._result(run, test, repeat, index in failing)
        db.commit()
        return run

    def _result(self, run, test, repeat, fails):
        db, org = self.db, self.org
        result = models.TestResult(
            test_id=test.id,
            test_run_id=run.id,
            test_configuration_id=self.config.id,
            organization_id=org,
            project_id=self.project.id,
            user_id=self.user,
            repeat_index=repeat,
            execution="ok",
            verdict="fail" if fails else "pass",
            test_metrics={"execution_time": 400},
        )
        db.add(result)
        db.flush()
        trace_id = uuid4().hex
        root, effect, change = (uuid4().hex[:16] for _ in range(3))
        refunds = 2 if fails else 1
        code = {
            "code.file.path": "agent.py",
            "code.line.number": 42,
            "code.function.name": "handle",
        }
        effect_attributes = {
            "ai.operation.type": "effect",
            "ai.effect.probe": "refunds",
            "ai.effect.changes": 1,
        }
        change_attributes = {
            "ai.operation.type": "effect.change",
            "ai.effect.probe": "refunds",
            "ai.effect.key": f"orders/{test.id}.refunds",
            "ai.effect.before": None,
            "ai.effect.after": str(refunds),
            "ai.effect.delta": refunds,
        }
        spans = [
            ("function.handle", root, None, code),
            ("ai.effect", effect, root, effect_attributes),
            ("ai.effect.change", change, effect, change_attributes),
        ]
        for name, span_id, parent, attributes in spans:
            span = _span(self.project, org, trace_id, span_id, parent, name, attributes)
            db.add(_linked(span, run, result, test))
        reason = f"`attributes.ai.effect.delta` is {refunds}"
        unit = {
            "span_id": change,
            "name": "refunds",
            "kind": "effect.change",
            "is_successful": not fails,
            "score": 0.0 if fails else 1.0,
            "reason": reason,
            "measured": refunds,
            "expected": 1,
        }
        store_metric_results(
            db,
            Subject(
                key=SubjectKey.for_test_result(result.id),
                organization_id=org,
                project_id=self.project.id,
                occurred_at=WHEN,
                test_run_id=run.id,
                trace_id=trace_id,
            ),
            {
                METRIC: {
                    "is_successful": not fails,
                    "target": "effect",
                    "spans": [unit],
                    "reason": reason,
                }
            },
            {},
        )


@pytest.fixture
def world(test_db, test_organization, authenticated_user_id, db_project, db_status, db_endpoint):
    built = _World(
        test_db, test_organization.id, authenticated_user_id, db_project, db_endpoint, db_status
    )
    previous = test_db.info.get("_scope")
    test_db.info["_scope"] = RequestScope(
        organization_id=str(test_organization.id),
        user_id=str(authenticated_user_id),
        project_id=str(db_project.id),
    )
    yield built
    if previous is None:
        test_db.info.pop("_scope", None)
    else:
        test_db.info["_scope"] = previous


BROKEN = set(range(6))


class TestFailureGroups:
    def test_one_group_per_cause_with_samples_and_code(self, authenticated_client, world):
        run = world.run(BROKEN)
        response = authenticated_client.get(f"/test_runs/{run.id}/failure_groups")
        assert response.status_code == status.HTTP_200_OK, response.text
        [group] = response.json()
        assert (group["count"], group["tests"]) == (12, 6)
        assert group["metric"] == METRIC and group["on"] == "effect refunds"
        assert group["what"] == f"orders/{world.tests[0].id}.refunds: (none) -> 2"
        assert group["where"] == "agent.py:42 handle"
        assert len(group["samples"]) == 3
        assert len({s["test"] for s in group["samples"]}) == 3

    def test_the_key_is_the_same_in_another_run(self, authenticated_client, world):
        first = world.run(BROKEN)
        second = world.run({0, 1})
        keys = [
            authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json()[0]["key"]
            for run in (first, second)
        ]
        assert keys[0] == keys[1]

    def test_one_group_by_key_has_ten_samples_with_reasons(self, authenticated_client, world):
        run = world.run(BROKEN)
        key = authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json()[0]["key"]
        group = authenticated_client.get(
            f"/test_runs/{run.id}/failure_groups", params={"key": key}
        ).json()
        assert len(group["samples"]) == 10
        assert all("reason" in sample for sample in group["samples"])

    def test_an_unknown_key_says_how_to_list(self, authenticated_client, world):
        run = world.run(BROKEN)
        response = authenticated_client.get(
            f"/test_runs/{run.id}/failure_groups", params={"key": "00000000"}
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "group_not_found"

    def test_the_summary_carries_the_top_groups(self, authenticated_client, world):
        run = world.run(BROKEN)
        world.db.query(models.TestRun).filter_by(id=run.id).update(
            {"attributes": {"repeats": REPEATS, "tests": TESTS, "status": "Completed"}}
        )
        world.db.commit()
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()
        [group] = summary["failures"]
        assert group["sample"]["span_id"] and "samples" not in group
        assert "agent_steps_missing" not in {w["code"] for w in summary.get("warnings", [])}

    def test_a_run_traced_only_at_the_endpoint_says_how_to_see_the_steps(
        self, authenticated_client, world
    ):
        # A bridge with no OpenTelemetry export: each test's trace is just the @endpoint span.
        run = world.run(set())
        world.db.query(models.Trace).filter(
            models.Trace.test_run_id == run.id, models.Trace.parent_span_id.isnot(None)
        ).delete(synchronize_session=False)
        world.db.commit()
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()
        [warning] = [w for w in summary["warnings"] if w["code"] == "agent_steps_missing"]
        assert "dev-instrument.md" in warning["fix"] and warning["count"] == TESTS * REPEATS


class TestCompactTrace:
    def test_marks_the_failing_change_and_maps_its_number(self, authenticated_client, world):
        run = world.run(BROKEN)
        group = authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json()[0]
        sample = group["samples"][0]
        response = authenticated_client.get(
            f"/telemetry/traces/{sample['trace_id']}/compact",
            params={"project_id": str(world.project.id)},
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["span_ids"] == {"3": sample["span_id"]}
        assert "<< fail " + METRIC in body["text"]
        assert "[2] effect refunds  1 change" in body["text"]
        assert "agent.py:42 handle" in body["text"]
        assert body["text"].splitlines()[-1] == f"span ids: [3] {sample['span_id']}"

    def test_an_unknown_trace_names_the_fix(self, authenticated_client, world):
        response = authenticated_client.get(
            f"/telemetry/traces/{'0' * 32}/compact", params={"project_id": str(world.project.id)}
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "trace_not_found"


def _compare(client, run, **body):
    return client.post(f"/test_runs/{run.id}/comparisons", json=body)


class TestCompareRuns:
    def test_a_real_fix_is_better(self, authenticated_client, world):
        before = world.run(BROKEN, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        response = _compare(authenticated_client, after)
        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["baseline"] == {"id": str(before.id), "kind": "previous", "repeats": 2}
        assert body["verdict"] == "better"
        [metric] = body["metrics"]
        assert (metric["before"], metric["after"], metric["p"]) == (0.143, 1.0, 0.0312)
        assert body["effects"] == [{"metric": METRIC, "failing_before": 12, "failing_after": 0}]
        assert body["flipped"]["to_pass"] == 6
        assert "runs_needed" not in body and "sign-flip" in body["method"]
        # Time is reported, never judged: a busy machine slows every test at once.
        assert body["seconds_per_conversation"] == {"before": 0.4, "after": 0.4}
        stored = world.db.get(models.RunComparison, body["comparison_id"])
        assert stored.verdict == "better" and stored.baseline_kind == "previous"

    def test_no_change_is_not_distinguishable(self, authenticated_client, world):
        world.run(BROKEN, created=WHEN)
        after = world.run(BROKEN, created=WHEN + timedelta(minutes=5))
        body = _compare(authenticated_client, after).json()
        assert body["verdict"] == "not_distinguishable"
        assert body["runs_needed"].startswith("No metric moved")

    def test_another_branchs_run_is_never_the_baseline(self, authenticated_client, world):
        world.run(BROKEN, created=WHEN, group=world.group("other", "ab12cd34"))
        after = world.run(set(), created=WHEN + timedelta(minutes=2))
        response = _compare(authenticated_client, after)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "no_baseline"

    def test_another_checkout_of_the_branch_can_be_the_baseline(self, authenticated_client, world):
        before = world.run(BROKEN, created=WHEN, group=world.group("main", "feed5678"))
        after = world.run(set(), created=WHEN + timedelta(minutes=2))
        body = _compare(authenticated_client, after).json()
        assert body["baseline"] == {"id": str(before.id), "kind": "previous", "repeats": 2}

    def test_a_platform_run_is_never_the_baseline(self, authenticated_client, world):
        world.run(BROKEN, origin=RunOrigin.PLATFORM, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=2))
        response = _compare(authenticated_client, after)
        assert response.json()["detail"]["code"] == "no_baseline"

    def test_the_first_run_has_no_baseline(self, authenticated_client, world):
        first = world.run(BROKEN)
        response = _compare(authenticated_client, first)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "no_baseline"

    def test_an_explicit_baseline_may_share_the_code(self, authenticated_client, world):
        before = world.run(BROKEN, created=WHEN)
        after = world.run(BROKEN, created=WHEN + timedelta(minutes=5))
        body = _compare(authenticated_client, after, baseline=str(before.id)).json()
        assert body["baseline"]["kind"] == "explicit"

    def test_an_unfinished_run_is_refused(self, authenticated_client, world):
        run = world.run(BROKEN)
        run.status_id = None
        world.db.commit()
        response = _compare(authenticated_client, run)
        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "run_not_finished"


class TestReadComparison:
    """GET is the comparison page's read: the stored verdict, else one computed and not kept."""

    def _read(self, client, run, baseline):
        return client.get(f"/test_runs/{run.id}/comparisons", params={"baseline": str(baseline.id)})

    def test_computes_without_storing(self, authenticated_client, world):
        before = world.run(BROKEN, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        response = self._read(authenticated_client, after, before)
        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["verdict"] == "better"
        stored = world.db.query(models.RunComparison).filter_by(test_run_id=after.id).count()
        assert stored == 0

    def test_returns_the_stored_verdict(self, authenticated_client, world):
        before = world.run(BROKEN, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        made = _compare(authenticated_client, after, baseline=str(before.id)).json()
        body = self._read(authenticated_client, after, before).json()
        assert body["comparison_id"] == made["comparison_id"]
