"""Project metrics attached to one test: the routes, what judges the test, and how the
attachments travel with writes."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.crud import test_metric as test_metric_crud
from rhesis.backend.app.services.metric_scope import MetricScope, MetricScopes, set_metric_rows

ONE_MESSAGE = [{"role": "user", "content": "Can I get a refund?"}]


@pytest.fixture
def add_metric(test_db, test_org_id, authenticated_user_id):
    def add(name, **fields):
        metric = models.Metric(
            name=name,
            class_name="NumericJudge",
            evaluation_prompt="Evaluate",
            score_type="numeric",
            threshold=0.5,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            **fields,
        )
        test_db.add(metric)
        test_db.commit()
        return metric

    return add


def _create(client, **body):
    response = client.post("/tests/", json={"messages": ONE_MESSAGE, **body})
    assert response.status_code == 200, response.text
    return response.json()


def _attached(client, test_id):
    return [m["name"] for m in client.get(f"/tests/{test_id}").json()["attached_metrics"]]


@pytest.mark.integration
class TestAttachAndDetach:
    def test_an_attached_metric_shows_in_the_evaluation_and_goes_when_detached(
        self, authenticated_client, add_metric
    ):
        metric, test = add_metric("Tone"), _create(authenticated_client)
        url = f"/tests/{test['id']}/metrics/{metric.id}"

        added = authenticated_client.post(url)

        assert added.status_code == 200, added.text
        [entry] = [e for e in added.json() if e["metric"]["name"] == "Tone"]
        assert [s["kind"] for s in entry["sources"]] == ["test"]
        assert entry["own"] is False
        assert _attached(authenticated_client, test["id"]) == ["Tone"]

        removed = authenticated_client.delete(url)

        assert "Tone" not in [e["metric"]["name"] for e in removed.json()]
        assert _attached(authenticated_client, test["id"]) == []

    def test_attaching_twice_or_detaching_what_is_not_attached_is_refused(
        self, authenticated_client, add_metric
    ):
        metric, test = add_metric("Tone"), _create(authenticated_client)
        url = f"/tests/{test['id']}/metrics/{metric.id}"

        assert authenticated_client.delete(url).status_code == 400
        assert authenticated_client.post(url).status_code == 200
        assert authenticated_client.post(url).status_code == 400

    def test_a_metric_that_does_not_exist_is_not_found(self, authenticated_client):
        test = _create(authenticated_client)
        url = f"/tests/{test['id']}/metrics/{uuid.uuid4()}"
        assert authenticated_client.post(url).status_code == 404

    def test_a_deleted_metric_is_no_longer_attached(self, authenticated_client, add_metric):
        kept, gone = add_metric("Kept"), add_metric("Gone")
        ids = [str(kept.id), str(gone.id)]
        test = _create(authenticated_client, attached_metric_ids=ids)
        assert authenticated_client.delete(f"/metrics/{gone.id}").status_code == 200

        stored = authenticated_client.get(f"/tests/{test['id']}").json()
        assert stored["attached_metric_ids"] == [str(kept.id)]

        url = f"/tests/{test['id']}"
        back = {"attached_metric_ids": stored["attached_metric_ids"]}
        assert authenticated_client.put(url, json=back).status_code == 200

    def test_a_copy_leaves_out_a_deleted_metric(
        self, authenticated_client, add_metric, test_db, test_org_id, authenticated_user_id
    ):
        kept, gone = add_metric("Kept"), add_metric("Gone")
        test = _create(authenticated_client)
        assert authenticated_client.delete(f"/metrics/{gone.id}").status_code == 200

        row = test_db.get(models.Test, uuid.UUID(test["id"]))
        test_metric_crud.set_attached_metrics(
            test_db, row, [gone.id, kept.id], authenticated_user_id, test_org_id, skip_missing=True
        )

        assert test_metric_crud.attached_metric_ids(test_db, row.id) == [kept.id]

    def test_tests_created_in_bulk_keep_theirs(self, authenticated_client, add_metric):
        metric = add_metric("Tone")
        tests = [
            {"messages": ONE_MESSAGE, "attached_metric_ids": [str(metric.id)]},
            {"messages": ONE_MESSAGE},
        ]

        made = authenticated_client.post("/test_sets/bulk", json={"name": "Set", "tests": tests})
        assert made.status_code == 200, made.text

        listed = authenticated_client.get(f"/test_sets/{made.json()['id']}/tests").json()
        assert sorted(t["attached_metric_ids"] for t in listed) == [[], [str(metric.id)]]

        tests[1]["attached_metric_ids"] = [str(uuid.uuid4())]
        bad = authenticated_client.post("/test_sets/bulk", json={"name": "Bad", "tests": tests})
        assert bad.status_code == 400, bad.text

    def test_a_metric_from_two_places_is_listed_once_with_both(
        self, authenticated_client, add_metric
    ):
        metric = add_metric("Everywhere", project_default=True)
        test = _create(authenticated_client, attached_metric_ids=[str(metric.id)])

        entries = authenticated_client.get(f"/tests/{test['id']}/evaluation").json()

        [entry] = [e for e in entries if e["metric"]["name"] == "Everywhere"]
        assert [s["kind"] for s in entry["sources"]] == ["project", "test"]

    def test_the_set_and_the_requirement_are_named(
        self, authenticated_client, add_metric, test_db, test_org_id, authenticated_user_id
    ):
        on_set, on_requirement = add_metric("On the set"), add_metric("On the requirement")
        test = _create(authenticated_client, requirement="Refunds are handled")
        test_set = authenticated_client.post("/test_sets/", json={"name": "Refund set"}).json()
        links = {"organization_id": test_org_id, "user_id": authenticated_user_id}
        for table, values in (
            (models.test_test_set_association, {"test_id": test["id"]}),
            (models.test_set_metric_association, {"metric_id": on_set.id}),
        ):
            values = {**values, **links, "test_set_id": test_set["id"]}
            test_db.execute(table.insert().values(**values))
        test_db.execute(
            models.requirement_metric_association.insert().values(
                requirement_id=test["requirement_id"], metric_id=on_requirement.id, **links
            )
        )
        test_db.commit()

        entries = authenticated_client.get(f"/tests/{test['id']}/evaluation").json()

        sources = {
            e["metric"]["name"]: [(s["kind"], s["name"]) for s in e["sources"]] for e in entries
        }
        assert sources["On the set"] == [("test_set", "Refund set")]
        assert sources["On the requirement"] == [("requirement", "Refunds are handled")]


@pytest.mark.integration
class TestWrites:
    def test_a_test_is_created_and_updated_with_attached_metrics(
        self, authenticated_client, add_metric
    ):
        tone, facts = add_metric("Tone"), add_metric("Facts")
        test = _create(authenticated_client, attached_metric_ids=[str(tone.id)])
        assert _attached(authenticated_client, test["id"]) == ["Tone"]

        url = f"/tests/{test['id']}"
        by_name = authenticated_client.put(url, json={"attached_metrics": ["Facts"]})
        assert by_name.status_code == 200, by_name.text
        assert _attached(authenticated_client, test["id"]) == ["Facts"]

        authenticated_client.put(url, json={"language_code": "de"})
        assert _attached(authenticated_client, test["id"]) == ["Facts"], "left out, they stay"

        authenticated_client.put(url, json={"attached_metric_ids": []})
        assert _attached(authenticated_client, test["id"]) == []
        assert facts.id

    def test_an_unknown_metric_leaves_no_test_behind(self, authenticated_client, test_db):
        before = test_db.query(models.Test).count()

        response = authenticated_client.post(
            "/tests/", json={"messages": ONE_MESSAGE, "attached_metric_ids": [str(uuid.uuid4())]}
        )

        assert response.status_code == 404
        assert test_db.query(models.Test).count() == before

    def test_an_unknown_name_is_refused(self, authenticated_client):
        test = _create(authenticated_client)
        response = authenticated_client.put(
            f"/tests/{test['id']}", json={"attached_metrics": ["Nope"]}
        )
        assert response.status_code == 404
        assert "Nope" in response.json()["detail"]


@pytest.mark.integration
class TestJudging:
    @pytest.fixture
    def attached(self, authenticated_client, add_metric, test_db):
        metric = add_metric("Tone")
        body = _create(authenticated_client, attached_metric_ids=[str(metric.id)])
        return test_db.get(models.Test, uuid.UUID(body["id"])), metric

    def test_it_judges_the_test_even_when_the_run_picks_its_metrics(
        self, attached, add_metric, test_db, test_org_id
    ):
        test, metric = attached
        other = add_metric("Picked")
        scopes = MetricScopes(test_db, test_org_id)
        assert {s.ref: s.scope for s in scopes.for_test(test)}[str(metric.id)] == MetricScope.TEST

        run = models.TestRun(run_config={"metrics": [{"id": str(other.id)}]})
        picked = MetricScopes(test_db, test_org_id, test_run=run).for_test(test)
        assert {s.name for s in picked} == {"Picked", "Tone"}

    def test_the_set_check_covers_it(
        self, attached, test_db, test_org_id, authenticated_user_id, db_status
    ):
        test, metric = attached
        test_set = models.TestSet(
            name="Set",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        assert metric.id not in {m.id for m in set_metric_rows(test_db, test_org_id, test_set)}
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id,
                test_set_id=test_set.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )

        assert metric.id in {m.id for m in set_metric_rows(test_db, test_org_id, test_set)}

    def test_a_copy_skips_a_metric_it_cannot_see(
        self, attached, test_db, test_org_id, authenticated_user_id
    ):
        test, metric = attached
        test_metric_crud.set_attached_metrics(
            test_db,
            test,
            [metric.id, uuid.uuid4()],
            authenticated_user_id,
            test_org_id,
            skip_missing=True,
        )
        assert test_metric_crud.attached_metric_ids(test_db, test.id) == [metric.id]


@pytest.mark.integration
def test_tests_are_filtered_by_whether_they_have_a_simulation(authenticated_client):
    written = _create(authenticated_client)["id"]
    simulated = _create(authenticated_client, simulation={"goal": "Get a refund"})["id"]

    def listed(value):
        response = authenticated_client.get(
            "/tests/", params={"$filter": f"has_simulation eq {value}", "limit": 100}
        )
        assert response.status_code == 200, response.text
        return {t["id"] for t in response.json()}

    assert simulated in listed("true") and written not in listed("true")
    assert written in listed("false") and simulated not in listed("false")


@pytest.mark.parametrize(
    "body, hint",
    [
        ({"turns": [{"input": "Hi"}]}, "messages"),
        ({"messages": ONE_MESSAGE, "expect": {"goal": "Refund"}}, "simulation.goal"),
        ({"simulation": {"goal": "Refund", "max_turns": 3}}, "max_messages"),
    ],
)
def test_an_old_field_is_refused_naming_what_replaced_it(authenticated_client, body, hint):
    response = authenticated_client.post("/tests/", json=body)
    assert response.status_code == 422
    assert hint in response.text
