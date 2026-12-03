"""TestRun.experiment_summary reads the parameters a run resolved from its run_config."""

from rhesis.sdk.entities.test_run import TestRun


def test_reads_the_resolved_parameters():
    run = TestRun(
        run_config={
            "parameter_experiment_id": "exp-1",
            "parameter_version": "v2",
            "parameter_source": "label",
            "parameter_source_environment": "production",
            "parameter_experiment_name": "Greenfield",
            "parameters": {"model": "gpt-4o"},
        }
    )
    assert run.experiment_summary == {
        "experiment_id": "exp-1",
        "version": "v2",
        "source": "environment",
        "source_environment": "production",
        "experiment_name": "Greenfield",
        "parameters": {"model": "gpt-4o"},
    }


def test_none_without_an_experiment():
    assert TestRun(run_config={"execution_mode": "Parallel"}).experiment_summary is None
    assert TestRun().experiment_summary is None
