"""Tests for downloading GitHub repository files via services.github."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from urllib.parse import quote, urlsplit

import pytest

from rhesis.backend.app.services import github


def _fake_github_raw(tree: list[dict], files: dict[str, bytes]):
    """Simulate GitHub tree API + raw.githubusercontent.com URL path matching."""
    encoded_files = {
        f"/owner/repo/main/{quote(path, safe='/')}": body for path, body in files.items()
    }

    def fake_request(url: str):
        resp = MagicMock()
        resp.__enter__.return_value = resp
        if url.startswith("https://api.github.com/"):
            resp.status_code = 200
            resp.json.return_value = {"tree": tree}
            resp.raise_for_status.return_value = None
        else:
            # Real HTTP clients split off ?query and #fragment before sending the path.
            req_path = urlsplit(url).path
            body = encoded_files.get(req_path)
            resp.status_code = 200 if body is not None else 404
            payload = body or b""
            resp.iter_bytes.side_effect = lambda chunk_size: iter(
                [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]
            )
        return resp

    return fake_request


@contextmanager
def _patch_http(fake):
    calls: list[str] = []

    def record(url: str):
        calls.append(url)
        return fake(url)

    with (
        patch.object(github, "_http_get", side_effect=record),
        patch.object(github, "_http_stream", side_effect=record),
    ):
        yield calls


@pytest.mark.unit
def test_download_github_repo_escapes_special_url_chars_in_paths(tmp_path):
    files = {
        "docs/c# guide.md": b"# C# Guide\n",
        "notes/what?.md": b"question\n",
        "data/100% real.txt": b"percent\n",
        "src/app.py": b"print('ok')\n",
    }
    tree = [{"type": "blob", "path": p, "size": len(b)} for p, b in files.items()]
    dest = tmp_path / "repo"

    with _patch_http(_fake_github_raw(tree, files)) as calls:
        github.download_github_repo("https://github.com/owner/repo", dest)

    assert calls == [
        "https://api.github.com/repos/owner/repo/git/trees/main?recursive=1",
        "https://raw.githubusercontent.com/owner/repo/main/docs/c%23%20guide.md",
        "https://raw.githubusercontent.com/owner/repo/main/notes/what%3F.md",
        "https://raw.githubusercontent.com/owner/repo/main/data/100%25%20real.txt",
        "https://raw.githubusercontent.com/owner/repo/main/src/app.py",
    ]
    for rel_path, expected in files.items():
        assert (dest / rel_path).read_bytes() == expected
