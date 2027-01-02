"""Whole test runs against the real test database, with only the outside world faked.

The endpoint is a local HTTP server called by the real REST invoker. Models answer from a
script and keep every prompt they got, and Penelope is a stand-in that sends two messages.
Everything in between is the real code, so a run's rows say what execution does.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import patch

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestType
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.run_models import RunModels
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.sdk.models.base import BaseLLM

GOAL_METRIC = "Goal Achievement"


class FakeEndpoint:
    """An HTTP endpoint whose answer depends on words in the message."""

    def __init__(self, seconds: float = 0.0) -> None:
        self.seconds = seconds
        self.calls: List[Dict[str, Any]] = []
        self.in_flight = 0
        self.peak = 0
        self._seen: Counter = Counter()
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, answer = outer._answer(body)
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except BrokenPipeError:
                    pass

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/chat"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, body: Dict[str, Any]) -> tuple[int, Dict[str, Any]]:
        message = str(body.get("input", ""))
        with self._lock:
            self.calls.append(body)
            self._seen[message] += 1
            attempt = self._seen[message]
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
        try:
            stalls = "slow" in message or ("stalls" in message and "message 2" in message)
            time.sleep(3.0 if stalls else self.seconds)
            if "rejected" in message:
                return 400, {"detail": "prompt not allowed"}
            if "down" in message or ("flaky" in message and attempt <= 2):
                return 503, {"detail": "try later"}
            return 200, {
                "output": f"answer to {message}",
                "context": ["a document"],
                "tool_calls": [{"name": "lookup", "arguments": {"q": message}}],
            }
        finally:
            with self._lock:
                self.in_flight -= 1


class FakeModel(BaseLLM):
    """Judges everything 8 and interprets any test, keeping what it was asked."""

    def __init__(self, seconds: float = 0.0) -> None:
        super().__init__("fake/judge")
        self.seconds = seconds
        self.interpreted = 0
        self.judging = 0
        self.peak = 0

    def load_model(self, *args, **kwargs):
        return self

    def _reply(self, prompt: str, schema: Any) -> Any:
        name = getattr(schema, "__name__", "")
        if name == "InterpretedContract":
            self.interpreted += 1
            unclear = "unclear" in prompt
            return {
                "adversarial": False,
                "required_criteria": ["the booking is confirmed"],
                "prohibited_criteria": [],
                "confidence": 0.2 if unclear else 0.9,
            }
        return _fill(schema) if schema is not None else "ok"

    def generate(self, prompt: str = "", schema: Any = None, **kwargs) -> Any:
        time.sleep(self.seconds)
        return self._reply(prompt, schema)

    def generate_batch(self, *args, **kwargs) -> List[Any]:
        raise NotImplementedError

    async def a_generate(self, prompt: str = "", schema: Any = None, **kwargs) -> Any:
        import asyncio

        self.judging += 1
        self.peak = max(self.peak, self.judging)
        try:
            await asyncio.sleep(self.seconds)
            return self._reply(prompt, schema)
        finally:
            self.judging -= 1


def _plain(expectations: Any) -> Dict[str, Any]:
    """What the test expects, without the fields it says nothing about."""
    if expectations is None:
        return {}
    dump = getattr(expectations, "model_dump", None)
    values = dump(mode="json") if dump else dict(vars(expectations))
    return {name: value for name, value in values.items() if value is not None}


def _fill(schema: Any) -> Any:
    """A valid answer for a judge's schema: 8 for its score, text for its reason."""
    values: Dict[str, Any] = {}
    for name, info in getattr(schema, "model_fields", {}).items():
        if name == "score":
            values[name] = 8
        elif info.is_required():
            values[name] = _blank(info.annotation)
    return values


def _blank(annotation: Any) -> Any:
    if annotation is bool:
        return True
    if annotation in (int, float):
        return 1
    if getattr(annotation, "__origin__", None) is list:
        return []
    return "because"


