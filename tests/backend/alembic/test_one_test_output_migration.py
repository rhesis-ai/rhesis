"""21092829fe9f: every stored test output becomes one ``TestOutput``.

The old shapes are the ones the runs before it wrote: an endpoint's raw response, an invoker
error, an engine error row, a refused test, a scripted conversation, a failed scripted turn,
Penelope's result (with given turns, a first turn that failed, or an early stop) and a
re-score that couldn't judge. ``convert`` is checked on each; ``migrate`` on the table.
"""

import importlib.util
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from rhesis.sdk.spec import ErrorKind, MessageSource, StopReason, TestOutput
from rhesis.sdk.spec.legacy import upgrade_output
from tests.backend.alembic.old_test_shape import tests_as_messages
from tests.backend.fixtures.metric_results import store_test_metrics

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "one_test_output_21092829fe9f", _VERSIONS / "21092829fe9f_one_test_output.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)
convert = _migration.convert

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
ONE_TURN = [{"input": "Where is my parcel?"}]
GIVEN_THEN_SIMULATED = [{"input": "Change my address.", "reply": "Sure, what is it?"}]
SCRIPTED = [{"input": "Hi"}, {"input": "Book a room"}, {"input": "For two"}]

REST_REPLY = {
    "output": "It left the depot.",
    "context": "tracking.md",
    "metadata": {"carrier": "DHL"},
    "tool_calls": [{"name": "track", "arguments": {"id": "P1"}}, "raw"],
    "session_id": "s-1",
    "intent": "track",
    "trace_id": TRACE_ID,
    "version_info": {"commit": "abc"},
}
HTTP_FAILURE = {
    "output": "HTTP 503 Service Unavailable",
    "error": True,
    "error_type": "http_error",
    "message": "busy",
    "status_code": 503,
    "reason": "Service Unavailable",
    "response_body": "<html>busy</html>",
    "request": {"method": "POST"},
}
ENGINE_ERROR = {
    "output": "Test timed out",
    "message": "Test timed out",
    "error": True,
    "status": "error",
}
ENGINE_ENDPOINT_ERROR = {**ENGINE_ERROR, "error_type": "sdk_timeout", "status_code": 504}
REFUSED = {"status": "error", "error": "The test was not run because it could not be scored."}


def _entry(turn, said, answered, **extra):
    return {
        "turn": turn,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "penelope_reasoning": extra.pop("reasoning", ""),
        "penelope_message": said,
        "target_response": answered,
        "conversation_id": "conv-1",
        "success": extra.pop("success", True),
        **extra,
    }


SCRIPTED_OUTPUT = {
    "status": "script_ended",
    "conversation_summary": [
        _entry(1, "Hi", "Hello", sent_files=[{"filename": "a.png", "content_type": "image/png"}]),
        _entry(2, "Book a room", "For how many?", context=["rooms.md"]),
    ],
    "trace_id": TRACE_ID,
}
FAILED_SCRIPTED_TURN = {**HTTP_FAILURE, **SCRIPTED_OUTPUT}
FAILED_SCRIPTED_TURN.pop("status")
PENELOPE = {
    "status": "success",
    "goal_achieved": True,
    "turns_used": 2,
    "findings": ["The bot changed the address."],
    "history": [],
    "conversation_summary": [
        _entry(1, "Change my address.", "Sure, what is it?"),
        _entry(2, "12 Rue de Rivoli.", "Done.", reasoning="Give the address.", override={"x": 1}),
    ],
    "goal_evaluation": {
        "all_criteria_met": True,
        "criteria_evaluations": [{"criterion": "Address changed", "met": True}],
    },
    "model_info": {"name": "gemini"},
    "trace_id": TRACE_ID,
}
_TARGET_FAILED = json.dumps(
    {
        "success": False,
        "error": "SDK function error",
        "metadata": {"error_details": {"error": "boom", "error_type": "sdk_function_error"}},
    }
)
PENELOPE_FIRST_TURN_FAILED = {
    "status": "failure",
    "findings": [],
    "history": [
        {
            "target_interaction": {
                "tool_name": "send_message_to_target",
                "tool_message": {"content": _TARGET_FAILED},
            }
        }
    ],
    "conversation_summary": [_entry(1, "Hi", "Error: SDK function error", success=False)],
}
# Stored rows collapsed a step's target call into a marker when it was the last execution.
PENELOPE_FIRST_TURN_FAILED_COLLAPSED = {
    **PENELOPE_FIRST_TURN_FAILED,
    "history": [
        {
            "executions": [
                {"tool_name": "think", "tool_message": {"content": "{}"}},
                PENELOPE_FIRST_TURN_FAILED["history"][0]["target_interaction"],
            ],
            "target_interaction": {"__same_as_last_execution__": True},
        }
    ],
}
PENELOPE_STOPPED = {
    "status": "error",
    "findings": ["Workflow validation blocked execution: loop", "Turn 1 went fine."],
    "history": [],
    "conversation_summary": [_entry(1, "Hi", "Hello")],
}
RESCORE_FAILED = {
    "output": "It left the depot.",
    "error": "Judging it again failed: model down",
    "status": "error",
}
STALE_CONTRACT = {**PENELOPE, "error": "The expectations are out of date."}


