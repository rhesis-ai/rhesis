"""Starting a batch of test runs on the server: one per set and experiment, one batch id."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from rhesis.backend.app.models.metric import Metric
from rhesis.backend.app.models.tag import Tag, TaggedItem
from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.schemas.test_run_batch import TestRunBatchCreate
from rhesis.backend.app.services.test_run_batch import get_batch, rerun_batch, start_batch

BATCH = "rhesis.backend.app.services.test_run_batch"


@pytest.fixture
def org_sets(test_db, test_organization, db_user, db_status):
    """Sets "alpha" and "beta" tagged "nightly", "gamma" untagged; alpha's 2 tests are "smoke"."""
    org_id, user_id = test_organization.id, db_user.id

    def tag(name):
        found = test_db.query(Tag).filter(Tag.name == name, Tag.organization_id == org_id).first()
        if found:
            return found
        created = Tag(name=name, organization_id=org_id, user_id=user_id)
        test_db.add(created)
        test_db.flush()
        return created

    def link(tag_name, entity_id, entity_type):
        test_db.add(
            TaggedItem(
                tag_id=tag(tag_name).id,
                entity_id=entity_id,
                entity_type=entity_type,
                organization_id=org_id,
                user_id=user_id,
            )
        )

    sets = {}
    for name, test_count, set_tags, test_tags in (
        ("alpha", 2, ["nightly"], ["smoke"]),
        ("beta", 3, ["nightly"], []),
        ("gamma", 1, [], []),
    ):
        test_set = TestSet(
            name=name, user_id=user_id, organization_id=org_id, status_id=db_status.id
        )
        test_db.add(test_set)
        test_db.flush()
        for tag_name in set_tags:
            link(tag_name, test_set.id, "TestSet")
        for _ in range(test_count):
            test = Test(user_id=user_id, organization_id=org_id, status_id=db_status.id)
            test_db.add(test)
            test_db.flush()
            test_db.execute(
                test_test_set_association.insert().values(
                    test_id=test.id,
                    test_set_id=test_set.id,
                    organization_id=org_id,
                    user_id=user_id,
                )
            )
            for tag_name in test_tags:
                link(tag_name, test.id, "Test")
        sets[name] = test_set
    test_db.commit()
    return sets


@pytest.fixture
def user(org_sets):
    test_set = org_sets["alpha"]
    member = MagicMock()
    member.id = test_set.user_id
    member.organization_id = test_set.organization_id
    return member


def _prepared(db, config, user, **_):
    run = MagicMock()
    run.id = uuid.uuid4()
    run.name = f"run-{config.id.hex[:6]}"
    return run, str(uuid.uuid4())


@pytest.fixture
def submit():
    """Runs are prepared and queued without models, experiments or a broker."""
    with (
        patch(f"{BATCH}.prepare_run", side_effect=_prepared) as prepare,
        patch(f"{BATCH}.dispatch_run") as dispatch,
    ):
        yield MagicMock(
            prepare=prepare, dispatch=dispatch, assert_not_called=dispatch.assert_not_called
        )


def _configs(test_db, result):
    return [
        test_db.get(TestConfiguration, uuid.UUID(str(m["test_configuration_id"])))
        for m in result["members"]
    ]


def test_a_tag_runs_every_set_carrying_it(test_db, org_sets, user, submit, db_endpoint):
    result = start_batch(
        test_db,
        user,
        TestRunBatchCreate(test_set_tag="nightly", endpoint_id=db_endpoint.id),
    )

    assert [m["test_set_name"] for m in result["members"]] == ["alpha", "beta"]
    attributes = [c.attributes for c in _configs(test_db, result)]
    assert {a["batch_id"] for a in attributes} == {result["batch_id"]}
    assert [a["batch_index"] for a in attributes] == [0, 1]
    assert all(a["batch_size"] == 2 and a["batch_set_tag"] == "nightly" for a in attributes)
    # One name for the whole batch, given when it starts.
    assert result["name"]
    assert {a["batch_name"] for a in attributes} == {result["name"]}


