"""`rhesis login`, `rhesis logout` and `rhesis whoami`.

Login is OAuth 2.1 authorization code with PKCE (S256) and a loopback redirect (RFC 8252).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from rhesis.sdk import credentials
from rhesis.sdk.cli.common import (
    LOCAL_FIRST,
    Api,
    CliError,
    api_parent,
    output,
    untrusted_error,
)
from rhesis.sdk.cli.work import work_context, work_lines
from rhesis.sdk.config import backend_headers
from rhesis.sdk.repo_settings import resolve

LOGIN_TIMEOUT_S = 300
STILL_WAITING_S = 60
CALLBACK_PATH = "/callback"
SCOPE = "full"

PAGE_DONE = "Signed in to Rhesis. You can close this tab and go back to your terminal.\n"
PAGE_FAILED = "Rhesis sign-in did not finish. Go back to your terminal for details.\n"


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class _CallbackServer(HTTPServer):
    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _CallbackHandler)
        self.state = state
        self.params: dict[str, str] | None = None
        self.done = threading.Event()


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackServer

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        if parts.path != CALLBACK_PATH or self.server.done.is_set():
            self.send_error(404)
            return
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        # Any page on this machine can hit the port; only our own answer ends the wait.
        if params.get("state") != self.server.state:
            self.send_error(400)
            return
        page = PAGE_DONE if "code" in params else PAGE_FAILED
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.server.params = params
        self.server.done.set()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _wait_for_approval(done: threading.Event, timeout_s: float) -> None:
    """Says it still waits, as some coding agents cancel a command that stays silent."""
    deadline = time.monotonic() + timeout_s
    while (left := deadline - time.monotonic()) > 0:
        if done.wait(min(left, STILL_WAITING_S)):
            return
        if time.monotonic() < deadline:
            print("Still waiting for the sign-in to be approved in the browser.", file=sys.stderr)


def _check_callback(params: dict[str, str] | None, state: str, issuer: str) -> str:
    if params is None:
        raise CliError(
            "Nobody approved the sign-in in the browser in time.",
            "Stop here and ask the developer to say when they are at their browser, then run "
            "`rhesis login` again. Nothing on this machine can replace that click.",
        )
    if params.get("state") != state:
        raise CliError("Sign-in answer did not match this request.", "Run `rhesis login` again.")
    if params.get("error") == "access_denied":
        raise CliError("Sign-in was cancelled in the browser.", "Run `rhesis login` and approve.")
    if params.get("error"):
        raise CliError(f"Sign-in failed: {params['error']}.", "Run `rhesis login` again.")
    if params.get("iss") and not credentials.same_issuer(params["iss"], issuer):
        raise CliError("Sign-in answer came from another server.", "Run `rhesis login` again.")
    if not params.get("code"):
        raise CliError("Sign-in answer had no code.", "Run `rhesis login` again.")
    return params["code"]


def _fetch_email(api_url: str, access_token: str) -> str | None:
    try:
        response = requests.get(
            f"{api_url}/tokens/current",
            headers=backend_headers(access_token),
            timeout=credentials.HTTP_TIMEOUT_S,
        )
        return response.json().get("user_email") if response.ok else None
    except (requests.RequestException, ValueError, AttributeError):
        return None


def login(
    api_url: str,
    open_browser: Callable[[str], Any] | None = webbrowser.open,
    timeout_s: float = LOGIN_TIMEOUT_S,
) -> dict[str, Any]:
    """Run the browser sign-in and store the session. Returns the stored entry."""
    if not credentials.instance_trusted(api_url):
        raise untrusted_error(credentials.UntrustedInstanceError(api_url))
    try:
        metadata = credentials.discover(api_url)
    except credentials.AuthServerError as exc:
        raise CliError(
            str(exc), f"Check `rhesis init --show` names the right instance. {LOCAL_FIRST}"
        ) from exc
    issuer = metadata["issuer"].rstrip("/")
    token_endpoint = metadata["token_endpoint"]
    if not credentials.same_origin(token_endpoint, api_url):
        raise CliError(
            f"{api_url} names a token endpoint on another server.",
            "Check `rhesis init --show` names the right instance.",
        )
    client_id = issuer + credentials.CLI_CLIENT_PATH
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)

    server = _CallbackServer(state)
    redirect_uri = f"http://127.0.0.1:{server.server_address[1]}{CALLBACK_PATH}"
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    url = f"{metadata['authorization_endpoint']}?{query}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
    thread.daemon = True
    thread.start()
    try:
        print("Open this link to sign in to Rhesis:", file=sys.stderr)
        print(url, file=sys.stderr)
        if open_browser is not None:
            open_browser(url)
        print(
            f"Waiting up to {timeout_s / 60:.0f} minutes for a click on Allow in the browser. "
            "Only a person can do this: a coding agent that opens the link doesn't sign in.",
            file=sys.stderr,
            flush=True,
        )
        _wait_for_approval(server.done, timeout_s)
    finally:
        server.shutdown()
        server.server_close()

    code = _check_callback(server.params, state, issuer)
    try:
        body = credentials.token_request(
            token_endpoint,
            {
                "grant_type": credentials.GrantType.AUTHORIZATION_CODE.value,
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
    except credentials.AuthServerError as exc:
        raise CliError(f"Could not finish sign-in: {exc}.", "Run `rhesis login` again.") from exc
    entry = credentials.entry_from_token_response(body, client_id, token_endpoint=token_endpoint)
    revocation_endpoint = metadata.get("revocation_endpoint")
    if revocation_endpoint and credentials.same_origin(revocation_endpoint, api_url):
        entry["revocation_endpoint"] = revocation_endpoint
    email = _fetch_email(api_url, entry["access_token"])
    if email:
        entry["email"] = email
    credentials.save_entry(api_url, entry)
    return entry


def cmd_login(args: argparse.Namespace) -> None:
    settings = resolve()
    entry = login(settings.api_url, None if args.no_browser else webbrowser.open)
    data = {"api_url": settings.api_url, "email": entry.get("email")}
    who = f" as {entry['email']}" if entry.get("email") else ""
    work = work_context(settings)
    signed_in = f"Signed in to {settings.api_url}{who}."
    output(args, {**data, "work": work}, signed_in, *work_lines(work))
    if credentials.api_key(settings.api_url):
        print(
            "Note: RHESIS_API_KEY is set, so commands keep using that key until you unset it.",
            file=sys.stderr,
        )


def cmd_logout(args: argparse.Namespace) -> None:
    settings = resolve()
    entry = credentials.get_entry(settings.api_url)
    if entry is None:
        output(
            args,
            {"api_url": settings.api_url, "signed_out": False},
            f"Not signed in to {settings.api_url}.",
        )
        return
    revoked = False
    endpoint = entry.get("revocation_endpoint")
    # Like refresh: the refresh token only goes where login found it, on the instance itself.
    if (
        entry.get("refresh_token")
        and endpoint
        and credentials.same_origin(endpoint, settings.api_url)
    ):
        try:
            response = requests.post(
                endpoint,
                data={"token": entry["refresh_token"], "client_id": entry.get("client_id", "")},
                timeout=credentials.HTTP_TIMEOUT_S,
            )
            revoked = response.ok
        except requests.RequestException:
            revoked = False
    credentials.remove_entry(settings.api_url)
    note = (
        None
        if revoked
        else (
            "The server could not be told; remove the app under Signed-in apps in Rhesis if needed."
        )
    )
    output(
        args,
        {"api_url": settings.api_url, "signed_out": True, "revoked": revoked},
        f"Signed out of {settings.api_url}.",
        note,
    )


def cmd_whoami(args: argparse.Namespace) -> None:
    api = Api()
    body = api.request("GET", "/tokens/current")
    kind = "API key" if api.auth.kind == credentials.AuthKind.API_KEY else "signed-in session"
    output(
        args,
        body,
        f"Instance: {api.settings.api_url}",
        f"Email: {body.get('user_email') or 'unknown'}",
        f"Auth: {kind}",
    )


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("login", parents=[api_parent()], help="sign in with your browser")
    p.add_argument("--no-browser", action="store_true", help="only print the sign-in link")
    p.set_defaults(func=cmd_login)
    p = sub.add_parser("logout", parents=[api_parent()], help="sign out of this instance")
    p.set_defaults(func=cmd_logout)
    p = sub.add_parser("whoami", parents=[api_parent()], help="show who you are signed in as")
    p.set_defaults(func=cmd_whoami)