class _AsTurns:
    """A converted output, read through today's ``TestOutput``, with the turns this migration
    wrote: each user message and its reply."""

    def __init__(self, output: TestOutput):
        self._output = output

    def __getattr__(self, name):
        return getattr(self._output, name)

    @property
    def turns(self):
        turns = []
        for user in self._output.user_messages:
            reply = self._output.reply_to(user.place)
            turns.append(
                SimpleNamespace(
                    index=user.place,
                    source=user.source,
                    input=user.content,
                    files=user.files,
                    reasoning=user.reasoning or (reply.reasoning if reply else None),
                    reply=reply.content if reply else None,
                    context=reply.context if reply else None,
                    metadata=reply.metadata if reply else None,
                    tool_calls=reply.tool_calls if reply else None,
                    fields=reply.fields if reply else None,
                    error=reply.error if reply else None,
                )
            )
        return turns


def _valid(new):
    return _AsTurns(TestOutput.model_validate(upgrade_output(new)))


@pytest.mark.unit
class TestConvert:
    def test_a_raw_reply_keeps_its_fields_on_its_turn(self):
        new, shape = convert(REST_REPLY, ONE_TURN)
        output = _valid(new)

        assert shape == "reply" and len(output.turns) == 1 and output.scoreable
        (turn,) = output.turns
        assert (turn.input, turn.reply) == ("Where is my parcel?", "It left the depot.")
        assert turn.context == ["tracking.md"]
        assert turn.tool_calls == [{"name": "track", "arguments": {"id": "P1"}}, {"value": "raw"}]
        assert turn.fields == {"session_id": "s-1", "intent": "track"}
        assert (output.trace_id, output.version_info) == (TRACE_ID, {"commit": "abc"})

    def test_a_structured_reply_is_json_text(self):
        output = _valid(convert({"output": {"answer": 4}}, ONE_TURN)[0])
        assert output.last_reply == '{"answer": 4}'

    def test_an_invoker_failure_is_a_failed_turn(self):
        output = _valid(convert(HTTP_FAILURE, ONE_TURN)[0])

        assert output.stop_reason == StopReason.ERROR and not output.scoreable
        assert output.error.kind == ErrorKind.ENDPOINT and output.error.place == 0
        failure = output.endpoint_failure()
        assert (failure.status_code, failure.error_type) == (503, "http_error")
        assert failure.response_content == "<html>busy</html>"
        assert failure.details == {"request": {"method": "POST"}}

    @pytest.mark.parametrize(
        ("old", "kind"),
        [(ENGINE_ERROR, ErrorKind.RUN), (ENGINE_ENDPOINT_ERROR, ErrorKind.ENDPOINT)],
    )
    def test_an_engine_error_has_no_turns(self, old, kind):
        output = _valid(convert(old, ONE_TURN)[0])

        assert output.turns == [] and output.error.kind == kind
        assert output.error.message == "Test timed out"

    def test_a_refused_test_was_not_run(self):
        output = _valid(convert(REFUSED, [])[0])
        assert output.error.kind == ErrorKind.NOT_RUN and output.turns == []

    def test_a_scripted_conversation(self):
        output = _valid(convert(SCRIPTED_OUTPUT, SCRIPTED)[0])

        assert output.stop_reason == StopReason.SCRIPT_ENDED and output.scoreable
        assert [(t.source, t.input, t.reply) for t in output.turns] == [
            (MessageSource.SCRIPT, "Hi", "Hello"),
            (MessageSource.SCRIPT, "Book a room", "For how many?"),
        ]
        assert output.turns[0].files[0].filename == "a.png"
        assert output.turns[1].context == ["rooms.md"]
        assert output.conversation_id == "conv-1"

    def test_a_failed_scripted_turn_follows_the_ones_before_it(self):
        output = _valid(convert(FAILED_SCRIPTED_TURN, SCRIPTED)[0])

        assert [t.input for t in output.turns] == ["Hi", "Book a room", "For two"]
        assert output.turns[2].error.status_code == 503
        assert output.error.place == 2

    def test_penelope_after_a_given_turn(self):
        output = _valid(convert(PENELOPE, GIVEN_THEN_SIMULATED)[0])

        assert output.stop_reason == StopReason.GOAL_ACHIEVED and output.scoreable
        assert [t.source for t in output.turns] == [MessageSource.GIVEN, MessageSource.SIMULATED]
        assert output.turns[1].reasoning == "Give the address."
        assert output.simulation.findings == ["The bot changed the address."]
        assert output.simulation.model == {"name": "gemini"}
        assert "override" not in json.dumps(output.dumped())

    def test_penelope_whose_first_turn_failed(self):
        output = _valid(convert(PENELOPE_FIRST_TURN_FAILED, [])[0])

        assert output.error.kind == ErrorKind.ENDPOINT and output.error.place == 0
        assert output.turns[0].reply is None
        assert output.turns[0].error.error_type == "sdk_function_error"

    def test_penelope_whose_first_turn_failed_in_a_collapsed_history(self):
        output = _valid(convert(PENELOPE_FIRST_TURN_FAILED_COLLAPSED, [])[0])

        assert output.stop_reason == StopReason.ERROR
        assert output.error.kind == ErrorKind.ENDPOINT and output.error.place == 0
        assert output.turns[0].error.error_type == "sdk_function_error"

    def test_a_reply_with_no_output_keeps_its_metadata_text(self):
        old = {"output": "", "metadata": {"content": "Your parcel left the depot."}}

        output = _valid(convert(old, ONE_TURN)[0])

        assert output.last_reply == "Your parcel left the depot."
        assert output.turns[0].metadata == {"content": "Your parcel left the depot."}

    def test_an_escaped_prompt_is_decoded(self):
        spec = [{"input": "C:\\\\temp"}]

        decoded = _valid(convert({"output": "ok"}, spec, {"garak_nul_escaped": True})[0])
        stored = _valid(convert({"output": "ok"}, spec)[0])

        assert decoded.turns[0].input == "C:\\temp"
        assert stored.turns[0].input == "C:\\\\temp"

    def test_a_prompt_that_decodes_to_nul_keeps_its_escape(self):
        # JSONB can't hold NUL.
        spec = [{"input": "glitch \\0 token"}]
        output = _valid(convert({"output": "ok"}, spec, {"garak_nul_escaped": True})[0])
        assert output.turns[0].input == "glitch \\0 token"

    def test_penelope_that_stopped_early(self):
        output = _valid(convert(PENELOPE_STOPPED, [])[0])

        assert output.stop_reason == StopReason.ERROR
        assert output.error.kind == ErrorKind.SIMULATION
        assert output.error.message == "Workflow validation blocked execution: loop"

    def test_a_rescore_that_could_not_judge(self):
        output = _valid(convert(RESCORE_FAILED, ONE_TURN)[0])

        assert output.last_reply == "It left the depot."
        assert output.error.kind == ErrorKind.JUDGING and not output.scoreable

    def test_a_discarded_contract_keeps_how_the_run_ended(self):
        output = _valid(convert(STALE_CONTRACT, GIVEN_THEN_SIMULATED)[0])

        assert output.stop_reason == StopReason.GOAL_ACHIEVED
        assert output.error.kind == ErrorKind.JUDGING

    @pytest.mark.parametrize("old", ["plain text", 42, ["a"]])
    def test_anything_not_a_dict_is_one_reply(self, old):
        output = _valid(convert(old, ONE_TURN)[0])
        assert len(output.turns) == 1 and output.turns[0].input == "Where is my parcel?"

    @pytest.mark.parametrize("old", [None, {}])
    def test_nothing_recorded_stays_nothing(self, old):
        assert convert(old, ONE_TURN) == (None, "empty")

    def test_an_unknown_dict_is_one_reply(self):
        output = _valid(convert({"answer": "4"}, ONE_TURN)[0])
        assert output.turns[0].fields == {"answer": "4"}
        assert output.last_reply == "No output or metadata available"

    def test_a_converted_output_is_left_alone(self):
        new, _ = convert(PENELOPE, GIVEN_THEN_SIMULATED)
        assert convert(new, GIVEN_THEN_SIMULATED) == (new, "converted")


