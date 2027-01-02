"""How ``TestSet.from_yaml`` and ``to_yaml`` read and write a test set.

These files live in users' repositories, where no migration reaches them. So a field can be
added, but a released one can't be renamed or change its meaning. ``Test`` ignores a field it
doesn't know; a file refuses it, or a misspelled ``expected_response`` would be dropped.
"""

from __future__ import annotations

import inspect
import re
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Type

import yaml

from rhesis.sdk.entities.requirement import Requirement
from rhesis.sdk.entities.test import KEY_HINT, Test, is_key
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics.metric_input import did_you_mean
from rhesis.sdk.metrics.targets import check_target, validation_text

if TYPE_CHECKING:
    from rhesis.sdk.entities.test_set import TestSet
    from rhesis.sdk.metrics.metric import Metric

_SET_FIELDS: Dict[str, Type] = {
    "name": str,
    "description": str,
    "holdout": float,
    "metrics": list,
    "requirements": list,
    "tests": list,
}
_REQUIREMENT_FIELDS: Dict[str, Type] = {
    "name": str,
    "description": str,
    "metrics": list,
}
_SIMULATION_FIELDS: Dict[str, Type] = {
    "restrictions": str,
    "instructions": str,
    "scenario": str,
    "min_messages": int,
    "max_messages": int,
}
_TEST_FIELDS: Dict[str, Type] = {
    "key": str,
    "input": str,
    "expected_response": str,
    "goal": str,
    **_SIMULATION_FIELDS,
    "expect": dict,
    "requirement": str,
    "topic": str,
    "test_parameters": dict,
}
_RULE_FIELDS: Dict[str, Type] = {
    "name": str,
    "class_name": str,
    "config": dict,
    "description": str,
    "explanation": str,
}
_SHOWN_TYPES = {
    str: "text: put it in quotes",
    int: "a whole number",
    float: "a share between 0 and 1, such as 0.25",
    list: "a list",
    dict: "a mapping of names to values",
}
_HINTS = {
    "messages": "is not supported yet: write one message in input, or a goal",
    "simulation": "is not supported yet: write goal, restrictions, scenario and instructions "
    "on the test itself",
    "prompt": "is written input here, with the answer in expected_response",
    "test_configuration": "is not used here: write goal, max_messages and the rest on the test",
    "max_turns": "is written max_messages here",
    "min_turns": "is written min_messages here",
    "expected_tool_calls": "is written expect: {tool_calls: [...]} here",
    "category": "is not used here: write topic",
}


