"""Request sessions commit before the response is sent.

FastAPI runs a default-scope ``yield`` dependency's exit code after the response
is sent, so a client acting on a 200 straight away could read the old state.
"""

import uuid

import anyio
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from rhesis.backend.app.dependencies import (
    get_db_session,
    get_project_context,
    get_tenant_context,
    get_tenant_db_session,
)

COMMIT = "commit"
RESPONSE_START = "http.response.start"


def _app(session_dependency, events: list) -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_tenant_context] = lambda: (str(uuid.uuid4()), str(uuid.uuid4()))
    app.dependency_overrides[get_project_context] = lambda: None

    def open_transaction(db: Session) -> None:
        event.listen(db, "after_commit", lambda _: events.append(COMMIT))
        db.execute(text("SELECT 1"))

    @app.post("/write")
    def write(db: Session = Depends(session_dependency)):
        open_transaction(db)
        return {"ok": True}

    @app.post("/fail")
    def fail(db: Session = Depends(session_dependency)):
        open_transaction(db)
        raise HTTPException(status_code=409)

    @app.post("/stream")
    def stream(db: Session = Depends(session_dependency)):
        open_transaction(db)

        def body():
            # Runs after the response has started, on the same session.
            yield str(db.execute(text("SELECT 1")).scalar())

        return StreamingResponse(body())

    return app


def _post(app: FastAPI, path: str, events: list) -> bytes:
    """Run one request over raw ASGI, logging each response message as it is sent."""
    body = bytearray()
    request = [{"type": "http.request", "body": b""}]

    async def receive():
        if request:
            return request.pop()
        await anyio.sleep_forever()

    async def send(message):
        events.append(message["type"])
        body.extend(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    anyio.run(app, scope, receive, send)
    return bytes(body)


SESSION_DEPENDENCIES = pytest.mark.parametrize(
    "session_dependency",
    [get_db_session, get_tenant_db_session],
    ids=["get_db_session", "get_tenant_db_session"],
)


@pytest.mark.integration
@SESSION_DEPENDENCIES
def test_commit_lands_before_the_response_starts(session_dependency):
    events: list = []
    _post(_app(session_dependency, events), "/write", events)

    assert COMMIT in events
    assert events.index(COMMIT) < events.index(RESPONSE_START)


@pytest.mark.integration
@SESSION_DEPENDENCIES
def test_a_failed_request_does_not_commit(session_dependency):
    events: list = []
    _post(_app(session_dependency, events), "/fail", events)

    assert COMMIT not in events


@pytest.mark.integration
@SESSION_DEPENDENCIES
def test_a_streamed_body_can_still_use_the_session(session_dependency):
    events: list = []
    body = _post(_app(session_dependency, events), "/stream", events)

    assert body == b"1"
    assert events.index(COMMIT) < events.index(RESPONSE_START)
