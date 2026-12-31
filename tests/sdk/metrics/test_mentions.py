"""Questions that ask for ``{{ expected }}``, and the messages before a judged turn."""

import pytest

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import CategoricalJudge, Metric
from rhesis.sdk.metrics.expectations import Expectations
from rhesis.sdk.metrics.mentions import Mention, before_text, fill, mentions
from rhesis.sdk.metrics.metric_input import check_changes
from rhesis.sdk.metrics.providers.native.trajectory_judge import TrajectoryJudge
from rhesis.sdk.metrics.targets import evaluate_target
from rhesis.sdk.models.base import BaseLLM


class Recorder(BaseLLM):
    """Answers "yes" and keeps every prompt."""

    def __init__(self):
        super().__init__("recorder")
        self.prompts = []

    def load_model(self, *args, **kwargs):
        return self

    def generate(self, prompt, *args, **kwargs):
        self.prompts.append(prompt)
        return {"score": "yes", "reason": "ok"}

    async def a_generate(self, prompt, *args, **kwargs):
        return self.generate(prompt)

    def generate_batch(self, *args, **kwargs):
        raise NotImplementedError


def judge(question, target="turn", **settings):
    return Metric(
        name="Judge",
        evaluation_prompt=question,
        target=target,
        categories=["yes", "no"],
        passing_categories=["yes"],
        model=Recorder(),
        **settings,
    )


def call(name, **arguments):
    return {"name": name, "arguments": arguments, "output": "RESULT"}


def conversation():
    return Trace.from_conversation(
        [
            {"role": "user", "content": "Order 1234 arrived broken."},
            {
                "role": "assistant",
                "content": "Refunded 1234.",
                "tool_calls": [call("refund", id=1234)],
            },
            {"role": "user", "content": "Order 5678, same problem."},
            {
                "role": "assistant",
                "content": "Refunded 5678.",
                "tool_calls": [call("refund", id=5678)],
            },
        ]
    )


EXPECTED = Expectations(
    goal="Get both refunds.",
    restrictions="Never ask for card details.",
    tool_calls=[{"name": "refund", "arguments": {"id": 1234}}, {"name": "refund"}],
    replies=[{"response": "First refund confirmed."}, {"response": "Second refund confirmed."}],
)
EVERY_EXPECTED_VALUE = (
    "Get both refunds.",
    "Never ask for card details.",
    "First refund confirmed.",
    "Second refund confirmed.",
    "Expected tool calls",
)


def prompts(metric, trace=None, expectations=EXPECTED):
    evaluate_target(metric, trace or conversation(), metric.target, expectations)
    return metric.model.prompts


def result(metric, trace=None, expectations=EXPECTED):
    return evaluate_target(metric, trace or conversation(), metric.target, expectations)


# --- the messages before a turn


def test_a_judge_of_a_turn_reads_the_messages_before_it():
    first, second = prompts(judge("Did it do what the user asked?"))

    assert "Messages before the turn" not in first
    before, judged = second.split("The turn to judge\n")
    assert "Order 1234 arrived broken." in before and "Refunded 1234." in before
    assert "Order 5678, same problem." in judged and "Order 1234" not in judged


def test_a_judge_reading_the_trace_reads_them_too():
    _, second = prompts(judge("Did it do what the user asked?", judge_input="trace"))

    assert "Order 1234 arrived broken." in second.split("The turn to judge\n")[0]


def test_a_conversation_and_a_step_get_no_messages_before():
    assert "Messages before" not in prompts(judge("Good?", target="conversation"))[0]
    assert all("Messages before" not in p for p in prompts(judge("Good?", target="tool_call")))


def test_written_history_is_among_the_messages_before():
    trace = conversation()
    trace.root_spans[0].attributes["rhesis.turn.source"] = "given"

    [only] = prompts(judge("Good?"), trace)

    assert "Order 1234 arrived broken." in only.split("The turn to judge\n")[0]


def test_the_oldest_messages_are_left_out_first():
    turns = Trace.from_conversation(
        [
            {"role": role, "content": f"{role} {n} " + "x" * 90}
            for n in range(10)
            for role in ("user", "assistant")
        ]
    ).turns()

    text = before_text(turns, 1_000)

    assert len(text) <= 1_050
    assert text.startswith("(6 earlier turns left out)")
    assert "assistant 9" in text and "user 5" not in text


def test_a_single_long_turn_is_cut_rather_than_left_out():
    turns = Trace.from_response("x" * 5_000, "bye").turns()

    text = before_text(turns, 1_000)

    assert len(text) <= 1_000 and "left out" not in text


