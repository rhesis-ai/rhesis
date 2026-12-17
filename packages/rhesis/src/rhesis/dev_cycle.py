"""Rules the SDK and the backend must agree on for a coding agent's local runs."""

import re
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

#: A probe's state is a JSON object of at most this size, as UTF-8 JSON.
MAX_PROBE_STATE_BYTES = 256 * 1024

#: Which checkout and git branch a call comes from. The rhesis CLI sends them on every call
#: made from a git checkout, so Rhesis groups a coding agent's work without anyone naming it.
CHECKOUT_HEADER = "X-Rhesis-Checkout"
BRANCH_HEADER = "X-Rhesis-Branch"
REMOTE_HEADER = "X-Rhesis-Remote"
REPO_NAME_HEADER = "X-Rhesis-Repo-Name"
WORK_HEADERS = (CHECKOUT_HEADER, BRANCH_HEADER, REMOTE_HEADER, REPO_NAME_HEADER)

# git@host:org/repo, with no scheme.
_SCP_LIKE = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?P<path>.+)$")


def normalise_remote(remote_url: Optional[str]) -> Optional[str]:
    """``host/org/repo`` for a git remote, or ``None`` when it names no remote host.

    User info (and so any credentials), port, query, a trailing ``.git`` and slashes are
    dropped and the host is lowercased; the path keeps its case.
    """
    url = (remote_url or "").strip()
    if not url:
        return None
    if "://" in url:
        parts = urlsplit(url)
        host, path = parts.hostname, parts.path
    else:
        match = _SCP_LIKE.match(url)
        if match is None:
            return None
        host, path = match.group("host"), match.group("path")
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].rstrip("/")
    if not host or not path:
        return None
    return f"{host.lower()}/{path}"


def remote_without_credentials(remote_url: str) -> str:
    """*remote_url* without user info, query or fragment. The scp-like form
    (``git@host:org/repo``) has no password field, so it stays as given."""
    if "://" not in remote_url:
        return remote_url
    parts = urlsplit(remote_url)
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))
