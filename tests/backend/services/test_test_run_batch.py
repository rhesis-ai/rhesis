"""Starting a batch of test runs on the server: one per set and experiment, one batch id."""

from __future__ import annotations

import uuid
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
from rhesis.backend.app.services.test_run_batch import get_batch, start_batch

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


def test_chosen_metrics_keep_their_run_target(test_db, org_sets, user, submit, db_endpoint):
    metric = Metric(
        name="Relevance",
        class_name="NumericJudge",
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
    for index, name in enumerate(names):
        config = m.TestConfiguration(
            organization_id=db_user.organization_id,
            user_id=db_user.id,
            endpoint_id=db_endpoint.id,
            test_set_id=org_sets[name].id,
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


def _single_run(test_db, org_sets, db_user, db_status, db_endpoint, name):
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
            attributes={"total_tests": 1},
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
    assert all(action.endswith(":read") for action in batch_row["permitted_actions"])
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