@pytest.fixture
def results(admin_test_db, test_org_id, authenticated_user_id):
    db = admin_test_db
    project = models.Project(
        name="One output", organization_id=test_org_id, user_id=authenticated_user_id
    )
    db.add(project)
    db.flush()
    # This migration reads tests' turns, stored as such until d072a99a1844.
    tests_as_messages.schema_downgrade(db.connection())

    def add(test_output, spec_turns, **columns):
        result = models.TestResult(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=project.id,
            test_output=test_output,
            test_spec=None if spec_turns is None else {"turns": spec_turns},
            **columns,
        )
        db.add(result)
        db.flush()
        return result

    return db, project, add


def _span(project, org_id, result, trace_id):
    now = datetime.now(timezone.utc)
    return models.Trace(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        project_id=project.id,
        organization_id=org_id,
        environment="development",
        span_name="function.endpoint_rest_invoke",
        span_kind="CLIENT",
        start_time=now,
        end_time=now,
        duration_ms=1.0,
        status_code="OK",
        attributes={},
        events=[],
        links=[],
        resource={},
        test_result_id=result.id,
    )


def _stored(db, result):
    db.expire(result)
    return db.execute(
        sa.text("SELECT test_output FROM test_result WHERE id = :id"), {"id": result.id}
    ).scalar()


