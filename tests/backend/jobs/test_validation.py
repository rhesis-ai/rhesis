"""Loading a test to run, and refusing to run one that breaks the spec rules."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from rhesis.backend.app.utils.database_exceptions import ItemDeletedException
from rhesis.backend.jobs.execution.conversation import run_conversation
from rhesis.backend.jobs.execution.executors.data import get_test

GET_ITEM_DETAIL = "rhesis.backend.app.utils.crud_utils.get_item_detail"


def test_deleted_test_raises_clear_value_error(mocker):
    """Executors catch ValueError for every failure; the message says "deleted"."""
    mocker.patch(GET_ITEM_DETAIL, side_effect=ItemDeletedException("Test", "some-id"))

    with pytest.raises(ValueError, match="has been deleted"):
        get_test(MagicMock(), str(uuid4()))


def test_missing_test_raises_value_error(mocker):
    mocker.patch(GET_ITEM_DETAIL, return_value=None)

    with pytest.raises(ValueError, match="not found"):
        get_test(MagicMock(), str(uuid4()))


def test_found_test_is_returned_scoped_to_its_organization(mocker):
    test = SimpleNamespace(id=uuid4())
    detail = mocker.patch(GET_ITEM_DETAIL, return_value=test)

    assert get_test(MagicMock(), str(test.id), "org-1") is test
    assert detail.call_args.kwargs["organization_id"] == "org-1"


def _stored(**columns) -> SimpleNamespace:
    values = {
        "messages": [],
        "simulate": False,
        "goal": None,
        "restrictions": None,
        "expect_data": None,
        "metrics": [],
        "contract": None,
        "instructions": None,
        "scenario": None,
        "min_messages": None,
        "max_messages": None,
    }
    return SimpleNamespace(id=uuid4(), test_metadata=None, **{**values, **columns})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "test, rule",
    [
        (_stored(), "at least one message"),
        (_stored(simulate=True), "needs a goal"),
        (_stored(simulate=True, goal=""), "needs a goal"),
    ],
    ids=["no_messages_no_simulation", "simulation_without_goal", "simulation_with_empty_goal"],
)
async def test_a_test_that_breaks_a_rule_is_not_run(test, rule):
    target = MagicMock()
    target.send_written = AsyncMock()

    conversation = await run_conversation(test, target, [], MagicMock(), AsyncMock())

    assert conversation.output.scoreable is False
    assert "breaks a rule" in conversation.output.error.message
    assert rule in conversation.output.error.message
    target.send_written.assert_not_awaited()
