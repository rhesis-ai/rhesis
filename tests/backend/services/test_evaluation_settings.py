from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services.evaluation_settings import (
    resolve_evaluation_timeout,
    resolve_project_evaluation_timeout,
)

SETTINGS_MODULE = "rhesis.backend.app.services.evaluation_settings"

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

def test_project_timeout_lookup():
    db = MagicMock()
    project = MagicMock(attributes={"evaluation_timeout": 1200})

    with (
        patch(f"{SETTINGS_MODULE}.find_project", return_value=project) as lookup,
        patch(f"{SETTINGS_MODULE}.get_job_limit_settings") as settings,
    ):
        settings.return_value.evaluation_timeout = 600
        settings.return_value.max_evaluation_timeout = 3600

        assert resolve_project_evaluation_timeout(db, "project-id") == 1200

    lookup.assert_called_once_with(db, "project-id")


def test_missing_project_uses_default_timeout():
    db = MagicMock()

    with (
        patch(f"{SETTINGS_MODULE}.find_project", return_value=None),
        patch(f"{SETTINGS_MODULE}.get_job_limit_settings") as settings,
    ):
        settings.return_value.evaluation_timeout = 600

        assert resolve_project_evaluation_timeout(db, "project-id") == 600


def test_no_project_skips_database_lookup():
    db = MagicMock()

    with (
        patch(f"{SETTINGS_MODULE}.find_project") as lookup,
        patch(f"{SETTINGS_MODULE}.get_job_limit_settings") as settings,
    ):
        settings.return_value.evaluation_timeout = 600

        assert resolve_project_evaluation_timeout(db, None) == 600

    lookup.assert_not_called()