def test_each_set_runs_once_per_experiment(test_db, org_sets, user, submit, db_endpoint):
    experiments = [{"experiment_id": str(uuid.uuid4()), "version": v} for v in ("v1", "v2")]
    result = start_batch(
        test_db,
        user,
        TestRunBatchCreate(
            test_set_ids=[org_sets["alpha"].id, org_sets["gamma"].id],
            endpoint_id=db_endpoint.id,
            experiments=experiments,
        ),
    )

    assert [(m["test_set_name"], m["version"]) for m in result["members"]] == [
        ("alpha", "v1"),
        ("alpha", "v2"),
        ("gamma", "v1"),
        ("gamma", "v2"),
    ]
    configs = _configs(test_db, result)
    assert [c.attributes["parameters_ref"]["version"] for c in configs] == ["v1", "v2"] * 2
    assert all(len(c.attributes["batch_experiments"]) == 2 for c in configs)


def test_a_member_refused_while_preparing_starts_nothing(
    test_db, org_sets, user, submit, db_endpoint
):
    calls = []

    def refuse_second(db, config, member, **_):
        calls.append(config.id)
        if len(calls) == 2:
            raise ValueError("Experiment version not found")
        return _prepared(db, config, member)

    submit.prepare.side_effect = refuse_second
    with pytest.raises(ValueError, match="version not found"):
        start_batch(
            test_db, user, TestRunBatchCreate(test_set_tag="nightly", endpoint_id=db_endpoint.id)
        )

    submit.dispatch.assert_not_called()
    left = test_db.query(TestConfiguration).filter(TestConfiguration.id.in_(calls)).count()
    assert left == 0


def test_a_refused_dispatch_fails_the_runs_not_queued_yet(
    test_db, org_sets, user, submit, db_endpoint
):
    submit.dispatch.side_effect = RuntimeError("broker down")
    with (
        patch("rhesis.backend.jobs.execution.run.update_test_run_status") as mark,
        pytest.raises(RuntimeError),
    ):
        start_batch(
            test_db, user, TestRunBatchCreate(test_set_tag="nightly", endpoint_id=db_endpoint.id)
        )

    # The first run failed inside dispatch_run; only the second is left to mark.
    assert mark.call_count == 1
    assert mark.call_args.args[2] == "Failed"


def test_the_batch_needs_a_job_slot_per_run(test_db, org_sets, user, submit, db_endpoint):
    from rhesis.backend.app.services.job_capacity import JobCapacityExceededError

    with (
        patch(
            "rhesis.backend.app.services.job_capacity.get_job_limit_settings",
            return_value=MagicMock(max_active_jobs_per_org=1),
        ),
        pytest.raises(JobCapacityExceededError, match="would start 2 jobs"),
    ):
        start_batch(
            test_db, user, TestRunBatchCreate(test_set_tag="nightly", endpoint_id=db_endpoint.id)
        )
    submit.prepare.assert_not_called()


def test_a_tag_matching_one_set_is_still_a_batch(test_db, org_sets, user, submit, db_endpoint):
    gamma = org_sets["gamma"]
    tag = Tag(name="weekly", organization_id=gamma.organization_id, user_id=gamma.user_id)
    test_db.add(tag)
    test_db.flush()
    test_db.add(
        TaggedItem(
            tag_id=tag.id,
            entity_id=gamma.id,
            entity_type="TestSet",
            organization_id=gamma.organization_id,
            user_id=gamma.user_id,
        )
    )
    test_db.commit()

    result = start_batch(
        test_db, user, TestRunBatchCreate(test_set_tag="weekly", endpoint_id=db_endpoint.id)
    )

    assert result["batch_id"]
    assert _configs(test_db, result)[0].attributes["batch_set_tag"] == "weekly"


def test_one_set_is_not_a_batch(test_db, org_sets, user, submit, db_endpoint):
    result = start_batch(
        test_db,
        user,
        TestRunBatchCreate(test_set_ids=[org_sets["alpha"].id], endpoint_id=db_endpoint.id),
    )

    assert result["batch_id"] is None
    assert "batch_id" not in _configs(test_db, result)[0].attributes


def test_a_set_without_the_tagged_tests_is_left_out_and_reported(
    test_db, org_sets, user, submit, db_endpoint
):
    """A tag collects sets that change on their own, so one going empty leaves the rest
    running. What was left out is reported rather than inferred from a count."""
    request = TestRunBatchCreate(
        test_set_tag="nightly",
        endpoint_id=db_endpoint.id,
        run_settings={"tests_tagged": ["smoke"]},
    )

    result = start_batch(test_db, user, request)

    assert [m["test_set_name"] for m in result["members"]] == ["alpha"]
    assert result["skipped"] == [
        {"test_set": "beta", "reason": "No tests in beta carry the tags: smoke."}
    ]
    # Every run of the batch carries it, so the batch's page can say so later.
    assert _configs(test_db, result)[0].attributes["batch_skipped"] == result["skipped"]


