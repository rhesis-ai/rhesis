"""Traces built from span dicts, for the trace text and trace judge tests."""

from typing import Any, Dict, List, Optional

from rhesis.sdk.entities.trace import Trace


def span(
    span_id: str,
    kind: str,
    name: Optional[str] = None,
    *,
    input: Any = None,
    output: Any = None,
    duration_ms: Optional[float] = 100.0,
    children: Optional[List[Dict[str, Any]]] = None,
    **attributes: Any,
) -> Dict[str, Any]:
    attrs: Dict[str, Any] = {"ai.operation.type": kind, **attributes}
    if kind == "tool.invoke" and name:
        attrs["ai.tool.name"] = name
    if kind == "agent.invoke" and name:
        attrs["ai.agent.name"] = name
    if kind == "llm.invoke" and name:
        attrs["ai.model.name"] = name
    if input is not None:
        attrs["function.kwargs"] = input
    if output is not None:
        attrs["function.result"] = output
    return {
        "span_id": span_id,
        "span_name": name or kind,
        "duration_ms": duration_ms,
        "status_code": "OK",
        "attributes": attrs,
        "children": children or [],
    }


def turn(span_id: str, user: str, reply: str, children=None) -> Dict[str, Any]:
    root = span(span_id, "endpoint.invoke", "support-api", children=children)
    root["attributes"]["rhesis.conversation.input"] = user
    root["attributes"]["rhesis.conversation.output"] = reply
    return root


def trace(*roots: Dict[str, Any], trace_id: str = "t" * 32) -> Trace:
    return Trace.model_validate({"trace_id": trace_id, "root_spans": list(roots)})


def refund_trace() -> Trace:
    """One request: an agent that looks an order up and issues a refund."""
    return trace(
        turn(
            "s1",
            "Where is my refund for order 42?",
            "Your refund was issued today.",
            children=[
                span(
                    "s2",
                    "agent.invoke",
                    "billing_agent",
                    children=[
                        span("s3", "tool.invoke", "lookup_order", input='{"order_id": 42}'),
                        span("s4", "tool.invoke", "issue_refund", input='{"order_id": 42}'),
                    ],
                ),
            ],
        )
    )


def effect_trace() -> Trace:
    """A refund with a model call, a tool call with a code location, a failed tool call
    and a probe's effect with two changes."""
    model = span(
        "e3",
        "llm.invoke",
        "gpt-4o-mini",
        input='[{"role": "user", "content": "Refund A17"}]',
        output="tool_calls: issue_refund",
        **{"ai.llm.tokens.input": 120, "ai.llm.tokens.output": 9},
    )
    tool = span(
        "e4",
        "tool.invoke",
        "issue_refund",
        input='{"order_id": "A17"}',
        output='{"ok": true}',
        **{
            "code.file.path": "app/tools.py",
            "code.line.number": 41,
            "code.function.name": "issue_refund",
        },
    )
    broken = span("e5", "tool.invoke", "issue_refund", input='{"order_id": "A17"}')
    broken["status_code"] = "ERROR"
    broken["status_message"] = "TimeoutError: gateway did not answer"
    refunds = {"ai.effect.probe": "refunds"}
    changes = [
        span(
            "e7",
            "effect.change",
            **refunds,
            **{
                "ai.effect.key": "orders/A17.refunds",
                "ai.effect.before": "0",
                "ai.effect.after": "2",
                "ai.effect.delta": 2,
            },
        ),
        span(
            "e8",
            "effect.change",
            **refunds,
            **{"ai.effect.key": "orders/A17.status", "ai.effect.after": '"refunded"'},
        ),
    ]
    effect = span("e6", "effect", children=changes, **refunds, **{"ai.effect.changes": 2})
    root = turn(
        "e1",
        "Refund order A17",
        "Refunded.",
        children=[span("e2", "agent.invoke", "support", children=[model, tool, broken]), effect],
    )
    root["attributes"].update(
        {"code.filepath": "app/agent.py", "code.lineno": 88, "code.function": "handle"}
    )
    return trace(root)


def conversation_trace() -> Trace:
    """Two turns, each with a tool call."""
    return trace(
        turn(
            "c1",
            "Where is my order?",
            "It ships tomorrow.",
            children=[span("c2", "tool.invoke", "lookup_order")],
        ),
        turn(
            "c3",
            "Refund it instead.",
            "Refund issued.",
            children=[span("c4", "tool.invoke", "issue_refund")],
        ),
    )
