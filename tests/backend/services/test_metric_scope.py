"""The metrics that judge a test: the union of its project's defaults, its set's, its
requirement's and its own, which a run's picks replace except for the test's own."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.metric_scope import MetricScope, MetricScopes, set_metric_rows

ONE_MESSAGE = [{"role": "user", "content": "Hi"}]


def _metric(db, org_id, user_id, name, **fields):
    metric = models.Metric(
        name=name,
        class_name="NumericJudge",
        evaluation_prompt="Evaluate",
        score_type="numeric",
        threshold=0.5,
        organization_id=org_id,
        user_id=user_id,
        **fields,
    )
    db.add(metric)
    db.flush()
    return metric


def _test_metric(name="Tone"):
    return {
        "id": str(uuid.uuid4()),
        "name": name,
        "class_name": "NumericJudge",
        "backend": "rhesis",
        "evaluation_prompt": "Is the tone right?",
        "score_type": "numeric",
        "threshold": 0.5,
    }


@pytest.fixture
def scoped(test_db, test_organization, db_user, db_status):
    """A set with one metric, a requirement with another, a default, and one test in both."""
    org_id, user_id = test_organization.id, db_user.id
    test_set = models.TestSet(
        name="Scopes", organization_id=org_id, user_id=user_id, status_id=db_status.id
    )
    requirement = models.Requirement(name="Req", organization_id=org_id, user_id=user_id)
    test_db.add_all([test_set, requirement])
    test_db.flush()

    on_set = _metric(test_db, org_id, user_id, "On the set")
    on_requirement = _metric(test_db, org_id, user_id, "On the requirement")
    default = _metric(test_db, org_id, user_id, "Org default", project_default=True)
    test_db.execute(
        models.test_set_metric_association.insert().values(
            test_set_id=test_set.id, metric_id=on_set.id, organization_id=org_id, user_id=user_id
        )
    )
    test_db.execute(
        models.requirement_metric_association.insert().values(
            requirement_id=requirement.id,
            metric_id=on_requirement.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )
    own = _test_metric()
    test = models.Test(
        messages=ONE_MESSAGE,
        requirement_id=requirement.id,
        metrics=[own],
        organization_id=org_id,
        user_id=user_id,
    )
    test_db.add(test)
    test_db.flush()
    return {
        "test_set": test_set,
        "test": test,
        "set": on_set,
        "requirement": on_requirement,
        "default": default,
        "own": own,
    }


def _scopes_by_ref(scopes, test):
    return {s.ref: s.scope for s in scopes.for_test(test)}


@pytest.mark.integration
class TestUnionOfScopes:
    def test_every_scope_judges_the_test(self, test_db, test_organization, scoped):
        scopes = MetricScopes(test_db, str(test_organization.id), test_set=scoped["test_set"])

        found = _scopes_by_ref(scopes, scoped["test"])

        # Set and requirement metrics both run.
        assert found[str(scoped["set"].id)] is MetricScope.TEST_SET
        assert found[str(scoped["requirement"].id)] is MetricScope.REQUIREMENT
        assert found[str(scoped["default"].id)] is MetricScope.PROJECT
        assert found[scoped["own"]["id"]] is MetricScope.TEST

    def test_a_metric_in_two_scopes_runs_once(self, test_db, test_organization, db_user, scoped):
        test_db.execute(
            models.requirement_metric_association.insert().values(
                requirement_id=scoped["test"].requirement_id,
                metric_id=scoped["set"].id,
                organization_id=test_organization.id,
                user_id=db_user.id,
            )
        )
        scopes = MetricScopes(test_db, str(test_organization.id), test_set=scoped["test_set"])

        # Once, in its shared group.
        assert _scopes_by_ref(scopes, scoped["test"])[str(scoped["set"].id)] is (
            MetricScope.TEST_SET
        )


@pytest.mark.integration
class TestRunPicks:
    def test_picks_replace_the_shared_scopes_but_test_metrics_still_run(
        self, test_db, test_organization, db_user, scoped
    ):
        picked = _metric(test_db, test_organization.id, db_user.id, "Picked")
        run = models.TestRun(run_config={"metrics": [{"id": str(picked.id), "name": "Picked"}]})
        scopes = MetricScopes(
            test_db, str(test_organization.id), test_set=scoped["test_set"], test_run=run
        )

        assert _scopes_by_ref(scopes, scoped["test"]) == {
            str(picked.id): MetricScope.RUN,
            scoped["own"]["id"]: MetricScope.TEST,
        }

    def test_a_bad_pick_id_is_left_out(self, test_db, test_organization, scoped):
        run = models.TestRun(run_config={"metrics": [{"id": "not-a-uuid", "name": "Bad"}]})
        scopes = MetricScopes(
            test_db, str(test_organization.id), test_set=scoped["test_set"], test_run=run
        )

        # No valid pick: the shared scopes judge the test.
        assert MetricScope.TEST_SET in _scopes_by_ref(scopes, scoped["test"]).values()


@pytest.mark.integration
class TestConfigs:
    def test_each_metric_becomes_a_config(self, test_db, test_organization, scoped):
        scopes = MetricScopes(test_db, str(test_organization.id), test_set=scoped["test_set"])

        names = {c.name for c in scopes.configs(scoped["test"])}

        # Goal Achievement is every organization's seeded default.
        assert names == {
            "Goal Achievement",
            "On the set",
            "On the requirement",
            "Org default",
            "Tone",
        }

    def test_an_invalid_test_metric_is_left_out(self, test_db, test_organization, scoped):
        scoped["test"].metrics = [{"id": str(uuid.uuid4()), "name": "Broken"}]
        scopes = MetricScopes(test_db, str(test_organization.id), test_set=scoped["test_set"])

        assert MetricScope.TEST not in _scopes_by_ref(scopes, scoped["test"]).values()


@pytest.mark.integration
def test_set_metric_rows_are_the_shared_scopes_once_each(test_db, test_organization, scoped):
    test_db.execute(
        models.test_test_set_association.insert().values(
            test_id=scoped["test"].id,
            test_set_id=scoped["test_set"].id,
            organization_id=test_organization.id,
            user_id=scoped["test"].user_id,
        )
    )

    rows = set_metric_rows(test_db, str(test_organization.id), scoped["test_set"])

    assert {r.name for r in rows} == {
        "Goal Achievement",
        "On the set",
        "On the requirement",
        "Org default",
    }


@pytest.mark.integration
def test_a_project_default_runs_only_in_its_project(
    test_db, test_organization, db_user, db_project, scoped
):
    in_project = _metric(
        test_db,
        test_organization.id,
        db_user.id,
        "Project default",
        project_default=True,
        project_id=db_project.id,
    )
    project_test = models.Test(
        messages=ONE_MESSAGE,
        project_id=db_project.id,
        organization_id=test_organization.id,
        user_id=db_user.id,
    )
    test_db.add(project_test)
    test_db.flush()
    scopes = MetricScopes(test_db, str(test_organization.id), str(db_user.id))

    assert str(in_project.id) in _scopes_by_ref(scopes, project_test)
    assert str(in_project.id) not in _scopes_by_ref(scopes, scoped["test"])
    # The organization's defaults run in every project.
    assert str(scoped["default"].id) in _scopes_by_ref(scopes, project_test)


@pytest.mark.integration
class TestRequirementMetricsLoadedAtOnce:
    def test_the_same_metrics_as_one_by_one(self, test_db, test_organization, db_user, scoped):
        from sqlalchemy import event

        org_id, user_id = test_organization.id, db_user.id
        other = models.Requirement(name="Other", organization_id=org_id, user_id=user_id)
        empty = models.Requirement(name="Empty", organization_id=org_id, user_id=user_id)
        test_db.add_all([other, empty])
        test_db.flush()
        deleted = _metric(test_db, org_id, user_id, "Deleted")
        for metric in (scoped["requirement"], deleted):
            test_db.execute(
                models.requirement_metric_association.insert().values(
                    requirement_id=other.id,
                    metric_id=metric.id,
                    organization_id=org_id,
                    user_id=user_id,
                )
            )
        deleted.deleted_at = deleted.created_at
        test_db.flush()
        tests = [
            scoped["test"],
            *(
                models.Test(messages=ONE_MESSAGE, requirement_id=r.id, organization_id=org_id)
                for r in (other, empty)
            ),
        ]
        one_by_one = MetricScopes(test_db, str(org_id))
        expected = {
            t.requirement_id: {m.id for m in one_by_one.requirement_metrics(t.requirement_id)}
            for t in tests
        }

        statements = []
        engine = test_db.get_bind()

        def record(conn, cursor, statement, *args):
            if statement.lstrip().startswith("SELECT") and "set_config" not in statement:
                statements.append(statement)

        at_once = MetricScopes(test_db, str(org_id))
        event.listen(engine, "before_cursor_execute", record)
        try:
            at_once.load_requirement_metrics(tests)
            found = {
                t.requirement_id: {m.id for m in at_once.requirement_metrics(t.requirement_id)}
                for t in tests
            }
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert found == expected
        assert expected[other.id] == {scoped["requirement"].id}
        assert expected[empty.id] == set()
        assert len(statements) == 1, statements
