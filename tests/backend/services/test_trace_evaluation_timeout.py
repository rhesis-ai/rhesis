from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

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
        evaluation_timeout=expected_timeout,
    )

    assert result is evaluator.return_value
