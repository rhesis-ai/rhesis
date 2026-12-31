"""Checks on what ``Metric(...)`` is given, reported together and in plain words."""

import math
import warnings
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from rhesis.sdk.metrics.constants import VALID_OPERATORS_BY_SCORE_TYPE, ThresholdOperator

#: For ``warnings.warn``, to point at the caller's code.
SDK_FILES = (str(Path(__file__).parents[1]),)

_CATEGORY_SETTINGS = ("categories", "passing_categories")
_RANGE = ("min_score", "max_score")
_NUMBERS = (*_RANGE, "threshold")
_SCORE_SETTINGS = (*_NUMBERS, "threshold_operator")
_REQUIRED_TEXT = ("name", "evaluation_prompt")
OPTIONAL_TEXT = (
    "description",
    "evaluation_steps",
    "reasoning",
    "evaluation_examples",
    "explanation",
)

#: What the platform and its tools call a setting, and what to write here.
_PLATFORM_SETTINGS = {
    "ground_truth_required": " Did you mean 'requires_ground_truth'?",
    "config": " Give target and judge_input as settings of the metric itself.",
}

_EXAMPLE = 'categories=["clear", "unclear"], passing_categories=["clear"]'


def did_you_mean(given: Any, choices: Iterable[str]) -> str:
    by_lower = {choice.strip().lower(): choice for choice in choices}
    close = get_close_matches(str(given).strip().lower(), by_lower, n=1, cutoff=0.75)
    return f" Did you mean {by_lower[close[0]]!r}?" if close else ""


def check_names(args: tuple, kwargs: Dict[str, Any], known: Iterable[str]) -> None:
    """Refuse settings given by position, unknown ones and missing ones (TypeError)."""
    known = list(known)
    if args:
        raise TypeError('Give Metric its settings by name, such as Metric(name="Clarity", ...)')
    problems = [
        f"Metric has no setting {key!r}.{_PLATFORM_SETTINGS.get(key) or did_you_mean(key, known)}"
        for key in kwargs
        if key not in known
    ]
    problems += [f"Metric needs {key!r}." for key in _REQUIRED_TEXT if key not in kwargs]
    if problems:
        raise TypeError(" ".join(problems))


def answers_by_category(settings: Dict[str, Any]) -> bool:
    return any(key in settings for key in _CATEGORY_SETTINGS)


def check_settings(settings: Dict[str, Any]) -> None:
    """Raise one ValueError that lists everything wrong with ``settings``."""
    _refuse(settings.get("name"), "created", _problems(settings))
    _warn_when_it_cannot_fail(settings)
    if "trace_text_max_chars" in settings and settings.get("judge_input") != "trace":
        warnings.warn(
            f"Metric {settings['name']!r} doesn't read the trace, so trace_text_max_chars does "
            'nothing. Add judge_input="trace" to read it.',
            skip_file_prefixes=SDK_FILES,
        )


def check_changes(name: Any, before: Dict[str, Any], after: Dict[str, Any]) -> None:
    """Refuse a change that breaks a metric. What was already wrong with it doesn't stop
    other changes: an older metric may break a rule that is newer than it."""
    old = _problems(before)
    _refuse(name, "changed", [problem for problem in _problems(after) if problem not in old])


def _refuse(name: Any, action: str, problems: List[str]) -> None:
    if problems:
        listed = "\n".join(f"  - {problem}" for problem in problems)
        raise ValueError(f"Metric {name!r} can't be {action}:\n{listed}")


def _problems(settings: Dict[str, Any]) -> List[str]:
    return [
        *_text_problems(settings),
        *_answer_problems(settings),
        *_reading_problems(settings),
        *_name_problems(settings),
    ]


def _name_problems(settings: Dict[str, Any]) -> Iterator[str]:
    from rhesis.sdk.metrics.mentions import MENTIONING_TEXT, mention_problems

    yield from mention_problems(settings.get(key) for key in MENTIONING_TEXT)