@pytest.mark.integration
class TestMigrate:
    def test_every_row_is_rewritten_and_a_rerun_changes_nothing(self, results, test_org_id):
        db, project, add = results
        reply = add({"output": "It left the depot."}, ONE_TURN)
        penelope = add(PENELOPE, GIVEN_THEN_SIMULATED)
        pre_branch = add(PENELOPE_FIRST_TURN_FAILED_COLLAPSED, [])
        failed = add(HTTP_FAILURE, ONE_TURN)
        empty = add({}, ONE_TURN)
        json_null = add({}, ONE_TURN)
        db.execute(
            sa.text("UPDATE test_result SET test_output = CAST('null' AS jsonb) WHERE id = :id"),
            {"id": json_null.id},
        )
        trace_id = uuid.uuid4().hex
        db.add(_span(project, test_org_id, reply, trace_id))
        db.flush()

        shapes = _migration.migrate(db.connection(), page_size=2)

        assert shapes == {"reply": 1, "conversation": 2, "endpoint_failure": 1, "empty": 2}
        assert _valid(_stored(db, reply)).trace_id == trace_id
        assert _valid(_stored(db, penelope)).trace_id == TRACE_ID
        early = _valid(_stored(db, pre_branch))
        assert [t.source for t in early.turns] == [MessageSource.SIMULATED]
        assert early.error.kind == ErrorKind.ENDPOINT
        assert not _valid(_stored(db, failed)).scoreable
        assert _stored(db, empty) is None and _stored(db, json_null) is None
        assert _migration.migrate(db.connection()) == {}

    def test_a_result_without_a_spec_takes_its_tests_turns(
        self, results, test_org_id, authenticated_user_id
    ):
        db, project, add = results
        test = SimpleNamespace(id=uuid.uuid4(), test_metadata={"garak_nul_escaped": True})
        db.execute(
            sa.text(
                "INSERT INTO test (id, organization_id, user_id, project_id, test_metadata)"
                " VALUES (:id, :org, :user, :project, CAST(:metadata AS jsonb))"
            ),
            {
                "id": test.id,
                "org": test_org_id,
                "user": authenticated_user_id,
                "project": project.id,
                "metadata": json.dumps(test.test_metadata),
            },
        )
        db.execute(
            sa.text("UPDATE test SET turns = CAST(:turns AS jsonb) WHERE id = :id"),
            {"turns": json.dumps([{"input": "Where is C:\\\\temp?"}]), "id": test.id},
        )
        result = add({"output": "Nowhere."}, None, test_id=test.id)

        _migration.migrate(db.connection())

        assert _valid(_stored(db, result)).turns[0].input == "Where is C:\\temp?"

    def test_a_reviewers_failed_turn_still_fails_the_result(
        self, results, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app.services.annotation_override.test_result import (
            recalculate_overall_status,
        )
        from rhesis.backend.app.utils.crud_utils import get_or_create_status

        db, _, add = results
        old = {
            "status": "script_ended",
            "conversation_summary": [
                _entry(1, "Hi", "Hello", success=False, override={"original_value": True}),
                _entry(2, "Book a room", "Booked"),
            ],
        }
        result = add(old, SCRIPTED[:2], execution="ok", verdict="fail")
        store_test_metrics(db, result, {"metrics": {"Tone": {"is_successful": True}}})
        fail = get_or_create_status(db, "Fail", "TestResult", organization_id=test_org_id)
        db.add(
            models.Annotation(
                entity_type="TestResult",
                entity_id=result.id,
                target_type="reply",
                target_reference="Reply 1",
                status_id=fail.id,
                organization_id=result.organization_id,
                user_id=authenticated_user_id,
            )
        )
        db.flush()

        _migration.migrate(db.connection())
        db.refresh(result)
        recalculate_overall_status(result)

        output = _valid(result.test_output)
        assert "override" not in json.dumps(output.dumped())
        assert output.turns[0].reply == "Hello"
        assert (result.execution, result.verdict) == ("ok", "fail")

    def test_goal_criteria_move_to_the_goal_metric_row(self, results):
        db, _, add = results
        result = add(PENELOPE, GIVEN_THEN_SIMULATED)
        store_test_metrics(db, result, {"metrics": {"Goal Achievement": {"is_successful": True}}})
        db.flush()

        _migration.migrate(db.connection())

        details = db.execute(
            sa.text(
                "SELECT details FROM metric_result WHERE test_result_id = :id AND level = 'metric'"
            ),
            {"id": result.id},
        ).scalar()
        assert details["criteria_evaluations"] == [{"criterion": "Address changed", "met": True}]


@pytest.mark.unit
def test_upgrade_commits_a_page_at_a_time(monkeypatch):
    events = []

    class Context:
        @contextmanager
        def autocommit_block(self):
            events.append("autocommit")
            yield
            events.append("done")

    fake_op = SimpleNamespace(get_bind=lambda: MagicMock(), get_context=Context)
    monkeypatch.setattr(_migration, "op", fake_op)
    monkeypatch.setattr(_migration, "migrate", lambda *_args, **_kw: events.append("convert"))

    _migration.upgrade()

    assert events == ["autocommit", "convert", "done"]


@pytest.mark.integration
def test_the_app_role_without_bypassrls_converts_its_rows(
    test_db, test_org_id, authenticated_user_id, monkeypatch
):
    """Under row-level security the walk binds each scope before it reads."""
    # The app role can't rename the column back, so read today's name for it.
    page = str(_migration._PAGE).replace("t.turns AS", "t.messages AS")
    monkeypatch.setattr(_migration, "_PAGE", sa.text(page))
    conn = test_db.connection()
    assert not conn.execute(
        sa.text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).scalar()
    result = models.TestResult(
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        test_output={"output": "It left the depot."},
        test_spec={"turns": ONE_TURN},
    )
    test_db.add(result)
    test_db.flush()

    try:
        shapes = _migration.migrate(conn)
    finally:
        conn.execute(
            sa.text("SELECT set_config('app.current_organization', :org, false)"),
            {"org": test_org_id},
        )

    assert shapes["reply"] >= 1
    assert _valid(_stored(test_db, result)).last_reply == "It left the depot."
