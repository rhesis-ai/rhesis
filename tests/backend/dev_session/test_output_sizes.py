"""start_session and get_session stay small enough to read on every turn (contract 14):
measured with o200k_base, the tokenizer of the GPT models Codex and Cursor run."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app.schemas.dev_session import DevSessionDetail, DevSessionStarted
from rhesis.backend.app.services.dev_session.service import (
    RECENT_EVENTS,
    _clip,
    _compact_plan,
    event_line,
)
from rhesis.backend.app.services.instance_readiness import no_model_problem

pytestmark = pytest.mark.unit

PROSE = (
    "The refund tool now retries once on a timeout and checks the order state before it "
    "issues a second refund, so a slow payment provider no longer causes double refunds. "
) * 20


@pytest.fixture(scope="module")
def count():
    tiktoken = pytest.importorskip("tiktoken")
    try:
        encoding = tiktoken.get_encoding("o200k_base")
    except Exception as error:  # the encoding is downloaded on first use
        pytest.skip(f"o200k_base unavailable: {error}")
    return lambda payload: len(encoding.encode(json.dumps(payload, default=str)))


def _ids():
    return uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def test_start_session_is_small(count):
    session_id, project_id, _ = _ids()
    started = DevSessionStarted(
        session_id=session_id,
        url=f"https://app.rhesis.ai/sessions/{session_id}",
        project={"id": project_id, "name": "support-agent", "created": True},
        instance={"kind": "local", "model_ready": False, "problems": [no_model_problem()]},
        budget_usd=2.0,
        approval_mode="plan",
    )

    assert count(started.model_dump(mode="json")) < 300


def test_get_session_at_every_cap_stays_under_the_limit(count):
    session_id, project_id, user_id = _ids()
    start = datetime(2026, 12, 7, 10, tzinfo=timezone.utc)
    events = [
        SimpleNamespace(
            created_at=start + timedelta(minutes=i),
            kind="change",
            data={
                "files": [f"app/services/payments/m{i}/f{j}.py" for j in range(9)],
                "summary": PROSE,
            },
        )
        for i in range(RECENT_EVENTS)
    ]
    plan = {
        "summary": PROSE,
        "flows": [{"name": PROSE, "risk": "high", "why": PROSE} for _ in range(20)],
        "requirement_ids": [str(uuid.uuid4()) for _ in range(100)],
        "metric_ids": [str(uuid.uuid4()) for _ in range(100)],
        "test_set_ids": [str(uuid.uuid4()) for _ in range(100)],
        "probes": [{"name": PROSE, "reads": PROSE} for _ in range(20)],
        "first_check": {"conversations": 5, "estimate_usd": 0.12},
    }
    detail = DevSessionDetail(
        id=session_id,
        user_id=user_id,
        project_id=project_id,
        title=PROSE[:200],
        status="active",
        approval_mode="plan",
        budget_usd=2.0,
        created_at=start,
        url=f"https://app.rhesis.ai/sessions/{session_id}",
        request=_clip(PROSE, 200),
        project={"id": project_id, "name": "support-agent"},
        repo={"name": "support-agent", "key": "github.com/acme/support-agent"},
        plan=_compact_plan(plan),
        events=[event_line(event) for event in events],
        event_count=RECENT_EVENTS,
        items={"created": {"Metric": 3, "Requirement": 2, "Test": 50, "TestSet": 2}},
        permitted_actions=["dev_session:update"],
    )

    assert count(detail.model_dump(mode="json")) < 1_500
