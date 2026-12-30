"""The chart must keep the runner's pod closed. Needs helm."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "charts" / "rhesis"

pytestmark = pytest.mark.skipif(not shutil.which("helm"), reason="helm is not installed")


def render(tmp_path, *options: str) -> dict[str, dict]:
    """The runner's objects by kind. Its templates only, so subcharts aren't needed."""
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
    objects = [o for o in yaml.safe_load_all(done.stdout) if o]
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


def test_production_uses_its_own_nodes(tmp_path):
    pod = render(tmp_path, "-f", str(CHART / "values-prd.yaml"), *ON)["Deployment"]["spec"][
        "template"
    ]["spec"]

    assert pod["nodeSelector"] == {"rhesis.ai/code-runner": "true"}
    assert pod["tolerations"][0]["key"] == "rhesis.ai/code-runner"
    assert pod["containers"][0]["image"].endswith("/rhesis-code-runner:abc")
