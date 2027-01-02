"""What a test needs before its endpoint is called: its evaluation contract and its files."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services import test_interpretation
from rhesis.backend.app.services.test_interpretation import (
    ContractResolution,
    resolve_multi_turn_contract,
)
from rhesis.backend.jobs.execution.batch import runner
from rhesis.backend.jobs.execution.batch.invocation import needs_preparation, prepare_test
from tests.backend.jobs.execution_doubles import (
    NO_CONTRACT,
    TEST_ID,
    make_context,
    multi_turn_test,
    single_turn_test,
)

pytestmark = pytest.mark.unit

RESOLVE = "rhesis.backend.jobs.execution.batch.invocation.resolve_multi_turn_contract"
LOAD_FILES = "rhesis.backend.app.services.endpoint.files.load_test_files"
READ_TEST = "rhesis.backend.app.utils.crud_utils.get_item_detail"


@pytest.fixture
def session():
    with patch("rhesis.backend.app.database.get_db_with_tenant_variables") as opened:
        opened.return_value.__exit__.return_value = False
        yield opened


class TestContract:
    async def test_the_test_is_read_again_and_interpreted_by_the_text_model(self, session):
        # The evaluation model can be a decision model, which writes no text.
        ctx = make_context(evaluation_model=MagicMock(), evaluation_text_model=MagicMock())
        stored = multi_turn_test()
        resolution = ContractResolution({"prohibited_criteria": ["X"]}, True)

        with (
            patch(READ_TEST, return_value=stored),
            patch(RESOLVE, return_value=resolution) as resolve,
        ):
            await prepare_test(ctx, multi_turn_test(), TEST_ID)

        db = session.return_value.__enter__.return_value
        resolve.assert_called_once_with(db, stored, ctx.user_id, ctx.evaluation_text_model)
        assert ctx.contracts[TEST_ID] == resolution

    async def test_a_test_deleted_since_the_run_started_cannot_be_scored(self, session):
        ctx = make_context()
        with patch(READ_TEST, return_value=None):
            await prepare_test(ctx, multi_turn_test(), TEST_ID)

        assert ctx.contracts[TEST_ID].usable is False
        assert "no longer exists" in ctx.contracts[TEST_ID].reason

    async def test_a_database_error_makes_the_contract_unusable(self, session):
        """One test's error must not stop the run."""
        ctx = make_context()
        session.side_effect = RuntimeError("db unavailable")

        await prepare_test(ctx, multi_turn_test(), TEST_ID)

        assert ctx.contracts[TEST_ID].usable is False
        assert "db unavailable" in ctx.contracts[TEST_ID].reason

    async def test_trials_reuse_a_usable_contract_and_retry_an_unusable_one(self, session):
        ctx, test = make_context(execution_model="fake/model"), multi_turn_test()
        unusable = ContractResolution(None, False, "model unreachable")
        with (
            patch(READ_TEST, return_value=test),
            patch(RESOLVE, side_effect=[unusable, NO_CONTRACT]) as resolve,
        ):
            for _ in range(3):
                if needs_preparation(ctx, test, TEST_ID):
                    await prepare_test(ctx, test, TEST_ID)

        assert resolve.call_count == 2
        assert ctx.contracts[TEST_ID] == NO_CONTRACT

    async def test_files_are_not_loaded_for_an_unusable_contract(self, session):
        ctx = make_context(tests_with_files={TEST_ID})
        with (
            patch(READ_TEST, return_value=multi_turn_test()),
            patch(RESOLVE, return_value=ContractResolution(None, False, "ambiguous")),
            patch(LOAD_FILES) as load,
        ):
            await prepare_test(ctx, multi_turn_test(), TEST_ID)

        load.assert_not_called()

    async def test_nothing_is_interpreted_without_an_execution_model(self, session):
        """The conversation can't run, so a model call for its contract is wasted."""
        test = multi_turn_test()
        ctx = make_context(
            execution_model=None,
            test_data={TEST_ID: {"test": test, "prompt_content": "", "expected_response": ""}},
        )
        with (
            patch(READ_TEST, return_value=test),
            patch(RESOLVE, return_value=NO_CONTRACT) as resolve,
            patch("rhesis.backend.jobs.execution.batch.persist.persist_result"),
        ):
            await runner._execute_single_test(ctx, TEST_ID, runner._Limits.of(ctx))

        resolve.assert_not_called()


class TestContractResolution:
    @pytest.mark.parametrize("usability", [(True, ""), (False, "too ambiguous")])
    def test_only_a_usable_contract_is_returned(self, usability):
        contract = MagicMock()
        contract.model_dump.return_value = {"prohibited_criteria": ["X"]}
        with (
            patch.object(test_interpretation, "ensure_contract", return_value=contract) as ensure,
            patch.object(test_interpretation, "contract_usability", return_value=usability),
        ):
            test, model = multi_turn_test(), MagicMock()
            resolution = resolve_multi_turn_contract(MagicMock(), test, "user-1", model)

        assert ensure.call_args.kwargs["model"] is model
        assert (resolution.usable, resolution.reason) == usability
        assert resolution.contract == ({"prohibited_criteria": ["X"]} if usability[0] else None)

    @pytest.mark.parametrize("config", [{}, None, {"instructions": "no goal key"}])
    def test_a_test_with_no_goal_has_nothing_to_interpret(self, config):
        """Not a failure: it is scored without a contract."""
        test = multi_turn_test()
        test.test_configuration = config
        with patch.object(test_interpretation, "ensure_contract") as ensure:
            assert resolve_multi_turn_contract(MagicMock(), test, "user-1") == NO_CONTRACT

        ensure.assert_not_called()


class TestFiles:
    async def test_a_test_without_files_needs_no_preparation(self):
        assert not needs_preparation(
            make_context(tests_with_files=set()), single_turn_test(), TEST_ID
        )

    @pytest.mark.parametrize("known", [{TEST_ID}, None], ids=["has files", "unknown"])
    @pytest.mark.parametrize("files", [["file"], []])
    async def test_files_are_looked_up_once(self, session, known, files):
        """Finding none is remembered too."""
        ctx, test = make_context(tests_with_files=known), single_turn_test()
        assert needs_preparation(ctx, test, TEST_ID)

        with patch(LOAD_FILES, return_value=files):
            await prepare_test(ctx, test, TEST_ID)

        assert ctx.input_files == {TEST_ID: files}
        assert not needs_preparation(ctx, test, TEST_ID)

    async def test_a_test_still_runs_when_its_files_cannot_be_read(self, session):
        ctx = make_context(tests_with_files=None)
        session.side_effect = RuntimeError("db unavailable")

        await prepare_test(ctx, single_turn_test(), TEST_ID)

        assert ctx.input_files == {TEST_ID: []}


@pytest.mark.parametrize("test", [single_turn_test(), multi_turn_test()])
def test_a_rescore_prepares_nothing(test):
    ctx = make_context(stored_outputs={}, tests_with_files=None)
    assert not needs_preparation(ctx, test, TEST_ID)
