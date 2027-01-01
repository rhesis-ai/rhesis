from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.services.telemetry.evaluation_context import build_evaluator

CONTEXT_MODULE = "rhesis.backend.app.services.telemetry.evaluation_context"
SETTINGS_MODULE = "rhesis.backend.app.services.evaluation_settings"


@pytest.mark.parametrize(
    ("attributes", "expected_timeout"),
    [
        ({"evaluation_timeout": 1200}, 1200),
        ({}, 600),
        (None, 600),
        ({"evaluation_timeout": 7200}, 3600),
    ],
)
def test_build_evaluator_uses_project_evaluation_timeout(attributes, expected_timeout):
    db = MagicMock()
    project = SimpleNamespace(attributes=attributes)
    default_model = MagicMock()
    default_model.usage_metered = False
    text_model = MagicMock()

    settings = SimpleNamespace(
        evaluation_timeout=600,
        max_evaluation_timeout=3600,
    )

    with (
        patch(
            f"{CONTEXT_MODULE}.project_judge_models",
            return_value=(default_model, text_model),
        ),
        patch(
            f"{SETTINGS_MODULE}.find_project",
            return_value=project,
        ) as lookup,
        patch(
            f"{SETTINGS_MODULE}.get_job_limit_settings",
            return_value=settings,
        ),
        patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as evaluator,
    ):
        result = build_evaluator(db, "project", "trace", "org")

    lookup.assert_called_once_with(db, "project")

    evaluator.assert_called_once_with(
        model=default_model,
        text_model=text_model,
        db=db,
        organization_id="org",
        require_model=True,
        unreported_targets=None,
        evaluation_timeout=expected_timeout,
    )

    assert result is evaluator.return_value


@pytest.mark.parametrize(
    ("endpoint_id", "known"),
    [("11111111-1111-1111-1111-111111111111", True), ("my-endpoint", False), (None, False)],
)
def test_build_evaluator_knows_what_the_traces_endpoint_cannot_report(endpoint_id, known):
    """The id is whatever the client sent: one that is no id must not reach the database."""
    hints = {"tool_call": "Map tool_calls."}
    with (
        patch(
            f"{CONTEXT_MODULE}.project_judge_models",
            return_value=(MagicMock(usage_metered=False), None),
        ),
        patch(f"{CONTEXT_MODULE}.resolve_project_evaluation_timeout", return_value=None),
        patch(
            "rhesis.backend.app.services.telemetry.trace_summary.endpoint_by_id"
        ) as read_endpoint,
        patch(
            "rhesis.backend.app.services.endpoint_report.unreported_targets",
            return_value=hints,
        ),
    ):
        root = SimpleNamespace(attributes={ENDPOINT_ID_SPAN_ATTRIBUTE: endpoint_id})
        evaluator = build_evaluator(MagicMock(), "project", "trace", "org", root)

    assert read_endpoint.called is known
    assert evaluator._unreported == (hints if known else {})
