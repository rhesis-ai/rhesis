"""A repository's remote becomes one key however it is written, and never keeps credentials."""

import pytest

from rhesis.backend.app.services.dev_session.repo import normalise_remote, repo_record

KEY = "github.com/acme/support-agent"


@pytest.mark.unit
class TestNormaliseRemote:
    @pytest.mark.parametrize(
        "remote",
        [
            "git@github.com:acme/support-agent.git",
            "git@github.com:acme/support-agent",
            "ssh://git@github.com/acme/support-agent.git",
            "ssh://git@github.com:22/acme/support-agent.git",
            "https://github.com/acme/support-agent.git",
            "https://github.com/acme/support-agent/",
            "https://GitHub.COM/acme/support-agent",
            "https://x-access-token:ghp_secret@github.com/acme/support-agent.git",
            "https://deploy:hunter2@github.com/acme/support-agent?ref=main#top",
            "  https://github.com/acme/support-agent.git  ",
        ],
    )
    def test_every_form_gives_the_same_key(self, remote):
        assert normalise_remote(remote) == KEY

    def test_the_path_keeps_its_case(self):
        assert normalise_remote("git@GitHub.com:Acme/Agent.git") == "github.com/Acme/Agent"

    def test_nested_groups_are_kept(self):
        assert (
            normalise_remote("git@gitlab.com:acme/team/agent.git") == "gitlab.com/acme/team/agent"
        )

    @pytest.mark.parametrize(
        "remote", [None, "", "   ", "/home/me/agent", "agent", "https://host/"]
    )
    def test_no_remote_host_gives_no_key(self, remote):
        assert normalise_remote(remote) is None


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

    def test_no_remote(self):
        assert repo_record("agent", None) == {"name": "agent", "key": None, "remote_url": None}
