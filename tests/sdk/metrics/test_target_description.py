"""A target read from a description: the model's answer is held to what the traces carry."""

import itertools

import pytest

from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.metrics.conditions import CONDITION_OPS, ConditionOp, SpecialField
from rhesis.sdk.metrics.target_description import (
    DESCRIBE_OPS,
    DescribedTarget,
    DescribeOp,
    DescriptionRejected,
    NoTracesToRead,
    TraceCatalogue,
    describe_target,
    render_prompt,
)
from rhesis.sdk.metrics.targets import Target, TargetKind

CHANNEL = "rhesis.reported.metadata.channel"
DESCRIPTION = "every refund or cancellation the billing agent makes, except for internal test chats"


def span(kind, name=None, children=(), **attributes):
    attrs = {key.replace("__", "."): value for key, value in attributes.items()}
    if kind == "tool.invoke" and name:
        attrs.setdefault("ai.tool.name", name)
    if kind == "agent.invoke" and name:
        attrs.setdefault("ai.agent.name", name)
    return Span(
        span_id=f"{kind}-{name}-{id(attrs)}",
        span_name=f"{kind} {name}",
        span_type=kind,
        attributes=attrs,
        duration_ms=10,
        children=list(children),
    )


def trace(number, tools, channel=None, agent="billing_agent"):
    meta = {} if channel is None else {"rhesis__reported__metadata__channel": channel}
    calls = [span("tool.invoke", tool, **meta) for tool in tools]
    inner = [span("agent.invoke", agent, children=calls)] if agent else calls
    root = span("endpoint.invoke", "chat", children=inner, **meta)
    built = Trace(trace_id=f"t{number}", root_spans=[root])
    built._detail_loaded = True
    return built


def full_traces():
    """Ten traces: refunds and cancellations in billing_agent, two of them internal chats."""
    plan = [
        (["lookup_order", "issue_refund"], "chat"),
        (["lookup_order", "issue_refund"], "email"),
        (["cancel_order"], "chat"),
        (["issue_refund"], "internal"),
        (["lookup_order"], "chat"),
    ]
    return [trace(i, *plan[i % len(plan)]) for i in range(10)]


def bare_traces():
    """The same agent and tools, but no channel on any span."""
    return [trace(i, ["lookup_order", "issue_refund"]) for i in range(6)]


def output_only_traces():
    return [trace(i, [], agent=None) for i in range(4)]


def condition(field, op, *values):
    return {"field": field, "op": op, "values": list(values)}


def phrase(text, conditions=(), within=""):
    return {"phrase": text, "conditions": list(conditions), "within": within}


FULL_ANSWER = {
    "on": "tool_call",
    "phrases": [
        phrase("refund or cancellation", [condition("name", "in", "issue_refund", "cancel_order")]),
        phrase("the billing agent", within="billing_agent"),
        phrase(
            "except for internal test chats",
            [condition("rhesis.reported.metadata.channel", "!=", "internal")],
        ),
    ],
    "not_mapped": [],
}


class FakeModel:
    """Answers with each of ``answers`` in turn, the last one again once they run out, and
    keeps the prompts it was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def generate(self, prompt, schema=None):
        self.prompts.append(prompt)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def describe(answer, traces):
    return describe_target(DESCRIPTION, traces, FakeModel(answer))


class TestFullMapping:
    def test_each_phrase_becomes_a_condition_of_one_target(self):
        result = describe(FULL_ANSWER, full_traces())

        assert result.target == Target(
            on="tool_call",
            within="billing_agent",
            where=[
                {"field": "name", "op": "in", "value": ["issue_refund", "cancel_order"]},
                {"field": "rhesis.reported.metadata.channel", "op": "!=", "value": "internal"},
            ],
        )
        assert result.not_mapped == []
        assert result.problem is None

    def test_each_reading_says_how_many_traces_it_finds(self):
        result = describe(FULL_ANSWER, full_traces())

        assert [(r.phrase, r.matching_traces) for r in result.readings] == [
            ("refund or cancellation", 8),
            ("the billing agent", 10),
            ("except for internal test chats", 8),
        ]
        assert result.traces == 10
        assert "named `issue_refund` or `cancel_order`" in result.readings[0].reading
        assert "inside `billing_agent`" in result.readings[1].reading

    def test_one_name_goes_where_the_editor_shows_it(self):
        answer = {
            "on": "tool_call",
            "phrases": [phrase("each refund", [condition("name", "==", "issue_refund")])],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target == Target(on="tool_call", name="issue_refund")
        assert result.readings[0].matching_traces == 6

    def test_a_tool_name_key_is_read_as_the_name_which_one_shows(self):
        answer = {
            "on": "tool_call",
            "phrases": [phrase("each refund", [condition("ai.tool.name", "==", "issue_refund")])],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target == Target(on="tool_call", name="issue_refund")

    def test_several_tool_names_stay_one_name_condition(self):
        answer = {
            "on": "tool_call",
            "phrases": [
                phrase("refunds", [condition("ai.tool.name", "in", "issue_refund", "cancel_order")])
            ],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target.where[0].field == "name"

    def test_a_value_spelled_otherwise_is_taken_as_the_traces_spell_it(self):
        answer = {
            "on": "tool_call",
            "phrases": [phrase("not internal", [condition(CHANNEL, "!=", "Internal")])],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target.where[0].value == "internal"


AGENT_KEY = "rhesis.reported.metadata.agent"


def mixed_traces():
    """Agent traces with billing_agent spans, and endpoint traces that report the agent in
    their tool calls' metadata only."""
    agent_runs = [trace(i, ["issue_refund"]) for i in range(3)]
    reported = [trace(10 + i, [], agent=None) for i in range(3)]
    for built in reported:
        built.root_spans[0].children = [
            span("tool.invoke", "issue_refund", rhesis__reported__metadata__agent="billing_agent")
        ]
    return agent_runs + reported


