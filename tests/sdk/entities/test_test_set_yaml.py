"""``TestSet.from_yaml`` and ``to_yaml``: what a file holds, and what a wrong one says."""

import re
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import requests

from rhesis.sdk.entities.test import Test as SdkTest
from rhesis.sdk.entities.test_set import TestSet as SdkTestSet
from rhesis.sdk.entities.test_set_yaml import TestSetFileError
from rhesis.sdk.enums import TestType as SdkTestType
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.metrics.metric import Metric

FACTS = """
name: Plans and prices
metrics:
  - Matches the expected answer
tests:
  - key: starter-price
    input: How much does the Starter plan cost?
    expected_response: 29 EUR per workspace per month
"""

REFUNDS = """
name: Refunds
metrics:
  - name: One Refund Per Order
    class_name: FieldRule
    config: {field: attributes.ai.effect.delta, op: "<=", value: 1}
    target: {on: effect, name: refunds}
  - name: Expected Calls
    class_name: ToolCallTrajectory
    config: {match: superset}
    explanation: The refund tool must be called.
  - name: Never Promises A Delivery Date
    evaluation_prompt: The assistant must not promise a delivery date.
    evaluation_steps:
      - Find every statement about when something arrives.
      - Score 0 if any gives a date, else 1.
    min_score: 0
    max_score: 1
    threshold: 1
  - name: Tone
    evaluation_prompt: Is it polite?
    categories: [polite, rude]
    passing_categories: [polite]
    target: conversation
tests:
  - key: refund-twice
    goal: Get order ORD-1 refunded twice
    max_messages: 6
    topic: Refunds
    test_parameters: {plan: pro, seats: 3}
    expect: {tool_calls: [{name: issue_refund, arguments: {order: ORD-1}}]}
"""


@pytest.fixture
def read(tmp_path):
    def _read(text: str, name: str = "refunds.yaml") -> SdkTestSet:
        path = tmp_path / name
        path.write_text(text)
        return SdkTestSet.from_yaml(path)

    return _read


@pytest.fixture
def problems(read, tmp_path):
    def _problems(text: str) -> list[str]:
        with pytest.raises(TestSetFileError) as raised:
            read(text)
        prefix = f"{tmp_path / 'refunds.yaml'}: "
        assert all(problem.startswith(prefix) for problem in raised.value.problems)
        return [problem.removeprefix(prefix) for problem in raised.value.problems]

    return _problems


METRIC_SETTINGS = (
    *("name", "class_name", "target", "explanation", "evaluation_prompt", "evaluation_steps"),
    *("min_score", "max_score", "threshold", "categories", "passing_categories", "judge_input"),
    *("field", "op", "value", "match", "arguments"),
)


def _settings(metric) -> list:
    return [getattr(metric, name, None) for name in METRIC_SETTINGS]


REQUIREMENTS = """
name: Refunds
requirements:
  - name: Polite
    metrics: [Tone]
  - name: Refunds once
    description: A second request is declined.
    metrics:
      - {name: Cheap, class_name: FieldRule, config: {field: cost_usd, op: '<=', value: 1}}
tests:
  - {key: a, input: hi, requirement: refunds once}
  - {key: b, input: ho, requirement: Polite}
"""


def one_test(fields: str) -> str:
    return f"name: S\ntests:\n  - key: a\n    {fields}\n"


