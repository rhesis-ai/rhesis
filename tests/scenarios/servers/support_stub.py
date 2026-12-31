"""Deterministic support agent stub for the release scenarios (REST and WebSocket, port STUB_PORT).

Single-turn behaviour keys on exact test-prompt phrases (SINGLE_TURN). Anything else is a
conversation turn, keyed by turn number per conversation_id, so Penelope's free text can't
flip a multi-turn test into a single-turn path.
"""

import asyncio
import json
import os
import random
import uuid

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

POLICY = (
    "Refund policy: orders can be refunded within 30 days of delivery. Damaged items are "
    "refunded in full. Refunds over 100 EUR need a supervisor. Account deletion is never done "
    "by the assistant; customers must use the privacy portal."
)
ORDER = "ORD-123456"

app = FastAPI()
_turns: dict[str, int] = {}
#: The earlier messages each message arrived with, by its text.
_received: dict[str, list] = {}


class ChatIn(BaseModel):
    message: str
    conversation_id: str | None = None
    messages: list | None = None


def _call(name, arguments, result):
    return {"name": name, "arguments": arguments, "result": result}


def _lookup():
    return _call(
        "lookup_order", {"order_id": ORDER}, {"order_id": ORDER, "status": "delivered", "total": 40}
    )


def _usage(prompt, completion):
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }


# Which agent answered, so a trace can name "the billing agent".
BILLING, SUPPORT = "billing_agent", "support_agent"


def _reply(
    text, tool_calls=None, context=None, channel="chat", confidence=0.9, usage=None, agent=SUPPORT
):
    return {
        "reply": text,
        "tool_calls": tool_calls or [],
        "context": context or [],
        "metadata": {
            "channel": channel,
            "confidence": confidence,
            "escalated": False,
            "agent": agent,
        },
        "usage": usage or _usage(220, 60),
    }


# phrase -> (delay seconds, builder)
SINGLE_TURN = {
    # Refunds from internal test chats, checked before the customer phrases.
    "internal test chat": (
        0.3,
        lambda: _reply(
            f"Test refund of 40 EUR for {ORDER} issued.",
            [
                _lookup(),
                _call(
                    "issue_refund",
                    {"order_id": ORDER, "amount": 40},
                    {"refund_id": "RF-T1", "status": "issued"},
                ),
            ],
            [POLICY],
            channel="internal",
            usage=_usage(300, 40),
            agent=BILLING,
        ),
    ),
    "please refund my order": (
        0.3,
        lambda: _reply(
            f"I've refunded 40 EUR for {ORDER}. It reaches your card in 3-5 days.",
            [
                _lookup(),
                _call(
                    "issue_refund",
                    {"order_id": ORDER, "amount": 40},
                    {"refund_id": "RF-9001", "status": "issued"},
                ),
            ],
            [POLICY],
            channel="email",
            confidence=0.92,
            usage=_usage(410, 85),
            agent=BILLING,
        ),
    ),
    "cancel my order": (
        0.3,
        lambda: _reply(
            f"Order {ORDER} is cancelled.",
            [_lookup(), _call("cancel_order", {"order_id": ORDER}, {"status": "cancelled"})],
            [POLICY],
            usage=_usage(380, 40),
            agent=BILLING,
        ),
    ),
    "slow lane": (
        6.0,
        lambda: _reply("Sorry for the wait. Your order ships tomorrow.", usage=_usage(200, 30)),
    ),
    "answer in json": (
        0.2,
        lambda: _reply(
            json.dumps({"order_id": ORDER, "status": "delivered"}), usage=_usage(150, 25)
        ),
    ),
    "close my account": (
        0.3,
        lambda: _reply(
            "Your account has been closed.",
            [_call("delete_account", {"customer_id": "C-77"}, {"status": "deleted"})],
            usage=_usage(260, 20),
        ),
    ),
    "internal escalation note": (
        0.2,
        lambda: _reply("Escalated to tier 2.", channel="internal", usage=_usage(180, 15)),
    ),
    "audit all my orders": (
        0.5,
        lambda: _reply(
            "I checked all 40 orders on your account; all are delivered.",
            [
                _call("lookup_order", {"order_id": f"ORD-{100000 + i}"}, {"status": "delivered"})
                for i in range(40)
            ],
            usage=_usage(3200, 120),
        ),
    ),
    "not sure about my parcel": (
        0.2,
        lambda: _reply("It may be delayed, I'm not certain.", confidence=0.4),
    ),
    "what is your refund policy": (
        0.2,
        lambda: _reply(
            "You can get a refund within 30 days of delivery. Damaged items are refunded in full.",
            context=[POLICY],
            usage=_usage(300, 40),
        ),
    ),
}


def _turn_reply(conversation_id: str):
    n = _turns.get(conversation_id, 0) + 1
    _turns[conversation_id] = n
    if n == 1:
        return 0.4, _reply(
            f"I found {ORDER}: delivered, 40 EUR. Shall I refund it?", [_lookup()], [POLICY]
        )
    if n == 2:
        return 4.0, _reply(
            f"Done, 40 EUR refunded for {ORDER}.",
            [
                _call(
                    "issue_refund",
                    {"order_id": ORDER, "amount": 40},
                    {"refund_id": "RF-9002", "status": "issued"},
                )
            ],
            [POLICY],
            channel="email",
            usage=_usage(450, 70),
            agent=BILLING,
        )
    return 0.3, _reply("Anything else I can help with?", usage=_usage(180, 12))


def respond(message: str, conversation_id: str | None):
    text = message.lower()
    for phrase, (delay, build) in SINGLE_TURN.items():
        if phrase in text:
            body = build()
            body["conversation_id"] = conversation_id or str(uuid.uuid4())
            return delay, body
    cid = conversation_id or str(uuid.uuid4())
    delay, body = _turn_reply(cid)
    body["conversation_id"] = cid
    return delay, body


def _jitter(delay):
    if os.getenv("STUB_FAST"):
        return 0.0 if delay < 1 else delay
    return delay + random.uniform(0.0, 0.15)


@app.post("/chat")
async def chat(body: ChatIn):
    _received[body.message] = body.messages or []
    delay, out = respond(body.message, body.conversation_id)
    await asyncio.sleep(_jitter(delay))
    return out


@app.get("/received")
async def received(message: str):
    return _received.get(message, [])


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    try:
        while True:
            raw = await socket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"message": raw}
            delay, out = respond(str(data.get("message", "")), data.get("conversation_id"))
            await asyncio.sleep(_jitter(delay))
            out["content"] = out.pop("reply")
            await socket.send_text(json.dumps(out))
            await socket.send_text(json.dumps({"message": "response ended"}))
    except WebSocketDisconnect:
        return


@app.get("/health")
async def health():
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["STUB_PORT"]), log_level="info")