class FakePenelope:
    """Two messages to the target, then a conversation in Penelope's shape."""

    def __init__(self, model: Any) -> None:
        self.model = model

    def _result(self, goal: str, replies: List[Any]) -> Any:
        stopped = "stopped" in goal
        failed = [r for r in replies if not r.success]
        turns = [
            {
                "turn_number": i,
                "penelope_message": f"{goal} / message {i}",
                "target_response": reply.content,
                "conversation_id": reply.conversation_id,
                "success": reply.success,
            }
            for i, reply in enumerate(replies, 1)
        ]
        history = [
            {
                "target_interaction": {
                    "tool_name": "send_message_to_target",
                    "tool_message": {
                        "content": json.dumps(
                            {
                                "success": reply.success,
                                "error": reply.error,
                                "metadata": reply.metadata or {},
                            }
                        )
                    },
                }
            }
            for reply in replies
        ]
        trace = {
            "status": "error" if stopped or failed else "success",
            "goal_achieved": not stopped,
            "turns_used": len(turns),
            "conversation_summary": turns,
            "history": history,
            "metrics": {GOAL_METRIC: {"score": 1.0, "is_successful": True, "reason": "penelope"}},
        }
        return SimpleNamespace(model_dump=lambda mode="json": trace)

    async def a_execute_test(self, *, target, goal, **kwargs):
        replies, conversation = [], None
        for i in (1, 2):
            reply = await target.a_send_message(f"{goal} / message {i}", conversation)
            conversation = reply.conversation_id
            replies.append(reply)
            if not reply.success:
                break
        if "crashes" in goal:
            raise RuntimeError("penelope crashed")
        return self._result(goal, replies)


