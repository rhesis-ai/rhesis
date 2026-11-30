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
