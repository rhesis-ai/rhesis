"""``create_pending_test_set`` stores the description and the type its content gives."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.constants import TestSetType
from rhesis.backend.app.services import test_set as test_set_service
from rhesis.sdk.synthesizers.content import Content


def _created_row_data(lookups=None, **kwargs) -> dict:
    lookups = [] if lookups is None else lookups

    def _lookup(**lookup_kwargs):
        if lookup_kwargs["type_name"] == "TestSetType":
            lookups.append(lookup_kwargs["type_value"])
        return MagicMock(id="type-id")

    with (
        patch.object(test_set_service, "get_or_create_status", return_value=MagicMock()),
        patch.object(test_set_service, "get_or_create_type_lookup", side_effect=_lookup),
        patch.object(test_set_service.test_set_crud, "create_test_set") as create,
    ):
        test_set_service.create_pending_test_set(
            db=MagicMock(),
            name="R1 safety",
            organization_id="00000000-0000-0000-0000-000000000001",
            user_id="00000000-0000-0000-0000-000000000002",
            project_id="00000000-0000-0000-0000-000000000003",
            task_id="task-1",
            requested_tests=5,
            **kwargs,
        )
    return create.call_args.args[1]


@pytest.mark.unit
class TestCreatePendingTestSetDescription:
    def test_stores_the_given_description(self):
        assert _created_row_data(description="From the plan")["description"] == "From the plan"

    def test_without_one_the_description_is_left_empty(self):
        assert _created_row_data()["description"] is None


@pytest.mark.unit
class TestCreatePendingTestSetType:
    @pytest.mark.parametrize(
        "content, set_type",
        [
            (Content.QUESTIONS, TestSetType.SINGLE_TURN.value),
            (Content.CONVERSATIONS, TestSetType.MULTI_TURN.value),
        ],
    )
    def test_one_kind_types_the_set(self, content, set_type):
        lookups = []
        data = _created_row_data(lookups=lookups, content=content)
        assert lookups == [set_type]
        assert data["test_set_type_id"] == "type-id"

    def test_both_kinds_leave_the_set_untyped(self):
        lookups = []
        data = _created_row_data(lookups=lookups, content=Content.BOTH)
        assert lookups == []
        assert data["test_set_type_id"] is None