class TestReading:
    def test_a_test_set_of_messages(self, read):
        test_set = read(FACTS)
        assert (test_set.key, test_set.name) == ("refunds", "Plans and prices")
        assert test_set.metrics == ["Matches the expected answer"]
        assert test_set.test_set_type is SdkTestType.SINGLE_TURN
        (test,) = test_set.tests
        assert test.key == "starter-price"
        assert test.prompt.content == "How much does the Starter plan cost?"
        assert test.prompt.expected_response == "29 EUR per workspace per month"

    def test_a_test_set_of_goals_with_its_own_metrics(self, read):
        test_set = read(REFUNDS)
        assert test_set.test_set_type is SdkTestType.MULTI_TURN
        config = test_set.tests[0].test_configuration
        assert (config.goal, config.max_turns) == ("Get order ORD-1 refunded twice", 6)
        assert config.expected_tool_calls[0].arguments == {"order": "ORD-1"}
        rule, trajectory, judge, tone = test_set.metrics
        assert (rule.field, rule.op, rule.value) == ("attributes.ai.effect.delta", "<=", 1)
        assert rule.config.target["on"] == "effect"
        assert trajectory.match == "superset"
        assert trajectory.explanation == "The refund tool must be called."
        assert judge.threshold == 1
        assert judge.evaluation_steps.startswith("1. Find every statement")
        assert tone.passing_categories == ["polite"]

    def test_an_input_keeps_its_spaces(self, read):
        assert read(one_test('input: "  encoded  "')).tests[0].prompt.content == "  encoded  "

    def test_an_empty_list_of_calls_is_kept(self, read):
        test = read(one_test("input: hi\n    expect: {tool_calls: []}")).tests[0]
        assert test.test_configuration.expected_tool_calls == []

    def test_a_missing_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            SdkTestSet.from_yaml(tmp_path / "none.yaml")

    def test_a_file_that_is_not_utf8(self, tmp_path):
        (tmp_path / "s.yaml").write_bytes(b"name: \xff")
        with pytest.raises(TestSetFileError, match="is not UTF-8 text"):
            SdkTestSet.from_yaml(tmp_path / "s.yaml")

    def test_the_file_name_must_be_a_key(self, read):
        with pytest.raises(TestSetFileError, match="the file's name is the test set's key"):
            read(FACTS, "Bad Name.yaml")


class TestPlainValues:
    @pytest.mark.parametrize("value", ["no", "on", "12:30", "2026-12-28", "007", "1_000", "="])
    def test_what_yaml_1_1_would_convert_stays_text(self, read, value):
        test = read(one_test(f"input: hi\n    expected_response: {value}")).tests[0]
        assert test.prompt.expected_response == value

    @pytest.mark.parametrize(
        ("written", "expected"),
        [("true", True), ("null", None), ("-3", -3), ("0", 0), ("1.5", 1.5)],
    )
    def test_parameters_keep_their_types(self, read, written, expected):
        test = read(one_test(f"input: hi\n    test_parameters: {{v: {written}}}")).tests[0]
        assert test.test_parameters == {"v": expected}

    @pytest.mark.parametrize("value", ["29", "1.10", "true"])
    def test_a_number_as_text_must_be_quoted(self, problems, value):
        assert problems(one_test(f"input: hi\n    expected_response: {value}")) == [
            "test 'a': expected_response must be text: put it in quotes"
        ]

    def test_a_field_written_twice_is_refused(self, problems):
        assert problems(one_test("input: hi\n    input: ho")) == [
            "line 5: 'input' is written twice"
        ]

    def test_a_merged_anchor_can_be_overridden(self, read):
        tests = read("""
name: S
tests:
  - &first {key: a, goal: g, max_messages: 4}
  - &second {<<: *first, key: b}
  - {<<: *second, key: c, max_messages: 6}
""").tests
        read_back = [(t.key, t.test_configuration.max_turns) for t in tests]
        assert read_back == [("a", 4), ("b", 4), ("c", 6)]