class TestSetFileError(ValueError):
    """Everything wrong with a test set file, one line per problem."""

    __test__ = False

    def __init__(self, problems: List[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


# --- YAML --------------------------------------------------------------------------------

#: YAML 1.2's plain values. PyYAML follows 1.1, which reads the ``on`` of a target as true,
#: 12:30 as 750 and a date as a date object.
_PLAIN_VALUES = (
    ("bool", r"true|True|TRUE|false|False|FALSE", "tTfF"),
    ("null", r"~|null|Null|NULL|", ["~", "n", "N", ""]),
    ("int", r"[-+]?(?:0|[1-9][0-9]*)", "-+0123456789"),
    ("float", r"[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?", "-+.0123456789"),
    ("merge", r"<<", "<"),
)


class _Loader(yaml.SafeLoader):
    # Its own, or add_implicit_resolver would start from SafeLoader's.
    yaml_implicit_resolvers: Dict[Any, Any] = {}

    def compose_mapping_node(self, anchor: Any) -> yaml.MappingNode:
        """Refuse a field written twice, where YAML would keep the last. Checked before merges
        (<<) are applied, since those repeat fields on purpose."""
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            if key.value in seen:
                raise yaml.composer.ComposerError(
                    None, None, f"{key.value!r} is written twice", key.start_mark
                )
            seen.add(key.value)
        return node


class _Dumper(yaml.SafeDumper):
    """Quotes text that YAML 1.1 or 1.2 would read as another type."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)


for _name, _pattern, _first in _PLAIN_VALUES:
    for _class in (_Loader, _Dumper):
        _class.add_implicit_resolver(
            f"tag:yaml.org,2002:{_name}", re.compile(rf"^(?:{_pattern})$"), list(_first)
        )


#: Line breaks to YAML 1.1, which would read them back as a space or a plain line break.
_RARE_BREAKS = re.compile("[\r\x85\u2028\u2029]")


def _text_node(dumper: yaml.SafeDumper, text: str) -> yaml.ScalarNode:
    style = '"' if _RARE_BREAKS.search(text) else "|" if "\n" in text else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", text, style=style)


_Dumper.add_representer(str, _text_node)


# --- Reading -----------------------------------------------------------------------------


def read_test_set(path: Path) -> Dict[str, Any]:
    """The arguments for the ``TestSet`` in the file at ``path``."""
    if not is_key(path.stem):
        raise TestSetFileError([f"{path}: the file's name is the test set's key: use {KEY_HINT}"])
    try:
        # A SafeLoader, so the file can't make Python objects.
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)
    except yaml.YAMLError as error:
        raise TestSetFileError([f"{path}: {_yaml_problem(error)}"]) from error
    except UnicodeDecodeError as error:
        raise TestSetFileError([f"{path}: is not UTF-8 text"]) from error
    if not isinstance(data, dict):
        raise TestSetFileError([f"{path}: must hold a name and tests"])
    problems = _field_problems(data, _SET_FIELDS, required=("name", "tests"))
    if data.get("tests") == []:
        problems.append("tests is empty")
    holdout = data.get("holdout")
    if isinstance(holdout, float) and not 0 < holdout < 1:
        problems.append(f"holdout must be {_SHOWN_TYPES[float]}")
    metrics = _each(_list(data, "metrics"), "metric", "name", _metric, problems)
    tests = _each(_list(data, "tests"), "test", "key", _test, problems)
    problems += [f"two tests have the key {key!r}" for key in _repeated(t.key for t in tests)]
    requirements = _each(_list(data, "requirements"), "requirement", "name", _requirement, problems)
    problems += _metric_name_problems(metrics, requirements)
    problems += _requirement_problems(requirements, tests)
    if len({test.test_type for test in tests}) > 1:
        problems.append(
            "tests with an input and tests with a goal can't share a test set yet: put them in "
            "two files"
        )
    if problems:
        raise TestSetFileError([f"{path}: {problem}" for problem in problems])
    return {
        "key": path.stem,
        "name": data["name"],
        "description": data.get("description"),
        "holdout": holdout,
        "metrics": metrics or None,
        "requirements": requirements or None,
        "tests": tests,
        "test_count": len(tests),
        "test_set_type": tests[0].test_type,
    }


def _list(data: Dict[str, Any], name: str) -> List[Any]:
    """The list, or none when the field isn't one, which is told as the file's own problem."""
    return data[name] if isinstance(data.get(name), list) else []


def _each(entries: List[Any], kind: str, label: str, build: Any, problems: List[str]) -> List[Any]:
    """Each entry built; what is wrong with one is added to ``problems`` under its label."""
    built = []
    for place, entry in enumerate(entries, start=1):
        named = entry.get(label) if isinstance(entry, dict) else None
        where = f"{kind} {named!r}" if isinstance(named, str) and named else f"{kind} {place}"
        try:
            built.append(build(entry))
        except TestSetFileError as error:
            problems.extend(f"{where}: {problem}" for problem in error.problems)
        except (TypeError, ValueError) as error:
            problems.append(f"{where}: {validation_text(error)}")
    return built


def _test(entry: Any) -> Test:
    problems = _field_problems(entry, _TEST_FIELDS, required=("key",))
    if not problems:
        problems = _kind_problems(entry)
    if problems:
        raise TestSetFileError(problems)
    fields = {name: value for name, value in entry.items() if value is not None}
    expect = fields.pop("expect", {})
    if unknown := _unknown(expect, ("tool_calls",)):
        raise TestSetFileError([f"expect: {problem}" for problem in unknown])
    return Test(
        **fields,
        expected_tool_calls=expect.get("tool_calls"),
        test_type=TestType.MULTI_TURN if "goal" in fields else TestType.SINGLE_TURN,
    )


def _kind_problems(entry: Dict[str, Any]) -> List[str]:
    given = {name for name, value in entry.items() if value is not None}
    if not given & {"input", "goal"}:
        return ["give it an input (one message) or a goal (a simulated conversation)"]
    if {"input", "goal"} <= given:
        return ["input and goal in one test are not supported yet: write two tests"]
    if "goal" in given:
        wrong = ["expected_response"] if "expected_response" in given else []
        return [f"{name} only applies to a test with an input" for name in wrong]
    return [f"{n} only applies to a test with a goal" for n in _SIMULATION_FIELDS if n in given]


def _requirement(entry: Any) -> Requirement:
    problems = _field_problems(entry, _REQUIREMENT_FIELDS, required=("name",))
    if problems:
        raise TestSetFileError(problems)
    metrics = _each(entry.get("metrics") or [], "metric", "name", _metric, problems)
    names = (_metric_name(metric) for metric in metrics)
    problems += [f"two metrics are named {name!r}" for name in _repeated(names)]
    if problems:
        raise TestSetFileError(problems)
    return Requirement(
        name=entry["name"].strip(), description=entry.get("description"), metrics=metrics
    )


def _metric_name(metric: Any) -> str:
    return (metric if isinstance(metric, str) else metric.name).strip().casefold()


def _metric_name_problems(metrics: List[Any], requirements: List[Requirement]) -> List[str]:
    """A metric is defined once, and any other list can name it."""
    lists = [metrics, *(requirement.metrics for requirement in requirements)]
    defined = [_metric_name(m) for found in lists for m in found if not isinstance(m, str)]
    repeated = _repeated(_metric_name(metric) for metric in metrics)
    problems = [f"two metrics are named {name!r}" for name in repeated]
    return problems + [
        f"the metric {name!r} is defined twice: define it once and use its name in the other place"
        for name in _repeated(defined)
        if name not in repeated
    ]


def _requirement_problems(requirements: List[Requirement], tests: List[Test]) -> List[str]:
    names = _repeated(requirement.name.casefold() for requirement in requirements)
    used = {test.requirement.strip() for test in tests if test.requirement}
    lowered = {name.casefold() for name in used}
    return [f"two requirements are named {name!r}" for name in names] + [
        f"requirement {r.name!r}: no test has it.{did_you_mean(r.name, sorted(used))}"
        for r in requirements
        if r.name.casefold() not in lowered
    ]


def requirement_definitions(test_set: "TestSet") -> Dict[str, Any]:
    """What a test set's file says about each requirement it defines, to compare two files."""
    requirements = test_set._defined_requirements()
    lists = [test_set.metrics or [], *(requirement.metrics for requirement in requirements)]
    settings = {
        _metric_name(metric): test_set._metric_to_sync(metric)
        for metrics in lists
        for metric in metrics
        if not isinstance(metric, str)
    }
    # A name without settings here is a metric saved on Rhesis.
    return {
        requirement.name: (
            requirement.description,
            {name: settings.get(name) for name in map(_metric_name, requirement.metrics)},
        )
        for requirement in requirements
    }


def _metric(entry: Any) -> Any:
    """A saved metric's name as it is, or the metric defined in the file."""
    from rhesis.sdk.metrics.metric import Metric
    from rhesis.sdk.metrics.saved_model import DefaultModel

    if isinstance(entry, str):
        if not entry.strip():
            raise TestSetFileError(["is empty"])
        return entry
    if not isinstance(entry, dict):
        raise TestSetFileError(["must be a metric's name or its definition"])
    settings = {name: value for name, value in entry.items() if value is not None}
    if "class_name" in settings:
        return _rule(settings)
    if "model" in settings:
        raise TestSetFileError(["model is not supported here: the project's model judges"])
    steps = settings.get("evaluation_steps")
    if isinstance(steps, list) and all(isinstance(step, str) for step in steps):
        settings["evaluation_steps"] = "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1))
    return Metric(**settings, model=DefaultModel())


def _rule_classes() -> Dict[str, type]:
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
    from rhesis.sdk.metrics.providers.native.rules import TraceRule

    factory = RhesisMetricFactory()
    classes = {name: factory.metric_class(name) for name in factory.list_supported_metrics()}
    return {name: found for name, found in classes.items() if issubclass(found, TraceRule)}


def _rule(settings: Dict[str, Any]) -> "Metric":
    target = settings.pop("target", None)
    if problems := _field_problems(settings, _RULE_FIELDS, required=("name", "class_name")):
        raise TestSetFileError(problems)
    rules = _rule_classes()
    rule_class = rules.get(settings["class_name"])
    if rule_class is None:
        raise TestSetFileError(
            [
                f"class_name must be one of {', '.join(sorted(rules))}. Save any other metric on "
                "Rhesis and give its name"
            ]
        )
    config = rule_class.validate_config(settings.get("config") or {})
    if target is not None:
        target = check_target(rule_class, target).to_config()
    rule = rule_class(
        **config, name=settings["name"], description=settings.get("description"), target=target
    )
    if "explanation" in settings:
        rule.explanation = settings["explanation"]
    return rule


def _field_problems(entry: Any, known: Dict[str, Type], required: Iterable[str]) -> List[str]:
    if not isinstance(entry, dict):
        return [f"must be {_SHOWN_TYPES[dict]}"]
    problems = _unknown(entry, known)
    problems += [f"{name} is missing" for name in required if entry.get(name) is None]
    for name, value in entry.items():
        wanted = known.get(name)
        if wanted is None or value is None:
            continue
        # bool is an int to Python
        if not isinstance(value, wanted) or isinstance(value, bool):
            problems.append(f"{name} must be {_SHOWN_TYPES[wanted]}")
        elif wanted is str and not value.strip():
            problems.append(f"{name} is empty: write something or leave it out")
    return problems


def _unknown(entry: Dict[str, Any], known: Iterable[str]) -> List[str]:
    known = list(known)
    return [
        f"{name} {_HINTS[name]}"
        if name in _HINTS
        else f"unknown field {name!r}.{did_you_mean(name, known)}"
        for name in entry
        if name not in known
    ]


def _repeated(values: Iterable[Any]) -> List[Any]:
    values = list(values)
    return sorted({value for value in values if values.count(value) > 1})


def _yaml_problem(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    what = getattr(error, "problem", None) or str(error)
    return f"line {mark.line + 1}: {what}" if mark else what


# --- Writing -----------------------------------------------------------------------------


def write_test_set(test_set: "TestSet", path: Path) -> None:
    if not is_key(path.stem):
        raise ValueError(f"{path}: the file's name is the test set's key: use {KEY_HINT}")
    if not test_set.name or not test_set.tests:
        raise ValueError("A test set file needs a name and at least one test")
    taken = {test.key for test in test_set.tests if test.key}
    data = {
        "name": test_set.name,
        "description": test_set.description or None,
        "holdout": test_set.holdout,
        "metrics": [_metric_entry(metric) for metric in test_set.metrics or []],
        "requirements": [
            _requirement_entry(requirement) for requirement in test_set._defined_requirements()
        ],
        "tests": [_test_entry(test, taken) for test in test_set.tests],
    }
    text = yaml.dump(
        _set_values(data), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100
    )
    path.write_text(text, encoding="utf-8")


_LEFT_OUT_EMPTY = ("metrics", "requirements", "test_parameters")


def _set_values(values: Dict[str, Any]) -> Dict[str, Any]:
    """Without what is unset. ``False``, 0 and an empty list of expected calls say something."""
    return {
        name: value.value if isinstance(value, Enum) else value
        for name, value in values.items()
        if value is not None and not (name in _LEFT_OUT_EMPTY and not value)
    }


def _requirement_entry(requirement: Requirement) -> Dict[str, Any]:
    return _set_values(
        {
            "name": requirement.name,
            "description": requirement.description or None,
            "metrics": [_metric_entry(metric) for metric in requirement.metrics or []],
        }
    )


def _test_entry(test: Test, taken: set) -> Dict[str, Any]:
    config = test.test_configuration
    prompt = test.prompt
    goal = config.goal if config else None
    message = prompt.content if prompt else None
    calls = config.expected_tool_calls if config else None
    label = test.key or (message or goal or "")[:60]
    if bool(goal) == bool(message):
        raise ValueError(f"Test {label!r} needs either a message or a goal to go in a file")
    if config and config.expected_tool_calls_per_turn is not None:
        raise ValueError(f"Test {label!r} expects tool calls per turn, which a file can't hold")
    entry: Dict[str, Any] = {"key": test.key or _new_key(message or goal, taken)}
    if goal:
        entry |= {
            "goal": goal,
            "restrictions": config.restrictions or None,
            "instructions": config.instructions or None,
            "scenario": config.scenario or None,
            "min_messages": config.min_turns,
            "max_messages": config.max_turns,
        }
    else:
        entry |= {"input": message, "expected_response": prompt.expected_response or None}
    if calls is not None:
        shown = [call.model_dump(mode="json", exclude_none=True) for call in calls]
        entry["expect"] = {"tool_calls": shown}
    entry |= {
        "requirement": test.requirement or None,
        "topic": test.topic or None,
        "test_parameters": test.test_parameters,
    }
    return _set_values(entry)


def key_from(text: Any) -> str:
    """A key from the first words of ``text``; empty when none has a letter a key can hold."""
    return "-".join(re.findall(r"[a-z0-9]+", str(text).lower())[:6])[:60].strip("-")


def _new_key(text: Any, taken: set) -> str:
    """A key from the test's first words, made unique among ``taken``, which it joins."""
    base = key_from(text) or "test"
    key, number = base, 1
    while key in taken:
        number += 1
        key = f"{base}-{number}"
    taken.add(key)
    return key


def _metric_entry(metric: Any) -> Any:
    """A saved metric by its name, and one made in code by its settings."""
    from rhesis.sdk.metrics.metric import Metric
    from rhesis.sdk.metrics.providers.native.configs import JudgeInput
    from rhesis.sdk.metrics.utils import OWN_JUDGE

    if isinstance(metric, str):
        return metric
    if not isinstance(metric, Metric):
        raise ValueError(f"A test set file takes a metric or its name, not {metric!r}")
    if metric.id:
        return metric.name
    entry = {"name": metric.name}
    if metric.class_name in _rule_classes():
        settings = _held(metric, type(metric).__init__)
        entry |= {"class_name": metric.class_name, "config": settings}
    elif metric.class_name == OWN_JUDGE:
        entry |= _held(metric, Metric.__init__)
        entry.pop("model", None)
        if entry.get("judge_input") == JudgeInput.INPUT_OUTPUT:
            entry.pop("judge_input")  # the default
    else:
        raise ValueError(f"Save metric {metric.name!r} on Rhesis first: a file can only name it")
    entry |= {"description": metric.description, "explanation": metric.explanation}
    entry["target"] = metric.target
    return _set_values(entry)


def _held(metric: "Metric", init: Any) -> Dict[str, Any]:
    """What ``init`` was given, read back from the metric, without what goes beside it."""
    beside = {"self", "kwargs", "id", "name", "target", "description", "explanation", "score_type"}
    names = [name for name in inspect.signature(init).parameters if name not in beside]
    held = {name: getattr(metric, name, None) for name in names}
    return _set_values({name: value for name, value in held.items() if value is not False})
