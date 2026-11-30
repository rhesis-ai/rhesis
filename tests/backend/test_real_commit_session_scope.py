"""real_commit_test_db stays on its own tenant across commits.

Its commits are real, so after one the session may take another pooled connection,
carrying the org GUC some earlier real-commit test left on it. Before the session re-applied
its scope at each transaction start, such a request resolved the shared user's role under the
wrong org and was denied (routes/test_connector.py's real-session test, in a full run).
"""

import uuid

import pytest
from sqlalchemy import text

from tests.backend.fixtures.rls import scope_session_to_org

_ORG = text("SELECT current_setting('app.current_organization', true)")


@pytest.mark.integration
def test_a_stale_org_on_the_connection_does_not_win_after_a_commit(
    real_commit_test_db, test_org_id
):
    db = real_commit_test_db
    # What another test leaves behind on a pooled connection: a session-level org.
    db.execute(
        text("SELECT set_config('app.current_organization', :org, false)"),
        {"org": str(uuid.uuid4())},
    )
    db.commit()

    assert db.execute(_ORG).scalar() == test_org_id


@pytest.mark.integration
def test_scoping_the_session_to_another_org_holds_across_commits(real_commit_test_db):
    db = real_commit_test_db
    other = str(uuid.uuid4())

    scope_session_to_org(db, other)
    db.commit()

    assert db.execute(_ORG).scalar() == other
