"""Exercise the optional deployment against the same application contracts as Docker."""
from pathlib import Path

import pytest

from galpi.backend.postgres import _pool_capacity
from galpi.node import Node, PROBES
from scripts.galpi_kubernetes import render

IMAGE = "registry.invalid/example/galpi@sha256:" + "a" * 64


def test_role_contract(monkeypatch):
    items = render(IMAGE, 144)["items"]
    assert len({(r["kind"], r["metadata"]["name"]) for r in items}) == len(items) == 10
    assert {r["metadata"]["namespace"] for r in items} == {"galpi"}
    public = [r["spec"] for r in items if r["kind"] == "Service" and
              not r["spec"].get("publishNotReadyAddresses")]
    assert len(public) == 1 and public[0]["type"] == "ClusterIP"
    roles = set()
    for deployment in (r["spec"] for r in items if r["kind"] == "Deployment"):
        labels = deployment["template"]["metadata"]["labels"]
        assert deployment["selector"]["matchLabels"] == labels
        role = labels["component"]
        roles.add(role)
        pod = deployment["template"]["spec"]
        assert pod["automountServiceAccountToken"] is False
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["volumes"][0]["persistentVolumeClaim"]["claimName"] == "galpi-data"
        container, = pod["containers"]
        assert container["image"] == IMAGE
        assert container["securityContext"]["allowPrivilegeEscalation"] is False
        assert container["volumeMounts"] == [{"name": "data", "mountPath": "/data"}]
        assert container["envFrom"] == [{"secretRef": {"name": "galpi-runtime"}}]
        env = {item["name"]: item["value"] for item in container["env"]}
        assert env["GALPI_TOOL_BUNDLES"] == "0" and env["WEB_CONCURRENCY"] == "1"
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("CHATNEXT_DATA", "/data/galpi/preview")
        monkeypatch.setenv("GALPI_WORK_DATA", "/data/galpi/work")
        assert _pool_capacity() == 6
        node = Node(None)
        assert node.role == role
        assert node.web == (public[0]["selector"] == labels)
        assert node.marker in container["lifecycle"]["preStop"]["exec"]["command"][-1]
        assert Path(node.marker).parent == Path("/tmp")
        assert pod["terminationGracePeriodSeconds"] > 12 + 30 + node.grace
        for check, path in (("startup", "startup"), ("readiness", "ready"), ("liveness", "live")):
            endpoint = container[check + "Probe"]["httpGet"]["path"]
            assert endpoint == "/health/" + path and endpoint in PROBES
        probe, = [r for r in items if r["metadata"]["name"] == f"galpi-{role}-probe"]
        assert probe["spec"]["selector"] == labels
        assert probe["spec"]["publishNotReadyAddresses"]
        pdb, = [r for r in items if r["kind"] == "PodDisruptionBudget"
                and r["spec"]["selector"] == deployment["selector"]]
        assert deployment["replicas"] - pdb["spec"]["maxUnavailable"] >= 1
        assert deployment["strategy"]["rollingUpdate"] == {"maxSurge": 0, "maxUnavailable": 1}
    assert roles == {"web", "worker", "scheduler"}


@pytest.mark.parametrize("options", [
    {"image": "galpi:latest"}, {"web": 1}, {"worker": 0}, {"pool": 0},
    {"pool": 129}, {"budget": 143}, {"web": 3}, {"worker": 3},
])
def test_invalid_plan(options):
    with pytest.raises(ValueError):
        render(**({"image": IMAGE, "budget": 144} | options))


def test_expansion():
    items = render(IMAGE, 168, web=3)["items"]
    for obj in items:
        if obj["kind"] == "Deployment":
            pod = obj["spec"]["template"]["spec"]
            env = {e["name"]: e["value"] for e in pod["containers"][0]["env"]}
            assert env["GALPI_PG_PROCESSES"] == "14"
            assert obj["spec"]["replicas"] == (3 if env["GALPI_ROLE"] == "web" else 2)
