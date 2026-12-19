"""Hold the agent's actions against the plan it saved.

The plan is a contract. The LLM writes it, the user approves it, and the
execution phase is meant to carry it out. Two things go wrong with that, and
they need different answers.

A *substitution* is a call whose arguments contradict the plan: a metric
created under a name nobody agreed to, a set of conversations generated as
questions. The plan and the arguments are both in hand at that moment, so
it is caught before the write lands.

A *shortfall* is a set that ends up smaller than planned. It can only be seen
afterwards, from the count the write reported, so it is recorded as it
happens and rendered into the plan the next prompt shows.

Neither check goes through the LLM. Both compare recorded values in Python
and hand back a finished verdict, so a divergence cannot be talked away --
the lesson of issues #2402 and #2516.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Sequence

from pydantic import ValidationError

from rhesis.sdk.agents.architect.plan import (
    ArchitectPlan,
    MetricSpec,
    class_default_target,
)
from rhesis.sdk.agents.architect.tool_registry import PlanCategory
from rhesis.sdk.metrics.conditions import Condition, ConditionOp, SpecialField, number, text
from rhesis.sdk.metrics.targets import (
    ON,
    Aggregation,
    Refinement,
    Target,
    TargetKind,
    UnsupportedTarget,
)
from rhesis.sdk.synthesizers.content import Content

# The writers that build a test set out of tests written in the call.
BULK_WRITERS = ("create_test_set_bulk", "add_tests_bulk")

# The create_metric arguments that make a metric follow a saved target.
SAVED_TARGET_NAME_ARG = "saved_target_name"
SAVED_TARGET_ID_ARG = "saved_target_id"

_CATEGORY_LABEL: Dict[PlanCategory, str] = {
    PlanCategory.REQUIREMENT: "requirement",
    PlanCategory.METRIC: "metric",
    PlanCategory.TEST_SET: "test set",
}


def _unique(names: Sequence[str]) -> List[str]:
    """De-duplicate case-insensitively, keeping the first spelling and order."""
    seen: set = set()
    out: List[str] = []
    for name in names:
        if not name:
            continue
        key = name.lower()
        if key not in seen:
            seen.add(key)
            out.append(name)
    return out


def planned_names(plan: ArchitectPlan, category: PlanCategory) -> List[str]:
    """Every name the plan offers for a category.

    A requirement or metric can be named in a mapping, or in a test set's
    requirement list, without having a spec entry of its own -- the plan
    validator does not require one. Creating it is then squarely in line with
    the plan, so collecting from everywhere the plan mentions a name keeps the
    guard off legitimate work.
    """
    if category == PlanCategory.REQUIREMENT:
        names = [spec.name for spec in plan.requirements]
        names += [mapping.requirement for mapping in plan.requirement_metric_mappings]
        for test_set in plan.test_sets:
            names += test_set.requirements
        return _unique(names)

    if category == PlanCategory.METRIC:
        names = [spec.name for spec in plan.metrics]
        for mapping in plan.requirement_metric_mappings:
            names += mapping.metrics
        return _unique(names)

    if category == PlanCategory.TEST_SET:
        return _unique([spec.name for spec in plan.test_sets])

    return []


def find_by_name(items: Sequence[Any], name: Any) -> Optional[Any]:
    """The spec with this name, matched case-insensitively."""
    if not isinstance(name, str) or not name:
        return None
    for item in items:
        if item.name.lower() == name.lower():
            return item
    return None


def check_name(plan: ArchitectPlan, category: PlanCategory, name: Any) -> Optional[str]:
    """Reject a create call for something the plan never mentions."""
    label = _CATEGORY_LABEL.get(category)
    if label is None or not isinstance(name, str) or not name:
        return None

    candidates = planned_names(plan, category)
    if any(candidate.lower() == name.lower() for candidate in candidates):
        return None

    listed = ", ".join(f"'{candidate}'" for candidate in candidates) if candidates else "none"
    return (
        f"{label.capitalize()} name '{name}' does not match anything in the "
        f"saved plan. Planned {label}s: {listed}. Use the planned name. If "
        f"the user has genuinely asked for something new, call save_plan "
        f"first so the plan and the work stay the same thing."
    )


def _test_content(test: Any) -> Optional[Content]:
    """Whether one written test is a question or a conversation. A simulated test is a
    conversation, and so is one of several turns, given history included."""
    if not isinstance(test, dict):
        return None
    turns = test.get("turns")
    if test.get("simulation") is not None or (isinstance(turns, list) and len(turns) > 1):
        return Content.CONVERSATIONS
    return Content.QUESTIONS if "turns" in test or "simulation" in test else None


def sent_content(tool_name: str, arguments: Dict[str, Any]) -> Optional[Content]:
    """What a test-set write builds: its ``content``, or what its written tests are."""
    if tool_name == "generate_test_set":
        try:
            return Content(arguments.get("content", Content.QUESTIONS))
        except ValueError:
            return None
    if tool_name not in BULK_WRITERS or not isinstance(arguments.get("tests"), list):
        return None
    kinds = {kind for kind in map(_test_content, arguments["tests"]) if kind is not None}
    if len(kinds) > 1:
        return Content.BOTH
    return next(iter(kinds), None)


def check_test_set_shape(
    plan: ArchitectPlan,
    tool_name: str,
    arguments: Dict[str, Any],
    name: Optional[str] = None,
) -> Optional[str]:
    """Reject a test set being built with other content than the plan called for.

    ``name`` is the set's planned name, for ``add_tests_bulk``, which names only its id.
    """
    spec = find_by_name(plan.test_sets, name or arguments.get("name"))
    sent = sent_content(tool_name, arguments)
    if spec is None or sent is None or sent is spec.content:
        return None
    # A set of both is built in batches, and a batch may hold only one kind.
    if spec.content is Content.BOTH and tool_name in BULK_WRITERS:
        return None

    return (
        f"Test set '{spec.name}' is planned as {spec.content.value} but this call "
        f"builds {sent.value}, which is not the set the user approved. Send the "
        f"planned content, or call save_plan first."
    )


# A one-value choice means the same as the plain comparison.
_ONE_OF = {ConditionOp.IN: ConditionOp.EQ, ConditionOp.NOT_IN: ConditionOp.NE}


def _sorted_by_text(values: List[Any]) -> List[Any]:
    return sorted(values, key=lambda value: json.dumps(value, sort_keys=True, default=str))


def _canonical_value(value: Any, field: str) -> Any:
    """A value as matching compares it: 200 and "200" are one number, and a status is the
    same in any case."""
    as_number = number(value)
    if as_number is not None:
        return as_number
    as_text = text(value)
    return as_text.lower() if field == SpecialField.STATUS else as_text


def _canonical_condition(condition: Condition) -> Dict[str, Any]:
    op, value = condition.op, condition.value
    if isinstance(value, list):
        values = {json.dumps(_canonical_value(v, condition.field)): v for v in value}
        value = _sorted_by_text([json.loads(key) for key in values])
        if op in _ONE_OF and len(value) == 1:
            op, value = _ONE_OF[op], value[0]
    elif value is not None and op not in (ConditionOp.CONTAINS, ConditionOp.MATCHES):
        value = _canonical_value(value, condition.field)
    return {"field": condition.field, "op": op.value, "value": value}


def _canonical(target: Target) -> Dict[str, Any]:
    """The expanded target with its conditions in a fixed order, so a preset and its span
    form, or the same conditions written in another order, compare equal."""
    config = target.expand().to_config()
    where = config.get(Refinement.WHERE)
    if where:
        conditions = [_canonical_condition(c) for c in target.expand().where]
        config[Refinement.WHERE] = _sorted_by_text(conditions)
    return config


def _sent_target(arguments: Dict[str, Any]) -> Optional[Target]:
    """The target a create call stores, or None when the call's target isn't one the
    server would accept (that refusal is the server's, with its own message)."""
    config = arguments.get("config")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        return None
    sent = config.get("target")
    if sent is None:
        # The server stores the class's own default: a run for Tool Call Trajectory, a
        # conversation for Goal Achievement, each turn for a custom judge.
        return Target(on=class_default_target(arguments.get("class_name")) or TargetKind.TURN)
    try:
        return Target.coerce(sent)
    except (ValidationError, UnsupportedTarget, TypeError):
        return None


# The parts of a target describe() puts in words; the rest is read and the pass rule.
_DESCRIBED = frozenset({ON, Refinement.NAME, Refinement.WITHIN, Refinement.WHERE})


def _target_differences(planned: Dict[str, Any], sent: Dict[str, Any]) -> List[str]:
    """The differing parts describe() leaves out: what is read, and how verdicts combine."""
    differing = {
        field
        for field in (set(planned) | set(sent)) - _DESCRIBED
        if planned.get(field) != sent.get(field)
    }
    differences = []
    if Refinement.READ in differing:
        differences.append("what the metric reads")
    if differing - {Refinement.READ}:
        differences.append("how the verdicts combine")
    return differences


def _check_target(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    sent = _sent_target(arguments)
    if sent is None:
        return None
    planned_form, sent_form = _canonical(spec.target), _canonical(sent)
    if planned_form == sent_form:
        return None
    planned_words, sent_words = spec.target.describe(), sent.describe()
    has_target = isinstance(arguments.get("config"), dict) and "target" in arguments["config"]
    how = "sends a target that judges" if has_target else "sends no target, so it judges"
    problem = (
        f"Metric '{spec.name}' is planned to judge {planned_words}, but this call "
        f"{how} {sent_words}."
    )
    if planned_words == sent_words:
        differing = _target_differences(planned_form, sent_form) or ["its conditions"]
        problem += f" The two differ in {' and '.join(differing)}."
    return (
        f"{problem} The target decides what the metric judges and which tests it runs "
        f'on. Send config {{"target": {json.dumps(spec.target.to_config())}}}, or call '
        f"save_plan."
    )


def _sent_saved_target(arguments: Dict[str, Any]) -> Optional[str]:
    """The saved target a create call follows: its name, "" when only an id is sent, or None
    when it follows none."""
    name = arguments.get(SAVED_TARGET_NAME_ARG)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return "" if arguments.get(SAVED_TARGET_ID_ARG) is not None else None


def _check_pass_rule(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    # The server takes only the pass rule from a target sent with a saved target.
    sent = _sent_target(arguments)
    planned = spec.target
    planned_rule_parts = (planned.aggregate, planned.min_share)
    if sent is None:
        # A target that can't be read; the server refuses it, so only a planned rule is flagged.
        if planned.aggregate is Aggregation.ALL:
            return None
    elif (sent.aggregate, sent.min_share) == planned_rule_parts:
        return None
    planned_rule = planned.describe_pass_rule() or "the default pass rule"
    sent_rule = (sent.describe_pass_rule() if sent else None) or "the default pass rule"
    return (
        f"Metric '{spec.name}' is planned with the pass rule \"{planned_rule}\" but this call "
        f'sends "{sent_rule}". Send the planned aggregate and min_share in config.target, or '
        f"call save_plan."
    )


def _check_saved_target(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    """A metric planned on a saved target follows it, and one planned with its own target
    doesn't: the saved definition replaces whatever conditions the call sends."""
    sent = _sent_saved_target(arguments)
    planned = spec.saved_target
    if planned is None:
        if sent is None:
            return _check_target(spec, arguments)
        following = f"the saved target '{sent}'" if sent else "a saved target"
        return (
            f"Metric '{spec.name}' is planned to judge {spec.target.describe()} with its own "
            f"target, but this call follows {following}, whose conditions replace it. Leave "
            f"out saved_target_name and saved_target_id, or call save_plan with saved_target "
            f"set."
        )
    # Exact: the platform matches saved target names exactly.
    if sent is None or (sent and sent != planned.strip()):
        how = f"follows the saved target '{sent}'" if sent else "sends no saved_target_name"
        return (
            f"Metric '{spec.name}' is planned to follow the saved target '{planned}', but this "
            f'call {how}. Send saved_target_name "{planned}", or call save_plan.'
        )
    return _check_pass_rule(spec, arguments)


def _check_rule(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    if spec.rule is None:
        return None
    sent = arguments.get("class_name")
    if sent == spec.rule:
        return None
    return (
        f"Metric '{spec.name}' is planned as a {spec.rule} rule but this call "
        f"{'sends class_name ' + repr(sent) if sent else 'sends no class_name'}. A rule needs "
        f'class_name "{spec.rule}", metric_type "rule" and backend_type "rhesis", with its '
        f"settings in config. Send them, or call save_plan."
    )


def _check_threshold(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    if "threshold" not in arguments:
        return None
    sent = arguments["threshold"]
    if isinstance(sent, bool) or not isinstance(sent, (int, float)):
        return None
    if math.isclose(float(sent), float(spec.threshold), rel_tol=1e-9, abs_tol=1e-9):
        return None
    return (
        f"Metric '{spec.name}' is planned with threshold {spec.threshold} but "
        f"this call sends {sent}. That is the line between pass and fail. "
        f"Send the planned threshold, or call save_plan first."
    )


def _check_threshold_operator(spec: MetricSpec, arguments: Dict[str, Any]) -> Optional[str]:
    if "threshold_operator" not in arguments:
        return None
    sent = arguments["threshold_operator"]
    if not isinstance(sent, str) or sent == spec.threshold_operator:
        return None
    return (
        f"Metric '{spec.name}' is planned with threshold_operator "
        f"'{spec.threshold_operator}' but this call sends '{sent}'. That "
        f"reverses which side of the threshold passes. Send the planned "
        f"operator, or call save_plan first."
    )


def check_metric_shape(plan: ArchitectPlan, arguments: Dict[str, Any]) -> Optional[str]:
    """Reject a metric whose scoring differs from the planned one.

    Only fields the call actually carries are compared. A plan field left at
    its default says nothing about a call that omits it, and treating that as
    a mismatch would fire on ordinary work until nobody read the warnings.
    """
    spec = find_by_name(plan.metrics, arguments.get("name"))
    if spec is None:
        return None

    for problem in (
        _check_rule(spec, arguments),
        _check_saved_target(spec, arguments),
        _check_threshold(spec, arguments),
        _check_threshold_operator(spec, arguments),
    ):
        if problem:
            return problem
    return None


def tests_written(data: Any) -> Optional[int]:
    """How many tests a bulk write reported creating.

    Both bulk writers answer in ``total_tests``. Anything else -- an error
    body, a shape change -- reads as "unknown" rather than as zero, because
    recording a zero would invent a shortfall that did not happen.
    """
    if not isinstance(data, dict):
        return None
    value = data.get("total_tests")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def apply_observed_counts(plan: ArchitectPlan, observed: Dict[str, int]) -> None:
    """Copy the counts seen this session onto the matching plan specs.

    ``actual_tests`` is internal, so ``save_plan`` strips it and the LLM's
    payload restores the default. The counts are kept outside the plan and
    written back here, the same way ``completed`` is recovered by
    ``_reconcile_plan_with_session_evidence``.
    """
    for spec in plan.test_sets:
        count = observed.get(spec.name.lower())
        if count is not None:
            spec.actual_tests = count


def shortfall_lines(plan: ArchitectPlan) -> List[str]:
    """One line per test set that came up short, for the progress summary."""
    lines: List[str] = []
    for spec in plan.test_sets:
        missing = spec.shortfall()
        if missing is not None:
            lines.append(f"'{spec.name}' has {spec.actual_tests} of {spec.num_tests} planned tests")
    return lines


__all__ = [
    "BULK_WRITERS",
    "apply_observed_counts",
    "check_metric_shape",
    "check_name",
    "check_test_set_shape",
    "find_by_name",
    "planned_names",
    "sent_content",
    "shortfall_lines",
    "tests_written",
]
