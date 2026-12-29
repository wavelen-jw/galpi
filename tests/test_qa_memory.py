import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import qa_memory as qa


def memory_files(group: Path, **items):
    group.mkdir(exist_ok=True)
    for name, mib in items.items():
        key = "memory." + name.replace("_", ".")
        (group / key).write_text(str(mib * qa.MIB if isinstance(mib, int) else mib))


def test_isolation_accounts_for_shared_slice_even_when_host_has_space(tmp_path):
    group = tmp_path / "user"
    (tmp_path / "meminfo").write_text(f"MemAvailable: {10000 * 1024} kB\n")
    memory_files(
        group, high=10240, max=12288, current=9020, swap_max=4096, swap_current=4090
    )
    info = qa.budget(group, tmp_path)
    assert info == qa.Budget(1220, 0, 6, 3268, measured=False)
    assert info.busy(2560) and not info.stalled()
    (group / "memory.pressure").write_text(
        "some avg10=4.00 avg60=0.0 avg300=0.0 total=0"
    )
    assert qa.budget(group, tmp_path).stalled()


def test_host_limit_and_unlimited_controllers(tmp_path):
    group = tmp_path / "user"
    memory_files(group, high="max", max="max", current=90)
    assert qa.budget(group, tmp_path) is None
    memory_files(group, max=10240, swap_max=0, swap_current=0)
    (tmp_path / "meminfo").write_text("MemAvailable: 65536 kB\n")
    assert qa.budget(group, tmp_path) == qa.Budget(64, 0, None, 64, measured=False)
    assert qa.budget(group, tmp_path).stalled()
    (tmp_path / "meminfo").unlink()
    assert not qa.budget(group, tmp_path).busy(2560)
    (tmp_path / "pressure").mkdir()
    (tmp_path / "pressure/memory").write_text(
        "some avg10=10.00 avg60=0.0 avg300=0.0 total=0"
    )
    assert qa.budget(group, tmp_path).busy(2560)


def test_soft_boundary_alone_does_not_interrupt_a_healthy_job():
    assert not qa.Budget(24, 0.5, 500, 2072).stalled()
    assert qa.Budget(24, 4, 500, 2072).stalled()
    assert qa.Budget(20, 0, None, 20).stalled()


def test_cold_cache_never_increases_hard_headroom_or_overrides_pressure(tmp_path):
    group = tmp_path / "user"
    memory_files(group, high=10240, max=12288, current=9240)
    (group / "memory.stat").write_text(
        f"inactive_file {2000 * qa.MIB}\nfile_dirty {200 * qa.MIB}\n"
        f"file_writeback {100 * qa.MIB}\nshmem {100 * qa.MIB}\n"
    )
    sample = qa.budget(group, tmp_path)
    assert sample.cold == 1600
    assert not sample.busy(1536) and sample.busy(1801)
    assert qa.Budget(1500, 0, None, 1520, 5000).busy(1536)
    assert qa.Budget(500, 0, None, 2048, 5000).busy(1152)
    assert qa.Budget(1000, 2, None, 3048, 2000).busy(1536)
    assert qa.Budget(1000, 0, None, 3048, 5000).busy(2025)


def test_budget_uses_the_shared_parent_not_just_the_test_scope(monkeypatch):
    shared = Path("/sys/fs/cgroup/user.slice/user-42.slice")
    monkeypatch.setattr(qa.os, "getuid", lambda: 42)
    monkeypatch.setattr(
        qa, "current_group", lambda: shared / "user@42.service/app.slice/run-qa.scope"
    )
    assert qa.user_slice() == shared
    monkeypatch.setattr(qa, "current_group", lambda: shared.parent / "user-43.slice")
    assert qa.user_slice() is None


def test_default_and_group_caps(monkeypatch):
    monkeypatch.delenv("GALPI_QA_LIGHT", raising=False)
    assert qa.scope_limits(["browser"]) == (1792, 2048)
    monkeypatch.setenv("GALPI_QA_LIGHT", "1")
    assert qa.scope_limits(["pytest"]) == (768, 1024)
    assert qa.scope_limits(["browser", "--group", "sequential"]) == (3840, 5120)


@pytest.mark.parametrize("mode", [
    "--collection", "--collection-mail", "--collection-works", "--collection-weekly", "--collection-review",
    "--collection-report", "--collection-agent", "--weekly-manager", "--weekly-manager-correction",
])
def test_collection_browser_reserves_its_own_peak(monkeypatch, mode):
    monkeypatch.setenv("GALPI_QA_LIGHT", "1")
    runner = ["python", "scripts/galpi_teams_browser.py", "--open"]
    assert qa.scope_limits([*runner, mode]) == (2560, 2816)
    assert qa.scope_limits([*runner, mode, "--group"]) == (3840, 5120)
    assert qa.scope_limits([*runner, "--coauthor"]) == (1792, 2048)
    assert qa.scope_limits(["pytest", mode]) == (768, 1024)


