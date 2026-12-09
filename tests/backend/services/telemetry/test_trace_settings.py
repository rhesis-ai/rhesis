"""services/telemetry/trace_settings.py: project, organization and plan resolve to one
retention window and one sampling rate."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.models.organization_settings import OrganizationSettingsManager
from rhesis.backend.app.services.telemetry.trace_settings import (
    org_retention_days,
    project_retention_days,
    sampled_in,
    sampling_rate,
    sweep_window,
)


def _org(traces: dict | None = None):
    return SimpleNamespace(settings=OrganizationSettingsManager({"traces": traces or {}}))


def _project(attributes: dict | None = None):
    return SimpleNamespace(attributes=attributes or {})


class TestSamplingRate:
    def test_defaults_to_every_trace(self):
        assert sampling_rate(_project(), _org()) == 1.0

    def test_project_wins_over_org(self):
        project = _project({"trace_sampling_rate": 0.1})
        assert sampling_rate(project, _org({"sampling_rate": 0.5})) == 0.1

    def test_org_applies_when_project_sets_none(self):
        assert sampling_rate(_project(), _org({"sampling_rate": 0.5})) == 0.5

    @pytest.mark.parametrize("raw", ["junk", None, -1, 0, True])
    def test_ignores_values_that_are_not_a_rate(self, raw):
        assert sampling_rate(_project({"trace_sampling_rate": raw}), None) == 1.0


class TestSampledIn:
    def test_full_rate_takes_everything_and_zero_takes_nothing(self):
        assert sampled_in("abc", 1.0)
        assert not sampled_in("abc", 0.0)

    def test_same_trace_same_answer(self):
        assert {sampled_in("trace-42", 0.5) for _ in range(20)} in ({True}, {False})

    def test_rate_is_roughly_kept(self):
        taken = sum(sampled_in(f"trace-{i}", 0.1) for i in range(10_000))
        assert 800 < taken < 1200


class TestRetention:
    def test_reads_and_validates_chosen_windows(self):
        assert org_retention_days(_org({"retention_days": 30})) == 30
        assert project_retention_days(_project({"trace_retention_days": "7"})) == 7
        assert project_retention_days(_project({"trace_retention_days": 0})) is None

    def test_shortest_chosen_window_wins(self):
        assert sweep_window(cap=None, org_days=30, project_days=7, operator_enabled=False) == (
            7,
            True,
        )
        assert sweep_window(cap=None, org_days=7, project_days=30, operator_enabled=False) == (
            7,
            True,
        )

    def test_chosen_window_applies_without_the_operator_switch(self):
        window = sweep_window(cap=14, org_days=30, project_days=None, operator_enabled=False)
        assert window == (14, True)

    def test_plan_window_needs_the_operator_switch(self):
        assert (
            sweep_window(cap=14, org_days=None, project_days=None, operator_enabled=False) is None
        )
        window = sweep_window(cap=14, org_days=None, project_days=None, operator_enabled=True)
        assert window == (14, False)

    def test_no_window_anywhere_keeps_everything(self):
        assert (
            sweep_window(cap=None, org_days=None, project_days=None, operator_enabled=True) is None
        )