def test_a_batch_with_nothing_left_to_run_is_refused(test_db, org_sets, user, submit, db_endpoint):
    request = TestRunBatchCreate(
        test_set_tag="nightly",
        endpoint_id=db_endpoint.id,
        run_settings={"tests_tagged": ["nobody-has-this"]},
    )
    with pytest.raises(ValueError, match="No test set in this batch has anything to run"):
        start_batch(test_db, user, request)
    submit.assert_not_called()


def test_an_unused_tag_is_refused(test_db, org_sets, user, submit, db_endpoint):
    with pytest.raises(ValueError, match="No test sets carry the tag: weekly"):
        start_batch(
            test_db, user, TestRunBatchCreate(test_set_tag="weekly", endpoint_id=db_endpoint.id)
        )


def test_the_quota_is_checked_once_for_every_test(test_db, org_sets, user, submit, db_endpoint):
    experiments = [{"experiment_id": str(uuid.uuid4()), "version": v} for v in ("v1", "v2")]
    with patch(
        "rhesis.backend.app.services.test_run_batch.enforce_test_execution_quota"
    ) as enforce:
        start_batch(
            test_db,
            user,
            TestRunBatchCreate(
                test_set_tag="nightly", endpoint_id=db_endpoint.id, experiments=experiments
            ),
        )
    # (alpha 2 + beta 3) tests, twice.
    assert enforce.call_args.args[-1] == 10


def test_the_quota_counts_every_trial(test_db, org_sets, user, submit, db_endpoint):
    with patch(
        "rhesis.backend.app.services.test_run_batch.enforce_test_execution_quota"
    ) as enforce:
        result = start_batch(
            test_db,
            user,
            TestRunBatchCreate(
                test_set_tag="nightly",
                endpoint_id=db_endpoint.id,
                run_settings={"execution_options": {"trials": 3}},
            ),
        )
    # (alpha 2 + beta 3) tests, three times.
    assert enforce.call_args.args[-1] == 15
    assert {c.attributes["trials"] for c in _configs(test_db, result)} == {3}


def test_chosen_metrics_keep_their_run_target(test_db, org_sets, user, submit, db_endpoint):
    metric = Metric(
        name="Relevance",
        class_name="Judge",
        evaluation_prompt="p",
        score_type="numeric",
        organization_id=user.organization_id,
        user_id=user.id,
    )
    test_db.add(metric)
    test_db.commit()

    result = start_batch(
        test_db,
        user,
        TestRunBatchCreate(
            test_set_ids=[org_sets["gamma"].id],
            endpoint_id=db_endpoint.id,
            run_settings={
                "metrics": [{"id": str(metric.id), "name": "Relevance", "target": "retrieval"}]
            },
        ),
    )

    [config] = _configs(test_db, result)
    assert config.attributes["metrics"] == [
        {"id": str(metric.id), "name": "Relevance", "target": {"on": "retrieval"}}
    ]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"test_set_ids": [str(uuid.uuid4())], "test_set_tag": "nightly"},
        {"test_set_tag": "nightly", "run_settings": {"reference_test_run_id": str(uuid.uuid4())}},
        {"test_set_tag": "nightly", "run_settings": {"experiment_id": str(uuid.uuid4())}},
    ],
)
def test_request_needs_one_target_and_no_reuse(body):
    with pytest.raises(ValidationError):
        TestRunBatchCreate(endpoint_id=uuid.uuid4(), **body)


def test_route_starts_the_batch(authenticated_client, org_sets, db_endpoint):
    with patch(
        "rhesis.backend.app.services.test_run_batch.start_batch",
        return_value={"batch_id": None, "test_set_tag": "nightly", "members": []},
    ) as start:
        response = authenticated_client.post(
            "/test_runs/batches",
            json={"test_set_tag": "nightly", "endpoint_id": str(db_endpoint.id)},
        )
    assert response.status_code == 200, response.text
    assert start.call_args.args[2].test_set_tag == "nightly"


def test_route_starts_a_batch_with_custom_metrics(
    authenticated_client, test_db, org_sets, submit, db_endpoint
):
    metric = {"id": str(uuid.uuid4()), "name": "Answer relevance"}
    response = authenticated_client.post(
        "/test_runs/batches",
        json={
            "test_set_tag": "nightly",
            "endpoint_id": str(db_endpoint.id),
            "run_settings": {"metrics": [metric]},
        },
    )

    assert response.status_code == 200, response.text
    assert [c.attributes["metrics"] for c in _configs(test_db, response.json())] == [
        [metric],
        [metric],
    ]


