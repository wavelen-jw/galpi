"""Check the optional offline document probes without a Docker daemon or models."""

from pathlib import Path

import pytest
import yaml

from scripts import galpi_docker_document as document


COMPOSE = Path(__file__).resolve().parents[2] / "deploy/compose"


def overlay(name):
    return yaml.safe_load((COMPOSE / f"document-{name}.yaml").read_text())["services"]


@pytest.mark.parametrize("mode", ["compile", "report"])
def test_editor_needs_no_external_files(mode):
    cmd = document.command("galpi:qa", mode)
    assert {"--pull=never", "--network=none", "--read-only", "10001:10001",
            "--cap-drop", "ALL", "no-new-privileges"} <= set(cmd)
    assert "--mount" not in cmd
    assert cmd[-4:] == ["python", "-", "--inside", mode]


def test_background_listeners_are_container_local():
    services = yaml.safe_load((COMPOSE / "compose.yaml").read_text())["services"]
    for role in ("worker-a", "worker-b", "scheduler-a", "scheduler-b"):
        command = services[role]["command"]
        assert command[command.index("--host") + 1] == "127.0.0.1"
        assert "127.0.0.1" in services[role]["healthcheck"]["test"][-1]
    for role in ("web-a", "web-b"):
        assert "command" not in services[role]
    for worker in overlay("report").values():
        assert worker["command"] == services["worker-a"]["command"]


def test_report_explicit_worker_only(capsys, monkeypatch):
    from galpi.onedit import check_report

    workers = overlay("report")
    assert set(workers) == {"worker-a", "worker-b"}
    for worker in workers.values():
        assert worker["environment"]["GALPI_REPORT_WORKER"] == "0"
        assert "galpi.onedit.check_report" in worker["entrypoint"][2]
        assert "galpi.standalone:create_site" in worker["command"]
    monkeypatch.setattr(check_report, "check", lambda: "sandbox")
    with pytest.raises(SystemExit) as stopped:
        document.inside("report")
    assert stopped.value.code != 0
    assert "report_worker sandbox" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["ocr", "embed"])
def test_probe_and_compose_use_same_optional_runtime(mode, tmp_path, monkeypatch):
    markers = (("pyvenv.cfg", "ko.onnx") if mode == "ocr"
               else ("torch/__init__.py", "model.safetensors"))
    for kind, marker in zip(("RUNTIME", "WEIGHTS"), markers):
        folder = tmp_path / kind
        path = folder / marker
        path.parent.mkdir(parents=True)
        monkeypatch.setenv(f"GALPI_{mode.upper()}_{kind}", str(folder))
        with pytest.raises(ValueError, match=kind):
            document.command("galpi:qa", mode)
        path.touch()
    cmd = document.command("galpi:qa", mode)
    mounts = [v for v in cmd if v.startswith("type=bind,")]
    assert len(mounts) == (3 if mode == "ocr" else 2)
    assert all(v.endswith(",readonly") for v in mounts)
    services = overlay(mode)
    roles = {"web", "worker"} | ({"scheduler"} if mode == "embed" else set())
    assert set(services) == {f"{role}-{suffix}" for role in roles for suffix in ("a", "b")}
    for service in services.values():
        for volume in service["volumes"]:
            assert volume["read_only"] and not volume["bind"]["create_host_path"]
            assert any(f"dst={volume['target']}," in v for v in mounts)
        assert all(f"{key}={value}" in cmd for key, value in service["environment"].items())


@pytest.mark.parametrize("path", ["", ".", "/", "relative"])
def test_no_implicit_directory(path, monkeypatch):
    monkeypatch.setenv("GALPI_OCR_RUNTIME", path)
    with pytest.raises(ValueError, match="GALPI_OCR_RUNTIME"):
        document.command("galpi:qa", "ocr")


@pytest.mark.parametrize("code,expected", [(0, "1"), (1, "0"), (124, "0")])
def test_report_gate_preserves_other_work(tmp_path, code, expected):
    import subprocess
    wrapper = tmp_path / "timeout"
    wrapper.write_text(f"#!/bin/sh\nexit {code}\n")
    wrapper.chmod(0o700)
    args = overlay("report")["worker-a"]["entrypoint"]
    result = subprocess.check_output(
        [*args, "/bin/sh", "-c", 'echo "$GALPI_REPORT_WORKER/$GALPI_ROLE"'],
        env={"PATH": str(tmp_path), "GALPI_ROLE": "worker"}, text=True)
    assert result.strip() == expected + "/worker"
