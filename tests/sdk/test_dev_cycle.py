"""The repo key the SDK and the backend share: one key however a remote is written."""

import pytest
from rhesis.dev_cycle import normalise_remote

KEY = "github.com/acme/support-agent"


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
