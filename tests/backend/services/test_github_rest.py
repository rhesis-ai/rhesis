"""Tests for the GitHub REST source — GitHubRestClient and URL parsing."""

import base64
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from rhesis.backend.app.services.tool.rest.github import (
    GitHubRestClient,
    _parse_github_url,
)

GITHUB = "rhesis.backend.app.services.tool.rest.github"
REPO = "https://github.com/o/r"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


@pytest.mark.unit
class TestParseGithubUrl:
    """Test _parse_github_url for the supported URL shapes."""

    def test_repo_root_uses_default_branch(self):
        [(api_url, branch)] = _parse_github_url("https://github.com/owner/repo")
        assert api_url == "https://api.github.com/repos/owner/repo/contents/"
        assert branch is None

    def test_blob_url_extracts_branch_and_path(self):
        (api_url, branch), *_ = _parse_github_url(
            "https://github.com/owner/repo/blob/dev/src/app.py"
        )
        assert api_url == "https://api.github.com/repos/owner/repo/contents/src/app.py"
        assert branch == "dev"

    def test_tree_url_extracts_branch_and_dir(self):
        (api_url, branch), *_ = _parse_github_url(
            "https://github.com/owner/repo/tree/feature/docs"
        )
        assert api_url == "https://api.github.com/repos/owner/repo/contents/docs"
        assert branch == "feature"

    def test_non_http_raises(self):
        with pytest.raises(ValueError, match="Expected a full GitHub URL"):
            _parse_github_url("owner/repo")

    def test_non_github_host_raises(self):
        with pytest.raises(ValueError, match="Expected a GitHub URL"):
            _parse_github_url("https://gitlab.com/owner/repo")

    def test_missing_repo_raises(self):
        with pytest.raises(ValueError, match="Cannot parse owner/repo"):
            _parse_github_url("https://github.com/owner")


@pytest.mark.unit
class TestDecode:
    """Test _decode base64 handling."""

    def test_base64_content(self):
        encoded = base64.b64encode(b"hello world").decode()
        data = {"content": encoded, "encoding": "base64"}
        assert GitHubRestClient._decode(data) == "hello world"

    def test_plain_content(self):
        data = {"content": "plain", "encoding": "utf-8"}
        assert GitHubRestClient._decode(data) == "plain"

    def test_missing_content(self):
        assert GitHubRestClient._decode({}) == ""


@pytest.mark.unit
@pytest.mark.asyncio
class TestGithubHealthCheck:
    async def test_authenticated(self):
        client = GitHubRestClient(token="t")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 200
        resp.json.return_value = {"login": "octocat"}
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            result = await client.health_check()
        assert result["is_authenticated"] == "Yes"
        assert "octocat" in result["message"]

    async def test_unauthenticated(self):
        client = GitHubRestClient(token="bad")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 401
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            result = await client.health_check()
        assert result["is_authenticated"] == "No"
        assert "401" in result["message"]

    async def test_verifies_repository_scope(self):
        client = GitHubRestClient(token="t")

        async def fake_get(url, *args, **kwargs):
            resp = Mock(spec=httpx.Response)
            if url.endswith("/user"):
                resp.status_code = 200
                resp.json.return_value = {"login": "octocat"}
            else:
                resp.status_code = 404
            return resp

        with patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=fake_get)):
            result = await client.health_check(
                tool_metadata={"repository": {"owner": "o", "repo": "r"}}
            )
        assert result["is_authenticated"] == "No"
        assert "cannot open o/r" in result["message"]


@pytest.mark.unit
@pytest.mark.asyncio
class TestGithubFetch:
    """Test fetch / fetch_all for files, directories, and errors."""

    def _file_payload(self, name, text):
        return {
            "type": "file",
            "name": name,
            "sha": f"sha-{name}",
            "html_url": f"https://github.com/o/r/blob/main/{name}",
            "content": base64.b64encode(text.encode()).decode(),
            "encoding": "base64",
        }

    async def test_fetch_single_file(self):
        client = GitHubRestClient(token="t")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 200
        resp.is_success = True
        resp.raise_for_status = Mock()
        resp.json.return_value = self._file_payload("app.py", "print('hi')")
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            text = await client.fetch("https://github.com/o/r/blob/main/app.py")
        assert "print('hi')" in text

    async def test_fetch_directory_lists_files(self):
        client = GitHubRestClient(token="t")
        listing = [
            {"type": "file", "url": "https://api.github.com/file/a"},
            {"type": "dir", "url": "https://api.github.com/dir/sub"},
        ]

        async def fake_get(self_client, url, *args, **kwargs):
            resp = Mock(spec=httpx.Response)
            resp.status_code = 200
            resp.raise_for_status = Mock()
            if url.endswith("/contents/"):
                resp.json.return_value = listing
            else:  # individual file fetch
                resp.json.return_value = self._file_payload("a.py", "a content")
            return resp

        with patch("httpx.AsyncClient.get", new=fake_get):
            # include_children=False → dir entry is skipped, only the file fetched
            sources = await client.fetch_all(
                "https://github.com/o/r", include_children=False
            )
        assert len(sources) == 1
        assert sources[0].title == "a.py"
        assert sources[0].content == "a content"

    async def test_404_raises(self):
        client = GitHubRestClient(token="t")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 404
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            with pytest.raises(ValueError, match="not found"):
                await client.fetch_all("https://github.com/o/r/blob/main/missing.py")

    async def test_401_raises_invalid_token(self):
        client = GitHubRestClient(token="bad")
        resp = Mock(spec=httpx.Response)
        resp.status_code = 401
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock, return_value=resp):
            with pytest.raises(ValueError, match="Invalid GitHub token"):
                await client.fetch_all("https://github.com/o/r")


