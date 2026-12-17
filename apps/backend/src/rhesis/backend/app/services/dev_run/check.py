"""`rhesis check`: is the developer's agent connected, and if not, the fix (contract 6.2)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import CheckProblem, CheckState
from rhesis.backend.app.crud.endpoint import sdk_endpoints_by_function
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.dev_run.code_version import state_summary
from rhesis.backend.app.services.dev_run.guidance import BRIDGE_FILE
from rhesis.backend.app.services.instance_readiness import instance_readiness
from rhesis.backend.app.services.telemetry.otlp.translate import INGEST_SOURCE, INGEST_SOURCE_OTLP

#: Spans newer than this count as arriving.
TRACES_FRESH_SECONDS = 15 * 60
SOURCE_SDK = "sdk"


def _problem(code: CheckProblem, message: str, fix: str) -> Dict[str, str]:
    return {"code": code.value, "message": message, "fix": fix}


def function_name_of(endpoint: Endpoint) -> Optional[str]:
    sdk = (endpoint.endpoint_metadata or {}).get("sdk_connection") or {}
    return sdk.get("function_name")


def latest_traces(db: Session, project_id: Any, environment: str) -> Dict[str, Any]:
    """When the newest span of the project and environment arrived, and who sent it."""
    span = (
        db.query(Trace.created_at, Trace.attributes[INGEST_SOURCE].astext)
        .filter(Trace.project_id == project_id, Trace.environment == environment)
        .order_by(Trace.start_time.desc())
        .first()
    )
    if span is None:
        return {"arriving": False, "last_seen_s": None, "source": None}
    seen = int((datetime.now(timezone.utc) - span[0]).total_seconds())
    return {
        "arriving": seen <= TRACES_FRESH_SECONDS,
        "last_seen_s": max(seen, 0),
        "source": span[1] or SOURCE_SDK,
    }


def _functions(
    endpoints: Dict[str, Endpoint], served: set, wanted: Optional[str]
) -> List[Dict[str, Any]]:
    """The served functions, plus the one asked about. Endpoints left from older
    registrations are not listed: they say nothing about the running process."""
    ids = {name: str(e.id) for name, e in endpoints.items()}
    names = set(served) | ({wanted} if wanted else set())
    return [
        {"name": name, "endpoint_id": ids.get(name), "connected": name in served}
        for name in sorted(names)
    ]


def _connection_problems(
    project: Project,
    environment: str,
    connected: bool,
    functions: List[Dict[str, Any]],
    traces: Dict[str, Any],
) -> List[Dict[str, str]]:
    problems = []
    otlp_only = traces["arriving"] and traces["source"] == INGEST_SOURCE_OTLP
    if not connected and otlp_only:
        problems.append(
            _problem(
                CheckProblem.TRACES_WITHOUT_FUNCTION,
                "OpenTelemetry spans arrive, but no bridge process is connected, so Rhesis "
                "cannot call the agent.",
                f"Start {BRIDGE_FILE} (`rhesis connect --otlp` writes it) next to the agent, "
                "then run `rhesis check` again.",
            )
        )
    elif not connected:
        problems.append(
            _problem(
                CheckProblem.NO_CONNECTION,
                f"No SDK process is connected to project {project.name} in environment "
                f"{environment}.",
                "Start the agent with `rhesis serve <module:function>` in this checkout, then "
                "run `rhesis check` again. An agent started from another checkout of this repo "
                f"registers under that checkout's environment, not {environment}.",
            )
        )
    for row in functions:
        if connected and not row["connected"]:
            problems.append(
                _problem(
                    CheckProblem.FUNCTION_MISSING,
                    f"The connected process does not serve {row['name']}.",
                    f"Decorate {row['name']} with @endpoint in the process you started, or "
                    "start the process that defines it.",
                )
            )
    if connected and not traces["arriving"]:
        problems.append(
            _problem(
                CheckProblem.NO_TRACES,
                f"No spans from environment {environment} in the last "
                f"{TRACES_FRESH_SECONDS // 60} minutes.",
                "Normal before the first run. If a run shows no traces, check that @endpoint "
                "keeps observe on and RHESIS_ENVIRONMENT matches.",
            )
        )
    return problems


def _code_problems(connected: bool, agent: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    if not connected:
        return []
    code = (agent or {}).get("code")
    if not code:
        return [
            _problem(
                CheckProblem.SDK_TOO_OLD,
                "The agent's SDK does not report its code version, so runs cannot say what "
                "code they ran.",
                "Run /rhesis-update in your coding agent, or upgrade rhesis-sdk in the agent "
                "with the project's own tool (uv add -U rhesis-sdk), then restart it.",
            )
        ]
    if code.get("error"):
        return [
            _problem(
                CheckProblem.NOT_A_GIT_REPO,
                f"The agent could not read its git state: {str(code['error'])[:120]}",
                "Run the agent from inside its git repository, or set RHESIS_REPO_ROOT.",
            )
        ]
    return []


def _probes(agent: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {"name": p["name"], "partitioned": bool(p.get("partitioned"))}
        for p in (agent or {}).get("probes") or []
        if p.get("name")
    ]


def _state(connected: bool, functions: List[Dict[str, Any]]) -> CheckState:
    if not connected:
        return CheckState.NOT_CONNECTED
    if all(row["connected"] for row in functions):
        return CheckState.CONNECTED
    return CheckState.PARTLY_CONNECTED


def check_without_project(db: Session, user: User, environment: str) -> Dict[str, Any]:
    """Before the first `rhesis serve` the repository has no project yet; models can still be
    checked."""
    readiness = instance_readiness(db, user)
    problem = _problem(
        CheckProblem.NO_CONNECTION,
        "This repository has no Rhesis project yet, so no agent is connected.",
        "Start the agent with `rhesis serve <module:function>` in this checkout; it makes the "
        "project. Then run `rhesis check` again.",
    )
    return {
        "state": CheckState.NOT_CONNECTED.value,
        "instance": {"kind": readiness["kind"], "model_ready": readiness["model_ready"]},
        "project": None,
        "environment": environment,
        "functions": [],
        "probes": [],
        "traces": {"arriving": False, "last_seen_s": None, "source": None},
        "code": None,
        "problems": [problem, *readiness.get("problems", [])],
    }


def check_agent(
    db: Session,
    user: User,
    project: Project,
    environment: str,
    *,
    connected: bool,
    served: set,
    agent: Optional[Dict[str, Any]],
    function: Optional[str] = None,
) -> Dict[str, Any]:
    """The check's answer from what the connector reported and what the database holds."""
    readiness = instance_readiness(db, user)
    registered = sdk_endpoints_by_function(db, str(project.id), environment)
    functions = _functions(registered, served, function)
    if function:
        functions = [row for row in functions if row["name"] == function]
    traces = latest_traces(db, project.id, environment)
    problems = _connection_problems(project, environment, connected, functions, traces)
    problems += _code_problems(connected, agent)
    problems += readiness.get("problems", [])
    code = state_summary((agent or {}).get("code")) if connected else None
    return {
        "state": _state(connected, functions).value,
        "instance": {"kind": readiness["kind"], "model_ready": readiness["model_ready"]},
        "project": {"id": str(project.id), "name": project.name},
        "environment": environment,
        "functions": functions,
        "probes": _probes(agent) if connected else [],
        "traces": traces,
        "code": code,
        "problems": problems,
    }