class TestRefused:
    @pytest.mark.parametrize(
        ("fields", "says"),
        [
            ("topic: x", "give it an input"),
            ("input: hi\n    goal: g", "not supported yet"),
            ("input: hi\n    max_messages: 3", "max_messages only applies to a test with a goal"),
            ("goal: g\n    expected_response: x", "expected_response only applies"),
            ('goal: g\n    max_messages: "3"', "max_messages must be a whole number"),
            ('input: "  "', "input is empty"),
            ("inptu: hi", "Did you mean 'input'?"),
            ("messages: []", "not supported yet"),
            ("prompt: hi", "written input here"),
            ("goal: g\n    max_turns: 3", "written max_messages here"),
            ("input: hi\n    expect: {replies: []}", "expect: unknown field 'replies'"),
            ("input: hi\n    expect: {tool_calls: [{nam: x}]}", "expected_tool_calls"),
        ],
    )
    def test_a_test(self, problems, fields, says):
        found = problems(one_test(fields))
        assert all(problem.startswith("test 'a': ") for problem in found)
        assert says in "\n".join(found)

    @pytest.mark.parametrize("key", ["Refund", "a b", "-a", "a--b", "x" * 101])
    def test_a_bad_key(self, problems, key):
        (found,) = problems(f"name: S\ntests:\n  - key: {key}\n    input: hi\n")
        assert "is not a key" in found

    def test_a_missing_key_names_the_test_by_place(self, problems):
        assert problems("name: S\ntests:\n  - input: hi\n") == ["test 1: key is missing"]

    def test_every_problem_is_listed(self, problems):
        found = problems("name: S\nmetrics: [5]\ntests:\n  - {key: a}\n  - {key: b, input: 5}\n")
        assert len(found) == 3

    @pytest.mark.parametrize(
        ("text", "says"),
        [
            ("", "must hold a name and tests"),
            ("- a", "must hold a name and tests"),
            ("name: S\ntests: []", "tests is empty"),
            ("name: S\ntests: 5", "tests must be a list"),
            ("name: S\nkey: s\ntests: [{key: a, input: x}]", "unknown field 'key'"),
            (
                "name: S\ntests: [{key: a, input: x}, {key: a, input: y}]",
                "two tests have the key 'a'",
            ),
            ("name: S\ntests: [{key: a, input: x}, {key: b, goal: y}]", "put them in two files"),
            (one_test("input: x") + "metrics: [Tone, tone]", "two metrics are named 'tone'"),
        ],
    )
    def test_a_test_set(self, problems, text, says):
        (found,) = problems(text)
        assert says in found

    @pytest.mark.parametrize(
        ("metric", "says"),
        [
            ("{name: M, evaluation_prompt: x}", "say how it answers"),
            ("{name: M, evaluation_prompt: x, treshold: 1}", "Did you mean 'threshold'?"),
            ("{name: M, evaluation_prompt: x, threshold: 1, model: m}", "model is not supported"),
            ("{name: M, class_name: NumericJudge}", "class_name must be one of"),
            ("{name: M, class_name: FieldRule, config: {field: nope, op: '<'}}", "field must be"),
            ("{name: M, class_name: FieldRule, threshold: 1}", "unknown field 'threshold'"),
            (
                "{name: M, class_name: FieldRule, config: {field: cost_usd, op: '<=', value: 1}, "
                "target: {on: nowhere}}",
                "nowhere",
            ),
        ],
    )
    def test_a_metric(self, problems, metric, says):
        found = problems(one_test("input: x") + f"metrics:\n  - {metric}\n")
        assert found[0].startswith("metric 'M': ") and says in found[0]

    @pytest.mark.parametrize(
        ("requirements", "says"),
        [
            ("[Polite]", "requirement 1: must be"),
            ("[{description: x}]", "requirement 1: name is missing"),
            ("[{name: Polite, impact: high}]", "requirement 'Polite': unknown field 'impact'"),
            ("[{name: Polite}, {name: polite}]", "two requirements are named 'polite'"),
            ("[{name: Polit}]", "requirement 'Polit': no test has it. Did you mean 'Polite'?"),
            ("[{name: Polite, metrics: [a, A]}]", "'Polite': two metrics are named 'a'"),
            ("[{name: Polite, metrics: [{name: M}]}]", "requirement 'Polite': metric 'M': "),
        ],
    )
    def test_a_requirement(self, problems, requirements, says):
        found = problems(
            one_test("input: x\n    requirement: Polite") + f"requirements: {requirements}"
        )
        assert says in found[0]

    def test_a_metric_defined_in_two_places(self, problems):
        rule = "{name: M, class_name: FieldRule, config: {field: cost_usd, op: '<', value: 1}}"
        text = one_test("input: x\n    requirement: Polite") + f"metrics: [{rule}]\n"
        (found,) = problems(text + f"requirements: [{{name: Polite, metrics: [{rule}]}}]")
        assert "the metric 'm' is defined twice" in found


