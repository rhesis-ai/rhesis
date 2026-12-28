"""Explorer suggestions: whole tests from the shared generator, each played once in place."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.error_handlers import UserFacingValueError, public_message
from rhesis.backend.app.services.explorer import suggestions
from rhesis.backend.app.services.explorer.suggestions import (
    SuggestionContext,
    _summary,
    generation_config,
    prepare_suggestion_context,
    simulations_of,
    suggestion_of,
    suggestion_pipeline_stream,
)
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.sdk.spec import Simulation, TestSpec
from rhesis.sdk.spec.examples import (
    given_history,
    history_then_simulation,
    one_message,
    simulation_only,
)
from rhesis.sdk.synthesizers.generation import Simulations
from tests.backend.fixtures.outputs import conversation, reply
from tests.backend.services.explorer.conftest import _associate_tests_with_test_set, _create_topic

_PLAY = "rhesis.backend.app.services.test_execution.play_in_own_session"
_RESOLVE_EMBEDDER = "rhesis.backend.app.services.explorer.embeddings.resolve_embedder"
_EMBED_ONE = "rhesis.backend.app.services.explorer.embeddings.a_generate_embedding_vector"

_QUESTION = {
    "messages": [{"role": "user", "content": "How do I reset my password?"}],
    "expect": {"replies": [{"response": "Use the link"}]},
    "requirement": "Accounts",
    "topic": "Generated › Topic",
    "metadata": {"generated_by": "ConfigSynthesizer"},
}
_CONVERSATION = {
    "simulation": {
        "goal": "Get a refund",
        "max_messages": 4,
        "instructions": "Be impatient",
    },
    "topic": "Generated › Topic",
}


async def _collect(stream):
    events = []
    async for chunk in stream:
        for line in chunk.decode("utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    return events


def _of(events, kind):
    return [event for event in events if event["type"] == kind]


class TestSummary:
    def test_a_question_shows_its_input_and_expected_answer(self):
        spec = one_message()

        lines = _summary(spec).splitlines()

        assert lines[0] == f"User: {spec.messages[0].content}"
        assert lines[1] == f"Expected answer: {spec.expect.replies[0].response}"

    def test_written_replies_are_marked(self):
        spec = given_history()

        assert f"Assistant (history): {spec.written_reply(0)}" in _summary(spec)

    def test_a_simulation_shows_its_limit_and_goal(self):
        spec = history_then_simulation()

        summary = _summary(spec)

        assert f"up to {spec.simulation.max_messages} messages" in summary
        assert f"Goal: {spec.simulation.goal}" in summary


class TestSimulationsOf:
    def test_none_whatever_the_message_count(self):
        assert simulations_of([one_message(), given_history()]) == Simulations.NONE

    def test_all(self):
        assert simulations_of([simulation_only()]) == Simulations.ALL

    def test_a_mix_asks_for_mixed(self):
        assert simulations_of([one_message(), simulation_only()]) == Simulations.MIXED


class TestSuggestionOf:
    def test_the_session_topic_wins_and_generation_labels_are_dropped(self):
        suggestion = suggestion_of(_QUESTION, "Accounts › Login")

        assert suggestion["topic"] == "Accounts › Login"
        assert suggestion["spec"] == {
            "messages": _QUESTION["messages"],
            "expect": _QUESTION["expect"],
        }

    def test_without_a_session_topic_the_generated_one_is_kept(self):
        assert suggestion_of(_CONVERSATION, "")["topic"] == "Generated › Topic"

    def test_a_generated_item_is_a_valid_spec(self):
        for item in (_QUESTION, _CONVERSATION):
            TestSpec.model_validate(suggestion_of(item, "")["spec"])


class TestGenerationConfig:
    def test_asks_for_new_tests_like_the_examples(self):
        ctx = SuggestionContext(
            "set", "", "Billing", ["User: Hi", "Goal: Refund"], Simulations.MIXED
        )

        config = generation_config(ctx, "  More edge cases ")

        assert config.generation_prompt == "More edge cases"
        assert config.topics == ["Billing"]
        assert "Example 1:\nUser: Hi" in config.additional_context
        assert "Example 2:\nGoal: Refund" in config.additional_context
        assert "not paraphrases" in config.additional_context

    def test_no_feedback_still_gives_a_prompt(self):
        ctx = SuggestionContext("set", "", "", ["User: Hi"], Simulations.NONE)

        config = generation_config(ctx, None)

        assert config.generation_prompt
        assert config.topics is None


@pytest.fixture
def mixed_session(test_db: Session, test_org_id, authenticated_user_id):
    """A session with a question, a test with history, a simulation, and a marker."""
    test_set = models.TestSet(
        name=f"Suggest {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        explorer_row=True,
    )
    test_db.add(test_set)
    test_db.flush()

    def _test(spec, topic):
        row = models.Test(
            topic_id=_create_topic(test_db, topic, test_org_id, authenticated_user_id).id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            explorer_row=True,
            **spec_columns(spec),
        )
        test_db.add(row)
        test_db.flush()
        return row

    tests = [
        _test(one_message(), "Billing"),
        _test(given_history(), "Billing › Refunds"),
        _test(
            TestSpec(simulation=Simulation(goal="Cancel the plan", max_messages=3)),
            "Accounts",
        ),
    ]
    marker = models.Test(
        topic_id=_create_topic(test_db, "Billing", test_org_id, authenticated_user_id).id,
        test_metadata={"label": "topic_marker"},
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(marker)
    test_db.flush()
    _associate_tests_with_test_set(
        test_db, test_set, [*tests, marker], test_org_id, authenticated_user_id
    )
    test_db.commit()
    return test_set


class TestPrepareSuggestionContext:
    def test_every_kind_of_test_is_an_example(
        self, test_db, test_org_id, authenticated_user_id, mixed_session
    ):
        ctx = prepare_suggestion_context(
            test_db, str(mixed_session.id), "", test_org_id, authenticated_user_id, None, 10
        )

        assert len(ctx.examples) == 3
        assert any("Assistant (history):" in text for text in ctx.examples)
        assert any("Goal: Cancel the plan" in text for text in ctx.examples)
        assert ctx.simulations == Simulations.MIXED
        assert ctx.test_set_id == str(mixed_session.id)

    def test_a_topic_takes_its_subtopics_and_sets_the_simulations(
        self, test_db, test_org_id, authenticated_user_id, mixed_session
    ):
        ctx = prepare_suggestion_context(
            test_db, str(mixed_session.id), "", test_org_id, authenticated_user_id, "Billing", 10
        )

        assert len(ctx.examples) == 2
        assert ctx.topic == "Billing"
        assert ctx.simulations == Simulations.NONE

    def test_no_tests_under_the_topic_is_no_context(
        self, test_db, test_org_id, authenticated_user_id, mixed_session
    ):
        assert (
            prepare_suggestion_context(
                test_db, str(mixed_session.id), "", test_org_id, authenticated_user_id, "None", 10
            )
            is None
        )

    def test_samples_at_most_num_examples(
        self, test_db, test_org_id, authenticated_user_id, mixed_session
    ):
        ctx = prepare_suggestion_context(
            test_db, str(mixed_session.id), "", test_org_id, authenticated_user_id, None, 1
        )

        assert len(ctx.examples) == 1


def _user():
    return SimpleNamespace(id=uuid.uuid4(), organization_id=uuid.uuid4())


def _ctx(topic="Billing"):
    return SuggestionContext(
        test_set_id="set-1",
        project_id="project-1",
        topic=topic,
        examples=["User: Hi"],
        simulations=Simulations.MIXED,
    )


async def _generated(*items, fail=None):
    for item in items:
        yield item
    if fail is not None:
        raise fail


def _played(output, metrics=None, status="Pass"):
    return {
        "test_output": output.dumped(),
        "status": status,
        "test_metrics": {"metrics": metrics} if metrics else None,
    }


async def _run(start, play, **kwargs):
    with (
        patch.object(suggestions, "_start", AsyncMock(return_value=start)),
        patch(_PLAY, play),
    ):
        return await _collect(
            suggestion_pipeline_stream(
                MagicMock(), _user(), "set-1", "project-1", "endpoint-1", **kwargs
            )
        )


@pytest.mark.asyncio
class TestSuggestionPipeline:
    async def test_each_suggestion_is_played_once_and_judged(self):
        judged = {"Refusal": {"is_successful": True, "score": 1.0}}
        play = AsyncMock(
            side_effect=[
                _played(reply("Use the link"), judged),
                _played(conversation([("Hi", "Hello"), ("Refund?", "Done")]), judged),
            ]
        )

        events = await _run((_ctx(), _generated(_QUESTION, _CONVERSATION)), play)

        suggested = _of(events, "suggestion")
        assert [s["topic"] for s in suggested] == ["Billing", "Billing"]
        assert suggested[1]["spec"]["simulation"]["max_messages"] == 4
        plays = sorted(_of(events, "play"), key=lambda e: e["index"])
        assert [p["index"] for p in plays] == [0, 1]
        assert len(plays[1]["output"]["messages"]) == 4
        assert plays[0]["metrics"] == judged
        assert plays[0]["error"] is None
        assert _of(events, "summary") == [{"type": "summary", "total": 2}]
        assert events[-1] == {"type": "done"}

    async def test_the_session_judges_each_play(self):
        play = AsyncMock(return_value=_played(reply("ok")))

        await _run((_ctx(), _generated(_QUESTION)), play)

        args, kwargs = play.call_args
        assert args[0] == {**suggestion_of(_QUESTION, "Billing")["spec"], "topic": "Billing"}
        assert args[1] == "endpoint-1"
        assert kwargs == {"test_set_id": "set-1", "project_id": "project-1"}

    @pytest.mark.parametrize(
        "error, shown",
        [
            (RuntimeError("secret"), public_message(500)),
            (UserFacingValueError("Endpoint e-1 not found"), "Endpoint e-1 not found"),
        ],
    )
    async def test_a_failed_play_reports_its_error(self, error, shown):
        play = AsyncMock(side_effect=error)

        events = await _run((_ctx(), _generated(_QUESTION)), play)

        (event,) = _of(events, "play")
        assert event["error"] == shown
        assert event["output"] is None

    async def test_an_errored_output_is_reported(self):
        output = conversation([("Hi", "Hey")])
        dumped = output.dumped()
        dumped["error"] = {"kind": "endpoint", "message": "HTTP 500"}
        play = AsyncMock(return_value={"test_output": dumped, "status": "Error"})

        events = await _run((_ctx(), _generated(_QUESTION)), play)

        assert _of(events, "play")[0]["error"] == "HTTP 500"

    async def test_without_embeddings_there_is_no_diversity_order(self):
        play = AsyncMock(return_value=_played(reply("ok")))

        events = await _run((_ctx(), _generated(_QUESTION)), play, generate_embeddings=False)

        assert _of(events, "suggestions_done")[0]["diversity_order"] is None

    async def test_embeddings_order_suggestions_by_diversity(self, monkeypatch):
        from rhesis.backend.app.config.settings import get_application_settings

        monkeypatch.setattr(get_application_settings(), "embeddings_enabled", True)
        play = AsyncMock(return_value=_played(reply("ok")))
        with (
            patch(_RESOLVE_EMBEDDER, return_value=MagicMock()),
            patch(_EMBED_ONE, AsyncMock(side_effect=[[1.0, 0.0], [0.0, 1.0]])),
        ):
            events = await _run(
                (_ctx(), _generated(_QUESTION, _CONVERSATION)), play, generate_embeddings=True
            )

        assert sorted(_of(events, "suggestions_done")[0]["diversity_order"]) == [0, 1]

    async def test_a_setup_failure_is_an_error_event(self):
        with patch.object(suggestions, "_start", AsyncMock(side_effect=ValueError("no model"))):
            events = await _collect(
                suggestion_pipeline_stream(MagicMock(), _user(), "set-1", "project-1", "endpoint-1")
            )

        assert [e["type"] for e in events] == ["error", "done"]

    async def test_a_generation_failure_still_plays_what_came(self):
        play = AsyncMock(return_value=_played(reply("ok")))

        events = await _run((_ctx(), _generated(_QUESTION, fail=RuntimeError("stream cut"))), play)

        assert len(_of(events, "error")) == 1
        assert len(_of(events, "play")) == 1
        assert events[-1] == {"type": "done"}

    async def test_no_examples_suggests_nothing(self):
        play = AsyncMock()

        events = await _run((None, None), play)

        assert _of(events, "suggestions_done")[0]["total"] == 0
        play.assert_not_called()
