"""Tests for a run's own settings, ``test_run.run_config``.

The invariant under test: a run carries a copy of the settings it executes with, so a later
change to the request or schedule it came from can't change what it reports or runs.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rhesis.backend.app.services.run_config import (
    RunConfigKey,
    build_parameters_ref,
    build_run_config,
    only_test_ids,
    record_resolved_evaluation_model,
    run_config_of,
)


class TestBuildRunConfig:
    def test_empty_request_gives_empty_settings(self):
        assert build_run_config() == {}

    def test_keeps_execution_options_including_false(self):
        """`run_preflight_checks: False` is the whole point; it must not be dropped."""
        config = build_run_config(
            execution_options={"execution_mode": "Sequential", "run_preflight_checks": False}
        )

        assert config == {"execution_mode": "Sequential", "run_preflight_checks": False}

    def test_tag_filter_comes_from_its_own_argument_not_the_options(self):
        config = build_run_config(execution_options={"tests_tagged": ["stale"]})
        assert RunConfigKey.TESTS_TAGGED.value not in config

        config = build_run_config(tests_tagged=["smoke"], tests_tagged_match="all")
        assert config == {"tests_tagged": ["smoke"], "tests_tagged_match": "all"}

    def test_tag_match_takes_an_enum_value(self):
        match = SimpleNamespace(value="any")
        config = build_run_config(tests_tagged=("smoke",), tests_tagged_match=match)

        assert config["tests_tagged_match"] == "any"

    def test_tag_match_without_tags_is_left_out(self):
        assert build_run_config(tests_tagged_match="all") == {}

    def test_ids_are_stored_as_strings(self):
        execution_model_id, evaluation_model_id = uuid.uuid4(), uuid.uuid4()
        config = build_run_config(
            execution_model_id=execution_model_id, evaluation_model_id=evaluation_model_id
        )

        assert config == {
            "execution_model_id": str(execution_model_id),
            "evaluation_model_id": str(evaluation_model_id),
        }

    def test_reference_run_marks_a_rescore(self):
        reference = uuid.uuid4()
        config = build_run_config(reference_test_run_id=reference)

        assert config == {"reference_test_run_id": str(reference), "is_rescore": True}

    def test_metrics_source_and_parameters_ref(self):
        metrics = [{"id": "m1", "name": "Metric"}]
        config = build_run_config(
            metrics=metrics,
            metrics_source="test_set",
            parameters_ref={"experiment_id": "e1"},
        )

        assert config == {
            "metrics": metrics,
            "metrics_source": "test_set",
            "parameters_ref": {"experiment_id": "e1"},
        }

    def test_options_are_copied_not_shared(self):
        """Changing the request afterwards must not reach through into the run."""
        options = {"execution_mode": "Parallel"}
        config = build_run_config(execution_options=options)

        options["execution_mode"] = "Sequential"

        assert config["execution_mode"] == "Parallel"


class TestBuildParametersRef:
    def test_empty(self):
        assert build_parameters_ref() == {}

    def test_strips_version_and_drops_blank(self):
        experiment_id = uuid.uuid4()
        assert build_parameters_ref(experiment_id, " v2 ", "staging") == {
            "experiment_id": str(experiment_id),
            "version": "v2",
            "environment": "staging",
        }
        assert build_parameters_ref(version="   ") == {}


class TestReadingRunConfig:
    @pytest.mark.parametrize("value", [None, "not a dict", []])
    def test_run_config_of_falls_back_to_empty(self, value):
        assert run_config_of(SimpleNamespace(run_config=value)) == {}

    def test_only_test_ids(self):
        ids = [uuid.uuid4(), uuid.uuid4()]
        run = SimpleNamespace(run_config={"only_test_ids": [str(i) for i in ids]})

        assert only_test_ids(run) == set(ids)

    def test_only_test_ids_absent_means_every_test(self):
        assert only_test_ids(SimpleNamespace(run_config={})) is None
        assert only_test_ids(SimpleNamespace(run_config={"only_test_ids": []})) is None


class TestRecordResolvedEvaluationModel:
    def _run(self, run_config=None):
        return SimpleNamespace(id=uuid.uuid4(), run_config=run_config)

    def test_writes_the_name_into_the_run_config(self):
        session = Mock()
        test_run = self._run({"execution_mode": "Parallel"})

        record_resolved_evaluation_model(session, test_run=test_run, model_name="gpt-4o")

        assert test_run.run_config == {
            "execution_mode": "Parallel",
            "evaluation_model_name": "gpt-4o",
        }
        session.commit.assert_called_once()

    def test_creates_the_settings_when_the_run_has_none(self):
        test_run = self._run()

        record_resolved_evaluation_model(Mock(), test_run=test_run, model_name="gpt-4o")

        assert test_run.run_config == {"evaluation_model_name": "gpt-4o"}

    def test_reassigns_rather_than_mutating(self):
        """A JSONB column only notices a new value, not an in-place change."""
        original = {"execution_mode": "Parallel"}
        test_run = self._run(original)

        record_resolved_evaluation_model(Mock(), test_run=test_run, model_name="gpt-4o")

        assert test_run.run_config is not original
        assert original == {"execution_mode": "Parallel"}

    def test_no_name_is_a_no_op(self):
        session = Mock()
        test_run = self._run({"execution_mode": "Parallel"})

        record_resolved_evaluation_model(session, test_run=test_run, model_name=None)

        assert test_run.run_config == {"execution_mode": "Parallel"}
        session.commit.assert_not_called()

    def test_skips_the_write_when_the_name_is_unchanged(self):
        """Both execution paths may reach this; the second one should not write again."""
        session = Mock()
        test_run = self._run({"evaluation_model_name": "gpt-4o"})

        record_resolved_evaluation_model(session, test_run=test_run, model_name="gpt-4o")

        session.commit.assert_not_called()

    def test_a_failure_does_not_stop_the_run(self):
        session = Mock()
        session.commit.side_effect = RuntimeError("db down")

        record_resolved_evaluation_model(session, test_run=self._run(), model_name="gpt-4o")
