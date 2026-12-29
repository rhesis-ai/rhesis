"""Which test result's messages a trace is read with."""

import uuid

import pytest

from rhesis.backend.app.crud.test_result import get_trace_messages
from tests.backend.fixtures.outputs import reply
from tests.backend.routes.test_trace_tool_calls import (
    _root,
    _store,
    _summary,
    _test_result,
)


@pytest.mark.integration
class TestTraceMessages:
    def test_the_first_roots_result_is_used(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        project = str(db_project.id)
        first = _test_result(test_db, test_org_id, authenticated_user_id, db_project, _summary(1))
        later = _test_result(test_db, test_org_id, authenticated_user_id, db_project, _summary(3))
        trace_id = uuid.uuid4().hex
        # Stored later root first, so insertion order can't pick the answer.
        _store(
            test_db,
            test_org_id,
            [
                _root(trace_id, project, offset_s=10, turn=2, result_id=later),
                _root(trace_id, project, offset_s=0, turn=1, result_id=first),
            ],
        )

        assert get_trace_messages(test_db, trace_id) == _summary(1).messages

    def test_a_later_roots_link_is_not_used(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        project = str(db_project.id)
        later = _test_result(test_db, test_org_id, authenticated_user_id, db_project, _summary(2))
        trace_id = uuid.uuid4().hex
        _store(
            test_db,
            test_org_id,
            [
                _root(trace_id, project, offset_s=0, turn=1),
                _root(trace_id, project, offset_s=10, turn=2, result_id=later),
            ],
        )

        assert get_trace_messages(test_db, trace_id) is None

    def test_a_lone_reply_gives_its_one_exchange(
        self, test_db, test_org_id, authenticated_user_id, db_project
    ):
        project = str(db_project.id)
        result = _test_result(test_db, test_org_id, authenticated_user_id, db_project, reply("4"))
        trace_id = uuid.uuid4().hex
        _store(test_db, test_org_id, [_root(trace_id, project, result_id=result)])

        [asked, answered] = get_trace_messages(test_db, trace_id)
        assert (asked.place, answered.place, answered.content) == (0, 0, "4")

    def test_an_unknown_trace_gives_none(self, test_db):
        assert get_trace_messages(test_db, uuid.uuid4().hex) is None
