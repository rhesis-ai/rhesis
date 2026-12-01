"""Which of a project's endpoints give a target spans, on stored traces."""

import uuid
from uuid import UUID

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import AISpanAttributes, TargetAvailability
from rhesis.backend.app.services.endpoint_report import CONTRADICTION_HINT
from rhesis.backend.app.services.target_availability import project_target_availability
from rhesis.sdk.metrics.targets import Target
from tests.backend.services.test_endpoint_report_traces import _invocation, _span, _store

CHANNEL = "rhesis.reported.metadata.channel"


def _endpoint(db, db_project, org, user, name: str) -> models.Endpoint:
    stored = models.Endpoint(
        name=name,
        connection_type="SDK",
        project_id=db_project.id,
        organization_id=org,
        user_id=user,
    )
    db.add(stored)
    db.flush()
    return stored


def _by_name(db, org, db_project, target):
    report = project_target_availability(db, org, db_project.id, target)
    return {entry.name: entry for entry in report.endpoints}


@pytest.mark.integration
class TestProjectTargetAvailability:
    def test_a_trace_of_a_test_run_against_the_endpoint_counts(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        org, user = UUID(test_org_id), UUID(authenticated_user_id)
        stored = _endpoint(test_db, db_project, org, user, "Tested")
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
        project, trace_id = str(db_project.id), uuid.uuid4().hex
        # The root names no endpoint: only the test run links the trace to it.
        root = _span(
            trace_id,
            project,
            name="function.answer",
            **{"rhesis.test.run_id": str(run.id), "rhesis.test.result_id": str(result.id)},
        )
        tool = _span(
            trace_id,
            project,
            name="ai.tool.invoke",
            operation="tool.invoke",
            parent=root.span_id,
            **{AISpanAttributes.TOOL_NAME: "issue_refund"},
        )
        _store(test_db, test_org_id, [root, tool])

        found = _by_name(test_db, org, db_project, Target(on="tool_call"))

        assert found["Tested"].availability == TargetAvailability.SEEN
        assert (found["Tested"].traces, found["Tested"].recent_traces) == (1, 1)

    def test_a_turn_target_s_conditions_are_checked(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        org, user = UUID(test_org_id), UUID(authenticated_user_id)
        email = _endpoint(test_db, db_project, org, user, "Email")
        chat = _endpoint(test_db, db_project, org, user, "Chat")
        project = str(db_project.id)
        _store(
            test_db,
            test_org_id,
            [_invocation(uuid.uuid4().hex, project, email.id, **{CHANNEL: "email"})],
        )
        _store(
            test_db,
            test_org_id,
            [_invocation(uuid.uuid4().hex, project, chat.id, **{CHANNEL: "chat"})],
        )
        target = Target(on="turn", where=[{"field": CHANNEL, "op": "==", "value": "email"}])

        found = _by_name(test_db, org, db_project, target)

        assert found["Email"].availability == TargetAvailability.SEEN
        assert found["Chat"].availability == TargetAvailability.NOT_SEEN
        assert found["Chat"].recent_traces == 1
        assert found["Chat"].hint is None

    def test_contradicting_kinds_match_nothing(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        org, user = UUID(test_org_id), UUID(authenticated_user_id)
        _endpoint(test_db, db_project, org, user, "Any")
        target = Target.spans(where=[("kind", "==", "tool.invoke"), ("kind", "==", "retrieval")])

        found = _by_name(test_db, org, db_project, target)

        assert found["Any"].availability == TargetAvailability.NOT_POSSIBLE
        assert found["Any"].hint == CONTRADICTION_HINT