class TestAgentNamedTwoWays:
    """In a project with agent traces and endpoint traces, "the billing agent" reads the same
    whichever way the model named it."""

    @pytest.mark.parametrize(
        "agent_phrase",
        [
            phrase("the billing agent", within="billing_agent"),
            phrase("the billing agent", [condition(AGENT_KEY, "==", "billing_agent")]),
            phrase(
                "the billing agent",
                [condition(AGENT_KEY, "==", "billing_agent")],
                within="billing_agent",
            ),
        ],
    )
    def test_it_reads_as_inside_the_agent(self, agent_phrase):
        answer = {
            "on": "tool_call",
            "phrases": [phrase("refunds", [condition("name", "==", "issue_refund")]), agent_phrase],
            "not_mapped": [],
        }

        result = describe(answer, mixed_traces())

        assert result.target == Target(on="tool_call", name="issue_refund", within="billing_agent")
        (note,) = result.readings[1].notes
        assert AGENT_KEY in note and "inside" in note

    def test_metadata_alone_stays_a_condition(self):
        reported = mixed_traces()[3:]
        answer = {
            "on": "tool_call",
            "phrases": [phrase("the billing agent", [condition(AGENT_KEY, "==", "billing_agent")])],
            "not_mapped": [],
        }

        result = describe(answer, reported)

        assert result.target.within is None
        assert result.target.where[0].field == AGENT_KEY


class TestWhatTheTracesLack:
    def test_a_key_no_span_carries_is_reported_not_kept(self):
        result = describe(FULL_ANSWER, bare_traces())

        fields = {c.field for c in result.target.where or ()}
        assert "rhesis.reported.metadata.channel" not in fields
        assert [p.phrase for p in result.not_mapped] == ["except for internal test chats"]
        assert "rhesis.reported.metadata.channel" in result.not_mapped[0].reason

    def test_an_unseen_value_is_dropped_and_said(self):
        result = describe(FULL_ANSWER, bare_traces())

        assert result.target.name == "issue_refund"
        assert any("cancel_order" in note for note in result.readings[0].notes)

    def test_a_key_only_another_kind_carries_names_where_it_is(self):
        traces = [trace(i, ["issue_refund"], agent="billing_agent") for i in range(3)]
        for built in traces:
            built.root_spans[0].attributes["rhesis.reported.metadata.channel"] = "chat"
        answer = {
            "on": "tool_call",
            "phrases": [phrase("not internal", [condition(CHANNEL, "!=", "internal")])],
            "not_mapped": [],
        }

        result = describe(answer, traces)

        assert result.target is None
        [unmapped] = result.not_mapped
        assert "is set on `endpoint.invoke` spans, not on tool calls" in unmapped.reason

    def test_an_unknown_agent_is_reported(self):
        answer = {**FULL_ANSWER, "phrases": [phrase("the billing agent", within="billing")]}

        result = describe(answer, full_traces())

        assert "No agent named `billing`" in result.not_mapped[0].reason

    def test_the_models_own_unmapped_phrases_are_kept(self):
        answer = {
            **FULL_ANSWER,
            "not_mapped": [{"phrase": "on weekends", "reason": "No time of day is recorded"}],
        }

        result = describe(answer, full_traces())

        assert ("on weekends", "No time of day is recorded") in [
            (p.phrase, p.reason) for p in result.not_mapped
        ]


