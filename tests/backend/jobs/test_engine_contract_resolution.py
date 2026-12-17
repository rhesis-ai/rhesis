"""Evaluation contract resolution and threading for simulated plays.

The engine pre-fetches ``test`` objects into ``ExecutionContext`` in a session that has
since closed (see ``ExecutionContext``'s docstring), so resolving a test's contract here
needs its own short-lived session and a fresh re-query -- these tests pin that mechanism down,
plus the fact that it delegates to the same usability rule an in-place run uses.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.conversation import ContractResolution, Conversation
from rhesis.backend.jobs.execution.engine.context import ExecutionContext
from rhesis.backend.jobs.execution.engine.play import (
    ConversationRun,
    Play,
    converse,
    judge,
    resolve_contract_lazy,
)
from rhesis.sdk.spec import Expect, Simulation, TestSpec

_RESOLVE_CONTRACT = "rhesis.backend.jobs.execution.conversation.resolve_contract"
_TARGET = "rhesis.backend.jobs.execution.penelope_target.BackendEndpointTarget"


def _ctx(**overrides) -> ExecutionContext:
    defaults = dict(
        test_run=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
    )
    defaults.update(overrides)
    return ExecutionContext(**defaults)


class TestResolveContractLazy:
    """resolve_contract_lazy: fresh session, fresh query, delegates to the shared rule."""

    @pytest.mark.asyncio
    async def test_re_queries_the_test_fresh_and_resolves_its_contract(self):
        # The text model, not the (possibly decision) evaluation model, interprets.
        ctx = _ctx(evaluation_model=MagicMock(), evaluation_text_model=MagicMock())
        fresh_test = MagicMock()

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch(
                "rhesis.backend.app.utils.crud_utils.get_item_detail", return_value=fresh_test
            ) as mock_get_item_detail,
            patch(
                _RESOLVE_CONTRACT,
                return_value=ContractResolution({"prohibited_criteria": ["X"]}, True),
            ) as mock_resolve,
        ):
            mock_db = MagicMock()
            mock_get_db.return_value.__enter__.return_value = mock_db
            mock_get_db.return_value.__exit__.return_value = False

            contract, usable, reason = await resolve_contract_lazy(
                ctx, "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"
            )

        mock_get_item_detail.assert_called_once()
        mock_resolve.assert_called_once_with(
            mock_db, fresh_test, ctx.user_id, ctx.evaluation_text_model
        )
        assert contract == {"prohibited_criteria": ["X"]}
        assert usable is True

    @pytest.mark.asyncio
    async def test_missing_test_is_unusable(self):
        """A test that vanished between prefetch and now must not silently score."""
        ctx = _ctx()

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch("rhesis.backend.app.utils.crud_utils.get_item_detail", return_value=None),
        ):
            mock_get_db.return_value.__enter__.return_value = MagicMock()
            mock_get_db.return_value.__exit__.return_value = False

            contract, usable, reason = await resolve_contract_lazy(
                ctx, "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"
            )

        assert contract is None
        assert usable is False

    @pytest.mark.asyncio
    async def test_an_exception_fails_safe_rather_than_propagating(self):
        """Mirrors load_input_files_lazy's own resilience: one test's infra hiccup must not
        crash the whole run."""
        ctx = _ctx()

        with patch(
            "rhesis.backend.app.database.get_db_with_tenant_variables",
            side_effect=RuntimeError("db unavailable"),
        ):
            contract, usable, reason = await resolve_contract_lazy(
                ctx, "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"
            )

        assert contract is None
        assert usable is False

    @pytest.mark.asyncio
    async def test_a_failed_interpretation_is_tried_again_by_the_next_repeat(self):
        """A failure may be passing (a model timeout), so it is not kept for later repeats."""
        ctx = _ctx()
        test_id = "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"

        with patch(
            "rhesis.backend.app.database.get_db_with_tenant_variables",
            side_effect=RuntimeError("model timed out"),
        ):
            assert (await resolve_contract_lazy(ctx, test_id)).usable is False
        assert test_id not in ctx.contract_tasks

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch("rhesis.backend.app.utils.crud_utils.get_item_detail"),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution({"x": 1}, True)),
        ):
            mock_get_db.return_value.__enter__.return_value = MagicMock()
            mock_get_db.return_value.__exit__.return_value = False
            assert (await resolve_contract_lazy(ctx, test_id)).usable is True


class TestContractOncePerTest:
    """Repeats of a simulated test share one contract: a current one from prefetch, a stale
    one interpreted once however many repeats ask at the same time."""

    @pytest.mark.asyncio
    async def test_a_prefetched_contract_needs_no_session(self):
        resolved = ContractResolution({"required_criteria": ["Y"]}, True)
        ctx = _ctx(contracts={"t1": resolved})
        with patch("rhesis.backend.app.database.get_db_with_tenant_variables") as get_db:
            assert await resolve_contract_lazy(ctx, "t1") is resolved
        get_db.assert_not_called()

    @pytest.mark.asyncio
    async def test_concurrent_repeats_interpret_once(self):
        import asyncio

        ctx = _ctx()
        calls = []

        async def interpret(ctx, test_id):
            calls.append(test_id)
            await asyncio.sleep(0)
            return ContractResolution({"n": len(calls)}, True)

        with patch("rhesis.backend.jobs.execution.engine.play._interpret", new=interpret):
            results = await asyncio.gather(*(resolve_contract_lazy(ctx, "t1") for _ in range(3)))

        assert calls == ["t1"]
        assert {r.contract["n"] for r in results} == {1}

    def test_prefetch_keeps_only_current_contracts(self):
        from rhesis.backend.jobs.execution.engine.context import _stored_contracts

        current = ContractResolution({"x": 1}, True)
        tests = {
            "scripted": SimpleNamespace(simulate=False),
            "current": SimpleNamespace(simulate=True),
            "stale": SimpleNamespace(simulate=True),
        }
        with patch(
            "rhesis.backend.jobs.execution.conversation.stored_resolution",
            side_effect=lambda test: current if test is tests["current"] else None,
        ):
            assert _stored_contracts(tests) == {"current": current}


def _simulated_test() -> SimpleNamespace:
    spec = TestSpec(simulation=Simulation(max_turns=3), expect=Expect(goal="Test goal"))
    return SimpleNamespace(
        id=uuid4(), test_metadata=None, test_parameters=None, **spec_columns(spec)
    )


def _target() -> MagicMock:
    target = MagicMock(takes_history=True, conversation_id=None, trace_id=None)
    target.reported_version_info = None
    target.deferred_traces = []
    return target


class TestConverseContractThreading:
    """converse: the lazily resolved contract reaches Penelope, and an unusable one stops
    the conversation before any turn is sent."""

    @staticmethod
    def _agent(metrics=None):
        agent = MagicMock()
        result = MagicMock()
        result.model_dump.return_value = {
            "conversation_summary": [],
            "metrics": metrics or {},
        }
        agent.a_execute_test = AsyncMock(return_value=result)
        return agent

    @pytest.mark.asyncio
    async def test_resolved_contract_is_passed_to_penelope(self):
        agent = self._agent(metrics={"goal_achievement": {"is_successful": True}})
        ctx = _ctx(test_run=MagicMock(attributes={}), penelope_agent=agent)
        test = _simulated_test()

        with (
            patch(
                _RESOLVE_CONTRACT,
                return_value=ContractResolution({"prohibited_criteria": ["X"]}, True),
            ),
            patch("rhesis.backend.app.utils.crud_utils.get_item_detail", return_value=test),
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch(_TARGET, return_value=_target()),
        ):
            mock_get_db.return_value.__enter__.return_value = MagicMock()
            mock_get_db.return_value.__exit__.return_value = False

            result = (await converse(ctx, Play(str(test.id)), test)).conversation

        assert agent.a_execute_test.call_args.kwargs["contract"] == {"prohibited_criteria": ["X"]}
        assert result.scoreable is True
        # Her goal verdict decided when to stop; it is not copied into the result.
        assert "metrics" not in result.output
        # Evaluation reads this one: the prefetched test never sees it.
        assert result.contract.contract == {"prohibited_criteria": ["X"]}

    @pytest.mark.asyncio
    async def test_unusable_contract_does_not_run_the_conversation(self):
        """Nothing this run produced could be scored, so it must not run: every verdict would
        be discarded downstream, so running the conversation would only spend target and judge
        tokens on a guaranteed Error.
        """
        agent = self._agent(metrics={"goal_achievement": {"is_successful": True, "score": 1.0}})
        ctx = _ctx(test_run=MagicMock(attributes={}), penelope_agent=agent)
        test = _simulated_test()
        target = _target()

        with (
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(None, False, "too ambiguous")),
            patch("rhesis.backend.app.utils.crud_utils.get_item_detail", return_value=test),
            patch("rhesis.backend.app.database.get_db_with_tenant_variables") as mock_get_db,
            patch(_TARGET, return_value=target),
        ):
            mock_get_db.return_value.__enter__.return_value = MagicMock()
            mock_get_db.return_value.__exit__.return_value = False

            result = (await converse(ctx, Play(str(test.id)), test)).conversation

        agent.a_execute_test.assert_not_called()
        target.send_turn.assert_not_called()
        assert result.scoreable is False
        assert result.output["status"] == "error"
        assert "too ambiguous" in result.output["error"]


class TestEvaluationReadsTheResolvedContract:
    """A live run judges the goal against the contract it resolved, not the prefetched test's
    stored one, which is out of date on a test's first run or after an edit."""

    @pytest.mark.asyncio
    async def test_the_resolved_contract_is_used(self):
        evaluator = MagicMock(a_evaluate=AsyncMock(return_value={}))
        test = _simulated_test()
        resolved = ContractResolution({"required_criteria": ["Y"]}, True)

        ctx = _ctx(endpoint=MagicMock(project_id=None, endpoint_metadata=None))
        with (
            patch("rhesis.backend.jobs.execution.evaluation.stored_contract_for_rescore") as stored,
            patch(
                "rhesis.backend.jobs.execution.evaluation.conversation_trace",
                return_value=MagicMock(),
            ),
        ):
            ctx.per_test_metric_configs = {"t": [MagicMock()]}
            ctx.evaluator = evaluator
            run = ConversationRun(
                Conversation(output={"conversation_summary": []}, contract=resolved), []
            )
            await judge(ctx, Play("t"), test, run)

        stored.assert_not_called()
        expectations = evaluator.a_evaluate.call_args.args[2]
        assert expectations.contract == {"required_criteria": ["Y"]}


class TestJudgedInTheRunsProject:
    """The trace is read in the run's project, the scope every session of the run binds."""

    @pytest.mark.asyncio
    async def test_judge_reads_the_trace_in_the_runs_project(self):
        ctx = _ctx(
            project_id="run-project", endpoint=MagicMock(project_id="other"), evaluator=MagicMock()
        )
        ctx.per_test_metric_configs = {"t": [MagicMock()]}
        run = ConversationRun(Conversation(output={"output": "hi"}), [])
        with patch(
            "rhesis.backend.jobs.execution.evaluation.a_evaluate_test",
            new=AsyncMock(return_value={}),
        ) as evaluate:
            await judge(ctx, Play("t"), _simulated_test(), run)

        assert evaluate.call_args.kwargs["project_id"] == "run-project"
