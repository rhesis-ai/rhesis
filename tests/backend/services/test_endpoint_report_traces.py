"""The endpoint report on stored traces: tiers, shares, names, links and isolation."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.schemas import SpanKind, StatusCode
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    REPORTED_SPAN_SOURCE,
    AISpanAttributes,
    EndpointTraceTier,
    TargetAvailability,
)
from rhesis.backend.app.crud.endpoint_report import statement_time_limit
from rhesis.backend.app.crud.project import create_project
from rhesis.backend.app.crud.telemetry import create_trace_spans
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services import endpoint_report as service
from rhesis.backend.app.services.endpoint_report import (
    endpoint_capabilities,
    endpoint_report,
    target_availability,
    with_targets,
)
from rhesis.sdk.metrics.targets import Target
from tests.backend.fixtures.rls import as_project, scope_to_project

INVOKE = AIAttributes.OPERATION_ENDPOINT_INVOKE


def _span(trace_id, project_id, *, name, operation=None, parent=None, offset_s=0, **attributes):
    if operation:
        attributes[AIAttributes.OPERATION_TYPE] = operation
    start = datetime.now(timezone.utc) - timedelta(hours=1) + timedelta(seconds=offset_s)
    reported = attributes.get(AISpanAttributes.SPAN_SOURCE) == REPORTED_SPAN_SOURCE
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        parent_span_id=parent,
        project_id=project_id,
        environment="development",
        span_name=name,
        span_kind=SpanKind.INTERNAL,
        start_time=start,
        end_time=start if reported else start + timedelta(seconds=1),
        status_code=StatusCode.OK,
        attributes=attributes,
    )


def _invocation(trace_id, project_id, endpoint_id, **attributes):
    span = _span(trace_id, project_id, name="ai.endpoint.invoke", operation=INVOKE, **attributes)
    if endpoint_id:
        span.attributes[ENDPOINT_ID_SPAN_ATTRIBUTE] = str(endpoint_id)
    return span


def _store(db, org_id, spans):
    create_trace_spans(db, spans, organization_id=org_id)


@pytest.fixture
def endpoint(db_project, test_org_id):
    return SimpleNamespace(
        id=uuid.uuid4(), organization_id=UUID(test_org_id), project_id=db_project.id
    )


def _report(db, endpoint):
    return endpoint_report(db, endpoint)


@pytest.mark.integration
class TestTiers:
    def test_no_trace(self, test_db, endpoint):
        report = _report(test_db, endpoint)
        assert report.traces == 0
        assert report.tier == EndpointTraceTier.NONE
        assert report.kinds == []

    def test_invocation_only(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        _store(test_db, test_org_id, [_invocation(uuid.uuid4().hex, project, endpoint.id)])

        report = _report(test_db, endpoint)

        assert report.traces == 1
        assert report.tier == EndpointTraceTier.INVOCATION
        assert report.kinds == []
        # The invocation span is in every trace; fields say what else the trace holds.
        assert report.fields.model_dump() == {
            "duration": False,
            "status": False,
            "tokens": False,
            "cost": False,
        }

    def test_reported_spans_and_keys(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        trace_id = uuid.uuid4().hex
        root = _invocation(
            trace_id, project, endpoint.id, **{"rhesis.reported.metadata.channel": "email"}
        )
        tool = _span(
            trace_id,
            project,
            name="ai.tool.invoke",
            operation="tool.invoke",
            parent=root.span_id,
            **{
                AISpanAttributes.SPAN_SOURCE: REPORTED_SPAN_SOURCE,
                AISpanAttributes.TOOL_NAME: "issue_refund",
            },
        )
        _store(test_db, test_org_id, [root, tool])

        report = _report(test_db, endpoint)

        assert report.tier == EndpointTraceTier.REPORTED
        assert report.reported_keys == ["rhesis.reported.metadata.channel"]
        [kind] = report.kinds
        assert kind.kind == "tool.invoke"
        assert kind.target == "tool_call"
        assert kind.reported_share == 1.0
        assert kind.timed_share == 0.0
        assert [(n.name, n.count) for n in kind.names] == [("issue_refund", 1)]

    def test_traced(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        spans = []
        for _ in range(2):
            trace_id = uuid.uuid4().hex
            root = _invocation(trace_id, project, endpoint.id)
            spans += [
                root,
                _span(
                    trace_id,
                    project,
                    name="ai.llm.invoke",
                    operation="llm.invoke",
                    parent=root.span_id,
                    **{
                        AISpanAttributes.MODEL_NAME: "gpt-4o-mini",
                        AISpanAttributes.TOKENS_INPUT: 10,
                        AISpanAttributes.TOKENS_OUTPUT: 5,
                    },
                ),
                _span(
                    trace_id,
                    project,
                    name="ai.tool.invoke",
                    operation="tool.invoke",
                    parent=root.span_id,
                    **{AISpanAttributes.TOOL_NAME: "lookup_order"},
                ),
            ]
        _store(test_db, test_org_id, spans)

        report = _report(test_db, endpoint)

        assert report.traces == 2
        assert report.tier == EndpointTraceTier.TRACED
        by_kind = {kind.kind: kind for kind in report.kinds}
        model = by_kind["llm.invoke"]
        assert (model.spans, model.traces, model.target) == (2, 2, "model_call")
        assert model.timed_share == 1.0 and model.reported_share == 0.0
        assert model.token_share == 1.0
        assert model.cost_share == 0.0
        assert model.names[0].name == "gpt-4o-mini"
        assert by_kind["tool.invoke"].token_share is None
        assert report.fields.tokens is True
        assert report.fields.duration is True

    def test_a_reported_model_call_gives_no_model_call_to_judge(
        self, test_db, test_org_id, endpoint
    ):
        project = str(endpoint.project_id)
        trace_id = uuid.uuid4().hex
        root = _invocation(trace_id, project, endpoint.id)
        usage = _span(
            trace_id,
            project,
            name="ai.llm.invoke",
            operation="llm.invoke",
            parent=root.span_id,
            **{
                AISpanAttributes.SPAN_SOURCE: REPORTED_SPAN_SOURCE,
                AISpanAttributes.TOKENS_INPUT: 10,
            },
        )
        _store(test_db, test_org_id, [root, usage])
        endpoint.connection_type, endpoint.disable_tracing = "SDK", False
        endpoint.endpoint_metadata = endpoint.response_mapping = endpoint.request_mapping = None

        report = with_targets(_report(test_db, endpoint), endpoint_capabilities(endpoint))

        model_call = next(entry for entry in report.targets if entry.on == "model_call")
        assert model_call.availability == TargetAvailability.NOT_SEEN

    def test_a_name_past_the_top_twenty_still_counts(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        trace_id = uuid.uuid4().hex
        root = _invocation(trace_id, project, endpoint.id)
        tools = [
            _span(
                trace_id,
                project,
                name="ai.tool.invoke",
                operation="tool.invoke",
                parent=root.span_id,
                **{AISpanAttributes.TOOL_NAME: f"tool_{index:02d}"},
            )
            for index in range(25)
        ]
        _store(test_db, test_org_id, [root, *tools])
        endpoint.connection_type, endpoint.disable_tracing = "SDK", False
        endpoint.endpoint_metadata = endpoint.response_mapping = endpoint.request_mapping = None

        report = _report(test_db, endpoint)

        [kind] = report.kinds
        assert len(kind.names) == 20
        assert "tool_24" not in {name.name for name in kind.names}
        named = Target(on="tool_call", name="tool_24")
        entry = target_availability(endpoint_capabilities(endpoint), report, named)
        assert entry.availability == TargetAvailability.SEEN


@pytest.mark.integration
class TestWhichTracesCount:
    def test_a_trace_linked_only_through_a_test_result(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        org, user = UUID(test_org_id), UUID(authenticated_user_id)
        stored = models.Endpoint(
            name=f"Linked {uuid.uuid4()}",
            connection_type="SDK",
            project_id=db_project.id,
            organization_id=org,
            user_id=user,
        )
        test_db.add(stored)
        test_db.flush()
        configuration = models.TestConfiguration(
            endpoint_id=stored.id, organization_id=org, user_id=user
        )
        test_db.add(configuration)
        test_db.flush()
        run = models.TestRun(
            test_configuration_id=configuration.id, organization_id=org, user_id=user
        )
        test_db.add(run)
        test_db.flush()
        result = models.TestResult(
            test_configuration_id=configuration.id,
            test_run_id=run.id,
            organization_id=org,
            user_id=user,
        )
        test_db.add(result)
        test_db.flush()
        project = str(db_project.id)
        trace_id = uuid.uuid4().hex
        root = _span(
            trace_id,
            project,
            name="function.answer",
            **{"rhesis.test.run_id": str(run.id), "rhesis.test.result_id": str(result.id)},
        )
        _store(test_db, test_org_id, [root])

        report = _report(test_db, stored)

        assert report.traces == 1
        assert report.tier == EndpointTraceTier.TRACED

    def test_another_projects_traces_are_not_counted(
        self, test_db, test_org_id, authenticated_user_id, endpoint
    ):
        other = create_project(
            test_db,
            {"name": f"Other {uuid.uuid4()}", "description": "isolation"},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        with as_project(test_db, other.id):
            _store(
                test_db,
                test_org_id,
                [_invocation(uuid.uuid4().hex, str(other.id), endpoint.id)],
            )

        assert _report(test_db, endpoint).traces == 0

    def test_an_app_trace_sent_through_the_sdk(self, authenticated_client, test_db, endpoint):
        # What the SDK's @endpoint sends once its connector knows the endpoint id.
        project = str(endpoint.project_id)
        trace_id = uuid.uuid4().hex
        root = _span(
            trace_id,
            project,
            name="function.chat",
            **{ENDPOINT_ID_SPAN_ATTRIBUTE: str(endpoint.id)},
        )
        llm = _span(
            trace_id,
            project,
            name="ai.llm.invoke",
            operation=AIAttributes.OPERATION_LLM_INVOKE,
            parent=root.span_id,
        )
        spans = [span.model_dump(mode="json") for span in (root, llm)]

        response = authenticated_client.post("/telemetry/traces", json={"spans": spans})
        assert response.status_code == 200
        # The request blanks this session's project GUC.
        scope_to_project(test_db, project)

        report = _report(test_db, endpoint)

        assert report.traces == 1
        assert report.tier == EndpointTraceTier.TRACED
        assert AIAttributes.OPERATION_LLM_INVOKE in [kind.kind for kind in report.kinds]

    def test_an_endpoint_span_below_the_root_is_not_counted(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        trace_id = uuid.uuid4().hex
        root = _span(trace_id, project, name="function.handle_request")
        nested = _span(
            trace_id,
            project,
            name="function.chat",
            parent=root.span_id,
            **{ENDPOINT_ID_SPAN_ATTRIBUTE: str(endpoint.id)},
        )
        _store(test_db, test_org_id, [root, nested])

        assert _report(test_db, endpoint).traces == 0

    def test_an_orphan_invocation_counts_as_a_root(self, test_db, test_org_id, endpoint):
        # Its parent (a caller's span) was never sent: the span tree, and the project
        # preview, treat it as a root, so the endpoint's traces do too.
        project = str(endpoint.project_id)
        orphan = _invocation(uuid.uuid4().hex, project, endpoint.id)
        orphan.parent_span_id = uuid.uuid4().hex[:16]
        _store(test_db, test_org_id, [orphan])

        assert _report(test_db, endpoint).traces == 1

    def test_another_endpoints_traces_are_not_counted(self, test_db, test_org_id, endpoint):
        project = str(endpoint.project_id)
        _store(test_db, test_org_id, [_invocation(uuid.uuid4().hex, project, uuid.uuid4())])

        assert _report(test_db, endpoint).traces == 0


@pytest.mark.integration
class TestTimeLimit:
    def test_past_the_limit_the_report_is_partial(
        self, test_db, test_org_id, endpoint, monkeypatch
    ):
        project = str(endpoint.project_id)
        _store(test_db, test_org_id, [_invocation(uuid.uuid4().hex, project, endpoint.id)])

        def slow(db, *args):
            db.execute(text("SELECT pg_sleep(1)"))
            return []

        monkeypatch.setattr(service, "REPORT_TIME_LIMIT_MS", 50)
        monkeypatch.setattr(service, "span_groups", slow)

        report = _report(test_db, endpoint)

        assert report.partial is True
        assert report.traces == 1
        assert report.tier == EndpointTraceTier.UNKNOWN
        # The request's transaction is still usable.
        assert test_db.execute(text("SELECT 1")).scalar() == 1

    def test_later_statements_get_only_the_time_left(
        self, test_db, test_org_id, endpoint, monkeypatch
    ):
        project = str(endpoint.project_id)
        _store(test_db, test_org_id, [_invocation(uuid.uuid4().hex, project, endpoint.id)])
        limits = []
        real = service.set_statement_time_limit

        def recorded(db, milliseconds):
            limits.append(milliseconds)
            real(db, milliseconds)

        monkeypatch.setattr(service, "set_statement_time_limit", recorded)

        assert _report(test_db, endpoint).partial is False
        assert len(limits) == 2
        assert all(0 < limit <= service.REPORT_TIME_LIMIT_MS for limit in limits)
        assert limits[1] <= limits[0]

    def test_a_spent_deadline_makes_the_report_partial(
        self, test_db, test_org_id, endpoint, monkeypatch
    ):
        project = str(endpoint.project_id)
        _store(test_db, test_org_id, [_invocation(uuid.uuid4().hex, project, endpoint.id)])
        clock = iter([0.0, 0.0, 5.0, 5.0, 5.0])
        monkeypatch.setattr(service.time, "monotonic", lambda: next(clock))

        report = _report(test_db, endpoint)

        assert report.partial is True
        assert report.traces == 1
        assert report.tier == EndpointTraceTier.UNKNOWN


def _timeout(db) -> str:
    return db.execute(text("SELECT current_setting('statement_timeout')")).scalar()


@pytest.mark.integration
class TestStatementTimeLimit:
    """The session's own limit is back after the block, however the block ends."""

    def test_restored_after_a_normal_exit(self, test_db):
        test_db.execute(text("SELECT set_config('statement_timeout', '7s', true)"))

        with statement_time_limit(test_db, 50):
            assert _timeout(test_db) == "50ms"

        assert _timeout(test_db) == "7s"

    def test_restored_after_a_cancel(self, test_db):
        test_db.execute(text("SELECT set_config('statement_timeout', '7s', true)"))

        with pytest.raises(OperationalError):
            with statement_time_limit(test_db, 50):
                test_db.execute(text("SELECT pg_sleep(1)"))

        assert _timeout(test_db) == "7s"
        assert test_db.execute(text("SELECT 1")).scalar() == 1
