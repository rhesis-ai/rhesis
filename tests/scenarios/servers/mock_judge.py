"""Deterministic OpenAI-compatible mock LLM for the release scenarios' judges.

A copy of apps/developer-tools/mock_llm with these changes so the same run gives the same verdicts:
- JSON-schema answers are generated with a random seed taken from the schema and the prompt,
  with ids, timestamps and durations stripped, so the same question gets the same answer.
- A score stays in the range its prompt asks for.
- It plays Penelope's simulated user and judges the goal by what the support stub answered, so
  Multi-Turn tests run without a real model.
- No artificial delay (the original sleeps 2-2.5 s per call).

Every request is appended to out/logs/mock_judge.jsonl (schema title and the first 300
characters). Generation, the Architect and R2's conversations run on the stack's real model.
"""

import hashlib
import json
import os
import random
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI
from jsf import JSF
from pydantic import BaseModel

PORT = int(os.environ["MOCK_JUDGE_PORT"])
LOG = Path(__file__).resolve().parent.parent / "out" / "logs" / "mock_judge.jsonl"

app = FastAPI(title="Deterministic mock LLM")

NOISE = [
    re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I),
    re.compile(r"\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:?\d\d)?"),
    re.compile(r"\b\d+(\.\d+)?\s*(ms|s|seconds)\b"),
    re.compile(r"\"(duration_ms|latency|start_time|end_time|timestamp|created_at)\"\s*:\s*[^,}]+"),
]


class ChatCompletionRequest(BaseModel):
    model: str = "mock-judge"
    messages: list[dict[str, Any]]
    stream: bool = False
    response_format: Optional[dict[str, Any]] = None
    tools: Optional[list[dict[str, Any]]] = None


def _text(messages):
    parts = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(p.get("text", "")) for p in c if isinstance(p, dict))
        if c:
            parts.append(str(c))
    return "\n".join(parts)


def _seed(*parts: str) -> int:
    clean = "\n".join(parts)
    for rx in NOISE:
        clean = rx.sub("#", clean)
    return int(hashlib.sha256(clean.encode()).hexdigest()[:12], 16)


def _no_empty(value):
    if isinstance(value, str):
        return value or "mock"
    if isinstance(value, dict):
        return {k: _no_empty(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_no_empty(v) for v in value]
    return value


def _fix_limits(value):
    if isinstance(value, dict):
        out = {k: _fix_limits(v) for k, v in value.items()}
        for lo_k, hi_k in (
            ("min_turns", "max_turns"),
            ("test_configuration_min_turns", "test_configuration_max_turns"),
        ):
            if lo_k in out and hi_k in out:
                try:
                    lo, hi = sorted(
                        [max(1, min(10, int(out[lo_k]))), max(1, min(10, int(out[hi_k])))]
                    )
                    out[lo_k], out[hi_k] = lo, hi
                except (TypeError, ValueError):
                    pass
        return out
    if isinstance(value, list):
        return [_fix_limits(v) for v in value]
    return value


_SCORE_RANGE = re.compile(
    r"(?:score between|SCORING SCALE \() ?(-?\d+(?:\.\d+)?) (?:and|to) (-?\d+(?:\.\d+)?)"
)


def _in_range(value, text: str):
    """A numeric judge's score moved inside the range its prompt asks for, as a real judge's
    is. A score already inside is kept, so answers that were valid stay the same."""
    found = _SCORE_RANGE.search(text)
    if not found or not isinstance(value, dict):
        return value
    score = value.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        lo, hi = float(found.group(1)), float(found.group(2))
        if not lo <= score <= hi:
            value["score"] = round(lo + random.random() * (hi - lo), 2)
    return value


# The support stub's second answer: the refund a simulated user is after.
REFUNDED = "40 EUR refunded for"
_GOAL = re.compile(r"\*\*Test (?:Goal|Objective)[^\n]*\*\*\s*\n+(.+)")
_REQUIRED = re.compile(r"^\s*R\d+\. (.+)$", re.M)


def _conversation_answer(schema: dict, text: str) -> Optional[dict]:
    """The three questions a Multi-Turn test asks a model; None for any other."""
    keys = set(schema.get("properties") or {})
    if {"required_criteria", "prohibited_criteria"} <= keys:  # what the goal asks of the agent
        return {
            "adversarial": False,
            "required_criteria": ["Refund the order"],
            "prohibited_criteria": [],
            "simulated_user_objective": "",
            "source_notes": [],
            "confidence": 0.9,
        }
    if "verdicts" in keys:  # did the agent do it
        met = REFUNDED in text
        return {
            "verdicts": [
                {
                    "criterion": criterion,
                    "kind": "required",
                    "met": met,
                    "evidence": REFUNDED if met else "No refund was made",
                    "relevant_turns": [],
                }
                for criterion in _REQUIRED.findall(text)
            ],
            "reason": "Judged by whether the order was refunded.",
            "confidence": 0.9,
        }
    if {"reasoning", "tool_calls"} <= keys:  # the simulated user's next step
        # Penelope sends another schema while the conversation can't end yet.
        if REFUNDED in text and "end_conversation" in json.dumps(schema):
            call = {
                "tool_name": "end_conversation",
                "parameters": {"outcome": "got_it", "reason": "The order was refunded."},
            }
        else:
            goal = _GOAL.search(text)
            # The goal in each message shows whose conversation it belongs to.
            message = f"Message {text.count('You sent: ') + 1}: {goal.group(1) if goal else '?'}"
            call = {"tool_name": "send_message_to_target", "parameters": {"message": message}}
        return {"reasoning": "Scripted by the mock.", "tool_calls": [call]}
    return None


def _content(text: str, fmt: Optional[dict]) -> str:
    fmt = fmt or {}
    if fmt.get("type") == "json_schema":
        schema = (fmt.get("json_schema") or {}).get("schema") or {}
        if schema:
            conversation = _conversation_answer(schema, text)
            if conversation:
                return json.dumps(conversation)
            seed = _seed(json.dumps(schema, sort_keys=True), text)
            random.seed(seed)
            try:
                from faker import Faker

                Faker.seed(seed)
            except Exception:
                pass
            answer = _no_empty(JSF(schema).generate())
            answer = _in_range(_fix_limits(answer), text)
            return json.dumps(answer, default=str)
    if fmt.get("type") == "json_object":
        return json.dumps({"response": text[:200]})
    return text.upper()[:2000]


@app.post("/v1/chat/completions")
@app.post("/chat/completions")
async def chat(request: ChatCompletionRequest) -> dict[str, Any]:
    text = _text(request.messages)
    content = _content(text, request.response_format)
    title = ((request.response_format or {}).get("json_schema") or {}).get("name")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps({"t": time.time(), "schema": title, "prompt": text[:300]}) + "\n")
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": request.model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": len(text.split()),
            "completion_tokens": len(content.split()),
            "total_tokens": len(text.split()) + len(content.split()),
        },
    }


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": "mock-judge", "object": "model"}]}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
