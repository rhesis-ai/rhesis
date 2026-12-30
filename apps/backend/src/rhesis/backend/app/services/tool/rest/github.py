"""GitHub REST API source for deterministic file content extraction."""

import base64
import codecs
import logging
import re
from typing import Any, Dict, List, Tuple
from urllib.parse import unquote, urlparse

import httpx

from rhesis.backend.app.services.tool.rest.schemas import (
    FetchedSource,
    IssueDestination,
    with_task_link,
)

logger = logging.getLogger(__name__)

_GITHUB_API = "https://api.github.com"
_BAD_TOKEN = "Invalid GitHub token. Please check your GITHUB_PERSONAL_ACCESS_TOKEN credentials."
_REPOSITORY = re.compile(r"[\w-]+/(?!\.{1,2}$)[\w.-]+")
_MAX_FILE_MB = 5  # the same limit as for uploaded files


def _parse_github_url(url: str) -> List[Tuple[str, str | None]]:
    """Parse a full GitHub URL into the (api_url, branch) pairs it can stand for.

    Accepts:
      - https://github.com/owner/repo
      - https://github.com/owner/repo/blob/branch/path/to/file
      - https://github.com/owner/repo/tree/branch/path/to/dir

    A URL doesn't show where a branch name that contains slashes ends, so there is
    one pair for each place it could end, shortest name first.

    Returns branch=None for repo-root URLs so callers omit the ``ref``
    parameter and GitHub uses the repo's default branch.
    """
    url = url.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError(f"Expected a full GitHub URL, got: {url!r}")

    parsed = urlparse(url)
    host = parsed.hostname or ""
    if not (host == "github.com" or host.endswith(".github.com")):
        raise ValueError(
            f"Expected a GitHub URL (github.com) but got: {url!r}. "
            "Make sure you selected the correct tool for this URL."
        )
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise ValueError(f"Cannot parse owner/repo from URL: {url}")

    owner, repo = parts[0], parts[1]
    contents_url = f"{_GITHUB_API}/repos/{owner}/{repo}/contents"

    if len(parts) >= 4 and parts[2] in ("blob", "tree"):
        return [
            (f"{contents_url}/{'/'.join(parts[end:])}", unquote("/".join(parts[3:end])))
            for end in range(4, len(parts) + 1)
        ]
    return [(f"{contents_url}/{'/'.join(parts[2:])}", None)]


