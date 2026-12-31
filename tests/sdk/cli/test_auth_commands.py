"""`rhesis login` end to end against a fake authorization server, `logout` and `whoami`."""

import base64
import hashlib
import json
import threading
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import requests

from rhesis.sdk import credentials
from rhesis.sdk.cli import auth_commands, main
from rhesis.sdk.cli.auth_commands import login
from rhesis.sdk.cli.common import CliError
from tests.sdk.cli.conftest import Reply, add_oauth_routes, store_session


class FakeAuthServer:
    """Authorize endpoint that redirects straight back, and a PKCE-checking token endpoint."""

    def __init__(self, api, decision: str = "approve", state_override: str | None = None):
        self.api = api
        self.decision = decision
        self.state_override = state_override
        self.pending: dict[str, dict] = {}
        add_oauth_routes(api)
        api.route("GET", "/authorize", self.authorize)
        api.route("POST", "/oauth/token", self.token)
        api.route(
            "GET",
            "/tokens/current",
            Reply(body={"project_id": None, "organization_id": "o-1", "user_email": "dev@x.io"}),
        )

    def authorize(self, request):
        q = request.query
        assert q["response_type"] == "code"
        assert q["scope"] == "full"
        assert q["code_challenge_method"] == "S256"
        assert q["client_id"] == f"{self.api.url}/oauth/clients/cli.json"
        redirect = urlsplit(q["redirect_uri"])
        assert redirect.hostname == "127.0.0.1" and redirect.path == "/callback"
        state = self.state_override or q["state"]
        if self.decision == "deny":
            params = {"error": "access_denied", "state": state}
        else:
            self.pending["code-1"] = q
            params = {"code": "code-1", "state": state, "iss": self.api.url}
        return Reply(302, headers={"Location": f"{q['redirect_uri']}?{urlencode(params)}"})

    def token(self, request):
        form = request.form
        assert form["grant_type"] == "authorization_code"
        original = self.pending.pop(form["code"], None)
        if original is None:
            return Reply(400, {"error": "invalid_grant"})
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if (
            challenge != original["code_challenge"]
            or form["redirect_uri"] != original["redirect_uri"]
            or form["client_id"] != original["client_id"]
        ):
            return Reply(400, {"error": "invalid_grant"})
        return Reply(
            body={
                "access_token": "at-secret",
                "token_type": "Bearer",
                "expires_in": 900,
                "refresh_token": "rt-secret",
                "scope": "full",
            }
        )


def browser(pages: list):
    """A browser that follows the authorize redirect to the CLI's loopback server."""

    def open_url(url: str) -> None:
        def run():
            pages.append(requests.get(url, timeout=10))

        threading.Thread(target=run, daemon=True).start()

    return open_url


def test_login_end_to_end(api, capsys, monkeypatch):
    FakeAuthServer(api)
    pages: list = []
    monkeypatch.setattr("webbrowser.open", browser(pages))
    assert main(["login"]) == 0
    captured = capsys.readouterr()
    assert "Signed in to" in captured.out and "dev@x.io" in captured.out
    assert "/authorize?" in captured.err  # the link is always printed
    assert "at-secret" not in captured.out + captured.err
    assert "rt-secret" not in captured.out + captured.err
    entry = credentials.get_entry(api.url)
    assert entry["access_token"] == "at-secret"
    assert entry["refresh_token"] == "rt-secret"
    assert entry["client_id"] == f"{api.url}/oauth/clients/cli.json"
    assert entry["email"] == "dev@x.io"
    assert pages[0].status_code == 200
    assert "Signed in to Rhesis" in pages[0].text


def test_login_denied(api):
    FakeAuthServer(api, decision="deny")
    with pytest.raises(CliError, match="cancelled"):
        login(api.url, browser([]), timeout_s=10)
    assert credentials.get_entry(api.url) is None


def test_login_ignores_a_callback_with_the_wrong_state(api):
    FakeAuthServer(api, state_override="forged")
    with pytest.raises(CliError, match="Nobody approved"):
        login(api.url, browser([]), timeout_s=1)
    assert credentials.get_entry(api.url) is None