def _text_problems(settings: Dict[str, Any]) -> Iterator[str]:
    for key in _REQUIRED_TEXT:
        value = settings.get(key)
        if not isinstance(value, str) or not value.strip():
            yield f"{key} must be text and can't be empty, not {value!r}"
    for key in OPTIONAL_TEXT:
        if key in settings and not isinstance(settings[key], str):
            yield f"{key} must be text, not {settings[key]!r}"


def _answer_problems(settings: Dict[str, Any]) -> Iterator[str]:
    by_category = answers_by_category(settings)
    by_score = any(key in settings for key in _SCORE_SETTINGS)
    if by_category and by_score:
        yield (
            "it answers with either categories or a score. Give categories and "
            "passing_categories, or min_score, max_score and threshold, not both"
        )
    elif by_category:
        yield from _category_problems(settings)
        yield from _score_type_problems(settings, "categorical")
    elif by_score:
        yield from _score_problems(settings)
        yield from _score_type_problems(settings, "numeric")
    else:
        yield (
            f"say how it answers. Give {_EXAMPLE}, or for a score, min_score, max_score and "
            "threshold"
        )


def _score_type_problems(settings: Dict[str, Any], described: str) -> Iterator[str]:
    given = settings.get("score_type")
    if given is not None and getattr(given, "value", given) != described:
        yield f"score_type is {given!r}, but the other settings describe a {described} metric"


def _category_problems(settings: Dict[str, Any]) -> Iterator[str]:
    categories = settings.get("categories")
    if not isinstance(categories, (list, tuple)) or not all(_is_word(c) for c in categories):
        yield f"categories must be a list of texts, such as {_EXAMPLE}; got {categories!r}"
        return
    if len(categories) < 2:
        yield f"categories needs at least 2 answers to choose from, not {list(categories)}"
    if len({c.strip().lower() for c in categories}) < len(categories):
        yield f"categories holds the same answer twice: {list(categories)}"

    passing = _as_list(settings.get("passing_categories"))
    if not passing:
        yield f"passing_categories must say which of {list(categories)} pass"
        return
    for value in passing:
        if value not in categories:
            hint = did_you_mean(value, categories)
            yield f"passing category {value!r} is not one of {list(categories)}.{hint}"