def _to_text(raw: bytes) -> str | None:
    """Decode a file, or return None if it is binary."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    # A NUL byte marks a binary file, but some PDFs have none.
    if b"\0" in raw or raw.startswith(b"%PDF-"):
        return None
    return raw.decode("utf-8", errors="replace")


def _issue_refusal(repository: str, response: httpx.Response) -> str:
    """Why GitHub did not create an issue, and what to do about it."""
    status = response.status_code
    try:
        message = response.json().get("message", "")
    except ValueError:  # an error page
        message = "no reason given"
    if status == 401:
        return _BAD_TOKEN
    if status == 410:
        return f"Issues are turned off in {repository}."
    if status == 429 or "rate limit" in message.lower():
        return "GitHub is limiting requests. Try again in a few minutes."
    if status in (403, 404):  # 404 also stands for a repository the token cannot see
        return (
            f"GitHub did not let this token create an issue in {repository}. A classic token needs "
            "the repo scope, a fine-grained one needs write access to Issues."
        )
    return f"GitHub could not create the issue ({status}): {message}"


class GitHubRestClient:
    """Reads GitHub files and creates issues directly via the REST API."""

    destination_label = "Repository"

    def __init__(self, token: str):
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify credentials by calling GET /user."""
        async with httpx.AsyncClient() as client:
            resp = await client.get("https://api.github.com/user", headers=self._headers)
            if resp.status_code != 200:
                return {
                    "is_authenticated": "No",
                    "message": f"Authentication failed: {resp.status_code}",
                }
            login = resp.json().get("login", "")
            message = f"Connected as {login}"

            repo_data = (tool_metadata or {}).get("repository")
            if isinstance(repo_data, dict):
                owner = repo_data.get("owner")
                repo = repo_data.get("repo")
                if owner and repo:
                    repo_resp = await client.get(
                        f"{_GITHUB_API}/repos/{owner}/{repo}",
                        headers=self._headers,
                    )
                    if repo_resp.status_code == 404:
                        return {
                            "is_authenticated": "No",
                            "message": (
                                f"This token cannot open {owner}/{repo}. Check the address, and "
                                "on GitHub add the repository to the token's repository access."
                            ),
                        }
                    if repo_resp.status_code != 200:
                        return {
                            "is_authenticated": "No",
                            "message": (
                                f"Repository {owner}/{repo} not accessible: {repo_resp.status_code}"
                            ),
                        }
                    message = f"Connected as {login}; verified access to {owner}/{repo}"

        return {"is_authenticated": "Yes", "message": message}

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> IssueDestination | None:
        """The repository the connection is limited to, if any."""
        repository = tool_metadata.get("repository") or {}
        if not (repository.get("owner") and repository.get("repo")):
            return None
        name = f"{repository['owner']}/{repository['repo']}"
        return IssueDestination(id=name, name=name)

    async def list_destinations(self) -> List[IssueDestination]:
        """The repositories that take issues, the most recently used 100."""
        async with httpx.AsyncClient(headers=self._headers, timeout=30) as client:
            response = await client.get(
                f"{_GITHUB_API}/user/repos", params={"sort": "pushed", "per_page": 100}
            )
        if response.status_code == 401:
            raise ValueError(_BAD_TOKEN)
        response.raise_for_status()
        return [
            IssueDestination(id=repo["full_name"], name=repo["full_name"])
            for repo in response.json()
            if repo["has_issues"] and not repo["archived"]
        ]

    async def create_issue(
        self, repository: str, title: str, description: str, link: str
    ) -> Dict[str, Any]:
        """Create an issue and return its ``issue_key`` and ``issue_url``."""
        if not _REPOSITORY.fullmatch(repository):
            raise ValueError("Choose a GitHub repository for the issue.")
        body = with_task_link(description, link)
        async with httpx.AsyncClient(headers=self._headers, timeout=30) as client:
            response = await client.post(
                f"{_GITHUB_API}/repos/{repository}/issues", json={"title": title, "body": body}
            )
        if response.status_code != 201:
            raise ValueError(_issue_refusal(repository, response))
        data = response.json()
        return {"issue_key": f"#{data['number']}", "issue_url": data["html_url"]}

    async def fetch(self, url: str) -> str:
        """Fetch a single file or top-level directory listing from a GitHub URL."""
        sources = await self.fetch_all(url, include_children=False)
        if len(sources) == 1:
            return sources[0].content
        return "\n".join(f"- {s.title}" for s in sources)

    async def fetch_all(self, url: str, include_children: bool = False) -> List[FetchedSource]:
        """Fetch a file or directory from a GitHub URL.

        For files: returns a single FetchedSource.
        For directories: returns one FetchedSource per text file.
            When include_children=True, recurses into subdirectories.
        """
        sources = None
        async with httpx.AsyncClient(headers=self._headers, timeout=30) as client:
            for api_url, branch in _parse_github_url(url):
                sources = await self._fetch(client, api_url, branch, include_children)
                if sources is not None:
                    break
        if sources is None:
            raise ValueError(
                f"GitHub resource not found: {url}. Check the URL and branch, and that the "
                "token has access to the repository."
            )
        if not sources:
            raise ValueError(
                f"Nothing to import at {url}. Only text files up to {_MAX_FILE_MB} MB are "
                "imported, and subdirectories only if you include them."
            )
        return sources

    async def _fetch(
        self,
        client: httpx.AsyncClient,
        api_url: str,
        branch: str | None,
        recursive: bool,
    ) -> List[FetchedSource] | None:
        """Return the text files at ``api_url``, or None if GitHub finds nothing there."""
        params = {"ref": branch} if branch else {}
        response = await client.get(api_url, params=params)

        if response.status_code == 404:
            return None
        if response.status_code == 401:
            raise ValueError(_BAD_TOKEN)

        response.raise_for_status()
        data = response.json()

        if isinstance(data, list):
            sources: List[FetchedSource] = []
            for entry in data:
                if entry["type"] == "file" or (entry["type"] == "dir" and recursive):
                    found = await self._fetch(client, entry["url"], branch, recursive)
                    if found is None:
                        raise ValueError("The directory changed during the import. Try again.")
                    sources.extend(found)
            return sources

        content = None
        # GitHub lists a submodule as a file too, so check the type again here.
        if data["type"] == "file" and data.get("size", 0) <= _MAX_FILE_MB * 1024 * 1024:
            if data.get("encoding") == "none":
                # GitHub leaves the content of files over 1 MB out of its JSON answer.
                response = await client.get(
                    api_url, params=params, headers={"Accept": "application/vnd.github.raw+json"}
                )
                response.raise_for_status()
                content = _to_text(response.content)
            else:
                content = self._decode(data)
        if content is None:
            logger.info("Skipping %s: not text, or over %d MB", data.get("html_url"), _MAX_FILE_MB)
            return []
        return [self._to_source(data, content)]

    def _to_source(self, data: Dict[str, Any], content: str) -> FetchedSource:
        return FetchedSource(
            id=data.get("sha", data.get("path", "")),
            title=data.get("name", ""),
            content=content,
            url=data.get("html_url"),
        )

    @staticmethod
    def _decode(data: Dict[str, Any]) -> str | None:
        content = data.get("content", "")
        if data.get("encoding") == "base64":
            return _to_text(base64.b64decode(content))
        return content