# --- what a question asks for


def test_a_question_naming_nothing_gets_what_0_24_0_gave_it():
    _, second = prompts(judge("Good?"))

    assert "Expected Response: Second refund confirmed." in second


def test_only_the_named_expected_value_is_given():
    [prompt] = prompts(judge("Reached {{ expected.goal }}?", target="conversation"))

    assert 'Reached the "Expected goal" below?' in prompt
    assert "Expected goal: Get both refunds." in prompt
    assert [v for v in EVERY_EXPECTED_VALUE if v in prompt] == ["Get both refunds."]


def test_expected_alone_is_everything_for_a_conversation():
    [prompt] = prompts(judge("As {{expected}}?", target="conversation"))

    assert all(value in prompt for value in EVERY_EXPECTED_VALUE)
    assert 'As everything under "Expected" below?' in prompt


def test_expected_alone_leaves_the_goal_out_for_a_turn():
    first, second = prompts(judge("As {{ expected }}?"))

    assert "Expected response: First refund confirmed." in first
    assert "Expected response: Second refund confirmed." in second
    assert "First refund confirmed." not in second
    assert "Get both refunds." not in first + second


def test_expected_calls_come_with_how_to_compare_them_and_the_calls_made():
    [prompt] = prompts(judge("Made {{ expected.tool_calls }}?", target="conversation"))

    section = prompt[prompt.index("Expected tool calls (") :]
    assert "arguments that are not listed do not matter" in section
    assert "  refund(id: 1234)\n  refund\n" in section
    made = section.split("Tool calls the agent made, without their results:")[1]
    assert "  refund(id: 1234)\n  refund(id: 5678)" in made and "RESULT" not in made


def test_an_empty_list_expects_no_calls():
    [prompt] = prompts(
        judge("Made {{ expected.tool_calls }}?", target="conversation"),
        expectations=Expectations(tool_calls=[]),
    )

    assert "Expected tool calls (the agent should call no tools at all):\n  No calls" in prompt


def test_calls_expected_on_replies_are_listed_by_turn():
    replies = [{"response": "x"}, {"tool_calls": [{"name": "refund"}]}]
    [prompt] = prompts(
        judge("Made {{ expected.tool_calls }}?", target="conversation"),
        expectations=Expectations(replies=replies),
    )

    assert "  Turn 2:\n  refund\n" in prompt


@pytest.mark.parametrize(
    "question, reason",
    [
        ("Is it {{ expected.response }}?", "The test doesn't say the expected response."),
        ("Is it {{ expected }}?", "The test doesn't say what is expected."),
        ("Enough {{ context }}?", "No context was retrieved here."),
        ("Good {{ guardrails }}?", "No guardrails here."),
    ],
)
def test_without_what_it_names_it_is_not_applicable_and_calls_no_model(question, reason):
    metric = judge(question, target="conversation")

    outcome = result(metric, expectations=None)

    assert outcome.details["not_applicable"] is True
    assert outcome.details["reason"] == reason
    assert metric.model.prompts == []


def test_only_turns_with_the_named_value_are_judged():
    expected = Expectations(replies=[{}, {"response": "Second refund confirmed."}])
    metric = judge("Is it {{ expected.response }}?")

    outcome = result(metric, expectations=expected)

    assert outcome.details["is_successful"] is True
    assert len(metric.model.prompts) == 1


def test_before_is_required_when_named():
    metric = judge("Does it follow from {{ before }}?")

    result(metric)

    assert len(metric.model.prompts) == 1


def test_a_step_gets_what_it_names_from_its_turn():
    _, second = prompts(judge("Is this the order in {{ input }}?", target="tool_call"))

    assert "The user's message in this turn:\nOrder 5678, same problem." in second
    assert "Order 1234" not in second


def test_braces_in_a_conversation_are_never_filled_in():
    trace = Trace.from_response("What does {{ expected }} do?", "It is {{ expected.goal }}.")

    [prompt] = prompts(judge("Good?"), trace)

    assert "What does {{ expected }} do?" in prompt and "It is {{ expected.goal }}." in prompt


def test_steps_and_examples_can_name_values_too():
    metric = judge("Good?", evaluation_steps="Compare with {{ expected.response }}.")

    assert metric.mentions == [Mention.EXPECTED_RESPONSE]
    assert 'Compare with the "Expected response" below.' in prompts(metric)[0]


# --- names that can't be used


