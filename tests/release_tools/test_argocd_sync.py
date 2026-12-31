"""argocd-sync.sh, run against stand-ins for argocd, kubectl and sleep."""

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github/scripts/argocd-sync.sh"
WAITING = "waiting for completion of hook batch/Job/backend-migrate"
NOT_FOUND = 'Error from server (NotFound): jobs.batch "backend-migrate" not found'

# A sync works once nothing else runs. `cancelled` appears when the stuck one is cancelled.
ARGOCD = """
echo "argocd $*" >> calls
case "$2" in
  sync) if [ -e cancelled ] || [ ! -s sync_error ]; then exit 0; fi; cat sync_error; exit 1 ;;
  wait) [[ "$*" == *--operation* ]] && [ ! -e cancelled ] && exit 1; exit 0 ;;
esac
"""
KUBECTL = """
case "$*" in
  *"get application"*) cat application.json ;;
  *"get job"*) cat job_answer; exit "$(cat job_exit)" ;;
  *patch*) echo "$*" > patch; [ -e patch_refused ] && exit 1; touch cancelled ;;
esac
"""
SLEEP = """
echo "sleep $1" >> calls
if [ -e new_operations ]; then
  sed 's/"startedAt": "T/"startedAt": "TT/' application.json > next && mv next application.json
fi
exit 0
"""


def _application(message: str = WAITING, phase: str = "Running") -> str:
    state = {"phase": phase, "message": message, "startedAt": "T1"}
    return json.dumps({"status": {"operationState": state}})


@pytest.fixture
def run(tmp_path):
    for name, body in {"argocd": ARGOCD, "kubectl": KUBECTL, "sleep": SLEEP}.items():
        tool = tmp_path / name
        tool.write_text(f"#!/usr/bin/env bash\n{body}")
        tool.chmod(0o755)

    def _run(
        application=None,
        job=(NOT_FOUND, 1),
        new_operations=False,
        sync_error="another operation is already in progress",
        service="backend",
    ):
        (tmp_path / "application.json").write_text(application or _application())
        (tmp_path / "job_answer").write_text(job[0])
        (tmp_path / "job_exit").write_text(str(job[1]))
        (tmp_path / "sync_error").write_text(sync_error)
        if new_operations:
            (tmp_path / "new_operations").touch()
        env = {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "APP": "rhesis",
            "SERVICE": service,
            "ARGOCD_SERVER": "argocd.example.com",
            "ARGOCD_AUTH_TOKEN": "t",
        }
        return subprocess.run(
            ["bash", str(SCRIPT)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60
        )

    return _run


@pytest.mark.parametrize("job", [(NOT_FOUND, 1), ("2026-12-31T13:59:30Z", 0)])
@pytest.mark.parametrize(
    "sync_error", ["another operation is already in progress", "timed out (2400s) waiting for app"]
)
def test_a_sync_waiting_for_a_lost_job_is_cancelled(run, tmp_path, sync_error, job):
    result = run(sync_error=sync_error, job=job)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Cancelling the sync from T1" in result.stdout
    patch = (tmp_path / "patch").read_text()
    operations = json.loads(patch[patch.index("[") :])
    assert [(o["op"], o["path"].rsplit("/", 1)[1], o["value"]) for o in operations] == [
        ("test", "startedAt", "T1"),
        ("test", "phase", "Running"),
        ("replace", "phase", "Terminating"),
    ]


@pytest.mark.parametrize(
    "state",
    [
        {"job": ("", 0)},
        {"job": ("Warning: something else", 0)},
        {"job": ("Error from server (Forbidden): jobs.batch is forbidden", 1)},
        {"job": ("Unable to connect to the server", 1)},
        {"application": _application(message="one or more tasks are running")},
        {"application": _application(phase="Succeeded")},
        {"application": "{}"},
        {"application": "not json"},
        {"new_operations": True},
    ],
)
def test_any_other_sync_is_left_alone(run, tmp_path, state):
    result = run(**state)
    assert result.returncode == 1
    assert "All 5 sync attempts failed." in result.stdout
    assert not (tmp_path / "patch").exists()


def test_an_error_that_a_retry_cannot_fix_fails_fast(run, tmp_path):
    result = run(sync_error="permission denied", job=("", 0))
    assert result.returncode == 1
    assert "failing fast" in result.stdout
    assert (tmp_path / "calls").read_text().count("argocd app sync") == 1


def test_a_refused_cancel_does_not_end_the_deploy(run, tmp_path):
    (tmp_path / "patch_refused").touch()
    result = run()
    assert (tmp_path / "patch").exists()
    assert (tmp_path / "calls").read_text().count("argocd app sync") == 5
    assert "All 5 sync attempts failed." in result.stdout


def test_a_sync_that_lost_its_job_is_retried(run, tmp_path):
    error = "Resource batch/Job/backend-migrate is missing, it might have been deleted"
    result = run(application=_application(phase="Failed"), sync_error=error)
    assert "failing fast" not in result.stdout
    assert (tmp_path / "calls").read_text().count("argocd app sync") == 5


@pytest.mark.parametrize(
    ("service", "synced", "waited"),
    [
        ("backend", None, "backend"),
        ("workers", "worker-default", "worker-default"),
        ("docs", "docs", "docs"),
        ("", None, None),
    ],
)
def test_a_backend_deploy_syncs_everything(run, tmp_path, service, synced, waited):
    """A partial sync skips the migrations, and the backend needs them first."""
    result = run(service=service, sync_error="")
    assert result.returncode == 0, result.stdout + result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    sync = next(c for c in calls if c.startswith("argocd app sync"))
    wait = next(c for c in calls if "--health" in c)
    for call, name in ((sync, synced), (wait, waited)):
        assert ("--resource" in call) == (name is not None)
        assert name is None or f"--resource apps:Deployment:{name} " in call
