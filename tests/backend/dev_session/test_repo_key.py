"""A session's repository record never keeps credentials."""

import pytest

from rhesis.backend.app.services.dev_session.repo import repo_record

KEY = "github.com/acme/support-agent"


@pytest.mark.unit
class TestRepoRecord:
    def test_credentials_never_reach_the_record(self):
        record = repo_record(
            "support-agent", "https://user:ghp_secret@github.com/acme/support-agent.git?t=1"
        )

        assert record == {
            "name": "support-agent",
            "key": KEY,
            "remote_url": "https://github.com/acme/support-agent.git",
        }
        assert "ghp_secret" not in str(record)

    def test_scp_form_is_kept_as_given(self):
        record = repo_record("support-agent", "git@github.com:acme/support-agent.git")
        assert record["remote_url"] == "git@github.com:acme/support-agent.git"

    def test_named_after_the_remote_not_the_folder(self):
        record = repo_record("repo", "https://github.com/acme/support-agent.git")
        assert record["name"] == "support-agent"

    def test_no_remote(self):
        assert repo_record("agent", None) == {"name": "agent", "key": None, "remote_url": None}