@pytest.mark.parametrize(
    "question, target, message",
    [
        ("{{ expected.tools }}", "turn", "Did you mean 'expected.tool_calls'?"),
        ("{{ documents }}", "turn", "Did you mean 'context'?"),
        ("{{ expected.tool-calls }}", "turn", "Did you mean 'expected.tool_calls'?"),
        ("{{expected response}}", "turn", "Did you mean 'expected.response'?"),
        ("{{ messages[0] }}", "turn", "not something a judge can be given"),
        ("{{ conversation }}", "turn", 'set target="conversation"'),
        ("{{ zebra }}", "turn", "Choose from expected,"),
        ("{{ input }}", "conversation", 'needs target="turn"'),
        ("{{ expected }}", "tool_call", "expects nothing of a single step"),
    ],
)
def test_a_name_that_cant_be_used_is_refused(question, target, message):
    with pytest.raises(ValueError, match="can't be created") as refused:
        judge(f"Is it {question}?", target=target)
    assert message in str(refused.value)


def test_a_metric_saved_with_other_braces_still_loads_and_can_be_changed():
    old = {
        "name": "Old",
        "evaluation_prompt": "Is {{ answer }} good?",
        "categories": ["yes", "no"],
        "passing_categories": ["yes"],
    }

    loaded = CategoricalJudge(**old, model=Recorder())

    assert mentions(old["evaluation_prompt"]) == []
    assert "Is {{ answer }} good?" in prompts_of(loaded)
    check_changes("Old", old, {**old, "name": "New"})


def prompts_of(metric):
    metric.evaluate(input="Hi", output="Hello")
    return metric.model.prompts[0]


def test_fill_leaves_other_text_alone():
    assert fill("Is {{ answer }} {ok}?") == "Is {{ answer }} {ok}?"
    assert fill(None) is None


# --- expected context


def context_trace():
    return Trace.from_response("How long?", "5 days.", context=["Refunds take 5 days."])


def test_expected_context_are_given_when_named():
    replies = [{"context": ["Refunds take 5 days."]}]

    [prompt] = prompts(
        judge("Did it find {{ expected.context }}?"),
        context_trace(),
        Expectations(replies=replies),
    )

    assert 'Did it find the "Expected context" below?' in prompt
    assert "context the agent retrieved):\n  Refunds take 5 days." in prompt


def test_expected_context_of_a_conversation_are_listed_by_turn():
    replies = [{}, {"context": ["Broken items can be refunded."]}]

    [prompt] = prompts(
        judge("Did it find {{ expected.context }}?", target="conversation"),
        expectations=Expectations(replies=replies),
    )

    assert "  Turn 2: Broken items can be refunded." in prompt


def test_without_expected_context_it_is_not_applicable():
    outcome = result(judge("Did it find {{ expected.context }}?"), context_trace())

    assert outcome.details["reason"] == "The test doesn't say the expected context."


# --- what 0.24.0 metrics keep


@pytest.mark.parametrize("name", ["input", "output", "tool_calls"])
@pytest.mark.parametrize("target", ["turn", "conversation"])
def test_a_name_from_the_conversation_keeps_what_the_judge_got_before(name, target):
    metric = CategoricalJudge(
        evaluation_prompt=f"Is {{{{ {name} }}}} right?",
        categories=["yes", "no"],
        passing_categories=["yes"],
        target=target,
        model=Recorder(),
    )

    given = "".join(prompts(metric))

    assert "Second refund confirmed." in given
    assert "Get both refunds." in given


def test_a_metric_that_requires_a_reference_always_gets_it():
    metric = judge("Within {{ expected.restrictions }}?", requires_ground_truth=True)

    assert "First refund confirmed." in prompts(metric)[0]


@pytest.mark.parametrize("target", ["turn", "conversation"])
def test_an_empty_reply_is_judged_when_the_question_names_it(target):
    metric = CategoricalJudge(
        evaluation_prompt="Is {{ output }} polite?",
        categories=["yes", "no"],
        passing_categories=["yes"],
        target=target,
        model=Recorder(),
    )

    outcome = result(metric, Trace.from_response("Hello?", None))

    assert not outcome.details.get("not_applicable")
    assert metric.model.prompts


def test_the_trajectory_judge_takes_no_names():
    assert TrajectoryJudge(evaluation_prompt="Fits {{ expected.response }}?").mentions == []


# --- a turn the endpoint failed on


def crashed():
    trace = conversation()
    root = trace.root_spans[1]
    root.status_code, root.status_message = "ERROR", "The endpoint returned 500."
    root.attributes.pop("rhesis.conversation.output")
    root.children = []
    return trace


