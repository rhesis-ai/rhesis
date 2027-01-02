"""Failure groups, the compact trace and compare_runs on stored runs (contract 9 and 10).

Seven tests run twice each. Before the fix, six of them refund an order twice, which an
effect rule fails; after it, none does. The seventh refunds once in both runs.
"""

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import ANY
from uuid import uuid4

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import EntityType, RunOrigin
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.scope import RequestScope
from rhesis.backend.app.services.dev_run import compare as compare_module
from rhesis.backend.app.services.dev_run.holdout import is_held_out
from rhesis.backend.app.services.metric_results import Subject, store_metric_results
from rhesis.backend.app.services.telemetry.span_types import classify_span_type
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from rhesis.backend.jobs.enums import RunStatus
from tests.backend.fixtures.metric_results import write_metric_rows
from tests.backend.fixtures.test_setup import create_test_organization_and_user

WHEN = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
METRIC = "At most one refund per order"
TESTS = 7
TRIALS = 2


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
            group = models.DevWork(
                organization_id=self.org,
                project_id=self.project.id,
                user_id=self.user,
                branch=branch,
                repo={"name": "agent", "key": None, "remote_url": None, "checkout_id": checkout},
            )
            self.db.add(group)
            self.db.flush()
        return group

    def code_version(self, fingerprint):
        version = models.CodeVersion(
            organization_id=self.org, project_id=self.project.id, fingerprint=fingerprint
        )
        self.db.add(version)
        self.db.flush()
        return version

    def run(self, failing, *, origin=RunOrigin.LOCAL, code_version=None, created=WHEN, group=None):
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
            dev_work_id=(group or self.main).id,
            attributes={"trials": TRIALS, "tests": TESTS},
            created_at=created,
        )
        db.add(run)
        db.flush()
        for index, test in enumerate(self.tests):
            for trial in range(TRIALS):
                self._result(run, test, trial, index in failing)
        db.commit()
        return run

    def _result(self, run, test, trial, fails):
        db, org = self.db, self.org
        result = models.TestResult(
            test_id=test.id,
            test_run_id=run.id,
            test_configuration_id=self.config.id,
            organization_id=org,
            project_id=self.project.id,
            user_id=self.user,
            trial_index=trial,
            execution="ok",
            verdict="fail" if fails else "pass",
            test_metrics={"execution_time": 400},
            test_output={"output": f"Refunded {2 if fails else 1} times."},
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
        return result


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
    def test_a_run_that_is_still_going_has_no_answer_yet(self, authenticated_client, world):
        """It used to answer "no failures" for whatever had not failed so far."""
        run = world.run(set())
        run.attributes = {**run.attributes, "status": "Progress", "total_tests": 24}
        world.db.commit()
        for route in ("failure_groups", "replies"):
            response = authenticated_client.get(f"/test_runs/{run.id}/{route}")
            assert response.status_code == status.HTTP_409_CONFLICT, response.text
            detail = response.json()["detail"]
            assert detail["code"] == "run_not_finished"
            assert f"progress, {TESTS * TRIALS} of 24 done" in detail["message"]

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
        assert {sample["reply"] for sample in group["samples"]} == {"Refunded 2 times."}

        rest = authenticated_client.get(
            f"/test_runs/{run.id}/failure_groups", params={"key": key, "skip": 10}
        ).json()
        assert rest["count"] == 12
        seen = {s["trace_id"] for s in group["samples"] + rest["samples"]}
        assert len(rest["samples"]) == 2 and len(seen) == 12

    def test_an_unknown_key_says_how_to_list(self, authenticated_client, world):
        run = world.run(BROKEN)
        response = authenticated_client.get(
            f"/test_runs/{run.id}/failure_groups", params={"key": "00000000"}
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "group_not_found"

    def test_a_metric_that_errored_is_listed_but_not_counted(self, authenticated_client, world):
        run = world.run(set())
        result = world.db.query(models.TestResult).filter_by(test_run_id=run.id).first()
        errored = {"is_successful": False, "score": 0.0, "reason": "Error: rate limited"}
        metrics = {
            "Tone": {**errored, "error": "rate limited"},
            "Reviewed": {
                "is_successful": True,
                "override": {"original_value": False, "original_error": "rate limited"},
            },
            "Format": {"is_successful": True},
            "Length": {"is_successful": None, "score": 0.4},
        }
        result.test_metrics = {"metrics": metrics}
        write_metric_rows(world.db, result)
        run.attributes = {**run.attributes, "status": "Completed"}
        world.db.commit()

        [group] = authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json()
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()

        assert (group["metric"], group["what"]) == ("Tone", "Error: rate limited")
        # The reviewer's verdict on an error counts.
        assert [row["name"] for row in summary["metrics"]] == ["Format", "Reviewed"]

    def test_the_summary_carries_the_top_groups(self, authenticated_client, world):
        run = world.run(BROKEN)
        world.db.query(models.TestRun).filter_by(id=run.id).update(
            {"attributes": {"trials": TRIALS, "tests": TESTS, "status": "Completed"}}
        )
        world.db.commit()
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()
        [group] = summary["failures"]
        assert group["sample"]["span_id"] and "samples" not in group
        assert "agent_steps_missing" not in {w["code"] for w in summary.get("warnings", [])}

    @pytest.mark.parametrize("origin", [RunOrigin.LOCAL, RunOrigin.CLI])
    def test_a_run_traced_only_at_the_endpoint_says_how_to_see_the_steps(
        self, authenticated_client, world, origin
    ):
        # A bridge with no OpenTelemetry export: each test's trace is just the @endpoint span.
        run = world.run(set(), origin=origin)
        world.db.query(models.Trace).filter(
            models.Trace.test_run_id == run.id, models.Trace.parent_span_id.isnot(None)
        ).delete(synchronize_session=False)
        world.db.commit()
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()
        [warning] = [w for w in summary["warnings"] if w["code"] == "agent_steps_missing"]
        assert "dev-instrument.md" in warning["fix"] and warning["count"] == TESTS * TRIALS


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
        assert body["baseline"] == {"id": str(before.id), "kind": "previous", "trials": 2}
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

    def test_a_branchs_first_run_is_compared_with_the_default_branch(
        self, authenticated_client, world
    ):
        on_main = world.run(BROKEN, created=WHEN)
        branch = world.group("fix/refunds", "ab12cd34")
        first = world.run(set(), created=WHEN + timedelta(minutes=2), group=branch)
        baseline = _compare(authenticated_client, first).json()["baseline"]
        assert (baseline["id"], baseline["branch"]) == (str(on_main.id), "main")
        # From then on its own runs come first, also when main has a newer one.
        world.run(BROKEN, created=WHEN + timedelta(minutes=3))
        second = world.run(set(), created=WHEN + timedelta(minutes=4), group=branch)
        baseline = _compare(authenticated_client, second).json()["baseline"]
        assert baseline["id"] == str(first.id) and "branch" not in baseline

    def test_a_pull_request_is_compared_with_the_default_branch(self, authenticated_client, world):
        """Also on its second push, when the branch has a run of its own."""
        branch = world.group("fix/refunds", "ab12cd34")
        alone = world.run(BROKEN, created=WHEN, group=branch)
        response = _compare(authenticated_client, alone, baseline="default_branch")
        assert response.json()["detail"]["code"] == "no_baseline"
        on_main = world.run(BROKEN, created=WHEN + timedelta(minutes=1), origin=RunOrigin.CLI)
        world.run(set(), created=WHEN + timedelta(minutes=2), group=branch)
        # Someone trying a change on their own main.
        world.run({0}, created=WHEN + timedelta(minutes=2, seconds=30), origin=RunOrigin.LOCAL)
        second = world.run(set(), created=WHEN + timedelta(minutes=3), group=branch)
        baseline = _compare(authenticated_client, second, baseline="default_branch").json()[
            "baseline"
        ]
        assert (baseline["id"], baseline["kind"]) == (str(on_main.id), "previous")
        assert baseline["branch"] == "main"

    def test_the_default_branch_may_be_named(self, authenticated_client, world):
        """A test set made on Rhesis doesn't know it."""
        world.run(BROKEN, created=WHEN + timedelta(minutes=1), origin=RunOrigin.CLI)
        develop = world.run(
            BROKEN, created=WHEN, group=world.group("develop", "ab12cd34"), origin=RunOrigin.CLI
        )
        group = world.group("fix/refunds", "ab12cd34")
        run = world.run(set(), created=WHEN + timedelta(minutes=2), group=group)
        ask = {"baseline": "default_branch", "default_branch": "develop"}
        baseline = _compare(authenticated_client, run, **ask).json()["baseline"]
        assert (baseline["id"], baseline["branch"]) == (str(develop.id), "develop")

    def test_a_branch_without_a_change_is_compared_with_the_same_code(
        self, authenticated_client, world
    ):
        """Not with an older version of the agent, which may have been better."""
        old, new = (world.code_version(name) for name in ("old", "new"))
        world.run(set(), created=WHEN, code_version=old, origin=RunOrigin.CLI)
        newest = world.run(
            BROKEN, created=WHEN + timedelta(minutes=1), code_version=new, origin=RunOrigin.CLI
        )
        group = world.group("fix/refunds", "ab12cd34")
        run = world.run(BROKEN, created=WHEN + timedelta(minutes=2), code_version=new, group=group)
        body = _compare(authenticated_client, run, baseline="default_branch").json()
        assert body["baseline"]["id"] == str(newest.id)
        assert body["verdict"] == "not_distinguishable"

    def test_a_file_says_which_branch_is_the_default(self, authenticated_client, world):
        world.test_set.key = "refunds"
        world.test_set.file_source = {"branch": "develop", "on_default_branch": True}
        develop = world.run(BROKEN, created=WHEN, group=world.group("develop", "ab12cd34"))
        world.run(BROKEN, created=WHEN + timedelta(minutes=1))
        group = world.group("fix/refunds", "ab12cd34")
        run = world.run(set(), created=WHEN + timedelta(minutes=2), group=group)
        baseline = _compare(authenticated_client, run).json()["baseline"]
        assert (baseline["id"], baseline["branch"]) == (str(develop.id), "develop")

    def test_a_new_metric_does_not_make_the_agent_worse(self, authenticated_client, world):
        """The same agent, judged by one more metric that it fails."""
        world.run(set(), created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        _judge_too(world, after, {"Tone": False})
        body = _compare(authenticated_client, after).json()
        assert body["verdict"] == "not_distinguishable"
        assert body["flipped"] == {"to_fail": [], "to_pass": 0}

    def test_a_shared_metric_still_counts_beside_a_new_one(self, authenticated_client, world):
        world.run(set(), created=WHEN)
        after = world.run({0}, created=WHEN + timedelta(minutes=5))
        _judge_too(world, after, {"Tone": False})
        [failing] = _compare(authenticated_client, after).json()["flipped"]["to_fail"]
        assert (failing["before"], failing["after"]) == ("2/2", "0/2")
        assert failing["span_id"]

    def test_one_failed_trial_makes_a_test_newly_failing(self, authenticated_client, world):
        def fail_one_trial(run, *indices):
            for index in indices:
                world.db.query(models.TestResult).filter_by(
                    test_run_id=run.id, test_id=world.tests[index].id, trial_index=1
                ).update({"verdict": "fail"})
            world.db.commit()

        fail_one_trial(world.run({1}, created=WHEN), 2)
        after = world.run({1, 2}, created=WHEN + timedelta(minutes=5))
        fail_one_trial(after, 0)

        flipped = _compare(authenticated_client, after).json()["flipped"]

        # Test 2 already failed in one of its trials, so it did not newly fail.
        assert [(t["before"], t["after"]) for t in flipped["to_fail"]] == [("2/2", "1/2")]

    def test_a_result_that_was_written_again_counts_once(self, authenticated_client, world):
        world.run(set(), created=WHEN)
        after = world.run({0}, created=WHEN + timedelta(minutes=5))
        for result in world.db.query(models.TestResult).filter_by(
            test_run_id=after.id, test_id=world.tests[0].id
        ):
            world._result(after, world.tests[0], result.trial_index, False).created_at = (
                result.created_at + timedelta(minutes=1)
            )
        world.db.commit()

        body = _compare(authenticated_client, after).json()

        assert body["flipped"] == {"to_fail": [], "to_pass": 0}
        assert body["metrics"][0]["after"] == 1.0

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
        assert body["baseline"] == {"id": str(before.id), "kind": "previous", "trials": 2}

    @pytest.mark.parametrize(
        "earlier, later", [(RunOrigin.CLI, RunOrigin.LOCAL), (RunOrigin.LOCAL, RunOrigin.CLI)]
    )
    def test_regular_and_development_runs_compare(
        self, authenticated_client, world, earlier, later
    ):
        before = world.run(BROKEN, origin=earlier, created=WHEN)
        after = world.run(set(), origin=later, created=WHEN + timedelta(minutes=2))
        assert _compare(authenticated_client, after).json()["baseline"]["id"] == str(before.id)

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


def _judge_too(world, run, metrics):
    """Add metrics to every result of ``run``, next to the one it has."""
    for result in world.db.query(models.TestResult).filter_by(test_run_id=run.id):
        own = world.db.query(models.MetricResult).filter_by(test_result_id=result.id)
        for name, passed in metrics.items():
            world.db.add(
                models.MetricResult(
                    organization_id=result.organization_id,
                    project_id=result.project_id,
                    source=own.first().source,
                    level="metric",
                    metric_name=name,
                    test_result_id=result.id,
                    test_run_id=run.id,
                    is_successful=passed,
                    occurred_at=WHEN,
                )
            )
            if not passed:
                result.verdict = "fail"
    world.db.commit()


def _hold_out(world, held_out):
    """Keep the test set in a file whose holdout is exactly the tests with these indices."""
    keys = {True: [], False: []}
    for n in range(200):
        keys[is_held_out(f"t{n}", 0.5)].append(f"t{n}")
    for index, test in enumerate(world.tests):
        test.key = keys[index in held_out].pop()
        test.file_test_set_id, test.content_hash = world.test_set.id, "0" * 64
    world.test_set.key, world.test_set.file_source = "refunds", {"holdout": 0.5}
    world.db.commit()


class TestHoldout:
    """A held-out test counts in one total and appears nowhere else."""

    def _finish(self, world, run):
        run.attributes = {**run.attributes, "status": "Completed"}
        world.db.commit()

    def test_the_summary_gives_only_their_total(self, authenticated_client, world):
        _hold_out(world, {0, 1})
        run = world.run({0, 1, 2})
        self._finish(world, run)
        summary = authenticated_client.get(f"/test_runs/{run.id}/summary").json()
        assert summary["held_out"] == {"tests": 2, "passed": 0, "of": 4}
        assert summary["verdict"] == "4 of 5 tests passed every check (8 of 10 trials)"
        assert summary["effects"][0]["tests_changed"] == 10
        [group] = summary["failures"]
        assert (group["count"], group["tests"]) == (2, 1)

    def test_a_flaky_one_is_not_named(self, authenticated_client, world):
        _hold_out(world, {0})
        run = world.run({0, 2})
        flaky = [world.tests[0].id, world.tests[2].id]
        world.db.query(models.TestResult).filter(
            models.TestResult.test_run_id == run.id,
            models.TestResult.test_id.in_(flaky),
            models.TestResult.trial_index == 1,
        ).update({"verdict": "pass"}, synchronize_session=False)
        self._finish(world, run)
        mixed = authenticated_client.get(f"/test_runs/{run.id}/summary").json()["mixed_tests"]
        assert mixed["count"] == 1
        assert [(t["failed"], t["of"]) for t in mixed["tests"]] == [(1, 2)]

    def test_failures_leave_them_out(self, authenticated_client, world):
        _hold_out(world, {0, 1})
        run = world.run({0, 1, 2})
        path = f"/test_runs/{run.id}/failure_groups"
        [group] = authenticated_client.get(path).json()
        one = authenticated_client.get(path, params={"key": group["key"]}).json()
        assert {sample["test"] for sample in one["samples"]} == {"Refund order X2, charged twice"}

        only_held_out = world.run({0, 1})
        assert (
            authenticated_client.get(f"/test_runs/{only_held_out.id}/failure_groups").json() == []
        )

    def test_replies_leave_them_out(self, authenticated_client, world):
        _hold_out(world, {0, 1})
        run = world.run({0, 2})
        path = f"/test_runs/{run.id}/replies"

        replies = authenticated_client.get(path).json()

        assert len(replies) == (TESTS - 2) * TRIALS
        assert not {"Refund order X0, charged twice", "Refund order X1, charged twice"} & {
            r["test"] for r in replies
        }
        failed = [r for r in replies if r["verdict"] == "fail"]
        assert {(r["test"], r["reply"]) for r in failed} == {
            ("Refund order X2, charged twice", "Refunded 2 times.")
        }
        assert all(r["trace_id"] for r in replies)
        rest = authenticated_client.get(path, params={"skip": 1, "limit": 2}).json()
        assert rest == replies[1:3]

    @pytest.mark.parametrize("deleted", ["test", "test set"])
    def test_deleting_it_shows_nothing(self, authenticated_client, world, deleted):
        _hold_out(world, {0})
        run = world.run({0})
        (world.tests[0] if deleted == "test" else world.test_set).deleted_at = WHEN
        world.db.commit()
        world.db.expire_all()
        assert authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json() == []

    def test_a_comparison_gives_them_a_verdict_of_their_own(self, authenticated_client, world):
        """The change broke all six held-out tests and fixed the one the agent could see."""
        _hold_out(world, BROKEN)
        world.run({6}, created=WHEN)
        after = world.run(BROKEN, created=WHEN + timedelta(minutes=5))
        body = _compare(authenticated_client, after).json()
        assert body["verdict"] == "too_few_tests" and body["tests_matched"] == 1
        held_out = body["held_out"]
        assert (held_out["tests"], held_out["before"], held_out["after"]) == (6, 1.0, 0.0)
        assert held_out["verdict"] == "worse"
        for index in BROKEN:
            assert f"X{index}" not in str(body)
        assert body["flipped"] == {"to_fail": [], "to_pass": 1, "to_pass_tests": ANY}
        assert body["effects"] == [{"metric": METRIC, "failing_before": 2, "failing_after": 0}]

    def test_a_new_metric_leaves_their_verdict_alone(self, authenticated_client, world):
        _hold_out(world, BROKEN)
        world.run(set(), created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        _judge_too(world, after, {"Tone": False})
        held_out = _compare(authenticated_client, after).json()["held_out"]
        assert (held_out["before"], held_out["after"]) == (1.0, 1.0)

    def test_a_run_of_versions_keeps_its_own_holdout(self, authenticated_client, world):
        """A branch may set one before the default branch does, or run without it."""
        _hold_out(world, {0})
        versions = {"tests": [str(test.id) for test in world.tests], "metrics": []}
        world.config.attributes = {"versions": versions}
        run = world.run({0})
        path = f"/test_runs/{run.id}/failure_groups"
        assert len(authenticated_client.get(path).json()) == 1
        world.test_set.file_source = {}
        world.config.attributes = {"versions": {**versions, "holdout": 0.5}}
        world.db.commit()
        assert authenticated_client.get(path).json() == []

    def test_without_a_holdout_nothing_is_said(self, authenticated_client, world):
        world.run(BROKEN, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        assert "held_out" not in _compare(authenticated_client, after).json()


class _Explainer:
    """Names one difference that is true of every failing reply."""

    calls = 0

    def generate(self, prompt, schema=None):
        type(self).calls += 1
        fields = schema.model_fields
        if "differences" in fields:
            return {"differences": ["Refunds twice"]}
        if "sentence" in fields:
            return {"sentence": "The agent refunds twice."}
        texts = re.split(r"<conversation-\w+ number=", prompt)[1:]
        return {
            "conversations": [
                {"conversation": n, "true_statements": [1] if "output: 2" in text else []}
                for n, text in enumerate(texts, 1)
            ]
        }


class TestExplanation:
    """What goes together with the tests that now fail."""

    SHOWN = {
        "what": "Refunds twice",
        "failing": "12 of 12",
        "passing": "0 of 12",
        "example": ANY,
    }

    @pytest.fixture
    def model(self, monkeypatch):
        monkeypatch.setattr(_Explainer, "calls", 0)
        monkeypatch.setattr(compare_module, "resolve_model", lambda *a, **k: _Explainer())
        return _Explainer

    def _runs(self, world):
        before = world.run(set(), created=WHEN)
        return before, world.run(BROKEN, created=WHEN + timedelta(minutes=5))

    def test_a_model_explains_and_it_is_kept(self, authenticated_client, world, model):
        before, after = self._runs(world)
        made = _compare(authenticated_client, after).json()
        assert made["verdict"] == "worse"
        assert made["explanation"] == {
            "differences": [],
            "model": {"summary": "The agent refunds twice.", "differences": [self.SHOWN]},
        }
        [line] = made["explanation"]["model"]["differences"]
        shown = world.db.get(models.TestResult, line["example"])
        assert (shown.test_run_id, shown.verdict) == (after.id, "fail")
        calls = model.calls
        again = _compare(authenticated_client, after).json()
        read = authenticated_client.get(
            f"/test_runs/{after.id}/comparisons", params={"baseline": str(before.id)}
        ).json()
        assert made["explanation"] == again["explanation"] == read["explanation"]
        assert model.calls == calls

    def test_reading_asks_no_model(self, authenticated_client, world, model):
        before, after = self._runs(world)
        read = authenticated_client.get(
            f"/test_runs/{after.id}/comparisons", params={"baseline": str(before.id)}
        ).json()
        assert read["explanation"] == {"differences": []}
        assert model.calls == 0

    def test_without_a_model_the_comparison_stands(self, authenticated_client, world, monkeypatch):
        def refuse(*args, **kwargs):
            raise RuntimeError("secret detail")

        monkeypatch.setattr(compare_module, "resolve_model", refuse)
        _, after = self._runs(world)
        made = _compare(authenticated_client, after).json()
        assert made["verdict"] == "worse"
        assert made["explanation"]["note"].startswith("No model could look")
        assert "secret detail" not in str(made)

    def test_changed_results_are_explained_anew(self, authenticated_client, world, model):
        _, after = self._runs(world)
        first = _compare(authenticated_client, after).json()
        calls = model.calls
        failed = world.db.query(models.TestResult).filter_by(test_run_id=after.id, verdict="fail")
        failed.filter_by(test_id=failed.first().test_id).update({"verdict": "pass"})
        world.db.commit()
        again = _compare(authenticated_client, after).json()
        [before_line], [line] = (
            made["explanation"]["model"]["differences"] for made in (first, again)
        )
        assert (before_line["failing"], line["failing"]) == ("12 of 12", "10 of 10")
        assert model.calls > calls
        assert "explanation_basis" not in again

    def test_an_older_comparison_gets_what_was_counted(self, authenticated_client, world, model):
        before, after = self._runs(world)
        _compare(authenticated_client, after)
        stored = world.db.query(models.RunComparison).filter_by(test_run_id=after.id).one()
        stored.result = {k: v for k, v in stored.result.items() if not k.startswith("explanation")}
        world.db.commit()
        calls = model.calls
        read = authenticated_client.get(
            f"/test_runs/{after.id}/comparisons", params={"baseline": str(before.id)}
        ).json()
        assert read["explanation"] == {"differences": []}
        assert read["comparison_id"] == str(stored.id)
        assert model.calls == calls

    @pytest.mark.parametrize("failing", [{0}, {0, 1}], ids=["one test", "too few trials"])
    def test_too_few_failing_tests_explain_nothing(
        self, authenticated_client, world, model, failing
    ):
        world.run(set(), created=WHEN)
        after = world.run(failing, created=WHEN + timedelta(minutes=5))
        assert "explanation" not in _compare(authenticated_client, after).json()
        assert model.calls == 0

    def test_held_out_tests_are_not_counted_with_the_others(
        self, authenticated_client, world, model
    ):
        _hold_out(world, {0, 1})
        _, after = self._runs(world)
        made = _compare(authenticated_client, after).json()
        [line] = made["explanation"]["model"]["differences"]
        assert (line["failing"], line["passing"]) == ("8 of 8", "0 of 8")
        shown = world.db.get(models.TestResult, line["example"])
        assert shown.test_id not in {test.id for test in world.tests[:2]}

    def test_held_out_tests_never_reach_the_model(self, authenticated_client, world, model):
        _hold_out(world, BROKEN)
        _, after = self._runs(world)
        assert "explanation" not in _compare(authenticated_client, after).json()
        assert model.calls == 0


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


class TestOtherOrganizations:
    """Another organization's caller gets 404 from every evidence route, never the run. The
    outsider is made before the world binds its scope."""

    @pytest.fixture
    def outsider(self, test_db, test_org_id):
        from tests.backend.fixtures.rls import scope_to_org, scope_to_project

        suffix = uuid4().hex[:8]
        org, _, token = create_test_organization_and_user(
            test_db, f"Outsider {suffix}", f"out_{suffix}@rhesis-test.com", "Out"
        )
        headers = {"Authorization": f"Bearer {token.token}"}
        org_id = str(org.id)
        # Making the org scopes the session to it; the world is built in the test's org.
        scope_to_org(test_db, test_org_id)
        scope_to_project(test_db, None)
        return headers, org_id

    @staticmethod
    def _scope_to(db, org_id):
        """Give the shared session the scope the outsider's own request would have."""
        from tests.backend.fixtures.rls import scope_to_org, scope_to_project

        db.info.pop("_scope", None)
        scope_to_org(db, org_id)
        scope_to_project(db, None)

    def test_run_routes_404(self, client, outsider, world):
        before = world.run(BROKEN, created=WHEN)
        after = world.run(set(), created=WHEN + timedelta(minutes=5))
        headers, org_id = outsider
        self._scope_to(world.db, org_id)
        calls = [
            client.get(f"/test_runs/{after.id}/summary", headers=headers),
            client.get(f"/test_runs/{after.id}/failure_groups", headers=headers),
            client.get(f"/test_runs/{after.id}/replies", headers=headers),
            client.get(
                f"/test_runs/{after.id}/comparisons",
                params={"baseline": str(before.id)},
                headers=headers,
            ),
            client.post(f"/test_runs/{after.id}/comparisons", json={}, headers=headers),
        ]
        assert [c.status_code for c in calls] == [status.HTTP_404_NOT_FOUND] * 5, calls[0].text

    def test_the_compact_trace_is_refused_like_a_missing_project(
        self, client, outsider, authenticated_client, world
    ):
        # project_id is access-checked first, as on the other trace routes: a project in
        # another organization gets the same 403 as one that does not exist.
        run = world.run(BROKEN)
        group = authenticated_client.get(f"/test_runs/{run.id}/failure_groups").json()[0]
        headers, org_id = outsider
        self._scope_to(world.db, org_id)
        path = f"/telemetry/traces/{group['samples'][0]['trace_id']}/compact"

        theirs = client.get(path, params={"project_id": str(world.project.id)}, headers=headers)
        missing = client.get(path, params={"project_id": str(uuid4())}, headers=headers)

        assert theirs.status_code == missing.status_code == status.HTTP_403_FORBIDDEN
        assert "span" not in theirs.text


class TestCapabilities:
    """Reading evidence needs test_run:read; storing a comparison needs test_run:update, so a
    read-only token compares through GET, which stores nothing."""

    @staticmethod
    def _capability(path, method):
        from rhesis.backend.app.auth.capabilities import _CAPABILITY_KEY
        from rhesis.backend.app.main import app

        [route] = [r for r in app.routes if r.path == path and method in r.methods]
        return route.openapi_extra[_CAPABILITY_KEY]

    @pytest.mark.parametrize(
        ("path", "method", "capability"),
        [
            ("/test_runs/{test_run_id}/summary", "GET", "test_run:read"),
            ("/test_runs/{test_run_id}/failure_groups", "GET", "test_run:read"),
            ("/test_runs/{test_run_id}/replies", "GET", "test_run:read"),
            ("/test_runs/{test_run_id}/comparisons", "GET", "test_run:read"),
            ("/test_runs/{test_run_id}/comparisons", "POST", "test_run:update"),
            ("/dev_work/discard/preview", "POST", "dev_work:update"),
        ],
    )
    def test_each_route_names_its_capability(self, path, method, capability):
        assert self._capability(path, method) == capability

    def test_a_read_token_cannot_store_a_comparison(self):
        from rhesis.backend.app.auth.oauth_scope import capabilities_for_oauth_scope

        read = capabilities_for_oauth_scope("read")
        assert "test_run:read" in read and "test_run:update" not in read
