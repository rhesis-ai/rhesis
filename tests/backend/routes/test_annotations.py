"""Tests for annotation CRUD endpoints: POST/GET/PUT/DELETE /annotations/."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app.constants import EntityType
from rhesis.backend.app.crud import annotation as annotation_crud
from rhesis.backend.app.models.annotation import Annotation
from rhesis.backend.app.models.metric import Metric
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_result import TestResult
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.scope import RequestScope
from rhesis.backend.app.utils.crud_utils import get_or_create_status


@contextmanager
def _project_scope(test_db, organization_id, user_id, project_id):
    previous = test_db.info.get("_scope")
    test_db.info["_scope"] = RequestScope(
        organization_id=str(organization_id),
        user_id=str(user_id),
        project_id=str(project_id) if project_id else None,
    )
    try:
        yield
    finally:
        if previous is None:
            test_db.info.pop("_scope", None)
        else:
            test_db.info["_scope"] = previous


def _ensure_pass_fail_statuses(test_db, test_organization, test_type_lookup, db_user):
    previous = test_db.info.get("_scope")
    if previous is not None:
        test_db.info["_scope"] = RequestScope(
            organization_id=previous.organization_id,
            user_id=previous.user_id,
            project_id=None,
        )
    try:
        pass_status = (
            test_db.query(Status)
            .filter(
                Status.name == "Pass",
                Status.organization_id == test_organization.id,
            )
            .first()
        )
        fail_status = (
            test_db.query(Status)
            .filter(
                Status.name == "Fail",
                Status.organization_id == test_organization.id,
            )
            .first()
        )
        if pass_status and fail_status:
            return pass_status, fail_status

        if not pass_status:
            pass_status = Status(
                name="Pass",
                description="Passed evaluation",
                entity_type_id=test_type_lookup.id,
                organization_id=test_organization.id,
                user_id=db_user.id,
            )
            test_db.add(pass_status)
        if not fail_status:
            fail_status = Status(
                name="Fail",
                description="Failed evaluation",
                entity_type_id=test_type_lookup.id,
                organization_id=test_organization.id,
                user_id=db_user.id,
            )
            test_db.add(fail_status)
        test_db.commit()
        test_db.refresh(pass_status)
        test_db.refresh(fail_status)
        return pass_status, fail_status
    finally:
        if previous is None:
            test_db.info.pop("_scope", None)
        else:
            test_db.info["_scope"] = previous


def _ensure_tuning_statuses(test_db, test_organization, db_user):
    """The Accepted/Rejected pair metric tuning files its judgements under."""
    previous = test_db.info.get("_scope")
    if previous is not None:
        test_db.info["_scope"] = RequestScope(
            organization_id=previous.organization_id,
            user_id=previous.user_id,
            project_id=None,
        )
    try:
        return tuple(
            get_or_create_status(
                test_db,
                name=name,
                entity_type=EntityType.ANNOTATION,
                organization_id=str(test_organization.id),
                user_id=str(db_user.id),
            )
            for name in ("Accepted", "Rejected")
        )
    finally:
        if previous is None:
            test_db.info.pop("_scope", None)
        else:
            test_db.info["_scope"] = previous


def _create_annotation(client, entity_type, entity_id, status_id, **kwargs):
    body = {
        "entity_type": entity_type,
        "entity_id": str(entity_id),
        "status_id": str(status_id),
        "comments": kwargs.get("comments", "test annotation"),
    }
    target = kwargs.get("target")
    if target:
        body["target"] = target
    if "resolved" in kwargs:
        body["resolved"] = kwargs["resolved"]
    resp = client.post("/annotations/", json=body)
    assert resp.status_code == status.HTTP_200_OK, resp.text
    return resp.json()


@pytest.mark.integration
class TestAnnotationCRUD:
    def test_create_and_read(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            created = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="Looks correct",
            )

            assert created["entity_type"] == "TestResult"
            assert created["entity_id"] == str(result.id)
            assert created["status"]["name"] == "Pass"
            assert created["comments"] == "Looks correct"

            detail = authenticated_client.get(f"/annotations/{created['id']}")
            assert detail.status_code == status.HTTP_200_OK
            assert detail.json()["id"] == created["id"]

    def test_create_already_resolved(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        """A confirmation of the automated verdict leaves nothing open to act on."""
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            confirmed = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="Confirmed automated pass result.",
                resolved=True,
            )
            assert confirmed["resolved"] is True
            assert confirmed["resolved_at"] is not None
            assert confirmed["resolved_by_id"] == str(authenticated_user.id)

            plain = _create_annotation(
                authenticated_client, "TestResult", result.id, pass_status.id
            )
            assert plain["resolved"] is False
            assert plain["resolved_at"] is None

    def test_update_annotation(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            created = _create_annotation(
                authenticated_client, "TestResult", result.id, pass_status.id
            )

            updated = authenticated_client.put(
                f"/annotations/{created['id']}",
                json={
                    "status_id": str(fail_status.id),
                    "comments": "Actually wrong",
                },
            )
            assert updated.status_code == status.HTTP_200_OK
            body = updated.json()
            assert body["status"]["name"] == "Fail"
            assert body["comments"] == "Actually wrong"

    def test_delete_annotation(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            created = _create_annotation(
                authenticated_client, "TestResult", result.id, pass_status.id
            )

            deleted = authenticated_client.delete(f"/annotations/{created['id']}")
            assert deleted.status_code == status.HTTP_200_OK

            gone = authenticated_client.get(f"/annotations/{created['id']}")
            assert gone.status_code == status.HTTP_410_GONE

    def test_read_nonexistent_annotation_404s(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        authenticated_user,
        db_project,
    ):
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            resp = authenticated_client.get(f"/annotations/{uuid.uuid4()}")
        assert resp.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.integration
class TestWhichAnnotationDecides:
    """The verdict of a result or trace that holds several annotations."""

    @pytest.fixture(params=[TestResult, Trace])
    def annotate(
        self,
        request,
        authenticated_client,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        """Annotates one parent that passed automatically; ``on`` names a metric or a turn."""
        passed, failed = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        statuses = {"Pass": str(passed.id), "Fail": str(failed.id)}
        metrics = {"metrics": {"Tone": {"is_successful": True}, "Facts": {"is_successful": True}}}
        now = datetime.now(timezone.utc)
        model = request.param
        fields = {
            TestResult: {
                "user_id": authenticated_user.id,
                "status_id": passed.id,
                "test_metrics": metrics,
                "test_output": {"conversation_summary": [{"turn": 1, "success": True}]},
            },
            Trace: {
                "trace_id": uuid.uuid4().hex,
                "span_id": uuid.uuid4().hex[:16],
                "environment": "development",
                "span_name": "ai.llm.invoke",
                "span_kind": "CLIENT",
                "start_time": now,
                "end_time": now,
                "duration_ms": 0.0,
                "status_code": "OK",
                "trace_metrics_status_id": passed.id,
                "trace_metrics": {"turn_metrics": metrics},
            },
        }[model]
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            parent = model(
                organization_id=test_organization.id,
                project_id=db_project.id,
                execution="ok",
                verdict="pass",
                **fields,
            )
            test_db.add(parent)
            test_db.commit()
            parent_id = parent.id

            times = (now - timedelta(hours=1) + timedelta(minutes=n) for n in range(60))

            def _annotate(verdict, on=None):
                target = on and {
                    "type": "turn" if on.startswith("Turn") else "metric",
                    "reference": on,
                }
                created = _create_annotation(
                    authenticated_client,
                    model.__name__,
                    parent_id,
                    statuses[verdict],
                    target=target,
                )
                # The test runs in one transaction, where every row gets the same now().
                row = test_db.get(Annotation, uuid.UUID(created["id"]))
                row.updated_at = next(times)
                test_db.commit()
                return created["id"]

            def _verdict():
                test_db.expire_all()
                return test_db.get(model, parent_id).verdict

            _annotate.verdict = _verdict
            _annotate.statuses = statuses
            yield _annotate

    @pytest.mark.parametrize("on", ["Tone", "Turn 1"])
    def test_a_part_leaves_the_verdict_on_the_whole(self, authenticated_client, annotate, on):
        whole = annotate("Fail")
        part = annotate("Pass", on=on)
        assert annotate.verdict() == "fail"

        authenticated_client.delete(f"/annotations/{part}")
        assert annotate.verdict() == "fail"

        authenticated_client.delete(f"/annotations/{whole}")
        assert annotate.verdict() == "pass"

    def test_a_part_decides_once_the_verdict_on_the_whole_is_gone(
        self, authenticated_client, annotate
    ):
        whole = annotate("Pass")
        annotate("Fail", on="Tone")
        assert annotate.verdict() == "pass"

        authenticated_client.delete(f"/annotations/{whole}")
        assert annotate.verdict() == "fail"

    @pytest.mark.parametrize("changes", [{"resolved": True}, {"comments": "Reworded since"}])
    def test_an_edit_that_keeps_the_verdict_does_not_outrank_a_newer_one(
        self, authenticated_client, annotate, changes
    ):
        older, newer = annotate("Pass"), annotate("Fail")
        # The app sends the verdict along with every edit.
        body = {"status_id": annotate.statuses["Pass"], **changes}
        before = authenticated_client.get(f"/annotations/{older}").json()
        after = authenticated_client.put(f"/annotations/{older}", json=body).json()
        assert after["updated_at"] == before["updated_at"]
        assert annotate.verdict() == "fail"

        # Nor does it on the next change: the newer one still counts as the latest.
        extra = annotate("Fail", on="Tone")
        authenticated_client.delete(f"/annotations/{extra}")
        assert annotate.verdict() == "fail"

        authenticated_client.delete(f"/annotations/{newer}")
        assert annotate.verdict() == "pass"

    def test_a_changed_verdict_decides(self, authenticated_client, annotate):
        older, _ = annotate("Pass"), annotate("Pass")
        fail = {"status_id": annotate.statuses["Fail"]}
        authenticated_client.put(f"/annotations/{older}", json=fail)
        assert annotate.verdict() == "fail"

    @pytest.mark.parametrize("on", [None, "Tone", "Turn 1"])
    def test_deleting_the_newest_brings_back_the_one_before(
        self, authenticated_client, annotate, on
    ):
        older, newer = annotate("Fail", on=on), annotate("Pass", on=on)
        assert annotate.verdict() == "pass"

        authenticated_client.delete(f"/annotations/{newer}")
        assert annotate.verdict() == "fail"

        authenticated_client.delete(f"/annotations/{older}")
        assert annotate.verdict() == "pass"

    def test_a_tuning_case_made_from_an_older_one_changes_nothing(self, test_db, annotate):
        older, _ = annotate("Pass"), annotate("Fail")
        test_db.expire_all()
        annotation = test_db.get(Annotation, uuid.UUID(older))
        before = annotation.updated_at
        annotation_crud.add_tuning_case_reference(test_db, annotation, uuid.uuid4(), uuid.uuid4())
        test_db.commit()
        test_db.refresh(annotation)
        assert annotation.updated_at == before
        assert annotation.attributes["tuning_cases"]


@pytest.mark.integration
class TestListAnnotations:
    def test_list_empty(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        authenticated_user,
        db_project,
    ):
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            response = authenticated_client.get("/annotations/")
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == []
        assert response.headers.get("X-Total-Count") == "0"

    def test_list_returns_annotations_with_context(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
        db_endpoint,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            test_config = TestConfiguration(
                endpoint_id=db_endpoint.id,
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            test_db.add(test_config)
            test_db.flush()

            test_run = TestRun(
                name="annotation-list-run",
                test_configuration_id=test_config.id,
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            test_db.add(test_run)
            test_db.flush()

            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
                test_configuration_id=test_config.id,
                test_run_id=test_run.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            created = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="context check",
            )

            listing = authenticated_client.get("/annotations/")
            assert listing.status_code == status.HTTP_200_OK
            data = listing.json()
            assert len(data) >= 1
            assert int(listing.headers.get("X-Total-Count", "0")) >= 1

            item = next(i for i in data if i["id"] == created["id"])
            assert item["entity_type"] == "TestResult"
            assert item["context"]["test_run_id"] == str(test_run.id)
            assert item["context"]["test_run_name"] == "annotation-list-run"

    def test_filter_by_rating(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="good",
            )
            fail_ann = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                fail_status.id,
                comments="bad",
            )

            fail_only = authenticated_client.get("/annotations/?rating=Fail")
            assert fail_only.status_code == status.HTTP_200_OK
            ids = {i["id"] for i in fail_only.json()}
            assert fail_ann["id"] in ids

    def test_filter_by_resolved(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            open_ann = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="open",
            )

            resolved_ann = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="resolved",
            )
            authenticated_client.put(
                f"/annotations/{resolved_ann['id']}",
                json={"resolved": True},
            )

            open_only = authenticated_client.get("/annotations/?resolved=false")
            assert open_only.status_code == status.HTTP_200_OK
            open_ids = {i["id"] for i in open_only.json()}
            assert open_ann["id"] in open_ids
            assert resolved_ann["id"] not in open_ids

    def test_filter_by_entity_type(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        now = datetime.now(timezone.utc)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            trace = Trace(
                trace_id=uuid.uuid4().hex,
                span_id=uuid.uuid4().hex[:16],
                project_id=db_project.id,
                organization_id=test_organization.id,
                environment="development",
                span_name="ai.llm.invoke",
                span_kind="CLIENT",
                start_time=now,
                end_time=now + timedelta(seconds=1),
                duration_ms=1000.0,
                status_code="OK",
                attributes={},
                events=[],
                links=[],
                resource={},
            )
            test_db.add_all([result, trace])
            test_db.commit()
            test_db.refresh(result)
            test_db.refresh(trace)

            result_ann = _create_annotation(
                authenticated_client, "TestResult", result.id, pass_status.id
            )
            trace_ann = _create_annotation(
                authenticated_client,
                "Trace",
                trace.id,
                pass_status.id,
                target={"type": "trace"},
            )

            tr_only = authenticated_client.get("/annotations/?entity_type=TestResult")
            assert tr_only.status_code == status.HTTP_200_OK
            assert all(i["entity_type"] == "TestResult" for i in tr_only.json())

            trace_only = authenticated_client.get("/annotations/?entity_type=Trace")
            assert trace_only.status_code == status.HTTP_200_OK
            assert all(i["entity_type"] == "Trace" for i in trace_only.json())

    def test_filter_by_metric_finds_both_ways_a_metric_is_named(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        """One metric, two reference schemes, one answer.

        A judgement on a metric within a test result names the metric, because
        that is all the result has to go on. A metric tuning judgement names the
        metric's id, so renaming the metric does not orphan it. Filtering on the
        name used to return only the first kind, which quietly dropped the
        judgements that are specifically about whether the metric is any good.
        """
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        accepted, _ = _ensure_tuning_statuses(test_db, test_organization, db_user)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            metric = Metric(
                name=f"Metric Filter {uuid.uuid4().hex[:8]}",
                evaluation_prompt="Score it.",
                score_type="binary",
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            tuning_case = Test(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add_all([metric, result, tuning_case])
            test_db.commit()
            for row in (metric, result, tuning_case):
                test_db.refresh(row)

            by_name = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                target={"type": "metric", "reference": metric.name},
            )
            # Filed the way the tuning endpoints file one; the generic route refuses it.
            by_id = {
                "id": str(
                    annotation_crud.create_annotation(
                        test_db,
                        {
                            "entity_type": "Test",
                            "entity_id": tuning_case.id,
                            "target_type": "metric",
                            "target_reference": str(metric.id),
                            "status_id": accepted.id,
                        },
                        organization_id=str(test_organization.id),
                        user_id=str(authenticated_user.id),
                    ).id
                )
            }
            test_db.commit()

            found = authenticated_client.get(f"/annotations/?metric={metric.name}")
            assert found.status_code == status.HTTP_200_OK
            ids = {i["id"] for i in found.json()}
            assert by_name["id"] in ids, "the metric-named judgement is missing"
            assert by_id["id"] in ids, "the tuning judgement, filed under the metric id, is missing"

            # Given the id instead, the same two come back.
            by_uuid = authenticated_client.get(f"/annotations/?metric={metric.id}")
            assert by_uuid.status_code == status.HTTP_200_OK
            assert {by_name["id"], by_id["id"]} <= {i["id"] for i in by_uuid.json()}

    def test_search_by_comment(
        self,
        authenticated_client: TestClient,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test_db.add(result)
            test_db.commit()
            test_db.refresh(result)

            marker = f"unique-search-{uuid.uuid4().hex[:8]}"
            created = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments=marker,
            )

            found = authenticated_client.get(f"/annotations/?search={marker}")
            assert found.status_code == status.HTTP_200_OK
            assert any(i["id"] == created["id"] for i in found.json())


@pytest.mark.integration
class TestAnnotationScoping:
    @pytest.fixture
    def annotated_run(
        self,
        authenticated_client,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
        db_endpoint,
    ):
        pass_status, _ = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        now = datetime.now(timezone.utc)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            test_config = TestConfiguration(
                endpoint_id=db_endpoint.id,
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            test_db.add(test_config)
            test_db.flush()

            test_run = TestRun(
                name="scoped-run",
                test_configuration_id=test_config.id,
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            test_db.add(test_run)
            test_db.flush()

            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
                test_configuration_id=test_config.id,
                test_run_id=test_run.id,
            )
            trace = Trace(
                trace_id=uuid.uuid4().hex,
                span_id=uuid.uuid4().hex[:16],
                project_id=db_project.id,
                organization_id=test_organization.id,
                environment="development",
                span_name="ai.llm.invoke",
                span_kind="CLIENT",
                start_time=now,
                end_time=now + timedelta(seconds=1),
                duration_ms=1000.0,
                status_code="OK",
                attributes={},
                events=[],
                links=[],
                resource={},
                test_run_id=test_run.id,
                test_result_id=None,
            )
            test_db.add_all([result, trace])
            test_db.commit()
            test_db.refresh(result)
            test_db.refresh(trace)

            trace.test_result_id = result.id
            test_db.commit()

            result_ann = _create_annotation(
                authenticated_client,
                "TestResult",
                result.id,
                pass_status.id,
                comments="scoped-result",
            )
            trace_ann = _create_annotation(
                authenticated_client,
                "Trace",
                trace.id,
                pass_status.id,
                comments="scoped-trace",
                target={"type": "trace"},
            )

            return {
                "test_run": test_run,
                "result": result,
                "trace": trace,
                "result_ann": result_ann,
                "trace_ann": trace_ann,
                "pass_status": pass_status,
            }

    def test_scope_by_test_run_id(
        self,
        authenticated_client,
        annotated_run,
    ):
        run_id = annotated_run["test_run"].id
        response = authenticated_client.get(f"/annotations/?test_run_id={run_id}")
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        ids = {i["id"] for i in data}
        assert annotated_run["result_ann"]["id"] in ids
        assert annotated_run["trace_ann"]["id"] in ids

    def test_entity_endpoint(
        self,
        authenticated_client,
        annotated_run,
    ):
        result_id = annotated_run["result"].id
        response = authenticated_client.get(f"/annotations/entity/TestResult/{result_id}")
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) >= 1
        assert all(i["entity_type"] == "TestResult" for i in data)
        assert any(i["id"] == annotated_run["result_ann"]["id"] for i in data)


@pytest.mark.integration
class TestStatusFitsTheAnnotation:
    """The override writers read any status that is not a pass as a fail, and tuning
    reads only Accepted/Rejected, so a status of the wrong kind would be misread."""

    @pytest.fixture
    def parents(
        self,
        test_db,
        test_organization,
        test_type_lookup,
        db_user,
        authenticated_user,
        db_project,
    ):
        pass_status, fail_status = _ensure_pass_fail_statuses(
            test_db, test_organization, test_type_lookup, db_user
        )
        accepted, rejected = _ensure_tuning_statuses(test_db, test_organization, db_user)
        with _project_scope(test_db, test_organization.id, authenticated_user.id, db_project.id):
            now = datetime.now(timezone.utc)
            metric = Metric(
                name=f"Fit {uuid.uuid4().hex[:8]}",
                evaluation_prompt="Score it.",
                score_type="binary",
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
            )
            result = TestResult(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            test = Test(
                organization_id=test_organization.id,
                user_id=authenticated_user.id,
                project_id=db_project.id,
            )
            trace = Trace(
                trace_id=uuid.uuid4().hex,
                span_id=uuid.uuid4().hex[:16],
                project_id=db_project.id,
                organization_id=test_organization.id,
                environment="development",
                span_name="ai.llm.invoke",
                span_kind="CLIENT",
                start_time=now,
                end_time=now + timedelta(seconds=1),
                duration_ms=1000.0,
                status_code="OK",
                attributes={},
                events=[],
                links=[],
                resource={},
            )
            test_db.add_all([metric, result, test, trace])
            test_db.commit()
            for row in (metric, result, test, trace):
                test_db.refresh(row)

            def tuning_judgement(status_row):
                # Filed the way the tuning endpoints file one, past the generic route.
                row = annotation_crud.create_annotation(
                    test_db,
                    {
                        "entity_type": "Test",
                        "entity_id": test.id,
                        "target_type": "metric",
                        "target_reference": str(metric.id),
                        "status_id": status_row.id,
                    },
                    organization_id=str(test_organization.id),
                    user_id=str(authenticated_user.id),
                )
                test_db.commit()
                return str(row.id)

            yield {
                "tuning_judgement": tuning_judgement,
                "TestResult": result.id,
                "Trace": trace.id,
                "Test": test.id,
                "metric": metric,
                "pass": pass_status,
                "fail": fail_status,
                "accepted": accepted,
                "rejected": rejected,
            }

    @staticmethod
    def _post(client, entity_type, entity_id, status_id, target=None):
        body = {
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "status_id": str(status_id),
        }
        if target:
            body["target"] = target
        return client.post("/annotations/", json=body)

    @pytest.mark.parametrize("entity_type", ["TestResult", "Trace", "Test"])
    @pytest.mark.parametrize("decision", ["accepted", "rejected"])
    def test_a_tuning_status_is_refused_off_a_tuning_case(
        self, authenticated_client, parents, entity_type, decision
    ):
        response = self._post(
            authenticated_client, entity_type, parents[entity_type], parents[decision].id
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert "metric tuning status" in response.json()["detail"]

    def test_a_tuning_status_is_refused_on_a_result_metric(self, authenticated_client, parents):
        response = self._post(
            authenticated_client,
            "TestResult",
            parents["TestResult"],
            parents["accepted"].id,
            target={"type": "metric", "reference": parents["metric"].name},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text

    @pytest.mark.parametrize("verdict", ["pass", "rejected"])
    def test_a_tuning_case_is_refused_whatever_its_status(
        self, authenticated_client, parents, verdict
    ):
        """Tuning also records the verdict a judgement was made against, which this
        route cannot, so one filed here would read as stale on arrival."""
        response = self._post(
            authenticated_client,
            "Test",
            parents["Test"],
            parents[verdict].id,
            target={"type": "metric", "reference": str(parents["metric"].id)},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert "/tuning/cases/" in response.json()["detail"]

    def test_a_tuning_judgement_can_switch_decision(self, authenticated_client, parents):
        annotation_id = parents["tuning_judgement"](parents["accepted"])
        response = authenticated_client.put(
            f"/annotations/{annotation_id}", json={"status_id": str(parents["rejected"].id)}
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["status"]["name"] == "Rejected"

    def test_a_tuning_judgement_cannot_be_retargeted(self, authenticated_client, parents):
        """Its judged verdict was recorded against the metric it names."""
        annotation_id = parents["tuning_judgement"](parents["accepted"])
        response = authenticated_client.put(
            f"/annotations/{annotation_id}",
            json={"target": {"type": "metric", "reference": str(uuid.uuid4())}},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert "cannot be retargeted" in response.json()["detail"]

    def test_a_tuning_judgement_refuses_pass(self, authenticated_client, parents):
        annotation_id = parents["tuning_judgement"](parents["accepted"])
        response = authenticated_client.put(
            f"/annotations/{annotation_id}", json={"status_id": str(parents["pass"].id)}
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        assert "'Accepted' or 'Rejected'" in response.json()["detail"]

    def test_an_update_to_a_tuning_status_is_refused(self, authenticated_client, parents):
        created = _create_annotation(
            authenticated_client, "TestResult", parents["TestResult"], parents["pass"].id
        )
        response = authenticated_client.put(
            f"/annotations/{created['id']}", json={"status_id": str(parents["accepted"].id)}
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
        unchanged = authenticated_client.get(f"/annotations/{created['id']}")
        assert unchanged.json()["status"]["name"] == "Pass"

    def test_retargeting_onto_a_tuning_case_is_checked_against_the_kept_status(
        self, authenticated_client, parents
    ):
        """A Test label moved onto a metric would become a tuning case this route cannot file."""
        created = _create_annotation(
            authenticated_client, "Test", parents["Test"], parents["pass"].id
        )
        response = authenticated_client.put(
            f"/annotations/{created['id']}",
            json={"target": {"type": "metric", "reference": str(parents["metric"].id)}},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text

    def test_an_update_that_leaves_status_and_target_alone_is_not_checked(
        self, authenticated_client, parents
    ):
        created = _create_annotation(
            authenticated_client, "TestResult", parents["TestResult"], parents["fail"].id
        )
        response = authenticated_client.put(
            f"/annotations/{created['id']}", json={"comments": "Still wrong."}
        )
        assert response.status_code == status.HTTP_200_OK, response.text
