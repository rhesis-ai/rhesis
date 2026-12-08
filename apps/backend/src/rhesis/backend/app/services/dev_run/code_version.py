"""The code a local run ran on: what the SDK reported, stored once per fingerprint.

The SDK sends its git state (``sdk/src/rhesis/sdk/code_state.py``) when it registers and
with every test result. Register-time state is kept in Redis for ``check_agent`` and the
run's start; each test's state is tallied per run so completion can tell whether the code
changed while the run went.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import AGENT_STATE_KEY_PREFIX, RUN_CODE_KEY_PREFIX
from rhesis.backend.app.crud.code_version import find_by_fingerprint, insert_once
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.services.cache import RedisBackedCache
from rhesis.backend.app.services.redis_constants import RedisDatabase

logger = logging.getLogger(__name__)

MAX_DIRTY_FILES = 200
STATE_TTL_SECONDS = 24 * 60 * 60
_FIRST = "first"
_SHORT_SHA = 7
_PATH_LENGTH = 1000


class _Store(RedisBackedCache):
    def __init__(self) -> None:
        super().__init__(redis_db=RedisDatabase.RUN_USAGE, cache_name="RunCode")

    def client(self) -> Optional[Any]:
        self.initialize()
        return self._redis


_store: Optional[_Store] = None
_store_lock = threading.Lock()


def _client() -> Optional[Any]:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = _Store()
    return _store.client()


# --- The state itself ----------------------------------------------------------------------


def _dirty_files(code: Dict[str, Any]) -> List[Dict[str, Any]]:
    files = code.get("dirty_files") or []
    clean = [
        {
            "path": str(f.get("path", ""))[:_PATH_LENGTH],
            "status": f.get("status"),
            "sha256": f.get("sha256"),
        }
        for f in files
        if isinstance(f, dict) and f.get("path")
    ]
    return sorted(clean, key=lambda f: f["path"])[:MAX_DIRTY_FILES]


def fingerprint(code: Optional[Dict[str, Any]]) -> Optional[str]:
    """sha256 over the git sha and the sorted dirty files; None when git gave no sha."""
    if not isinstance(code, dict) or code.get("error") or not code.get("git_sha"):
        return None
    files = [[f["path"], f["status"], f["sha256"]] for f in _dirty_files(code)]
    canonical = json.dumps([code["git_sha"], files], separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


#: Dirty paths shown per code version. An installed skill or a build folder adds dozens of
#: files, which pushed a run summary past its token limit; the count says how many there are.
MAX_DIRTY_SHOWN = 5


def _shown(paths: List[str]) -> Dict[str, Any]:
    view: Dict[str, Any] = {"dirty": paths[:MAX_DIRTY_SHOWN]}
    if len(paths) > MAX_DIRTY_SHOWN:
        view["dirty_count"] = len(paths)
    return view


def code_summary(code_version: Optional[CodeVersion]) -> Optional[Dict[str, Any]]:
    """``{"sha", "dirty", "on_main"}`` as tools show it: a short sha and the first dirty
    paths, with ``dirty_count`` when there are more."""
    if code_version is None:
        return None
    return {
        "sha": (code_version.git_sha or "")[:_SHORT_SHA] or None,
        **_shown([f["path"] for f in code_version.dirty_files or []]),
        "on_main": code_version.on_main,
    }


def state_summary(code: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The same shape from an SDK report that is not stored yet."""
    if not isinstance(code, dict) or code.get("error") or not code.get("git_sha"):
        return None
    return {
        "sha": code["git_sha"][:_SHORT_SHA],
        **_shown([f["path"] for f in _dirty_files(code)]),
        "on_main": code.get("on_main"),
    }


