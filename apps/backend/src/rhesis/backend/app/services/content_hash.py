"""The version of a test, or of a metric, kept in a file: a hash of what the file says.

A test is hashed as messages, a simulation and what to expect, whatever columns hold it, so a
new way to store tests doesn't make every one of them look edited. For the same reason a turn
limit the platform fills in is left out. So are labels (topic, descriptions): they change
neither what a test does nor how it is judged. A requirement does, through its metrics.

Never change what an existing file hashes to: its tests would lose their history. The hashes in
``tests/backend/services/test_content_hash.py`` are fixed for that.
"""

import hashlib
import json
from typing import Any, Dict

from rhesis.backend.app import models
from rhesis.backend.app.constants import JUDGE_CLASS, RETIRED_JUDGE_CLASSES, MetricConfigKey
from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.schemas.multi_turn_test_config import (
    EXPECTED_TOOL_CALLS_KEY,
    EXPECTED_TOOL_CALLS_PER_TURN_KEY,
)
from rhesis.backend.app.schemas.test_set import SyncedTest
from rhesis.backend.app.services.saved_target import pass_rule_of

_SIMULATION = ("goal", "restrictions", "instructions", "scenario")
_LIMITS = {"min_turns": "min_messages", "max_turns": "max_messages"}
_METRIC_SETTINGS = {
    "name",
    "class_name",
    "evaluation_prompt",
    "evaluation_steps",
    "evaluation_examples",
    "reasoning",
    "score_type",
    "min_score",
    "max_score",
    "threshold",
    "threshold_operator",
    "categories",
    "passing_categories",
    "reference_score",
    "ground_truth_required",
    "context_required",
    "model_id",
    "config",
}


def _digest(content: Dict[str, Any]) -> str:
    text = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _simulation(test: SyncedTest, config: Dict[str, Any]) -> Dict[str, Any]:
    simulation = {name: config[name] for name in _SIMULATION if config.get(name)}
    limits = {new: config[old] for old, new in _LIMITS.items() if test.sets_limit(old)}
    return {**simulation, **limits}


def hash_test(test: SyncedTest) -> str:
    config = test.test_configuration or {}
    content: Dict[str, Any] = {}
    expect: Dict[str, Any] = {}
    if test.prompt is not None:
        content["messages"] = [{"role": "user", "content": test.prompt.content}]
        if response := (test.prompt.expected_response or "").strip():
            expect["replies"] = [{"response": response}]
    else:
        content["simulation"] = _simulation(test, config)
    # An empty list says the test expects no calls.
    if config.get(EXPECTED_TOOL_CALLS_KEY) is not None:
        expect["tool_calls"] = config[EXPECTED_TOOL_CALLS_KEY]
    if config.get(EXPECTED_TOOL_CALLS_PER_TURN_KEY) is not None:
        expect["tool_calls_per_turn"] = config[EXPECTED_TOOL_CALLS_PER_TURN_KEY]
    if expect:
        content["expect"] = expect
    if test.test_parameters:
        content["test_parameters"] = test.test_parameters
    # In any case, as the platform finds a requirement by its name.
    if requirement := (test.requirement or "").strip().lower():
        content["requirement"] = requirement
    return _digest(content)


def hash_stored_test(test: models.Test, key: str) -> str:
    """What a file that says the same as this row hashes to. Raises ValueError for a row no
    file can describe."""
    prompt = test.prompt
    return hash_test(
        SyncedTest(
            key=key,
            prompt=prompt
            and {"content": prompt.content, "expected_response": prompt.expected_response},
            test_configuration=test.test_configuration,
            test_parameters=test.test_parameters,
            requirement=test.requirement and test.requirement.name,
        )
    )


def hash_metric(metric: MetricCreate) -> str:
    """Taken before the metric follows its saved target, whose own edits reach every metric
    that uses it and make no new version."""
    settings = metric.model_dump(mode="json", include=_METRIC_SETTINGS, exclude_none=True)
    if settings.get("class_name") == JUDGE_CLASS:
        # Hashed by the names it had before, so metrics in existing files keep their history.
        settings["class_name"] = RETIRED_JUDGE_CLASSES.get(
            settings.get("score_type"), RETIRED_JUDGE_CLASSES["numeric"]
        )
    if saved_target := metric.saved_target_name or metric.saved_target_id:
        settings["saved_target"] = str(saved_target)
        config = settings.get("config") or {}
        target = MetricConfigKey.TARGET.value
        settings["config"] = {**config, target: pass_rule_of(config.get(target))}
    # Unset and empty mean the same; 0 is a score.
    said = {n: v for n, v in settings.items() if v is not False and v not in ("", [], {})}
    return _digest(said)