class FakeGitHub:
    """GitHub's contents API for one repository, answered over a mocked transport."""

    def __init__(self):
        self.branches = {"main": {}}  # {branch: {path: bytes, or None for a submodule}}
        self.deleted = []  # paths that are still listed, but no longer there

    def __call__(self, request):
        path = request.url.path.removeprefix("/repos/o/r/contents").strip("/")
        branch = request.url.params.get("ref", "main")
        files = self.branches.get(branch, {})
        if path in files and path not in self.deleted:
            return self.file(request, path, files[path])
        folder = f"{path}/" if path else ""
        names = {f.removeprefix(folder).split("/")[0] for f in files if f.startswith(folder)}
        if not names:
            return httpx.Response(404, json={"message": "Not Found"})
        listing = [
            {
                "type": "file" if folder + name in files else "dir",
                "url": f"https://api.github.com/repos/o/r/contents/{folder}{name}?ref={branch}",
            }
            for name in sorted(names)
        ]
        return httpx.Response(200, json=listing)

    def file(self, request, path, raw):
        if raw is None:
            return httpx.Response(200, json={"type": "submodule", "name": path})
        if request.headers["Accept"] == "application/vnd.github.raw+json":
            return httpx.Response(200, content=raw)
        answer = {"type": "file", "name": path.split("/")[-1], "size": len(raw)}
        if len(raw) > 1_000_000:
            answer |= {"content": "", "encoding": "none"}
        else:
            answer |= {"content": base64.b64encode(raw).decode(), "encoding": "base64"}
        return httpx.Response(200, json=answer)


@pytest.fixture
def github():
    fake = FakeGitHub()
    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(fake), **kwargs)

    with patch(f"{GITHUB}.httpx.AsyncClient", side_effect=client):
        yield fake


@pytest.mark.unit
@pytest.mark.asyncio
class TestGithubFileContents:
    async def test_file_over_1_mb_keeps_its_text(self, github):
        text = "One line of the export.\n" * 60_000
        github.branches["dev"] = {"export.csv": text.encode()}

        [source] = await GitHubRestClient(token="t").fetch_all(f"{REPO}/blob/dev/export.csv")

        assert source.content == text

    async def test_folder_brings_in_only_text(self, github):
        github.branches["main"] = {
            "docs/guide.md": "Größe".encode(),
            "docs/notes.txt": "Größe".encode("utf-16"),
            "docs/logo.png": PNG,
            "docs/photo.png": PNG + bytes(1_000_000),
            "docs/report.pdf": b"%PDF-1.4\n1 0 obj\n<< /Filter /ASCII85Decode >>",
            "docs/huge.csv": b"a" * (5 * 1024 * 1024 + 1),
            "docs/vendored": None,
            "docs/api/calls.md": b"Calls",
        }
        client = GitHubRestClient(token="t")

        flat = await client.fetch_all(f"{REPO}/tree/main/docs")
        deep = await client.fetch_all(f"{REPO}/tree/main/docs", include_children=True)

        assert [(s.title, s.content) for s in flat] == [
            ("guide.md", "Größe"),
            ("notes.txt", "Größe"),
        ]
        assert [s.title for s in deep] == ["calls.md", "guide.md", "notes.txt"]

    @pytest.mark.parametrize("link", ["blob/main/docs/logo.png", "tree/main/docs", "tree/main"])
    async def test_nothing_to_import_is_an_error(self, github, link):
        github.branches["main"]["docs/logo.png"] = PNG

        with pytest.raises(ValueError, match=f"Nothing to import at {REPO}/{link}"):
            await GitHubRestClient(token="t").fetch_all(f"{REPO}/{link}")

    async def test_file_deleted_during_the_import(self, github):
        github.branches["main"] = {"docs/guide.md": b"Guide", "docs/old.md": b"Old"}
        github.deleted = ["docs/old.md"]

        with pytest.raises(ValueError, match="changed during the import"):
            await GitHubRestClient(token="t").fetch_all(f"{REPO}/tree/main/docs")


@pytest.mark.unit
@pytest.mark.asyncio
class TestGithubBranchNames:
    @pytest.mark.parametrize(
        "link",
        [
            "blob/feature/new-docs/docs/guide.md",
            "tree/feature/new-docs/docs",
            "tree/feature/new-docs",
            "blob/fix/%23123/docs/guide.md",
        ],
    )
    async def test_branch_name_with_a_slash(self, github, link):
        github.branches["feature/new-docs"] = {"docs/guide.md": b"New"}
        github.branches["fix/#123"] = {"docs/guide.md": b"New"}

        [source] = await GitHubRestClient(token="t").fetch_all(
            f"{REPO}/{link}", include_children=True
        )

        assert source.content == "New"

    async def test_wrong_link_is_named_in_the_error(self, github):
        github.branches["feature/new-docs"] = {"docs/guide.md": b"New"}
        link = f"{REPO}/blob/feature/new-docs/docs/gide.md"

        with pytest.raises(ValueError, match=f"not found: {link}"):
            await GitHubRestClient(token="t").fetch_all(link)
