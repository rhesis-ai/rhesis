"""Shared pieces of the `rhesis` commands: errors, output and authenticated API calls."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Mapping

import requests

from rhesis.dev_cycle import BRANCH_HEADER
from rhesis.sdk import credentials
from rhesis.sdk.config import USER_AGENT, backend_headers
from rhesis.sdk.repo_settings import RepoSettings, resolve
from rhesis.sdk.work_context import work_headers

HTTP_TIMEOUT_S = 60
FIX_LOGIN = "Run `rhesis login`. It opens a browser to sign in. In CI, set RHESIS_API_KEY."
FIX_PROJECT = (
    "This repo names that project in RHESIS_PROJECT_ID, .env or `rhesis init --project`. Ask a "
    "project owner to add you, or name another project."
)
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
    def __init__(
        self,
        message: str,
        fix: str | None = None,
        code: str | None = None,
        status: int | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.fix = fix
        # Rhesis's own error code (``detail.code``), for commands that act on one.
        self.code = code
        #: The HTTP status, when it is all an answer said.
        self.status = status


def print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def print_lines(*lines: str | None) -> None:
    for line in lines:
        if line:
            print(line)


def counted(count: int | None, noun: str) -> str:
    """`counted(1, "test")` as "1 test", `counted(2, "test")` as "2 tests"."""
    return f"{count} {noun}{'' if count == 1 else 's'}"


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
    parent.add_argument("--json", action="store_true", help="print the answer as JSON")
    return parent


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


def _limit_reached(body: dict[str, Any]) -> CliError:
    """What a plan limit's 402 says, which has its text at the top level."""
    message = body["message"]
    if last_day := body.get("period_end"):
        message += f" The limit resets on {date.fromisoformat(last_day[:10]) + timedelta(days=1)}."
    return CliError(
        message,
        "Tell the developer. A smaller run may still fit; otherwise the plan has to change or the "
        "limit has to reset. The Usage page in Rhesis shows every limit.",
        body.get("error"),
    )


def error_from_response(response: requests.Response) -> CliError:
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("message"):
        return CliError(detail["message"], detail.get("fix"), detail.get("code"))
    if response.status_code == 402 and isinstance(body, dict) and body.get("message"):
        return _limit_reached(body)
    if response.status_code == 401:
        return CliError("Rhesis did not accept your credentials.", FIX_LOGIN)
    if response.status_code == 403:
        return CliError(str(detail or "You do not have access to this."), None)
    if isinstance(detail, list) and detail:
        return CliError(
            f"Rhesis refused the request: {_validation_errors(detail)}",
            "Fix those fields; `rhesis tool <name> --describe` shows what a tool takes.",
            status=response.status_code,
        )
    message = detail if isinstance(detail, str) else f"HTTP {response.status_code}"
    return CliError(f"Rhesis answered: {message}", status=response.status_code)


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
        # Every call says which checkout and branch it is for, so Rhesis groups the work.
        self.work_headers = work_headers(Path(self.settings.repo_root))

    @property
    def branch(self) -> str | None:
        """The branch checked out, as every call names it."""
        return self.work_headers.get(BRANCH_HEADER)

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
        timeout: float = HTTP_TIMEOUT_S,
    ) -> Any:
        url = self.settings.api_url + path
        all_headers = {"Accept": "application/json", **self.work_headers, **(headers or {})}
        response = self._send(method, url, json_body, all_headers, timeout)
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
            response = self._send(method, url, json_body, all_headers, timeout)
        if response.status_code >= 400:
            error = error_from_response(response)
            project_id = self.settings.project_id
            if error.fix is None and project_id and project_id in error.message:
                error.fix = FIX_PROJECT
            raise error
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise CliError(f"Rhesis answered {path} with something that is not JSON.") from exc

    def _send(
        self,
        method: str,
        url: str,
        json_body: Any,
        headers: dict[str, str],
        timeout: float = HTTP_TIMEOUT_S,
    ) -> requests.Response:
        identity = backend_headers(self.auth.token) if self.auth else {"User-Agent": USER_AGENT}
        headers = {**headers, **identity}
        # Without it, Rhesis picks the project by the repository's remote or folder name.
        if self.auth and self.settings.project_id:
            headers["X-Project-Id"] = self.settings.project_id
        try:
            return requests.request(method, url, json=json_body, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            raise CliError(
                f"Could not reach Rhesis at {self.settings.api_url}.",
                "Check the instance is running and `rhesis init --show` names the right URL.",
            ) from exc
