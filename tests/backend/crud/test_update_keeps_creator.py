"""Updating a record must not change who created it."""

import pytest
from fastapi import status

from rhesis.backend.app.models.task import Task
from rhesis.backend.app.services.tool.rest.jira import _record_jira_issue_on_task
from rhesis.backend.app.utils.crud_utils import update_item


@pytest.fixture
def assigned_task(test_db, test_organization, db_user, db_status, authenticated_user_id):
    """A task created by db_user and assigned to the caller."""
    task = Task(
        title="Check refunds",
        user_id=db_user.id,
        assignee_id=authenticated_user_id,
        organization_id=test_organization.id,
        status_id=db_status.id,
    )
    test_db.add(task)
    test_db.flush()
    return task


@pytest.mark.integration
def test_an_assignees_edit_keeps_the_creator(authenticated_client, assigned_task, db_user):
    response = authenticated_client.patch(
        f"/tasks/{assigned_task.id}", json={"title": "Check all refunds"}
    )

    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json()["title"] == "Check all refunds"
    assert response.json()["user_id"] == str(db_user.id)
    assert "task:delete" not in response.json()["permitted_actions"]


@pytest.mark.integration
def test_creating_a_jira_issue_keeps_the_creator(
    test_db, assigned_task, db_user, test_organization, authenticated_user_id
):
    _record_jira_issue_on_task(
        test_db,
        assigned_task,
        assigned_task.id,
        "tool",
        {"issue_key": "QA-1", "issue_url": "https://jira.example.com/browse/QA-1"},
        str(test_organization.id),
        str(authenticated_user_id),
    )

    assert assigned_task.task_metadata["jira_issue"]["issue_key"] == "QA-1"
    assert assigned_task.user_id == db_user.id


@pytest.mark.integration
def test_an_update_cannot_name_another_creator(
    test_db, assigned_task, db_user, test_organization, authenticated_user_id
):
    for user_id in (None, str(authenticated_user_id)):
        data = {"title": "Mine now", "user_id": authenticated_user_id}
        update_item(test_db, Task, assigned_task.id, data, str(test_organization.id), user_id)

    assert assigned_task.title == "Mine now"
    assert assigned_task.user_id == db_user.id