def test_refused_phrases_go_back_once_with_the_reasons():
    wrong_key = {
        **FULL_ANSWER,
        "phrases": FULL_ANSWER["phrases"][:2]
        + [phrase("except for internal test chats", [condition("app.test", "not_exists")])],
    }
    model = FakeModel(wrong_key, FULL_ANSWER)

    result = describe_target(DESCRIPTION, full_traces(), model)

    assert len(model.prompts) == 2
    assert "could not keep" in model.prompts[1] and "app.test" in model.prompts[1]
    assert [r.phrase for r in result.readings][-1] == "except for internal test chats"
    assert result.not_mapped == []


def test_an_unmapped_phrase_naming_a_value_the_spans_carry_is_asked_again():
    lost = {
        **FULL_ANSWER,
        "phrases": FULL_ANSWER["phrases"][:2],
        "not_mapped": [{"phrase": "except for internal test chats", "reason": "No such field"}],
    }
    model = FakeModel(lost, FULL_ANSWER)

    result = describe_target(DESCRIPTION, full_traces(), model)

    assert len(model.prompts) == 2
    assert [r.phrase for r in result.readings][-1] == "except for internal test chats"


def test_a_retry_that_reads_less_is_not_taken():
    model = FakeModel(
        {**FULL_ANSWER, "phrases": [phrase("x", [condition("app.test", "exists")])]},
        {"on": "tool_call", "phrases": [], "not_mapped": []},
    )

    result = describe_target(DESCRIPTION, full_traces(), model)

    assert result.target is None
    assert [p.phrase for p in result.not_mapped] == ["x"]


def test_a_phrase_inside_another_unmapped_one_is_listed_once():
    answer = {
        **FULL_ANSWER,
        "not_mapped": [
            {"phrase": "internal test chats", "reason": "No such field"},
            {"phrase": "except for internal test chats", "reason": "No such field"},
        ],
    }

    result = describe(answer, bare_traces())

    phrases = [p.phrase for p in result.not_mapped]
    assert "except for internal test chats" in phrases
    assert "internal test chats" not in phrases


class TestOutputOnly:
    def test_steps_that_are_not_reported_give_no_target(self):
        answer = {
            "on": "tool_call",
            "phrases": [phrase("each refund", [condition("name", "==", "issue_refund")])],
            "not_mapped": [],
        }

        result = describe(answer, output_only_traces())

        assert result.target is None
        assert "hold no tool calls" in result.problem
        assert "map tool_calls" in result.problem
        assert [p.phrase for p in result.not_mapped] == ["each refund"]

    def test_custom_spans_of_a_missing_step_say_what_to_map(self):
        answer = {
            "on": "span",
            "phrases": [phrase("each refund tool call", [condition("kind", "==", "tool.invoke")])],
            "not_mapped": [],
        }

        result = describe(answer, output_only_traces())

        assert result.target is None
        assert "map tool_calls" in result.problem


def test_a_phrase_the_model_reported_unmapped_is_not_also_read():
    answer = {
        "on": "tool_call",
        "phrases": [
            phrase("every refund", [condition("name", "==", "issue_refund")]),
            phrase("or cancellation", within="billing_agent"),
        ],
        "not_mapped": [{"phrase": "or cancellation", "reason": "No cancellation tool is listed"}],
    }

    result = describe(answer, bare_traces())

    assert [r.phrase for r in result.readings] == ["every refund"]
    assert result.target == Target(on="tool_call", name="issue_refund")


