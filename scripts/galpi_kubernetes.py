"""Render an optional isolated Galpi installation. No cluster or secret access."""
import argparse
import json
import re

NAMESPACE = "galpi"
# Initial lab requests and limits, not a production sizing claim.
RESOURCES = {
    "web": ("500m", "1Gi", "2", "2Gi"),
    "worker": ("1", "2Gi", "4", "4Gi"),
    "scheduler": ("250m", "512Mi", "1", "1Gi"),
}
DRAIN = "/tmp/galpi-draining"


def resource(version, kind, name, spec):
    return dict(apiVersion=version, kind=kind,
                metadata=dict(name=name, namespace=NAMESPACE), spec=spec)


def probe(path, period, failures):
    return dict(httpGet=dict(path="/health/" + path, port="http"), timeoutSeconds=3,
                periodSeconds=period, failureThreshold=failures)


def workload(role, count, image, common):
    name = "galpi-" + role
    labels = {"app": "galpi", "component": role}
    selector = dict(matchLabels=labels)
    cpu, memory, max_cpu, max_memory = RESOURCES[role]
    env = dict(common, GALPI_ROLE=role)
    if role == "worker":
        env["GALPI_WORKER_SLOTS"] = "1"
    container = dict(
        name="galpi", image=image, ports=[dict(name="http", containerPort=8000)],
        envFrom=[dict(secretRef=dict(name="galpi-runtime"))],
        env=[dict(name=k, value=v) for k, v in env.items()],
        securityContext=dict(allowPrivilegeEscalation=False, capabilities=dict(drop=["ALL"])),
        resources=dict(requests=dict(cpu=cpu, memory=memory),
                       limits=dict(cpu=max_cpu, memory=max_memory)),
        startupProbe=probe("startup", 5, 60), livenessProbe=probe("live", 10, 6),
        readinessProbe=probe("ready", 5, 2),
        lifecycle={"preStop": {"exec": {"command": [
            "python", "-I", "-S", "-c",
            f"import time,pathlib; pathlib.Path('{DRAIN}').touch(); time.sleep(12)",
        ]}}},
        volumeMounts=[dict(name="data", mountPath="/data")],
    )
    # Keep /tmp in the container layer. An emptyDir drain marker survives restarts.
    pod = dict(
        automountServiceAccountToken=False, enableServiceLinks=False,
        securityContext=dict(runAsNonRoot=True, runAsUser=10001, runAsGroup=10001,
                             seccompProfile=dict(type="RuntimeDefault")),
        terminationGracePeriodSeconds=120,
        containers=[container],
        volumes=[dict(name="data", persistentVolumeClaim=dict(claimName="galpi-data"))],
        affinity=dict(podAntiAffinity=dict(requiredDuringSchedulingIgnoredDuringExecution=[
            dict(topologyKey="kubernetes.io/hostname", labelSelector=selector)
        ])),
    )
    # With two nodes strict separation precludes a surge on either one.
    spec = dict(replicas=count, selector=selector, minReadySeconds=10,
                strategy=dict(type="RollingUpdate", rollingUpdate=dict(maxSurge=0, maxUnavailable=1)),
                template=dict(metadata=dict(labels=labels), spec=pod))
    # Probe individual pods even when all readiness checks fail.
    yield resource("v1", "Service", name + "-probe", dict(
        clusterIP="None", publishNotReadyAddresses=True, selector=labels,
        ports=[dict(name="http", port=8000, targetPort="http")]))
    yield resource("apps/v1", "Deployment", name, spec)
    yield resource("policy/v1", "PodDisruptionBudget", name,
                   dict(maxUnavailable=1, selector=selector))


def render(image, budget, web=2, worker=2, pool=6):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)+@sha256:[0-9a-f]{64}", image):
        raise ValueError("use a registry/repository@sha256 digest")
    counts = dict(web=web, worker=worker, scheduler=2)
    if min(counts.values()) < 2 or not 1 <= pool <= 128 or not 1 <= budget <= 999999999:
        raise ValueError("check replicas (>=2), pool (1..128) and DB budget")
    # Allow a full previous generation while connections drain, for both stores.
    processes = 2 * sum(counts.values())
    required = processes * pool * 2
    if budget < required:
        raise ValueError(f"need {required} ordinary PostgreSQL slots before dedicated connections")
    env = dict(WEB_CONCURRENCY="1", GALPI_HOME="/data/galpi", GALPI_DRAIN_FILE=DRAIN,
               GALPI_SHUTDOWN_GRACE="15", GALPI_TOOL_BUNDLES="0", GALPI_LIVE_SHARED="1",
               GALPI_PG_POOL=str(pool), GALPI_PG_PROCESSES=str(processes),
               GALPI_PG_BUDGET=str(budget))
    items = [resource("v1", "Service", "galpi-web", dict(
        type="ClusterIP", selector=dict(app="galpi", component="web"),
        ports=[dict(name="http", port=8000, targetPort="http")]))]
    for role, count in counts.items():
        items.extend(workload(role, count, image, env))
    return dict(apiVersion="v1", kind="List", items=items)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--web", type=int, default=2)
    parser.add_argument("--worker", type=int, default=2)
    parser.add_argument("--pool", type=int, default=6)
    try:
        print(json.dumps(render(**vars(parser.parse_args())), indent=2))
    except ValueError as exc:
        parser.error(str(exc))