def _is_word(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def _score_problems(settings: Dict[str, Any]) -> Iterator[str]:
    wrong = [key for key in _NUMBERS if key in settings and not _is_number(settings[key])]
    for key in wrong:
        yield f"{key} must be a number, not {settings[key]!r}"
    operators = [op.value for op in VALID_OPERATORS_BY_SCORE_TYPE["numeric"]]
    operator = settings.get("threshold_operator")
    if operator is not None:
        if getattr(operator, "value", operator) not in operators:
            yield f"threshold_operator must be one of {', '.join(operators)}, not {operator!r}"
            return
        if "threshold" not in settings:
            yield "threshold_operator needs a threshold to compare the score with"
    if not wrong:
        yield from _range_problems(settings, operator)


def _is_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # a whole number too large to store
        return False


def _range_problems(settings: Dict[str, Any], operator: Any) -> Iterator[str]:
    missing = [key for key in _RANGE if key not in settings]
    if len(missing) == 1:
        yield f"give {missing[0]} too: the lowest and highest score go together"
        return
    low, high = settings.get("min_score", 0), settings.get("max_score", 1)
    if low >= high:
        yield f"min_score ({low}) must be below max_score ({high})"
        return
    threshold = settings.get("threshold")
    if threshold is None:
        return
    if not low <= threshold <= high:
        default = " Without min_score and max_score, scores run from 0 to 1." if missing else ""
        yield f"threshold must be between {low} and {high}, not {threshold}.{default}"
    elif (operator, threshold) in (
        (ThresholdOperator.GREATER_THAN, high),
        (ThresholdOperator.LESS_THAN, low),
    ):
        sign = getattr(operator, "value", operator)
        yield f"no score from {low} to {high} is {sign} {threshold}, so it could never pass"


def _reading_problems(settings: Dict[str, Any]) -> Iterator[str]:
    from rhesis.sdk.entities.model import Model
    from rhesis.sdk.metrics.providers.native.configs import check_judge_input
    from rhesis.sdk.models.base import BaseModel as SdkModel

    try:
        check_judge_input(settings.get("judge_input"), settings.get("trace_text_max_chars"))
    except ValueError as e:
        yield str(e)
    if (target := settings.get("target")) is not None and (problem := _target_problem(target)):
        yield problem
    else:
        yield from _reference_answer_problems(settings)
    model = settings.get("model")
    if model is not None and not (
        isinstance(model, (str, SdkModel, Model)) or callable(getattr(model, "generate", None))
    ):
        yield (
            "model must be a model or its name, such as Models.pull(name=...) or "
            f"'openai/gpt-6-luna', not {model!r}"
        )
    elif isinstance(model, str) and not model.strip():
        yield "model can't be empty. Leave it out for the default model"


def _reference_answer_problems(settings: Dict[str, Any]) -> Iterator[str]:
    from rhesis.sdk.metrics.mentions import MENTIONING_TEXT, mentions
    from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
    from rhesis.sdk.metrics.saved_targets import split_metric_target
    from rhesis.sdk.metrics.targets import ExpectationName, supported_targets

    required = settings.get("requires_ground_truth")
    if required is not None and not isinstance(required, bool):
        yield f"requires_ground_truth must be True or False, not {required!r}"
    compared = [
        (f"{{{{ {name} }}}} compares with what the test expects", name.field)
        for name in mentions(settings.get(key) for key in MENTIONING_TEXT)
    ]
    if required is True:
        why = "requires_ground_truth=True judges against a test's expected response"
        compared.insert(0, (why, ExpectationName.RESPONSE))
    target, _ = split_metric_target(settings.get("target"))
    if target is None:
        return
    for why, expectation in compared:
        kinds = [kind.value for kind in supported_targets(NumericJudge, (expectation,))]
        if target["on"] not in kinds:
            choices = " or ".join(map(repr, kinds))
            yield f"{why}, so target must be {choices}, not {target['on']!r}"
            return


def _target_problem(target: Any) -> Optional[str]:
    from rhesis.sdk.entities.saved_target import SavedTarget
    from rhesis.sdk.metrics.saved_targets import SavedTargetReference, split_metric_target
    from rhesis.sdk.metrics.targets import TARGETS, Target, validation_text

    kinds = [kind.value for kind in TARGETS]
    if isinstance(target, str) and target not in kinds and (hint := did_you_mean(target, kinds)):
        # Any other text names a saved target, which only the platform can check.
        return (
            f"target {target!r} is not a target.{hint} For a saved target with this name, "
            "give SavedTargets.pull(name=...)"
        )
    if not isinstance(target, (str, dict, Target, SavedTarget, SavedTargetReference)) or not target:
        return f"target must be a name such as 'turn' or 'conversation', or a dict, not {target!r}"
    try:
        split_metric_target(target)
    except ValueError as e:
        return f"target is not valid: {validation_text(e)}"
    return None


def _warn_when_it_cannot_fail(settings: Dict[str, Any]) -> None:
    if answers_by_category(settings):
        always = set(settings["categories"]) == set(_as_list(settings["passing_categories"]))
    else:
        operator = settings.get("threshold_operator", ThresholdOperator.GREATER_THAN_OR_EQUAL)
        always = (operator, settings.get("threshold")) in (
            (ThresholdOperator.GREATER_THAN_OR_EQUAL, settings.get("min_score", 0)),
            (ThresholdOperator.LESS_THAN_OR_EQUAL, settings.get("max_score", 1)),
        )
    if always:
        warnings.warn(
            f"Metric {settings['name']!r} passes whatever it answers, so it can never fail.",
            skip_file_prefixes=SDK_FILES,
        )
