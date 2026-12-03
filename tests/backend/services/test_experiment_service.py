"""Unit tests for experiment service helpers.

:func:`rhesis.backend.app.services.experiment.resolve_parameter_snapshot` writes what a run's
``parameters_ref`` resolves to into its run_config, and returns the experiment UUID for the
run's ``experiment_id`` column.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

from rhesis.backend.app.services.experiment import (
    ParameterSnapshot,
    connector_execute_extras,
    experiment_summary_dict,
    resolve_parameter_snapshot,
)


class TestParameterSnapshotNoRef:
    """``resolve_parameter_snapshot`` when no ``parameters_ref``."""

    def test_no_parameters_ref_returns_passthrough(self):
        """No ref means: leave run_config alone and emit ``experiment_id=None``."""
        result = resolve_parameter_snapshot(
            db=MagicMock(),
            endpoint_id=uuid.uuid4(),
            run_config={"execution_mode": "Parallel"},
            organization_id="org-1",
            user_id="user-1",
        )

        assert isinstance(result, ParameterSnapshot)
        assert result.run_config == {"execution_mode": "Parallel"}
        assert result.experiment_id is None

    def test_a_copied_run_config_drops_what_it_resolved_before(self):
        """A run started again resolves afresh; the old values don't linger."""
        result = resolve_parameter_snapshot(
            db=MagicMock(),
            endpoint_id=uuid.uuid4(),
            run_config={"parameters": {"model": "old"}, "parameter_version": "v0", "x": 1},
            organization_id="org-1",
            user_id="user-1",
        )

        assert result.run_config == {"x": 1}

    def test_non_dict_parameters_ref_returns_passthrough(self):
        """Defensive: a malformed ``parameters_ref`` short-circuits to passthrough."""
        result = resolve_parameter_snapshot(
            db=MagicMock(),
            endpoint_id=uuid.uuid4(),
            run_config={"parameters_ref": "not-a-dict", "x": 1},
            organization_id="org-1",
            user_id="user-1",
        )

        assert result.experiment_id is None
        assert result.run_config == {"parameters_ref": "not-a-dict", "x": 1}


class TestParameterSnapshotWithRef:
    """``resolve_parameter_snapshot`` when a ref resolves."""

    def test_resolves_experiment_id_and_merges_snapshot(self):
        """A populated ``parameters_ref`` produces ``ParameterSnapshot``
        with the experiment UUID on the FK side and the merged snapshot
        keys in ``run_config``.
        """
        exp_uuid = uuid.uuid4()

        run_config = {
            "parameters_ref": {
                "experiment_id": str(exp_uuid),
                "version": "v_abc",
            }
        }

        mock_endpoint = MagicMock()
        mock_endpoint.project_id = uuid.uuid4()

        mock_project = MagicMock()
        mock_resolved = MagicMock()
        mock_resolved.experiment_id = exp_uuid
        mock_resolved.version = "v_abc"
        mock_resolved.source = "version"
        mock_resolved.source_environment = None
        mock_resolved.schema_.model_dump.return_value = {"fields": []}
        mock_resolved.values = {}

        mock_exp_row = MagicMock()
        mock_exp_row.name = "Greenfield"
        mock_exp_row.visibility = "shared"

        db = MagicMock()
        db.get.side_effect = [mock_endpoint, mock_exp_row]

        with (
            patch(
                "rhesis.backend.app.services.experiment.get_project",
                return_value=mock_project,
            ),
            patch(
                "rhesis.backend.app.services.experiment.resolve_parameters",
                return_value=mock_resolved,
            ),
            patch(
                "rhesis.backend.app.services.experiment.unwrap_parameter_values_for_wire",
                return_value={"model": "gpt-4o"},
            ),
        ):
            result = resolve_parameter_snapshot(
                db=db,
                endpoint_id=uuid.uuid4(),
                run_config=run_config,
                organization_id="org-1",
                user_id="user-1",
            )

        assert isinstance(result, ParameterSnapshot)
        assert result.experiment_id == exp_uuid
        config = result.run_config
        assert config["parameters_ref"] == run_config["parameters_ref"]
        assert config["parameter_experiment_id"] == str(exp_uuid)
        assert config["parameter_experiment_name"] == "Greenfield"
        assert config["parameter_experiment_visibility"] == "shared"
        assert config["parameter_version"] == "v_abc"
        assert config["parameters"] == {"model": "gpt-4o"}
        assert "parameter_source_environment" not in config


class TestExperimentSummary:
    """The summary reads the parameters the run resolved, from its run_config."""

    def test_summary_reads_from_run_config(self):
        exp_id = str(uuid.uuid4())
        attrs = {
            "parameter_experiment_id": exp_id,
            "parameter_experiment_name": "Greenfield",
            "parameter_version": "v_abc",
            "parameter_source_environment": "production",
            "parameter_experiment_visibility": "shared",
        }
        summary = experiment_summary_dict(attrs)
        assert summary == {
            "id": exp_id,
            "name": "Greenfield",
            "version": "v_abc",
            "source_environment": "production",
            "visibility": "shared",
        }

    def test_summary_is_none_without_experiment_id(self):
        assert experiment_summary_dict({"parameter_version": "v"}) is None

    def test_summary_is_none_for_empty_run_config(self):
        assert experiment_summary_dict(None) is None
        assert experiment_summary_dict({}) is None


class TestConnectorExecuteExtras:
    """connector_execute_extras emits both wire names."""

    def test_emits_both_parameters_and_experiment_parameters(self):
        attrs = {
            "parameters": {"model": "gpt-4o"},
            "parameter_experiment_id": str(uuid.uuid4()),
            "parameter_version": "v1",
            "parameter_source": "environment",
            "parameter_source_environment": "production",
        }
        extras = connector_execute_extras(attrs)
        assert extras["experiment_parameters"] == {"model": "gpt-4o"}
        assert extras["parameters"] == {"model": "gpt-4o"}

    def test_returns_empty_when_no_experiment(self):
        assert connector_execute_extras({}) == {}
        assert connector_execute_extras(None) == {}
