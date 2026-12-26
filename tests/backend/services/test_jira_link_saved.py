"""The Jira issue is saved on the task next to what its metadata already holds."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.tool.rest.jira import _record_jira_issue_on_task


@pytest.mark.integration
@pytest.mark.parametrize("metadata", [None, {}, {"comment_id": "c-1"}])
def test_the_jira_issue_is_saved(test_db, test_org_id, authenticated_user_id, db_status, metadata):
    task = models.Task(
        title="t",
        status_id=db_status.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        task_metadata=metadata,
    )
    test_db.add(task)
    test_db.commit()

    _record_jira_issue_on_task(
        test_db,
        task,
        task.id,
        str(uuid.uuid4()),
        {"issue_key": "PROJ-1", "issue_url": "https://jira.example.com/browse/PROJ-1"},
        str(test_org_id),
        str(authenticated_user_id),
    )

    test_db.expire_all()
    stored = test_db.get(models.Task, task.id).task_metadata
    assert stored.pop("jira_issue")["issue_key"] == "PROJ-1"
    assert stored == (metadata or {})