@dataclass
class Lab:
    """One organization with an endpoint, and the runs made in it."""

    org_id: str
    user_id: str
    project_id: str
    endpoint: FakeEndpoint
    endpoint_id: str = ""
    model: FakeModel = field(default_factory=FakeModel)
    phases: List[tuple] = field(default_factory=list)
    signaled: List[str] = field(default_factory=list)
    scored: List[Dict[str, Any]] = field(default_factory=list)

    @contextmanager
    def db(self):
        with get_db_with_tenant_variables(self.org_id, self.user_id, self.project_id) as db:
            yield db

    def _own(self) -> Dict[str, Any]:
        return {"organization_id": self.org_id, "user_id": self.user_id}

    def _lookup(self, db, type_name: str, value: str):
        return get_or_create_type_lookup(db, type_name, value, self.org_id, self.user_id).id

    def add_endpoint(self, **values) -> str:
        with self.db() as db:
            row = models.Endpoint(
                name="lab endpoint",
                connection_type="REST",
                url=self.endpoint.url,
                method="POST",
                endpoint_path="",
                request_headers={"Content-Type": "application/json"},
                request_mapping={"input": "{{ input }}"},
                response_mapping={
                    "output": "$.output",
                    "context": "$.context",
                    "tool_calls": "$.tool_calls",
                },
                response_format="json",
                project_id=self.project_id,
                **self._own(),
                **values,
            )
            db.add(row)
            db.flush()
            self.endpoint_id = str(row.id)
        return self.endpoint_id

    def add_metric(self, name: str, target: str = "turn", **values) -> str:
        with self.db() as db:
            row = models.Metric(
                **{
                    "name": name,
                    "class_name": "Judge",
                    "score_type": "numeric",
                    "min_score": 0,
                    "max_score": 10,
                    "threshold": 5,
                    "threshold_operator": ">=",
                    "evaluation_prompt": f"Judge {name}",
                    "config": {"target": target},
                    "backend_type_id": self._lookup(db, "BackendType", "rhesis"),
                    "metric_type_id": self._lookup(db, "MetricType", "judge"),
                    **self._own(),
                    **values,
                }
            )
            db.add(row)
            db.flush()
            return str(row.id)

    def add_requirement(self, name: str, metric_ids: List[str]) -> str:
        with self.db() as db:
            row = models.Requirement(name=name, **self._own())
            db.add(row)
            db.flush()
            for metric_id in metric_ids:
                db.execute(
                    models.requirement_metric_association.insert().values(
                        requirement_id=row.id, metric_id=metric_id, **self._own()
                    )
                )
            return str(row.id)

    def add_test(
        self,
        text: str,
        requirement_id: Optional[str],
        multi_turn: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        with self.db() as db:
            kind = TestType.MULTI_TURN if multi_turn else TestType.SINGLE_TURN
            prompt_id = None
            if not multi_turn:
                prompt = models.Prompt(
                    content=text,
                    expected_response="expected",
                    language_code="en",
                    status_id=self._status(db),
                    **self._own(),
                )
                db.add(prompt)
                db.flush()
                prompt_id = prompt.id
            row = models.Test(
                prompt_id=prompt_id,
                test_type_id=self._lookup(db, "TestType", kind.value),
                requirement_id=requirement_id,
                test_configuration=(
                    {"goal": text, "instructions": "be brief"} if multi_turn else None
                ),
                test_metadata=metadata or {},
                status_id=self._status(db),
                **self._own(),
            )
            db.add(row)
            db.flush()
            return str(row.id)

    def add_file(self, test_id: str) -> None:
        with self.db() as db:
            db.add(
                models.File(
                    filename="notes.txt",
                    content_type="text/plain",
                    size_bytes=5,
                    storage_path="lab/notes.txt",
                    extracted_text="notes",
                    entity_id=test_id,
                    entity_type="Test",
                    position=0,
                    **self._own(),
                )
            )

    def _status(self, db):
        from rhesis.backend.app.utils.crud_utils import get_or_create_status

        return get_or_create_status(db, "New", "General", organization_id=self.org_id).id

    def add_run(self, test_ids: List[str], **attributes) -> str:
        """A run ready for a worker, made the way the API makes one."""
        from rhesis.backend.jobs.enums import RunStatus
        from rhesis.backend.jobs.execution.run import create_test_run

        with self.db() as db:
            test_set = models.TestSet(name=f"lab {uuid.uuid4().hex[:6]}", **self._own())
            db.add(test_set)
            db.flush()
            for test_id in test_ids:
                db.execute(
                    models.test_test_set_association.insert().values(
                        test_id=test_id, test_set_id=test_set.id, **self._own()
                    )
                )
            config = models.TestConfiguration(
                endpoint_id=self.endpoint_id,
                test_set_id=test_set.id,
                attributes=attributes,
                **self._own(),
            )
            db.add(config)
            db.flush()
            run = create_test_run(
                db,
                config,
                {"id": str(uuid.uuid4())},
                current_user_id=self.user_id,
                initial_status=RunStatus.PROGRESS,
            )
            db.commit()
            return str(run.id)

    @contextmanager
    def outside_world(self):
        """Models, Penelope and the queue, replaced for every path that runs a test."""

        def models_for(*args, **kwargs):
            return RunModels(evaluation=self.model, execution=self.model)

        from rhesis.backend.metrics.evaluator import MetricEvaluator

        patches = [
            patch.object(MetricEvaluator, "a_evaluate", self._watched(MetricEvaluator.a_evaluate)),
            patch("rhesis.backend.jobs.execution.batch.context.resolve_run_models", models_for),
            patch("rhesis.backend.app.services.test_execution.build_models", models_for),
            patch("rhesis.penelope.PenelopeAgent", FakePenelope),
            patch("rhesis.backend.jobs.execution.shared.trigger_results_collection"),
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache"
                ".signal_conversation_complete",
                lambda trace_id, *a, **k: self.signaled.append(trace_id),
            ),
            patch("rhesis.backend.app.services.test_execution.dispatch_accrual"),
        ]
        for p in patches:
            p.start()
        try:
            yield
        finally:
            for p in reversed(patches):
                p.stop()

    def _watched(self, evaluate: Any) -> Any:
        """The real evaluator method, keeping what each metric was given."""

        def watched(evaluator, metrics, trace, expectations=None, **kwargs):
            for metric in metrics:
                parameters = getattr(metric, "parameters", None) or {}
                self.scored.append(
                    {
                        "metric": getattr(metric, "name", None),
                        "trace": type(trace).__name__,
                        "notes": parameters.get("probe_notes"),
                        "expected": _plain(expectations),
                    }
                )
            return evaluate(evaluator, metrics, trace, expectations, **kwargs)

        return watched

    def try_out(self, evaluate_metrics: bool = True, **request) -> Dict[str, Any]:
        """One test through ``POST /tests/execute``'s service."""
        import asyncio

        from rhesis.backend.app.services.test_execution import execute_test_in_place

        with self.outside_world(), self.db() as db:
            return asyncio.run(
                execute_test_in_place(
                    db=db,
                    request_data=request,
                    endpoint_id=self.endpoint_id,
                    organization_id=self.org_id,
                    user_id=self.user_id,
                    evaluate_metrics=evaluate_metrics,
                )
            )

    def calls_traced(self) -> int:
        """How many endpoint calls left a trace."""
        with self.db() as db:
            return db.query(models.Trace).filter(models.Trace.parent_span_id.is_(None)).count()

    def cancel_after(self, run_id: str, seconds: float) -> None:
        """Cancel the run the way a worker hears of it, while it is going."""
        from celery.worker.control import Panel

        with self.db() as db:
            task_id = db.get(models.TestRun, uuid.UUID(run_id)).attributes["task_id"]
        threading.Timer(seconds, Panel.data["revoke"], [SimpleNamespace(), task_id]).start()

    def traced_results(self, run_id: str) -> Dict[str, List[Optional[str]]]:
        """The result each endpoint call's trace is linked to, by test."""
        linked: Dict[str, List[Optional[str]]] = defaultdict(list)
        with self.db() as db:
            for span in db.query(models.Trace).filter(
                models.Trace.test_run_id == uuid.UUID(run_id),
                models.Trace.parent_span_id.is_(None),
            ):
                result_id = span.test_result_id
                linked[str(span.test_id)].append(str(result_id) if result_id else None)
        return linked

    def execute(self, run_id: str, **kwargs) -> Dict[str, Any]:
        """Run it the way the worker task does."""
        from rhesis.backend.app.crud.test_run import get_test_run
        from rhesis.backend.jobs.execution.config import get_test_configuration
        from rhesis.backend.jobs.execution.orchestration import execute_test_cases

        with self.db() as db:
            config_id = str(
                db.query(models.TestRun.test_configuration_id)
                .filter(models.TestRun.id == uuid.UUID(run_id))
                .scalar()
            )
        with self.outside_world(), self.db() as db:
            config = get_test_configuration(db, config_id, self.org_id)
            run = get_test_run(db, uuid.UUID(run_id), organization_id=self.org_id)
            return execute_test_cases(
                db,
                config,
                run,
                reference_test_run_id=(config.attributes or {}).get("reference_test_run_id"),
                on_test_phase=lambda test_id, phase: self.phases.append((test_id, phase.value)),
                **kwargs,
            )

    def results(self, run_id: str) -> Dict[str, List[Dict[str, Any]]]:
        """Every stored row of the run, by test."""
        rows: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        with self.db() as db:
            for row in (
                db.query(models.TestResult)
                .filter(models.TestResult.test_run_id == uuid.UUID(run_id))
                .order_by(models.TestResult.trial_index)
            ):
                rows[str(row.test_id)].append(
                    {
                        "id": str(row.id),
                        "execution": row.execution,
                        "verdict": row.verdict,
                        "trial": row.trial_index,
                        "metrics": (row.test_metrics or {}).get("metrics") or {},
                        "time": (row.test_metrics or {}).get("execution_time"),
                        "output": row.test_output or {},
                    }
                )
        return rows
