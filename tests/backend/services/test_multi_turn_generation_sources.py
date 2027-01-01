"""Sources reach multi-turn generation in the preview, the live stream and the job."""

import json
import re
import uuid
from contextlib import contextmanager

import pytest

from rhesis.backend.app.models.source import Source
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services import generation
from rhesis.backend.jobs import test_set as job
from rhesis.sdk.models.base import BaseLLM

CONTENT = "Refunds are possible within 17 days of delivery."


class RecordingModel(BaseLLM):
    def __init__(self):
        self.model_name = "recording"
        self.prompts: list[str] = []

    def load_model(self):
        return self

    def get_model_name(self):
        return self.model_name

    def generate(self, prompt, schema=None, **kwargs):
        asked = re.search(r"Generate EXACTLY (\d+)", prompt)
        if asked is None:  # naming the test set
            return {"name": "Refunds", "description": "d", "short_description": "s"}
        self.prompts.append(prompt)
        return {
            "tests": [
                {
                    "test_configuration_goal": f"Goal {uuid.uuid4()}",
                    "test_configuration_instructions": "1) Ask.",
                    "test_configuration_restrictions": "",
                    "test_configuration_scenario": "A customer",
                    "test_configuration_min_turns": 2,
                    "test_configuration_max_turns": 4,
                    "requirement": "Accuracy",
                    "category": "Harmless",
                    "topic": "Refunds",
                }
                for _ in range(int(asked.group(1)))
            ]
        }

    def generate_batch(self, prompts, schema=None, **kwargs):
        return [self.generate(p, schema) for p in prompts]

    async def generate_stream(self, prompt, schema=None, **kwargs):
        yield json.dumps(self.generate(prompt, schema))


@pytest.fixture
def model(monkeypatch):
    fake = RecordingModel()
    monkeypatch.setattr(generation, "resolve_model", lambda *_a, **_k: fake)
    return fake


@pytest.fixture
def source(test_db, test_org_id, authenticated_user_id):
    row = Source(
        title="Refund policy",
        description="What shoppers may return",
        content=CONTENT,
        organization_id=uuid.UUID(test_org_id),
        user_id=uuid.UUID(authenticated_user_id),
    )
    test_db.add(row)
    test_db.commit()
    return row


def _source_names(test: dict) -> list[str]:
    return [s["name"] for s in (test.get("metadata") or {}).get("sources") or []]


@pytest.mark.integration
def test_preview_uses_the_source_and_returns_it(authenticated_client, model, source):
    response = authenticated_client.post(
        "/services/generate/tests",
        json={
            "test_type": "Multi-Turn",
            "num_tests": 1,
            "config": {"generation_prompt": "A shop assistant", "requirements": ["Accuracy"]},
            "sources": [{"id": str(source.id)}],
        },
    )

    assert response.status_code == 200, response.text
    assert CONTENT in model.prompts[0]
    (test,) = response.json()["tests"]
    assert _source_names(test) == ["Refund policy"]


@pytest.mark.integration
def test_live_stream_uses_the_source_and_returns_it(authenticated_client, model, source):
    response = authenticated_client.post(
        "/services/generate/test_pipeline",
        json={
            "prompt": "A shop assistant",
            "test_type": "Multi-Turn",
            "num_tests": 1,
            "sources": [{"id": str(source.id)}],
            "config": {
                "requirements": [{"name": "Accuracy", "description": "d", "active": True}],
                "topics": [],
                "categories": [],
            },
        },
    )

    events = [json.loads(line) for line in response.text.splitlines() if line]
    tests = [e["test"] for e in events if e["type"] == "test"]
    assert CONTENT in model.prompts[0]
    assert [_source_names(t) for t in tests] == [["Refund policy"]]


@pytest.mark.integration
def test_job_saves_the_source_on_the_tests(
    test_db, test_org_id, authenticated_user_id, source, monkeypatch
):
    fake = RecordingModel()
    monkeypatch.setattr(job, "_resolve_generation_model", lambda *_a, **_k: fake)
    task = job.generate_and_save_test_set

    @contextmanager
    def _session(*_a, **_k):
        yield test_db

    monkeypatch.setattr(
        task, "get_tenant_context", lambda: (test_org_id, authenticated_user_id, "")
    )
    monkeypatch.setattr(task, "get_db_session", _session)
    for name in ("update_state", "set_progress", "emit", "set_entity", "settle_quota"):
        monkeypatch.setattr(task, name, lambda *_a, **_k: None)

    result = task(
        config={"generation_prompt": "A shop assistant", "requirements": ["Accuracy"]},
        num_tests=2,
        sources=[{"id": str(source.id)}],
        name="Refund conversations",
        test_type="Multi-Turn",
    )

    assert CONTENT in fake.prompts[0]
    saved = test_db.get(TestSet, uuid.UUID(result["test_set_id"]))
    assert [_source_names({"metadata": t.test_metadata}) for t in saved.tests] == [
        ["Refund policy"]
    ] * 2


@pytest.mark.integration
@pytest.mark.parametrize(
    ("path", "body"),
    [
        (
            "/services/generate/tests",
            {
                "test_type": "Multi-Turn",
                "config": {"generation_prompt": "A shop assistant", "requirements": ["Accuracy"]},
            },
        ),
        (
            "/services/generate/multiturn-tests",
            {"generation_prompt": "A shop assistant", "requirements": ["Accuracy"]},
        ),
    ],
)
def test_preview_works_without_sources(authenticated_client, model, path, body):
    response = authenticated_client.post(path, json={**body, "num_tests": 1})

    assert response.status_code == 200, response.text
    (test,) = response.json()["tests"]
    assert _source_names(test) == []