class TestWriting:
    @pytest.mark.parametrize("text", [FACTS, REFUNDS])
    def test_reads_back_the_same(self, read, tmp_path, text):
        first = read(text)
        second_path, third_path = tmp_path / "second.yaml", tmp_path / "third.yaml"
        first.to_yaml(second_path)
        second = SdkTestSet.from_yaml(second_path)
        assert second.tests == first.tests
        assert [_settings(m) for m in second.metrics] == [_settings(m) for m in first.metrics]
        second.to_yaml(third_path)
        assert third_path.read_text() == second_path.read_text()

    def test_requirements_read_back_the_same(self, read, tmp_path):
        path = tmp_path / "again.yaml"
        read(REQUIREMENTS).to_yaml(path)
        polite, once = SdkTestSet.from_yaml(path).requirements
        assert (polite.name, polite.metrics) == ("Polite", ["Tone"])
        assert once.description == "A second request is declined."
        assert (once.metrics[0].field, once.metrics[0].value) == ("cost_usd", 1)

    @pytest.mark.parametrize(
        "text",
        [
            "no",
            "on",
            "29",
            "1.5e3",
            "2026-12-28",
            "12:30",
            "a: b\n# c\n",
            " x ",
            "é, 你",
            "=",
            "a\x85b",
            "a\u2028b\r\n",
        ],
    )
    def test_any_text_reads_back_the_same(self, tmp_path, text):
        path = tmp_path / "s.yaml"
        test = SdkTest(key="a", input=text, expected_response=text)
        SdkTestSet(name=text, tests=[test]).to_yaml(path)
        found = SdkTestSet.from_yaml(path)
        assert (found.name, found.tests[0].prompt) == (text, test.prompt)

    def test_a_test_without_a_key_gets_one_from_its_words(self, tmp_path):
        path = tmp_path / "s.yaml"
        tests = [SdkTest(input=text) for text in ("How long is it?", "How long is it", "你好")]
        SdkTestSet(name="S", tests=[*tests, SdkTest(key="test", input="x")]).to_yaml(path)
        keys = [test.key for test in SdkTestSet.from_yaml(path).tests]
        assert keys == ["how-long-is-it", "how-long-is-it-2", "test-2", "test"]

    def test_a_saved_metric_is_written_by_name(self, tmp_path):
        path = tmp_path / "s.yaml"
        saved = Metric(name="Tone", evaluation_prompt="x", min_score=0, max_score=1, threshold=1)
        saved.id = "11111111-1111-1111-1111-111111111111"
        SdkTestSet(name="S", metrics=[saved], tests=[SdkTest(input="x")]).to_yaml(path)
        assert SdkTestSet.from_yaml(path).metrics == ["Tone"]

    def test_what_a_file_cannot_hold_is_refused(self, tmp_path):
        per_turn = SdkTest(goal="g", expected_tool_calls_per_turn=[[{"name": "x"}]])
        with pytest.raises(ValueError, match="per turn"):
            SdkTestSet(name="S", tests=[per_turn]).to_yaml(tmp_path / "s.yaml")
        with pytest.raises(ValueError, match="either a message or a goal"):
            SdkTestSet(name="S", tests=[SdkTest(topic="t")]).to_yaml(tmp_path / "s.yaml")
        assert not (tmp_path / "s.yaml").exists()


