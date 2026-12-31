"""Have a model write a metric's code from a description, for what the project really records."""

import json
from typing import Any, List

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rhesis.backend.app.schemas.code_metric import CodeGenerated, CodeGenerateRequest
from rhesis.backend.app.services.code_metric.answers import ask
from rhesis.backend.app.services.code_metric.preview import UnitOf, units_to_try
from rhesis.backend.app.services.code_metric.runner import MAX_DETAILS_CHARS
from rhesis.backend.app.utils.prompt_fence import fence_untrusted
from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric, check_code
from rhesis.sdk.metrics.targets import Target, evaluate_unit
from rhesis.sdk.models.base import BaseLLM

#: Example units the model sees, and how much of each.
_EXAMPLES = 3
_EXAMPLE_CHARS = 6_000
_TEXT_CHARS = 400


class WrittenCode(BaseModel):
    code: str = Field(description="The whole Python file, with line breaks and indentation")
    explanation: str = Field(
        description="One or two short sentences on what it checks and when it passes. When the "
        "sandbox can't do what was asked, such as opening a link or calling a model, say that "
        "first, and what the code checks instead."
    )


_PROMPT = """Write a Python function called `evaluate` that checks one result of an AI application.

What it should do: {description}

It checks {scored}. It takes any of these parameters, by these exact names:
- input: text the application was given
- output: text it answered
- trace: what happened. Fields: trace_id, input, output, context (list of retrieved texts),
  tool_calls (list of name, arguments, output), metadata (dict the application reported),
  messages (list of role, content, and on some tool_calls, context, metadata), spans (list of
  span_id, parent_id, name, kind, tool_name, model_name, input, output, start_time, end_time,
  duration_ms, cost_usd, status, status_message, attributes, events). A span's kind is such as
  "llm.invoke", "tool.invoke" or "retrieval", its input and output are text, its times ISO text.
- expectations: what the test expects. Fields: response (the answer the test wants), goal,
  instructions, restrictions, contract, tool_calls (list of name, arguments),
  tool_calls_per_turn. Every field is null outside a test, so handle null.

It all is plain JSON data. Read objects as trace.context or trace["context"]. There are no methods.
Any value can be null.

It returns True when the result passes and False when it fails, or a dict with that as "score" and
optionally "reason" (a short sentence for the reader) and "details" (a small dict). Prefer the dict
with a reason. The score is never a number: compare a number with its limit, or a category with the
ones that pass, in the code, and put it in the reason.

It runs in a sandbox, and can import the standard library and: {packages}.
Nothing else is installed. It can't use the network, files, environment variables, threads or
other processes. It has {seconds} seconds for each result, and details can be {details:,}
characters at most. Keep it short, take only the parameters it uses, and add no **kwargs and no
usage example.
Write normal Python, each statement on its own line, laid out like this:

def evaluate(output):
    words = len((output or "").split())
    return {{
        "score": words > 0,
        "reason": f"The answer has {{words}} words.",
    }}
{current}
{examples}
"""

#: What the sandbox gives the code. ``tests/backend/services/test_code_metric_help.py`` holds
#: these, and what the form, the docs and the MCP tools say, to the runner's own settings.
UNIT_SECONDS = 5
#: The packages the runner's Python has, by import name.
PACKAGES = (
    "fastjsonschema",
    "jmespath",
    "jsonpath_ng",
    "deepdiff",
    "sqlglot",
    "bs4",
    "markdown_it",
    "dateutil",
)


def generate_code(
    db: Session,
    model: BaseLLM,
    organization_id: str,
    project_id: str,
    body: CodeGenerateRequest,
) -> CodeGenerated:
    """Code for ``body.description``. Raises ValueError when the model's code can't run even
    after one retry, and RuntimeError when the model fails. ``db`` must be scoped to the
    project."""
    target = Target.coerce(body.target)
    units, _ = units_to_try(db, organization_id, project_id, target)
    prompt = _PROMPT.format(
        description=body.description,
        scored=target.describe(short=True, pass_rule=False),
        packages=", ".join(PACKAGES),
        seconds=UNIT_SECONDS,
        details=MAX_DETAILS_CHARS,
        current=_current(body),
        examples=_examples(target, units),
    )
    written = ask(model, prompt, WrittenCode, lambda answer: check_code(answer.code))
    return CodeGenerated(code=written.code.strip() + "\n", explanation=written.explanation)


def _current(body: CodeGenerateRequest) -> str:
    if not body.current_code:
        return ""
    parts = [
        "\nStart from the code there is now, and change only what is needed.",
        fence_untrusted(body.current_code, "current code"),
    ]
    if body.error:
        parts.append(fence_untrusted(body.error, "error it gave"))
    return "\n".join(parts)


def _examples(target: Target, units: List[UnitOf]) -> str:
    shown = [_example(target, unit) for _, unit in units[:_EXAMPLES]]
    return "\n" + fence_untrusted("\n\n".join(shown), "examples of what evaluate receives")


def _example(target: Target, unit: Any) -> str:
    """One unit as the code gets it, with long texts cut."""
    received: List[dict] = []

    def keep(code: str, data: dict) -> dict:
        received.append(data)
        return {"status": "ok", "score": 1.0}

    metric = CodeMetric(code="", name="example")
    metric.run_code = keep
    evaluate_unit(metric, target if unit.span is not None else "run", unit)
    return json.dumps(_cut(received[0]), indent=1)[:_EXAMPLE_CHARS]


def _cut(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _TEXT_CHARS:
        return value[:_TEXT_CHARS] + "…"
    if isinstance(value, dict):
        return {key: _cut(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_cut(item) for item in value]
    return value