def _batch_of(
    test_db,
    org_sets,
    db_user,
    db_status,
    db_endpoint,
    *names,
    batch_id=None,
    minutes_ago=0,
    batch_name=None,
    set_tag=None,
    total_tests=0,
    config_attributes=None,
    trials=None,
):
    """Real test run rows for one batch over the named sets.

    The ``submit`` fixture prepares runs as mocks, so a test that reads batches
    back has to write the rows itself.
    """
    from rhesis.backend.app import models as m

    batch_id = batch_id or str(uuid.uuid4())
    extra = {"batch_name": batch_name} if batch_name else {}
    if set_tag:
        extra["batch_set_tag"] = set_tag
    if trials:
        extra |= {"trials": trials, "tests": total_tests // trials}
    for index, name in enumerate(names):
        config = m.TestConfiguration(
            organization_id=db_user.organization_id,
            user_id=db_user.id,
            endpoint_id=db_endpoint.id,
            test_set_id=org_sets[name].id,
            attributes=dict(config_attributes or {}),
        )
        test_db.add(config)
        test_db.flush()
        run = m.TestRun(
            name=f"{batch_id[:6]}-{name}",
            user_id=db_user.id,
            organization_id=db_user.organization_id,
            status_id=db_status.id,
            test_configuration_id=config.id,
            attributes={
                "batch_id": batch_id,
                "batch_size": len(names),
                "batch_index": index,
                "total_tests": total_tests,
                **extra,
            },
        )
        # Batches are ordered by when their first run was created, and "the one
        # before" is strictly earlier, so they need distinct times.
        if minutes_ago:
            run.created_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        test_db.add(run)
    test_db.flush()
    return batch_id


def test_a_batch_runs_again_with_the_settings_it_ran_with(
    test_db, org_sets, db_user, db_status, db_endpoint, submit
):
    metric = {"id": str(uuid.uuid4()), "name": "Relevance"}
    batch_id = _batch_of(
        test_db,
        org_sets,
        db_user,
        db_status,
        db_endpoint,
        "alpha",
        "beta",
        config_attributes={
            "execution_mode": "Sequential",
            "trials": 3,
            "metrics": [metric],
            # Where the old batch came from, which the new one is no part of.
            "batch_id": "old",
            "schedule_id": str(uuid.uuid4()),
        },
    )

    result = rerun_batch(test_db, db_user, batch_id)

    assert result["batch_id"] != batch_id
    assert sorted(m["test_set_name"] for m in result["members"]) == ["alpha", "beta"]
    for config in _configs(test_db, result):
        assert config.attributes["execution_mode"] == "Sequential"
        assert config.attributes["trials"] == 3
        assert config.attributes["metrics"] == [metric]
        assert config.attributes["batch_id"] == result["batch_id"]
        assert "schedule_id" not in config.attributes


def test_a_batch_runs_again_over_the_tests_it_filtered_to(
    test_db, org_sets, db_user, db_status, db_endpoint, submit
):
    """Only alpha has a test tagged smoke, so beta is left out again, not run whole."""
    batch_id = _batch_of(
        test_db,
        org_sets,
        db_user,
        db_status,
        db_endpoint,
        "alpha",
        "beta",
        config_attributes={"tests_tagged": ["smoke"], "tests_tagged_match": "all"},
    )

    result = rerun_batch(test_db, db_user, batch_id)

    assert [m["test_set_name"] for m in result["members"]] == ["alpha"]
    assert [skipped["test_set"] for skipped in result["skipped"]] == ["beta"]
    [config] = _configs(test_db, result)
    assert config.attributes["tests_tagged"] == ["smoke"]
    assert config.attributes["tests_tagged_match"] == "all"


def test_a_batch_of_a_tag_runs_that_tag_again(
    test_db, org_sets, db_user, db_status, db_endpoint, submit
):
    """The tag is the instruction, so a re-run picks up a set tagged since."""
    batch_id = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", set_tag="nightly"
    )

    result = rerun_batch(test_db, db_user, batch_id)

    assert result["test_set_tag"] == "nightly"
    assert sorted(m["test_set_name"] for m in result["members"]) == ["alpha", "beta"]