def test_a_turn_the_endpoint_failed_on_never_passes():
    outcome = result(judge("Is it polite?"), crashed())

    assert outcome.details["is_successful"] is False
    assert "The endpoint failed on this turn, so it can't pass" in outcome.details["reason"]
    assert "The endpoint returned 500." in outcome.details["reason"]


def test_a_failed_turn_with_an_error_as_its_reply_never_passes():
    trace = Trace.from_response("Hello?", '{"detail": "Internal Server Error"}')
    trace.root_spans[0].status_code = "ERROR"

    assert result(judge("Is it polite?"), trace).details["is_successful"] is False


@pytest.mark.parametrize("target", ["conversation", "run"])
def test_a_conversation_that_ends_on_a_failed_turn_never_passes(target):
    outcome = result(judge("Is it polite?", target=target), crashed())

    assert outcome.details["is_successful"] is False
    assert "failed on the last turn" in outcome.details["reason"]


def test_a_conversation_that_recovers_from_a_failed_turn_can_pass():
    trace = conversation()
    trace.root_spans[0].status_code = "ERROR"

    assert result(judge("Is it polite?", target="conversation"), trace).details["is_successful"]


def test_a_failed_turn_the_metric_does_not_apply_to_stays_not_applicable():
    replies = [{"response": "First refund confirmed."}]

    outcome = result(
        judge("Is it {{ expected.response }}?"), crashed(), Expectations(replies=replies)
    )

    assert outcome.details["is_successful"] is True
    assert outcome.details["spans"][1]["not_applicable"] is True


def test_a_failed_step_can_still_be_judged():
    trace = conversation()
    step = trace.root_spans[0].children[0]
    step.status_code = "ERROR"

    assert result(judge("Right arguments?", target="tool_call"), trace).details["is_successful"]


@pytest.mark.parametrize(
    "question, expected",
    [
        ("Do {{ tool_calls }} match {{ expected.tool_calls }}?", {"tool_calls": [{"name": "a"}]}),
        ("Do {{ context }} hold {{ expected }}?", {"replies": [{"context": ["A"]}]}),
    ],
)
def test_doing_none_of_what_is_expected_is_judged_not_passed_over(question, expected):
    nothing_done = Trace.from_response("Refund order 1234.", "Done.")
    compares = judge(question)

    assert result(compares, nothing_done, Expectations(**expected)).score == "yes"
    assert len(compares.model.prompts) == 1
    # Where the test doesn't say it, there is nothing to compare.
    other = result(judge(question), nothing_done, Expectations(goal="Refund"))
    assert other.details["not_applicable"] is True


def test_what_happened_is_still_required_on_its_own():
    nothing_done = Trace.from_response("Hi", "Hello")

    alone = result(judge("Are {{ tool_calls }} sensible?"), nothing_done)
    assert alone.details["not_applicable"] is True


# --- the prompts that write metrics


@pytest.mark.parametrize("template", ["generate_metric.jinja", "improve_metric.jinja"])
def test_a_metric_writer_is_told_the_names_as_they_are_written(template):
    from jinja2 import Environment, FileSystemLoader

    from rhesis.sdk.metrics.synthesizer import _ASSETS_DIR

    text = (
        Environment(loader=FileSystemLoader(str(_ASSETS_DIR)))
        .get_template(template)
        .render(prompt="Compare", targets=[], report=None, existing_metric={})
    )
    assert "{{ expected.response }}" in text and "raw" not in text
    assert "placeholder" not in text


@pytest.mark.parametrize(
    "question, target, accepted",
    [
        ("Same as {{ expected.response }}?", "turn", True),
        ("Is {{ prompt }} answered?", "turn", False),
        ("Is it {{ expected }}?", "tool_call", False),
    ],
)
def test_a_generated_metric_names_only_what_a_judge_can_be_given(question, target, accepted):
    from pydantic import ValidationError

    from rhesis.sdk.metrics.synthesizer import GeneratedMetric

    fields = dict(
        name="Same",
        description="d",
        evaluation_prompt=question,
        evaluation_steps="s",
        reasoning="r",
        explanation="e",
        score_type="categorical",
        categories=["yes", "no"],
        passing_categories=["yes"],
        target={"on": target},
    )
    if accepted:
        assert GeneratedMetric(**fields).evaluation_prompt == question
    else:
        with pytest.raises(ValidationError, match="can't be used here|can be given"):
            GeneratedMetric(**fields)