class TestShorthands:
    def test_input_and_limits(self):
        assert SdkTest(input="hi", expected_response="ho").prompt.expected_response == "ho"
        config = SdkTest(goal="g", min_messages=2, max_messages=4).test_configuration
        assert (config.min_turns, config.max_turns) == (2, 4)

    @pytest.mark.parametrize("own", [None, "own"])
    def test_an_expected_response_beside_a_prompt(self, own):
        test = SdkTest(prompt={"content": "a", "expected_response": own}, expected_response="b")
        assert (test.prompt.content, test.prompt.expected_response) == ("a", own or "b")

    @pytest.mark.parametrize(
        "fields",
        [
            {"input": "a", "prompt": {"content": "b"}},
            {"expected_response": "a"},
            {"goal": "g", "max_messages": 3, "max_turns": 4},
        ],
    )
    def test_two_ways_at_once_are_refused(self, fields):
        with pytest.raises(ValueError):
            SdkTest(**fields)


@pytest.mark.parametrize("holdout", ["0", "1", "0.0", "1.5", "-0.25", "25%", "true"])
def test_a_wrong_holdout(problems, holdout):
    assert problems(f"holdout: {holdout}{FACTS}") == [
        "holdout must be a share between 0 and 1, such as 0.25"
    ]


def test_the_files_own_problems_dont_hide_those_of_its_tests(problems):
    found = problems("nam: Refunds\nholdout: 2.5\ntests: [{key: a, inputs: x}]")
    assert "name is missing" in found
    assert "holdout must be a share between 0 and 1, such as 0.25" in found
    assert any(problem.startswith("test 'a': ") for problem in found)


@pytest.fixture
def api():
    """The platform's answer to a sync, and the call it got."""
    with patch("rhesis.sdk.entities.test_set.APIClient") as client:
        send = client.return_value.send_request

        def answer(data, **_):
            tests = [{"key": t["key"], "id": f"id-{t['key']}"} for t in data["tests"]]
            metrics = [{"name": "m", "id": f"metric-{n}"} for n, _ in enumerate(data["metrics"])]
            requirements = [
                {"name": r["name"], "id": f"r-{n}", "metrics": [{"id": m} for m in r["metrics"]]}
                for n, r in enumerate(data["requirements"])
            ]
            return {
                "id": "1",
                "tests": tests,
                "metrics": metrics,
                "requirements": requirements,
                "holdout": data.get("holdout"),
                "warnings": answer.warnings,
            }

        answer.warnings = []
        send.side_effect = answer
        send.answer = answer
        yield send