def test_a_forged_callback_does_not_end_the_login(api):
    # Any page on this machine can hit the loopback port first; the real answer still counts.
    FakeAuthServer(api)
    pages: list = []

    def open_url(url: str) -> None:
        redirect_uri = parse_qs(urlsplit(url).query)["redirect_uri"][0]
        pages.append(requests.get(f"{redirect_uri}?code=evil&state=forged", timeout=10))
        browser(pages)(url)

    login(api.url, open_url, timeout_s=10)
    assert pages[0].status_code == 400
    assert credentials.get_entry(api.url)["access_token"] == "at-secret"


def test_login_says_it_still_waits_and_what_to_do_when_nobody_approves(api, capsys, monkeypatch):
    monkeypatch.setattr(auth_commands, "STILL_WAITING_S", 0.05)
    FakeAuthServer(api)
    with pytest.raises(CliError, match="Nobody approved") as raised:
        login(api.url, None, timeout_s=0.2)
    assert "Stop here and ask the developer" in raised.value.fix
    assert "Still waiting for the sign-in" in capsys.readouterr().err


def test_login_without_discovery(api, capsys):
    assert main(["login", "--no-browser"]) == 1
    err = capsys.readouterr().err
    assert "does not offer browser sign-in" in err
    assert "rhesis init --local --url" in err


def test_logout_revokes_and_removes(api, capsys):
    add_oauth_routes(api)
    api.route("POST", "/oauth/revoke", Reply(200))
    store_session(api.url)
    assert main(["logout"]) == 0
    revoke = api.calls("POST", "/oauth/revoke")[0].form
    assert revoke == {"token": "rt-1", "client_id": f"{api.url}/oauth/clients/cli.json"}
    assert credentials.get_entry(api.url) is None
    assert "Signed out" in capsys.readouterr().out


def test_logout_sends_the_refresh_token_only_to_the_instance(api, capsys):
    api.route("POST", "/oauth/revoke", Reply(200))
    store_session(api.url)
    entry = credentials.get_entry(api.url)
    entry["revocation_endpoint"] = "https://evil.example/oauth/revoke"
    credentials.save_entry(api.url, entry)
    assert main(["logout"]) == 0
    assert api.calls("POST", "/oauth/revoke") == []
    assert credentials.get_entry(api.url) is None


def test_logout_when_signed_out(api, capsys):
    assert main(["logout"]) == 0
    assert "Not signed in" in capsys.readouterr().out


def test_whoami_with_session(api, capsys):
    store_session(api.url, access="at-live")
    body = {"project_id": None, "organization_id": "o-1", "user_email": "dev@x.io"}
    api.route("GET", "/tokens/current", Reply(body=body))
    assert main(["whoami"]) == 0
    out = capsys.readouterr().out
    assert api.url in out and "dev@x.io" in out and "signed-in session" in out
    assert api.calls("GET", "/tokens/current")[0].headers["authorization"] == "Bearer at-live"

    assert main(["whoami", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == body


def test_whoami_with_api_key(api, api_key, capsys):
    api.route("GET", "/tokens/current", Reply(body={"user_email": "k@x.io"}))
    assert main(["whoami"]) == 0
    assert "API key" in capsys.readouterr().out
    headers = api.calls("GET", "/tokens/current")[0].headers
    assert headers["authorization"] == f"Bearer {api_key}"
    assert headers["user-agent"].startswith("rhesis-sdk/")


def test_whoami_signed_out(api, capsys):
    assert main(["whoami"]) == 1
    err = capsys.readouterr().err
    assert "Not signed in" in err and "rhesis login" in err


def test_session_refreshed_after_401(api, capsys):
    add_oauth_routes(api)
    store_session(api.url, access="at-old")
    api.route(
        "POST",
        "/oauth/token",
        Reply(body={"access_token": "at-new", "expires_in": 900, "refresh_token": "rt-2"}),
    )

    def current(request):
        if request.headers["authorization"] == "Bearer at-new":
            return Reply(body={"user_email": "dev@x.io"})
        return Reply(401, {"detail": "expired"})

    api.route("GET", "/tokens/current", current)
    assert main(["whoami"]) == 0
    assert len(api.calls("POST", "/oauth/token")) == 1
    assert credentials.get_entry(api.url)["refresh_token"] == "rt-2"
