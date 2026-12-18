"""The settings a test run executes with, stored on the run as ``test_run.run_config``.

A run gets its own copy when it is created (from the request, a schedule, or the run it
repeats) and the worker reads only that copy, so editing a schedule never changes a run
already queued or finished.
"""

import logging
import uuid
from enum import Enum
from typing import Any, Dict, Optional, Sequence

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class RunConfigKey(str, Enum):
    EXECUTION_MODE = "execution_mode"
    METRICS = "metrics"
    METRICS_SOURCE = "metrics_source"
    EXECUTION_MODEL_ID = "execution_model_id"
    EVALUATION_MODEL_ID = "evaluation_model_id"
    EVALUATION_MODEL_NAME = "evaluation_model_name"
    TESTS_TAGGED = "tests_tagged"
    TESTS_TAGGED_MATCH = "tests_tagged_match"
    PARAMETERS_REF = "parameters_ref"
    ONLY_TEST_IDS = "only_test_ids"
    # How many times the run plays each test.
    REPEATS = "repeats"
    # The probes a ``rhesis run`` reads around each test (services/dev_run/effects.py).
    PROBES = "probes"
    # Origin, work and code version of a ``rhesis run`` (services/dev_run/origin.py).
    DEV_RUN = "dev_run"
    # What a re-score judges again: a source run or a production window (services/rescore.py).
    RESCORE = "rescore"
    # What parameters_ref resolved to when the run was created.
    PARAMETERS = "parameters"
    PARAMETER_VERSION = "parameter_version"
    PARAMETER_EXPERIMENT_ID = "parameter_experiment_id"
    PARAMETER_SOURCE = "parameter_source"
    PARAMETER_SOURCE_ENVIRONMENT = "parameter_source_environment"
    PARAMETER_SCHEMA = "parameter_schema"
    PARAMETER_EXPERIMENT_NAME = "parameter_experiment_name"
    PARAMETER_EXPERIMENT_VISIBILITY = "parameter_experiment_visibility"


RESOLVED_PARAMETER_KEYS = tuple(
    key.value
    for key in RunConfigKey
    if key.value.startswith("parameter") and key is not RunConfigKey.PARAMETERS_REF
)


def build_parameters_ref(
    experiment_id: Any = None, version: str | None = None, environment: str | None = None
) -> dict[str, str]:
    """The experiment, version and environment a run resolves its parameters from."""
    parameters_ref = {}
    if experiment_id is not None:
        parameters_ref["experiment_id"] = str(experiment_id)
    if version and str(version).strip():
        parameters_ref["version"] = str(version).strip()
    if environment is not None:
        parameters_ref["environment"] = str(environment)
    return parameters_ref


def build_run_config(
    *,
    execution_options: Optional[Dict[str, Any]] = None,
    metrics: Optional[list] = None,
    metrics_source: Optional[str] = None,
    tests_tagged: Sequence[str] = (),
    tests_tagged_match: Any = None,
    execution_model_id: Any = None,
    evaluation_model_id: Any = None,
    parameters_ref: Optional[Dict[str, str]] = None,
    only_test_ids: Sequence[Any] = (),
) -> Dict[str, Any]:
    """One run's settings. Keys whose value is empty are left out."""
    config: Dict[str, Any] = {
        k: v for k, v in (execution_options or {}).items() if k != RunConfigKey.TESTS_TAGGED
    }
    if tests_tagged:
        config[RunConfigKey.TESTS_TAGGED.value] = list(tests_tagged)
        if tests_tagged_match is not None:
            config[RunConfigKey.TESTS_TAGGED_MATCH.value] = str(
                getattr(tests_tagged_match, "value", tests_tagged_match)
            )
    if metrics:
        config[RunConfigKey.METRICS.value] = metrics
    if metrics_source:
        config[RunConfigKey.METRICS_SOURCE.value] = metrics_source
    if execution_model_id:
        config[RunConfigKey.EXECUTION_MODEL_ID.value] = str(execution_model_id)
    if evaluation_model_id:
        config[RunConfigKey.EVALUATION_MODEL_ID.value] = str(evaluation_model_id)
    if parameters_ref:
        config[RunConfigKey.PARAMETERS_REF.value] = parameters_ref
    if only_test_ids:
        config[RunConfigKey.ONLY_TEST_IDS.value] = sorted({str(i) for i in only_test_ids})
    return config


def run_parameters(test_run) -> Dict[str, Any]:
    """The experiment parameter values the run resolved; empty when it has none."""
    if test_run is None:
        return {}
    return run_config_of(test_run).get(RunConfigKey.PARAMETERS.value) or {}


def run_config_of(test_run) -> Dict[str, Any]:
    return test_run.run_config if isinstance(test_run.run_config, dict) else {}


def only_test_ids(test_run) -> Optional[set[uuid.UUID]]:
    """The tests a run is limited to (chosen, or its failures), ``None`` for every test."""
    ids = run_config_of(test_run).get(RunConfigKey.ONLY_TEST_IDS.value)
    return {uuid.UUID(str(i)) for i in ids} if ids else None


def record_resolved_evaluation_model(
    session: Session, *, test_run, model_name: Optional[str]
) -> None:
    """Record the evaluation model the run actually resolved, by name, for its Configuration tab.

    Called once per run right after resolution. Best-effort: a run must still execute if
    this fails.
    """
    if not model_name:
        return
    try:
        run_config = dict(run_config_of(test_run))
        if run_config.get(RunConfigKey.EVALUATION_MODEL_NAME.value) == model_name:
            return
        run_config[RunConfigKey.EVALUATION_MODEL_NAME.value] = model_name
        test_run.run_config = run_config
        # Commits the caller's shared session; both call sites reach here right after
        # update_test_run_start, which commits the same way (expire_on_commit is off).
        session.commit()
    except Exception:
        logger.warning(
            "Failed to record resolved evaluation model for test run %s",
            getattr(test_run, "id", "?"),
            exc_info=True,
        )
