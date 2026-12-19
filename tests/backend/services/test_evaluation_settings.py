from types import SimpleNamespace
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.evaluation_settings import (
    resolve_evaluation_timeout,
)


@pytest.fixture
def limits():
    with patch(
        "rhesis.backend.app.services.evaluation_settings.get_job_limit_settings"
    ) as mock:
        mock.return_value = SimpleNamespace(
            evaluation_timeout=600,
            max_evaluation_timeout=3600,
        )
        yield mock.return_value


@pytest.mark.parametrize(
    "attributes, expected",
    [
        (None, 600),
        ({}, 600),
        ({"evaluation_timeout": None}, 600),
        ({"evaluation_timeout": 300}, 300),
        ({"evaluation_timeout": 1200}, 1200),
        ({"evaluation_timeout": 3600}, 3600),
        ({"evaluation_timeout": 5000}, 3600),
        ({"evaluation_timeout": 0}, 600),
        ({"evaluation_timeout": -100}, 600),
        ({"evaluation_timeout": True}, 600),
        ({"evaluation_timeout": False}, 600),
        ({"evaluation_timeout": 1.5}, 600),
        ({"evaluation_timeout": "invalid"}, 600),
        ({"evaluation_timeout": "1200"}, 600),
        ({"evaluation_timeout": []}, 600),
        ({"evaluation_timeout": {}}, 600),
    ],
)
def test_resolve_evaluation_timeout(limits, attributes, expected):
    project = SimpleNamespace(attributes=attributes)

    assert resolve_evaluation_timeout(project) == expected


def test_missing_project_uses_default(limits):
    assert resolve_evaluation_timeout(None) == 600


def test_custom_deployment_limits(limits):
    limits.evaluation_timeout = 900
    limits.max_evaluation_timeout = 1800

    project = SimpleNamespace(
        attributes={"evaluation_timeout": 2400}
    )

    assert resolve_evaluation_timeout(project) == 1800
    assert resolve_evaluation_timeout(None) == 900


def test_server_default_is_not_clamped(limits):
    limits.evaluation_timeout = 7200

    assert resolve_evaluation_timeout(None) == 7200


def test_project_settings_are_independent(limits):
    first = SimpleNamespace(
        attributes={"evaluation_timeout": 1200}
    )
    second = SimpleNamespace(attributes={})

    assert resolve_evaluation_timeout(first) == 1200
    assert resolve_evaluation_timeout(second) == 600