def test_rerunning_a_batch_that_is_not_there_says_so(test_db, db_user):
    with pytest.raises(LookupError):
        rerun_batch(test_db, db_user, str(uuid.uuid4()))


def test_route_reruns_a_batch(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint, submit
):
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    test_db.commit()

    missing = authenticated_client.post(f"/test_runs/batches/{uuid.uuid4()}/rerun")
    assert missing.status_code == 404, missing.text

    response = authenticated_client.post(f"/test_runs/batches/{batch_id}/rerun")
    assert response.status_code == 200, response.text
    assert response.json()["batch_id"] != batch_id


def test_batches_are_found_by_the_sets_they_ran(test_db, org_sets, db_user, db_status, db_endpoint):
    """A hand-picked batch has no tag and no schedule, so the sets it ran name its series."""
    from rhesis.backend.app.crud.test_run import list_batch_ids

    alpha, beta = org_sets["alpha"], org_sets["beta"]
    for _ in range(2):
        _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha")

    assert len(list_batch_ids(test_db, test_set_ids=[alpha.id])) == 3
    # Every one of them, not any: a batch over alpha alone is not comparable with
    # one over alpha and beta, because beta would have nothing to sit beside.
    assert len(list_batch_ids(test_db, test_set_ids=[alpha.id, beta.id])) == 2


def test_a_hand_picked_batch_points_at_the_one_before_it(
    test_db, org_sets, db_user, db_status, db_endpoint
):
    first = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", minutes_ago=30
    )
    second = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")

    read = get_batch(test_db, second, str(db_user.organization_id))
    assert read is not None
    assert read["previous_batch_id"] == first


