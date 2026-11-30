"""A trace as numbered text for judges: numbering, caps and the fixed format."""

import json

from trace_fixtures import conversation_trace, refund_trace, span, trace, turn

from rhesis.sdk.metrics.targets import Target, matching_units
from rhesis.sdk.metrics.trace_text import (
    FIELD_MAX_CHARS,
    MAX_RENDERED_SPANS,
    TRACE_TEXT_MAX_CHARS,
    keep_root,
    render_trace,
    turns_of,
    unit_span,
)


def _headers(text: str):
    return [line.strip() for line in text.splitlines() if line.strip().startswith("[")]


def test_spans_are_numbered_depth_first():
    rendered = render_trace(refund_trace())

    assert [(s.index, s.name) for s in rendered.spans] == [
        (1, "support-api"),
        (2, "billing_agent"),
        (3, "lookup_order"),
        (4, "issue_refund"),
    ]
    assert rendered.spans[2].span_id == "s3"
    assert not rendered.cut and rendered.left_out == 0


def test_a_units_numbers_match_the_whole_trace():
    whole = refund_trace()
    units = matching_units(whole, Target(on="tool_call"))

    assert [render_trace(unit.trace).spans[0].index for unit in units] == [3, 4]
    assert "[4] tool.invoke issue_refund" in render_trace(units[1].trace).text
    assert unit_span(units[1].trace)["index"] == 4


def test_a_later_turns_numbers_match_the_whole_conversation():
    whole = conversation_trace()
    second = matching_units(whole, Target(on="turn"))[1]

    assert [s.index for s in render_trace(second.trace).spans] == [3, 4]


def test_keep_root_keeps_the_turns_numbers():
    kept = keep_root(conversation_trace(), "c3")

    assert [s.index for s in render_trace(kept).spans] == [3, 4]


def test_a_conversation_or_run_has_no_span_to_judge():
    assert unit_span(refund_trace()) is None


def test_turns_of_cited_spans():
    assert turns_of(conversation_trace(), [4, 2, 4]) == [1, 2]


def test_a_long_field_keeps_its_head_and_tail():
    long_result = "a" * 3000 + "b" * 2000 + "z" * 1000
    rendered = render_trace(
        trace(turn("r", "q", "a", children=[span("x", "tool.invoke", "t", output=long_result)]))
    )

    line = next(line for line in rendered.text.splitlines() if "result:" in line)
    assert line.strip().startswith("result: " + "a" * 1500)
    assert line.endswith("z" * 400)
    assert f"[… {len(long_result) - 1900:,} characters cut …]" in line
    assert len(line.strip()) < len("result: ") + FIELD_MAX_CHARS
    assert rendered.cut


def test_the_unit_root_gets_twice_a_fields_share():
    answer = "x" * 3500
    rendered = render_trace(trace(turn("r", "q", answer)))

    assert answer in rendered.text


def test_the_total_is_capped():
    calls = [span(f"x{i}", "tool.invoke", f"t{i}", output="y" * 5000) for i in range(20)]
    rendered = render_trace(trace(turn("r", "q", "a", children=calls)), max_chars=5000)

    assert len(rendered.text) <= 5000
    assert len(rendered.spans) == 21  # every header stays


def test_spans_past_the_limit_are_left_out_and_counted_by_kind():
    calls = [span(f"x{i}", "tool.invoke", "t") for i in range(120)]
    calls += [span(f"m{i}", "llm.invoke", "gpt") for i in range(80)]
    rendered = render_trace(trace(turn("r", "q", "a", children=calls)))

    assert len(rendered.spans) == MAX_RENDERED_SPANS
    assert rendered.left_out == 201 - MAX_RENDERED_SPANS
    assert rendered.spans[99].index == 100 and rendered.spans[100].index == 152
    assert "[spans 101 to 151 left out: 30 model calls, 21 tool calls]" in rendered.text


def test_reported_spans_are_marked():
    reported = span("x", "tool.invoke", "issue_refund", **{"rhesis.span.source": "reported"})
    rendered = render_trace(trace(turn("r", "q", "a", children=[reported])))

    assert "[2] tool.invoke issue_refund  reported, no timing  ok" in rendered.text


def test_a_model_call_shows_its_last_message():
    messages = [{"role": "system", "content": "Be brief."}] + [
        {"role": "user", "content": f"message {i}"} for i in range(5)
    ]
    call = span("m", "llm.invoke", "gpt-4o-mini", **{"ai.llm.tokens.input": 812})
    call["events"] = [
        {"name": "ai.prompt", "attributes": {"ai.prompt.content": json.dumps(messages)}}
    ]
    rendered = render_trace(trace(turn("r", "q", "a", children=[call])))

    assert "prompt (last of 6 messages): message 4" in rendered.text
    assert "message 3" not in rendered.text
    assert "tokens 812 in" in rendered.text


_EXPECTED = """[1] endpoint.invoke support-api  0.10 s  ok
    metadata: channel=email
    input: Where is my refund for order 42?
    output: Your refund was issued today.
  [2] agent.invoke billing_agent  0.10 s  ok
    [3] tool.invoke lookup_order  0.10 s  ok
        arguments: {"order_id": 42}
    [4] tool.invoke issue_refund  0.10 s  ok
        arguments: {"order_id": 42}"""


def test_the_format_is_fixed():
    whole = refund_trace()
    whole.root_spans[0].attributes["rhesis.reported.metadata.channel"] = "email"

    assert render_trace(whole).text == _EXPECTED


def test_a_long_trace_stays_under_the_prompt_cap():
    calls = [
        span(f"x{i}", "tool.invoke", f"tool_{i}", input="i" * 3000, output="o" * 8000)
        for i in range(300)
    ]
    rendered = render_trace(trace(turn("r", "q" * 10_000, "a" * 10_000, children=calls)))

    assert len(rendered.text) <= TRACE_TEXT_MAX_CHARS
    assert rendered.cut