class TestNeverOutsideTheCatalogue:
    """Whatever the model answers, every condition names a key and values a judged span
    carries."""

    FIELDS = ["name", "ai.tool.name", "rhesis.reported.metadata.channel", "app.tier", "kind"]
    VALUES = [["issue_refund"], ["refund_v2"], ["internal"], ["gold"], ["tool.invoke"], []]
    OPS = ["==", "!=", "in", "not_in", "exists", ">"]

    @pytest.mark.parametrize("traces", [full_traces(), bare_traces()], ids=["full", "bare"])
    def test_every_condition_is_in_the_catalogue(self, traces):
        catalogue = TraceCatalogue(traces)
        combos = itertools.product(self.FIELDS, self.OPS, self.VALUES)
        for field, op, values in combos:
            answer = {
                "on": "tool_call",
                "phrases": [phrase("x", [condition(field, op, *values)])],
                "not_mapped": [],
            }
            result = describe(answer, traces)
            if result.target is None:
                continue
            for row in result.target.expand().where:
                if row.field == SpecialField.KIND:
                    continue
                found = catalogue.merged(["tool.invoke"], row.field)
                assert found is not None, (field, op, values)
                picked = row.value if isinstance(row.value, list) else [row.value]
                if row.op in (ConditionOp.EQ, ConditionOp.NE, ConditionOp.IN, ConditionOp.NOT_IN):
                    assert all(str(v) in found.values for v in picked), (field, op, values)


class TestTheAnswer:
    def test_a_broken_answer_is_sent_back_once(self):
        model = FakeModel({"on": "everything"}, FULL_ANSWER)

        result = describe_target(DESCRIPTION, full_traces(), model)

        assert result.target is not None
        assert "previous answer was rejected" in model.prompts[1]

    def test_two_broken_answers_are_refused(self):
        model = FakeModel({"on": "everything"}, {"phrases": "no"})

        with pytest.raises(DescriptionRejected):
            describe_target(DESCRIPTION, full_traces(), model)

    def test_no_traces_means_nothing_to_read(self):
        with pytest.raises(NoTracesToRead):
            describe_target(DESCRIPTION, [], FakeModel(FULL_ANSWER))

    def test_the_prompt_shows_the_catalogue_and_the_description(self):
        prompt = render_prompt(DESCRIPTION, TraceCatalogue(full_traces()))

        assert DESCRIPTION in prompt
        assert "issue_refund" in prompt and "billing_agent" in prompt
        assert "rhesis.reported.metadata.channel" in prompt


class TestParity:
    """The answer's schema offers what the platform takes, and only that."""

    def test_its_operators_are_condition_operators(self):
        assert {op.value for op in DescribeOp} == {op.value for op in DESCRIBE_OPS}
        assert set(DESCRIBE_OPS) <= set(CONDITION_OPS)

    def test_its_targets_are_the_registrys(self):
        schema = DescribedTarget.model_json_schema()
        on = schema["$defs"]["TargetKind"]["enum"]
        assert on == [kind.value for kind in TargetKind]

    def test_its_schema_offers_only_those_operators(self):
        schema = DescribedTarget.model_json_schema()
        assert schema["$defs"]["DescribeOp"]["enum"] == [op.value for op in DESCRIBE_OPS]


class TestWhatATargetCanSay:
    def test_nothing_read_gives_no_target(self):
        answer = {
            "on": "tool_call",
            "phrases": [],
            "not_mapped": [{"phrase": "by the fraud team", "reason": "No team is recorded"}],
        }

        result = describe(answer, full_traces())

        assert result.target is None
        assert result.problem

    def test_a_turn_reads_the_turn_root_only(self):
        """A key a child of the same kind carries is no turn condition."""
        traces = full_traces()
        for built in traces:
            built.root_spans[0].children.append(span("endpoint.invoke", "inner", app__flag="x"))
        answer = {
            "on": "turn",
            "phrases": [phrase("flagged", [condition("app.flag", "==", "x")])],
            "not_mapped": [],
        }

        result = describe(answer, traces)

        assert result.target is None
        assert "app.flag" in result.not_mapped[0].reason

    def test_a_turn_reads_what_its_root_carries(self):
        answer = {
            "on": "turn",
            "phrases": [phrase("not internal", [condition(CHANNEL, "!=", "internal")])],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target == Target(
            on="turn", where=[{"field": CHANNEL, "op": "!=", "value": "internal"}]
        )
        assert result.readings[0].matching_traces == 8

    def test_a_preset_takes_no_other_kind(self):
        answer = {
            "on": "tool_call",
            "phrases": [
                phrase("each refund", [condition("name", "==", "issue_refund")]),
                phrase("agents", [condition("kind", "==", "agent.invoke")]),
            ],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target == Target(on="tool_call", name="issue_refund")
        assert [p.phrase for p in result.not_mapped] == ["agents"]

    def test_custom_spans_must_name_their_kind(self):
        answer = {
            "on": "span",
            "phrases": [phrase("chats", [condition(CHANNEL, "==", "chat")])],
            "not_mapped": [],
        }

        result = describe(answer, full_traces())

        assert result.target is None
        assert "which kind of span" in result.problem