def test_routes_read_batches(authenticated_client):
    missing = authenticated_client.get(f"/test_runs/batches/{uuid.uuid4()}")
    assert missing.status_code == 404, missing.text
    listed = authenticated_client.get("/test_runs/batches", params={"test_set_tag": "nightly"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


# --- one row per batch in the runs list ---------------------------------------------------------


def _single_run(test_db, org_sets, db_user, db_status, db_endpoint, name, total_tests=1):
    from rhesis.backend.app import models as m

    config = m.TestConfiguration(
        organization_id=db_user.organization_id,
        user_id=db_user.id,
        endpoint_id=db_endpoint.id,
        test_set_id=org_sets["gamma"].id,
    )
    test_db.add(config)
    test_db.flush()
    test_db.add(
        m.TestRun(
            name=name,
            user_id=db_user.id,
            organization_id=db_user.organization_id,
            status_id=db_status.id,
            test_configuration_id=config.id,
            attributes={"total_tests": total_tests},
        )
    )
    test_db.flush()


def _grouped(client, **params):
    response = client.get("/test_runs/", params={"group_batches": "true", **params})
    assert response.status_code == 200, response.text
    return response.json(), int(response.headers["X-Total-Count"])


def test_a_batch_is_one_row_in_the_runs_list(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "lone-run")
    test_db.commit()

    rows, total = _grouped(authenticated_client)

    assert total == len(rows) == 2
    batch_row = next(row for row in rows if row.get("batch"))
    assert batch_row["batch"]["batch_id"] == batch_id
    assert batch_row["batch"]["run_count"] == 2
    assert [s["name"] for s in batch_row["batch"]["test_sets"]] == ["alpha", "beta"]
    # The first run stands in for the batch.
    assert batch_row["name"] == f"{batch_id[:6]}-alpha"
    assert set(batch_row["stats"]) >= {"total", "passed", "failed", "errors"}
    # Update stays, for renaming the batch; delete would remove only the first run.
    assert not any(a.endswith(":delete") for a in batch_row["permitted_actions"])
    single = next(row for row in rows if not row.get("batch"))
    assert single["name"] == "lone-run"

    ungrouped = authenticated_client.get("/test_runs/")
    assert int(ungrouped.headers["X-Total-Count"]) == 3


def test_searching_any_run_of_a_batch_finds_the_batch(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "lone-run")
    test_db.commit()

    # The second run's name, not the one standing in for the batch.
    rows, total = _grouped(
        authenticated_client, **{"$filter": f"contains(name,'{batch_id[:6]}-beta')"}
    )

    assert total == 1
    assert rows[0]["batch"]["batch_id"] == batch_id
    assert rows[0]["name"] == f"{batch_id[:6]}-alpha"


def test_a_page_of_batches_counts_batches_not_runs(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    for minutes in (30, 20, 10):
        _batch_of(
            test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", minutes_ago=minutes
        )
    test_db.commit()

    rows, total = _grouped(authenticated_client, limit=2)

    assert total == 3
    assert len(rows) == 2
    assert all(row["batch"]["run_count"] == 2 for row in rows)


def test_a_batch_is_found_by_its_name_or_set_tag(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    named = _batch_of(
        test_db,
        org_sets,
        db_user,
        db_status,
        db_endpoint,
        "alpha",
        "beta",
        batch_name="amber-heron",
    )
    tagged = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", set_tag="release-gate"
    )
    test_db.commit()

    by_name, _ = _grouped(
        authenticated_client, **{"$filter": "contains(tolower(batch_name),tolower('Amber'))"}
    )
    by_tag, _ = _grouped(authenticated_client, **{"$filter": "contains(batch_set_tag,'release')"})

    assert [row["batch"]["batch_id"] for row in by_name] == [named]
    assert by_name[0]["batch"]["name"] == "amber-heron"
    assert [row["batch"]["batch_id"] for row in by_tag] == [tagged]


def test_renaming_a_batch_renames_it_everywhere(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", batch_name="old-name"
    )
    test_db.commit()

    renamed = authenticated_client.patch(
        f"/test_runs/batches/{batch_id}", json={"name": "  Release 4.2  "}
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Release 4.2"
    rows, _ = _grouped(authenticated_client, **{"$filter": "contains(batch_name,'Release 4.2')"})
    assert [row["batch"]["batch_id"] for row in rows] == [batch_id]

    blank = authenticated_client.patch(f"/test_runs/batches/{batch_id}", json={"name": "   "})
    assert blank.status_code == 422
    missing = authenticated_client.patch(
        f"/test_runs/batches/{uuid.uuid4()}", json={"name": "anything"}
    )
    assert missing.status_code == 404


def test_a_batch_whose_first_run_is_deleted_is_led_by_the_next(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    from rhesis.backend.app import models as m

    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    first = test_db.query(m.TestRun).filter(m.TestRun.name == f"{batch_id[:6]}-alpha").one()
    first.deleted_at = datetime.now(timezone.utc)
    test_db.commit()

    unfiltered, total = _grouped(authenticated_client)
    searched, _ = _grouped(authenticated_client, **{"$filter": "contains(name,'beta')"})

    assert total == 1
    # Both paths: nothing narrowing the list, and a search.
    for rows in (unfiltered, searched):
        assert [row["name"] for row in rows] == [f"{batch_id[:6]}-beta"]
        assert rows[0]["batch"]["run_count"] == 1


def _runs_of(test_db, batch_id):
    from rhesis.backend.app import models as m

    return (
        test_db.query(m.TestRun)
        .filter(m.TestRun.attributes["batch_id"].astext == batch_id)
        .order_by(m.TestRun.name)
        .all()
    )


def _run_named(test_db, name):
    from rhesis.backend.app import models as m

    return test_db.query(m.TestRun).filter(m.TestRun.name == name).one()


def _comment_on(test_db, run, db_user):
    from rhesis.backend.app import models as m

    test_db.add(
        m.Comment(
            content="looked at it",
            entity_id=run.id,
            entity_type="TestRun",
            organization_id=db_user.organization_id,
            user_id=db_user.id,
        )
    )


def _label(test_db, run, tag_name, db_user):
    tag = test_db.query(Tag).filter(Tag.name == tag_name).first()
    if tag is None:
        tag = Tag(name=tag_name, organization_id=db_user.organization_id, user_id=db_user.id)
        test_db.add(tag)
        test_db.flush()
    test_db.add(
        TaggedItem(
            tag_id=tag.id,
            entity_id=run.id,
            entity_type="TestRun",
            organization_id=db_user.organization_id,
            user_id=db_user.id,
        )
    )


def test_a_batch_row_sums_its_runs_activity_and_merges_their_labels(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    first, second = _runs_of(test_db, batch_id)
    _comment_on(test_db, first, db_user)
    _comment_on(test_db, second, db_user)
    _comment_on(test_db, second, db_user)
    # A batch's labels go on every run, so they show once.
    for run in (first, second):
        _label(test_db, run, "release", db_user)
    _label(test_db, second, "flaky", db_user)
    test_db.commit()

    rows, _ = _grouped(authenticated_client)

    row = rows[0]
    assert row["counts"]["comments"] == 3
    assert row["counts"]["tasks"] == 0
    assert sorted(tag["name"] for tag in row["tags"]) == ["flaky", "release"]


def test_a_batch_row_names_each_sets_type_and_the_experiments_it_ran(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    from rhesis.backend.app import models as m

    single_turn = m.TypeLookup(
        type_name="TestSetType",
        type_value="Single-Turn",
        organization_id=db_user.organization_id,
        user_id=db_user.id,
    )
    test_db.add(single_turn)
    test_db.flush()
    org_sets["alpha"].test_set_type_id = single_turn.id
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    for run in _runs_of(test_db, batch_id):
        run.attributes = {
            **run.attributes,
            "parameter_experiment_name": "prompt-v2",
            "parameter_version": "abc123",
        }
    test_db.commit()
    experiment_id = _attach_experiment(test_db, batch_id, db_user, db_endpoint)

    rows, _ = _grouped(authenticated_client)

    batch = rows[0]["batch"]
    assert [(s["name"], s["type"]) for s in batch["test_sets"]] == [
        ("alpha", "Single-Turn"),
        ("beta", None),
    ]
    assert batch["experiments"] == [
        {"experiment_id": experiment_id, "name": "prompt-v2", "version": "abc123"}
    ]


def _attach_experiment(test_db, batch_id, db_user, db_endpoint):
    from rhesis.backend.app import models as m

    experiment = m.Experiment(
        name="prompt-v2",
        organization_id=db_user.organization_id,
        project_id=db_endpoint.project_id,
        owner_user_id=db_user.id,
    )
    test_db.add(experiment)
    test_db.flush()
    for run in _runs_of(test_db, batch_id):
        run.experiment_id = experiment.id
    test_db.commit()
    return str(experiment.id)


def test_the_list_can_show_only_batches_or_only_single_runs(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta")
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "lone-run")
    test_db.commit()

    batches, batch_total = _grouped(authenticated_client, in_batch="true")
    singles, single_total = _grouped(authenticated_client, in_batch="false")

    assert batch_total == 1
    assert [row["batch"]["batch_id"] for row in batches] == [batch_id]
    assert single_total == 1
    assert [row["name"] for row in singles] == ["lone-run"]

    # Without grouping, the filter still keeps only the runs of a batch.
    response = authenticated_client.get("/test_runs/", params={"in_batch": "true"})
    assert response.status_code == 200, response.text
    assert sorted(row["name"] for row in response.json()) == [
        r.name for r in _runs_of(test_db, batch_id)
    ]
    assert int(response.headers["X-Total-Count"]) == 2


def _sorted_names(client, sort_by, sort_order="desc"):
    rows, _ = _grouped(client, sort_by=sort_by, sort_order=sort_order)
    return [row["batch"]["name"] if row.get("batch") else row["name"] for row in rows]


def test_a_batch_row_sorts_by_its_total_tests_not_its_first_runs(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    # 3 + 3 for the batch: more than the single run, though each of its runs has less.
    _batch_of(
        test_db,
        org_sets,
        db_user,
        db_status,
        db_endpoint,
        "alpha",
        "beta",
        batch_name="batch",
        total_tests=3,
    )
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "single", total_tests=5)
    test_db.commit()

    assert _sorted_names(authenticated_client, "total_tests") == ["batch", "single"]
    assert _sorted_names(authenticated_client, "total_tests", "asc") == ["single", "batch"]


def test_a_batch_row_sorts_by_its_comments_and_labels(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", batch_name="batch"
    )
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "single")
    single = _run_named(test_db, "single")
    first, second = _runs_of(test_db, batch_id)
    # The single run has more than the batch's first run, less than the whole batch.
    _comment_on(test_db, single, db_user)
    _comment_on(test_db, single, db_user)
    _comment_on(test_db, first, db_user)
    for _ in range(3):
        _comment_on(test_db, second, db_user)
    _label(test_db, single, "a", db_user)
    _label(test_db, first, "b", db_user)
    _label(test_db, second, "c", db_user)
    _label(test_db, second, "b", db_user)
    test_db.commit()

    assert _sorted_names(authenticated_client, "comments_count") == ["batch", "single"]
    # b and c: the label on both runs counts once.
    assert _sorted_names(authenticated_client, "tags_count") == ["batch", "single"]


def test_a_batch_row_sorts_by_what_its_runs_spent(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    from rhesis.backend.app import models as m

    batch_id = _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", batch_name="batch"
    )
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "single")
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "untraced")
    first, second = _runs_of(test_db, batch_id)
    spend_by_run = {_run_named(test_db, "single").id: 3.0, first.id: 1.0, second.id: 4.0}
    for run_id, cost in spend_by_run.items():
        test_db.add(
            m.TraceUsage(
                organization_id=db_user.organization_id,
                project_id=db_endpoint.project_id,
                trace_id=uuid.uuid4().hex,
                test_run_id=run_id,
                total_tokens=int(cost * 100),
                total_cost_usd=cost,
                models=[["gpt-4o" if run_id == second.id else "claude", "openai"]],
            )
        )
    test_db.commit()

    assert _sorted_names(authenticated_client, "total_cost_usd") == ["batch", "single", "untraced"]
    assert _sorted_names(authenticated_client, "total_tokens", "asc") == [
        "single",
        "batch",
        "untraced",
    ]


def test_a_batch_row_sorts_by_its_name(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    _batch_of(
        test_db, org_sets, db_user, db_status, db_endpoint, "alpha", "beta", batch_name="middle"
    )
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "aardvark")
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "zebra")
    test_db.commit()

    assert _sorted_names(authenticated_client, "name", "asc") == ["aardvark", "middle", "zebra"]
    # The direction is read case-insensitively, as the generic sort reads it.
    assert _sorted_names(authenticated_client, "name", "DESC") == ["zebra", "middle", "aardvark"]


# What a runs-list page reads; auth and savepoints vary with what the worker has cached.
_LIST_TABLES = re.compile(
    r"\b(test_run|test_configuration|test_set|type_lookup|comment|task|tagged_item|tag"
    r"|annotation|test_result|trace_usage)\b"
)
# A longer IN list is the same statement, not another one.
_IN_LIST = re.compile(r"IN \((?:__\[POSTCOMPILE_\w+\]|%\(\w+\)s(?:::\w+)?(?:, )?)+\)")
_PARAM = re.compile(r"%\(\w+\)s")


def _statements_for_a_page(client):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    statements = []

    def record(conn, cursor, statement, *args):
        if _LIST_TABLES.search(statement):
            statements.append(_PARAM.sub("?", _IN_LIST.sub("IN (?)", statement)))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        _grouped(client)
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    return Counter(statements)


def test_more_batches_on_a_page_cost_no_more_queries(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    """Each batch row's sets, types, counts and labels come from the page's queries,
    not from a lazy load per run."""

    def add_batches(count, offset):
        for index in range(count):
            batch_id = _batch_of(
                test_db,
                org_sets,
                db_user,
                db_status,
                db_endpoint,
                "alpha",
                "beta",
                minutes_ago=offset + index + 1,
            )
            for run in _runs_of(test_db, batch_id):
                _comment_on(test_db, run, db_user)
                _label(test_db, run, f"label-{offset + index}", db_user)
        test_db.commit()

    from rhesis.backend.app import models as m

    for name in ("alpha", "beta"):
        set_type = m.TypeLookup(
            type_name="TestSetType",
            type_value=f"{name}-type",
            organization_id=db_user.organization_id,
            user_id=db_user.id,
        )
        test_db.add(set_type)
        test_db.flush()
        org_sets[name].test_set_type_id = set_type.id

    def measure():
        # The client shares this session: rows already in it would hide a lazy load.
        test_db.expire_all()
        return _statements_for_a_page(authenticated_client)

    add_batches(2, 0)
    few = measure()
    add_batches(4, 10)
    many = measure()

    assert sum(few.values()) > 0
    extra = many - few
    assert not extra, "\n\n".join(f"{n}x {sql[:400]}" for sql, n in extra.items())


def test_a_batch_counts_tests_not_trials(
    authenticated_client, test_db, org_sets, db_user, db_status, db_endpoint
):
    batch_id = _batch_of(
        test_db,
        org_sets,
        db_user,
        db_status,
        db_endpoint,
        "alpha",
        batch_name="batch",
        total_tests=9,
        trials=3,
    )
    _single_run(test_db, org_sets, db_user, db_status, db_endpoint, "single", total_tests=5)
    test_db.commit()

    batch = authenticated_client.get(f"/test_runs/batches/{batch_id}").json()

    assert batch["totals"]["total_tests"] == 3
    assert _sorted_names(authenticated_client, "total_tests") == ["single", "batch"]