@pytest.mark.parametrize("native", [True, False])
def test_chrome_cannot_move_to_a_sibling_scope_except_for_desktop_print(
    monkeypatch, tmp_path, native
):
    # The outer test suite already holds the real checkout lock.
    lock = tmp_path / "script"
    lock.touch()
    monkeypatch.setattr(qa, "__file__", str(lock))
    monkeypatch.setenv("GALPI_QA_SUPERVISED", "")
    monkeypatch.setenv("GALPI_QA_SCOPE", "1")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "test")
    monkeypatch.setattr(qa, "user_slice", lambda: tmp_path)
    monkeypatch.setattr(qa, "budget", lambda _: qa.Budget(6200, 0, None, 8248))
    monkeypatch.setattr(qa.signal, "signal", Mock())
    watch = Mock(return_value=0)
    monkeypatch.setattr(qa, "watch", watch)
    assert qa.main(["test", "--native-print" if native else "--warm"]) == 0
    watch.assert_called_once()
    assert qa.os.getenv("DBUS_SESSION_BUS_ADDRESS") == (
        "test" if native else "unix:path=/dev/null"
    )


def test_guard_defers_before_spawn(tmp_path, monkeypatch):
    monkeypatch.setenv("GALPI_QA_SUPERVISED", "")
    monkeypatch.setattr(qa, "user_slice", lambda: tmp_path)
    monkeypatch.setattr(qa, "budget", lambda _: qa.Budget(100, 0, None, 2148))
    monkeypatch.setattr(
        qa.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("launched")
    )
    monkeypatch.setattr(qa.os, "execv", lambda *_a: pytest.fail("created scope"))
    assert qa.main(["example"]) == 75


@pytest.mark.parametrize(
    "pressure,expected", [([12, 12, 0, 12, 12], 7), ([12, 12, 12], 75)]
)
def test_guard_stops_only_its_own_child_after_consecutive_samples(
    monkeypatch, pressure, expected
):
    child = Mock(pid=43210)
    child.wait.side_effect = [
        subprocess.TimeoutExpired("test", 1) for _ in pressure
    ] + [7]
    child.poll.return_value = None if expected == 75 else 7
    launch = Mock(return_value=child)
    send = Mock()
    monkeypatch.setattr(qa.subprocess, "Popen", launch)
    monkeypatch.setattr(qa.os, "killpg", send)

    def sample(psi):
        return qa.Budget(8192, psi, None, 10240)

    monkeypatch.setattr(qa, "budget", Mock(side_effect=list(map(sample, pressure))))
    assert qa.watch(["example"], None, sample(0)) == expected
    launch.assert_called_once_with(["example"], start_new_session=True)
    if expected == 75:
        send.assert_called_once_with(child.pid, qa.signal.SIGTERM)
    else:
        send.assert_not_called()


def test_idle_clean_cache_credit_keeps_all_hard_and_pressure_guards():
    # Measurements from a real browser launch and counterexamples at each bound.
    idle = qa.Budget(890, 0.42, 1893, 2938, 4380)
    assert idle.cache_credit(2560) == 2048 and not idle.busy(2560)
    assert idle.busy(3328)
    assert not qa.Budget(512, 0, 512, 2560, 4096).busy(2560)
    for case in (
        qa.Budget(511, 0, 512, 2560, 8192),
        qa.Budget(512, 0, 512, 2559, 8192),
        qa.Budget(512, 0.5, 512, 2560, 8192),
        qa.Budget(512, 0, 511, 2560, 8192),
        qa.Budget(512, 0, None, 2560, 8192),
        qa.Budget(512, 0, 512, 2560, 4095),
    ):
        assert case.busy(2560)
    assert qa.Budget(1431, 19.58, 1660, 3479, 1717).stalled()


@pytest.mark.parametrize("args", [
    ["python", "-m", "scripts.galpi_browser_smoke"],
    ["python", "scripts/galpi_teams_browser.py", "--personal"],
    ["python", "-m", "scripts.galpi_teams_browser", "--coauthor"],
    ["python", "scripts/galpi_editor_drop.py"],
    ["python", "-m", "scripts.galpi_entry_browser", "--warm"],
])
def test_editor_browser_is_not_throttled_by_light_mode(monkeypatch, args):
    monkeypatch.setenv("GALPI_QA_LIGHT", "1")
    assert qa.scope_limits(["bash", "scripts/isolated_postgres.sh", *args]) == (1792, 2048)
    assert qa.scope_limits([*args, "--group", "sequential"]) == (3840, 5120)
    assert qa.scope_limits([*args, "--group=together"]) == (3840, 5120)
    assert qa.scope_limits(["python", "-m", "pytest"]) == (768, 1024)

def test_expanded_cache_allowance_needs_host_and_both_pressure_readings(tmp_path):
    group = tmp_path / "user"
    memory_files(group, high=10240, max=12288, current=9500, swap_max=4096, swap_current=0)
    (group / "memory.stat").write_text(
        f"inactive_file {4200 * qa.MIB}\nfile_dirty 0\nfile_writeback 0\nshmem 0\n"
    )
    (tmp_path / "pressure").mkdir()
    for path, content in (
        (tmp_path / "meminfo", "MemAvailable: 6000000 kB"),
        (group / "memory.pressure", "some avg10=0.08"),
        (tmp_path / "pressure/memory", "some avg10=0.01"),
    ):
        info = qa.budget(group, tmp_path)
        assert info.measured is False and info.cache_credit(2560) == 1024
        assert info.deferral(2560) == "soft headroom after cache allowance"
        path.write_text(content)
    info = qa.budget(group, tmp_path)
    assert info.measured and not info.busy(2560)
    assert info.deferral(3000) == "host or cgroup hard headroom"
    assert qa.Budget(5000, 12, 5000, 6000).deferral(2560) == "memory pressure"
    assert qa.Budget(5000, 5, 100, 6000).deferral(2560) == "swap and memory pressure"
