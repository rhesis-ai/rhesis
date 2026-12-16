"""Shared pieces of the `rhesis` commands: errors, output and authenticated API calls."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

import requests

from rhesis.sdk import credentials
from rhesis.sdk.config import USER_AGENT, backend_headers
from rhesis.sdk.repo_settings import RepoSettings, ensure_checkout_id, resolve

HTTP_TIMEOUT_S = 60
SESSION_HEADER = "X-Rhesis-Session"
FIX_LOGIN = "Run `rhesis login`, or set RHESIS_API_KEY."
#: Sign-in goes to Rhesis cloud until the repo names another instance.
LOCAL_FIRST = "For a local or self-hosted Rhesis, run `rhesis init --local --url <address>` first."


def login_fix(api_url: str) -> str:
    """How to sign in, naming the instance an environment key belongs to when it is another."""
    elsewhere = credentials.key_elsewhere(api_url)
    if elsewhere is None:
        return FIX_LOGIN
    return (
        f"RHESIS_API_KEY is for {elsewhere}, so it is not sent to {api_url}. Run `rhesis login`, "
        f"or set RHESIS_BASE_URL={api_url} if the key is for this instance."
    )


class CliError(Exception):
    def __init__(self, message: str, fix: str | None = None):
        super().__init__(message)
        self.message = message
        self.fix = fix


#: The tool that starts a session; its repo record carries this checkout's id.
START_SESSION_TOOL = "start_session"


def with_checkout_id(tool: str, arguments: Any, repo_root: str) -> Any:
    """``start_session`` arguments with this checkout's id in ``repo``, so the session's runs
    and checks go to this checkout's own environment. Other tools pass unchanged."""
    if tool != START_SESSION_TOOL or not isinstance(arguments, dict):
        return arguments
    repo = arguments.get("repo")
    if not isinstance(repo, dict) or repo.get("checkout_id"):
        return arguments
    return {**arguments, "repo": {**repo, "checkout_id": ensure_checkout_id(Path(repo_root))}}


def print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def print_lines(*lines: str | None) -> None:
    for line in lines:
        if line:
            print(line)


def output(args: argparse.Namespace, data: Any, *lines: str | None) -> None:
    if getattr(args, "json", False):
        print_json(data)
    else:
        print_lines(*lines)


def report_error(error: CliError) -> None:
    print(f"Error: {error.message}", file=sys.stderr)
    if error.fix:
        print(f"Fix: {error.fix}", file=sys.stderr)


def api_parent() -> argparse.ArgumentParser:
    """Options every command that calls the API takes."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", help="print the route's JSON")
    return parent


def session_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--session", help="session id (default: the stored one)")
    return parent


def session_id_of(api: "Api", given: str | None) -> str:
    """The given session, else the stored one."""
    session_id = given or api.settings.session_id
    if not session_id:
        raise CliError("No session given and none stored.", 'Run `rhesis session start "..."`.')
    return session_id


def session_headers(api: "Api", given: str | None, required: bool = False) -> dict[str, str]:
    if required:
        return {SESSION_HEADER: session_id_of(api, given)}
    session_id = given or api.settings.session_id
    return {SESSION_HEADER: session_id} if session_id else {}


def problem_lines(problems: list[Any]) -> list[str]:
    lines = []
    for problem in problems:
        if isinstance(problem, dict):
            lines.append(f"Problem: {problem.get('message') or problem.get('code')}")
            if problem.get("fix"):
                lines.append(f"Fix: {problem['fix']}")
    return lines


def untrusted_error(exc: credentials.UntrustedInstanceError) -> CliError:
    return CliError("Not sending your Rhesis credentials to an unconfirmed address.", exc.fix)


def error_from_response(response: requests.Response) -> CliError:
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("message"):
        return CliError(detail["message"], detail.get("fix"))
    if response.status_code == 401:
        return CliError("Rhesis did not accept your credentials.", FIX_LOGIN)
    if response.status_code == 403:
        return CliError(str(detail or "You do not have access to this."), None)
    if isinstance(detail, list) and detail:
        return CliError(
            f"Rhesis refused the request: {_validation_errors(detail)}",
            "Fix those fields; `rhesis tool <name> --describe` shows what a tool takes.",
        )
    message = detail if isinstance(detail, str) else f"HTTP {response.status_code}"
    return CliError(f"Rhesis answered: {message}")


def _validation_errors(errors: list, limit: int = 3) -> str:
    """FastAPI's 422 list as `plan.flows.0.name: Field required; ...`, so the agent can fix
    the input instead of guessing."""
    parts = []
    for error in errors[:limit]:
        if not isinstance(error, dict):
            parts.append(str(error))
            continue
        loc = [str(p) for p in error.get("loc", []) if p != "body"]
        parts.append(f"{'.'.join(loc) or 'body'}: {error.get('msg', 'invalid')}")
    if len(errors) > limit:
        parts.append(f"and {len(errors) - limit} more")
    return "; ".join(parts)


class Api:
    """Calls the resolved instance with the resolved auth."""

    def __init__(self, settings: RepoSettings | None = None, require_auth: bool = True):
        self.settings = settings or resolve()
        self.auth: credentials.Auth | None = None
        if require_auth:
            self.auth = self._auth()

    def _auth(self) -> credentials.Auth:
        try:
            auth = credentials.resolve_auth(self.settings.api_url)
        except credentials.AuthServerError as exc:
            raise CliError(f"Could not refresh your sign-in: {exc}", FIX_LOGIN) from exc
        except credentials.UntrustedInstanceError as exc:
            raise untrusted_error(exc) from exc
        if auth is None:
            raise CliError(
                f"Not signed in to {self.settings.api_url}.", login_fix(self.settings.api_url)
            )
        return auth

    def request(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        url = self.settings.api_url + path
        all_headers = {"Accept": "application/json", **(headers or {})}
        response = self._send(method, url, json_body, all_headers)
        if (
            response.status_code == 401
            and self.auth
            and self.auth.kind == credentials.AuthKind.SESSION
        ):
            try:
                token = credentials.refresh_session(self.settings.api_url, self.auth.token)
            except (credentials.NotSignedInError, credentials.AuthServerError) as exc:
                raise CliError("Your sign-in has expired.", FIX_LOGIN) from exc
            self.auth = credentials.Auth(credentials.AuthKind.SESSION, token)
            response = self._send(method, url, json_body, all_headers)
        if response.status_code >= 400:
            raise error_from_response(response)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise CliError(f"Rhesis answered {path} with something that is not JSON.") from exc

    def _send(
        self, method: str, url: str, json_body: Any, headers: dict[str, str]
    ) -> requests.Response:
        identity = backend_headers(self.auth.token) if self.auth else {"User-Agent": USER_AGENT}
        headers = {**headers, **identity}
        try:
            return requests.request(
                method, url, json=json_body, headers=headers, timeout=HTTP_TIMEOUT_S
            )
        except requests.RequestException as exc:
            raise CliError(
                f"Could not reach Rhesis at {self.settings.api_url}.",
                "Check the instance is running and `rhesis init --show` names the right URL.",
            ) from exc
