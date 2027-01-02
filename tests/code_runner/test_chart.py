"""The chart must keep the runner's pod closed. Needs helm."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "charts" / "rhesis"

pytestmark = pytest.mark.skipif(not shutil.which("helm"), reason="helm is not installed")


def render_text(tmp_path, *options: str) -> str:
    """The chart as YAML. Its own templates only, so subcharts aren't needed."""
    chart = tmp_path / "rhesis"
    shutil.copytree(CHART, chart, ignore=shutil.ignore_patterns("charts", "Chart.lock"))
    meta = yaml.safe_load((chart / "Chart.yaml").read_text())
    meta.pop("dependencies", None)
    (chart / "Chart.yaml").write_text(yaml.safe_dump(meta))
    done = subprocess.run(
        [
            "helm",
            "template",
            "rhesis",
            str(chart),
            "--set",
            "externalDatabase.host=db,externalAnalyticsDatabase.host=db",
            *options,
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def render(tmp_path, *options: str) -> dict[str, dict]:
    """The runner's objects by kind."""
    objects = [o for o in yaml.safe_load_all(render_text(tmp_path, *options)) if o]
    return {o["kind"]: o for o in objects if o["metadata"]["name"] == "code-runner"}


ON = ("--set", "codeRunner.enabled=true", "--set", "codeRunner.image.tag=abc")


def test_off_by_default(tmp_path):
    assert render(tmp_path) == {}


def test_pod_holds_nothing_and_can_do_nothing(tmp_path):
    pod = render(tmp_path, *ON)["Deployment"]["spec"]["template"]["spec"]
    [container] = pod["containers"]

    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    assert "envFrom" not in container
    assert [e["name"] for e in container["env"]] == ["CODE_RUNNER_SLOTS"]
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert all(m["readOnly"] for m in container["volumeMounts"])


def test_network_is_closed(tmp_path):
    policy = render(tmp_path, *ON)["NetworkPolicy"]["spec"]

    assert sorted(policy["policyTypes"]) == ["Egress", "Ingress"]
    assert not policy.get("egress")
    [rule] = policy["ingress"]
    [source] = rule["from"]
    [expression] = source["podSelector"]["matchExpressions"]
    assert expression["values"] == ["backend", "worker"]


def test_can_use_its_own_nodes(tmp_path):
    label = {"rhesis.ai/code-runner": "true"}
    toleration = {"key": "rhesis.ai/code-runner", "operator": "Exists", "effect": "NoSchedule"}
    options = (
        "--set-json",
        f"codeRunner.nodeSelector={json.dumps(label)}",
        "--set-json",
        f"codeRunner.tolerations={json.dumps([toleration])}",
        "--set",
        "global.registry=registry.example.com",
    )
    pod = render(tmp_path, *options, *ON)["Deployment"]["spec"]["template"]["spec"]

    assert pod["nodeSelector"] == label
    assert pod["tolerations"] == [toleration]
    assert pod["containers"][0]["image"] == "registry.example.com/rhesis-code-runner:abc"


def test_the_app_is_told_where_the_runner_is_only_when_it_is_on(tmp_path):
    url = "CODE_RUNNER_URL"
    assert url not in render_text(tmp_path / "off")
    assert f"{url}: http://code-runner:8080" in render_text(tmp_path / "on", *ON)