def upsert_code_version(
    db: Session, code: Optional[Dict[str, Any]], organization_id: str, project_id: str
) -> Optional[CodeVersion]:
    """The stored row for this state, made on first sight. No commit."""
    key = fingerprint(code)
    if key is None:
        return None
    existing = find_by_fingerprint(db, CodeVersion, project_id, key)
    if existing is not None:
        if code.get("on_main") and not existing.on_main:
            existing.on_main = True
        return existing
    from rhesis.backend.app.services.dev_session.repo import normalise_remote

    files = _dirty_files(code)
    attributes = {"repo_root_name": code.get("repo_root_name")}
    if code.get("dirty_files_truncated") or len(code.get("dirty_files") or []) > len(files):
        attributes["dirty_files_truncated"] = True
    row = CodeVersion(
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=key,
        git_sha=code["git_sha"][:40],
        branch=(code.get("branch") or None) and str(code["branch"])[:255],
        remote_key=normalise_remote(code.get("remote_key")),
        dirty=bool(files),
        dirty_files=files,
        on_main=code.get("on_main"),
        attributes=attributes,
    )
    return insert_once(db, row)


# --- What a connection reported at register ------------------------------------------------
# On the connector's Redis, which the API replicas that hold the sockets share.


def _agent_key(project_id: str, environment: str) -> str:
    return f"{AGENT_STATE_KEY_PREFIX}{project_id}:{environment.lower()}"


async def remember_agent(
    project_id: str,
    environment: str,
    sdk_version: str,
    code: Optional[dict],
    probes: Optional[List[dict]] = None,
) -> None:
    """Keep the SDK version, code state and probes the newest registration in project:env
    sent."""
    from rhesis.backend.app.services.connector.redis_client import redis_manager

    if not redis_manager.is_available:
        return
    value = {"sdk_version": sdk_version, "code": code, "probes": probes or [], "at": time.time()}
    try:
        await redis_manager.client.set(
            _agent_key(project_id, environment), json.dumps(value), ex=STATE_TTL_SECONDS
        )
    except Exception:
        logger.warning("Could not store the agent state of %s", project_id, exc_info=True)


async def read_agent(project_id: str, environment: str) -> Optional[Dict[str, Any]]:
    """What the newest registration in project:env reported, or None."""
    from rhesis.backend.app.services.connector.redis_client import redis_manager

    if not redis_manager.is_available:
        return None
    try:
        raw = await redis_manager.client.get(_agent_key(project_id, environment))
        return json.loads(raw) if raw else None
    except Exception:
        logger.warning("Could not read the agent state of %s", project_id, exc_info=True)
        return None


# --- What each test of a run reported -------------------------------------------------------


def record_test_code(test_run_id: Optional[str], code: Optional[Dict[str, Any]]) -> None:
    """Tally one test's code state against its run. Best effort, never raises."""
    key = fingerprint(code)
    if not test_run_id or key is None:
        return
    try:
        client = _client()
        if client is None:
            return
        name = f"{RUN_CODE_KEY_PREFIX}{test_run_id}"
        pipe = client.pipeline()
        pipe.hsetnx(name, _FIRST, json.dumps(code))
        pipe.hincrby(name, key, 1)
        pipe.expire(name, STATE_TTL_SECONDS)
        pipe.execute()
    except Exception:
        logger.debug("Could not record the code state of run %s", test_run_id, exc_info=True)


def take_run_code(test_run_id: str) -> Optional[Dict[str, Any]]:
    """``{"first": code state, "fingerprints": n}`` for the run's tests, then forget them."""
    try:
        client = _client()
        if client is None:
            return None
        name = f"{RUN_CODE_KEY_PREFIX}{test_run_id}"
        raw = client.hgetall(name)
        client.delete(name)
    except Exception:
        logger.warning("Could not read the code states of run %s", test_run_id, exc_info=True)
        return None
    if not raw:
        return None
    decoded = {
        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
        for k, v in raw.items()
    }
    first = decoded.pop(_FIRST, None)
    return {"first": json.loads(first) if first else None, "fingerprints": len(decoded)}
