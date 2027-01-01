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


def test_report_explicit_worker_only(capsys, monkeypatch):
    from galpi.onedit import check_report

    assert overlay("report") == {
        "worker-a": {"environment": {"GALPI_REPORT_WORKER": "1"}},
        "worker-b": {"environment": {"GALPI_REPORT_WORKER": "1"}},
    }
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