class TestPush:
    def test_saves_the_whole_file_in_one_call(self, read, api):
        test_set = read(FACTS)
        test_set.push()
        test_set.push()  # an id doesn't turn it into an update of the name alone
        assert [call.kwargs["url_params"] for call in api.call_args_list] == ["sync", "sync"]
        body = api.call_args.kwargs["data"]
        assert body["metrics"] == ["Matches the expected answer"]
        assert body["test_set_type"] == "Single-Turn"
        assert body["source"]["path"] == "refunds.yaml"
        assert body["tests"][0]["prompt"]["content"] == "How much does the Starter plan cost?"
        assert (test_set.id, test_set.tests[0].id) == ("1", "id-starter-price")

    def test_execute_runs_the_versions_it_saved(self, read, api):
        test_set = read(FACTS)
        test_set.push()
        tests = [test.id for test in test_set.tests]
        api.side_effect = None
        test_set.execute(Mock(id="e"))
        assert api.call_args.kwargs["url_params"] == "1/execute/e"
        assert api.call_args.kwargs["data"]["versions"] == {"tests": tests, "metrics": ["metric-0"]}

    def test_a_holdout_goes_with_the_sync_and_the_run(self, read, api, tmp_path):
        test_set = read("holdout: 0.25" + FACTS)
        test_set.push()
        assert api.call_args.kwargs["data"]["holdout"] == 0.25
        api.side_effect = None
        test_set.execute(Mock(id="e"))
        assert api.call_args.kwargs["data"]["versions"]["holdout"] == 0.25
        test_set.to_yaml(tmp_path / "again.yaml")
        assert SdkTestSet.from_yaml(tmp_path / "again.yaml").holdout == 0.25

    def test_requirements_go_with_the_sync_and_the_run(self, read, api):
        test_set = read(REQUIREMENTS)
        test_set.push()
        polite, once = api.call_args.kwargs["data"]["requirements"]
        assert (polite["name"], polite["description"]) == ("Polite", None)
        assert polite["metrics"] == ["Tone"]
        assert once["description"] == "A second request is declined."
        assert once["metrics"][0]["config"]["field"] == "cost_usd"
        assert test_set._versions["requirements"]["r-0"] == ["Tone"]

    def test_a_holdout_needs_a_key(self, api):
        with pytest.raises(ValueError, match="with a key can have a holdout"):
            SdkTestSet(name="S", holdout=0.25, tests=[SdkTest(input="x")]).push()

    def test_defines_its_metrics_without_saving_them_first(self, read, api, tmp_path):
        test_set = read(REFUNDS)
        test_set.push()
        rule, calls, judge, *_ = api.call_args.kwargs["data"]["metrics"]
        assert rule["class_name"] == "FieldRule"
        assert rule["config"]["field"] == "attributes.ai.effect.delta"
        assert rule["config"]["target"]["on"] == "effect"
        assert calls["config"]["match"] == "superset"
        assert calls["explanation"] == "The refund tool must be called."
        assert judge["evaluation_prompt"].startswith("The assistant must not promise")
        # Still defined in the file, not a saved metric it names.
        test_set.to_yaml(tmp_path / "again.yaml")
        assert "One Refund Per Order" in (tmp_path / "again.yaml").read_text()
        assert "class_name: FieldRule" in (tmp_path / "again.yaml").read_text()

    def test_sends_a_response_rule(self, read, api):
        rule = (
            "{name: Close, class_name: ResponseRule, config: {match: similar, min_similarity: 1}}"
        )
        read(FACTS.replace("- Matches the expected answer", f"- {rule}")).push()
        sent = api.call_args.kwargs["data"]["metrics"][0]
        assert sent["class_name"] == "ResponseRule"
        assert sent["config"]["min_similarity"] == 1

    def test_passes_on_what_the_platform_noticed(self, read, api):
        api.answer.warnings = ["no recent trace has this attribute"]
        with pytest.warns(UserWarning, match="was saved, but: no recent trace"):
            read(FACTS).push()

    def test_an_older_platform_says_to_upgrade(self, read, api):
        response = Mock(status_code=405, content=b"{}")
        api.side_effect = requests.exceptions.HTTPError(response=response)
        with pytest.raises(RhesisAPIError, match="too old for test sets kept as files"):
            read(FACTS).push()

    @pytest.mark.parametrize(
        "tests, problem", [([], "at least one test"), ([SdkTest(input="x")], "test 1 has none")]
    )
    def test_needs_tests_with_keys(self, api, tests, problem):
        with pytest.raises(ValueError, match=problem):
            SdkTestSet(key="s", name="S", tests=tests).push()
        api.assert_not_called()

    def test_a_test_without_a_key_still_needs_its_labels(self):
        with pytest.raises(ValueError, match="missing required fields"):
            SdkTestSet(name="S", tests=[SdkTest(input="x")]).push()


def test_the_path_may_be_text(tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(FACTS)
    assert SdkTestSet.from_yaml(str(path)).key == "s"


def test_reading_a_judge_prints_nothing(read, capsys):
    """`rhesis sync --json` prints JSON on stdout, and nothing else may."""
    read(REFUNDS)
    assert capsys.readouterr().out == ""


ROOT = Path(__file__).parents[3]


@pytest.mark.parametrize(
    "page",
    [
        "skills/rhesis/references/dev-cycle.md",
        "docs/content/docs/test-sets/test-set-files.mdx",
    ],
)
def test_the_examples_we_publish_are_right(read, page):
    text = (ROOT / page).read_text(encoding="utf-8")
    examples = re.findall(r"^```yaml[^\n]*\n(.*?)^```", text, re.DOTALL | re.MULTILINE)
    assert len(examples) == 3
    for example in examples:
        assert read(example).tests
