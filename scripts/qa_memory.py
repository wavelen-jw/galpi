"""Keep isolated Galpi tests within the shared developer's Linux memory budget.

Only active under a memory-limited systemd user slice. On other machines this
is a transparent exec. No system-wide settings or other processes are changed.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

MIB = 1024 * 1024
TEMPFAIL = 75
STANDARD = (1792, 2048)
RESERVE = 512


def value(path):
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):  # cgroup "max" and missing optional controllers
        return None


def current_group():
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if not line.startswith("0::/"):
                continue
            parts = Path(line[4:]).parts
            if ".." not in parts:
                return Path("/sys/fs/cgroup").joinpath(*parts)
    except OSError:
        pass
    return None


def user_slice():
    current = current_group()
    if current is not None:
        return next(
            (
                p
                for p in (current, *current.parents)
                if p.name == f"user-{os.getuid()}.slice"
            ),
            None,
        )
    return None


def pressure(path):
    """Read the rolling some average and cumulative full stall time together."""
    avg, total = None, None
    try:
        for line in path.read_text().splitlines():
            kind, *items = line.split()
            fields = dict(pair.split("=", 1) for pair in items)
            if kind == "some":
                avg = float(fields["avg10"])
            elif kind == "full":
                total = int(fields["total"])
    except (OSError, ValueError, KeyError):
        pass
    return avg, total


@dataclass(frozen=True)
class Budget:
    free: int  # MiB until the earliest of reclaim, hard limit and host exhaustion
    psi: float
    swap_free: int | None
    hard_free: int
    cold: int = 0
    measured: bool = True
    full_us: tuple[int | None, int | None] = (None, None)
    reclaimable_slab: int = 0

    def ample(self):
        # Do not count cache against either hard limit.
        return (self.measured and self.hard_free >= 2 * RESERVE
                and self.swap_free is not None and self.swap_free >= RESERVE
                and self.free + self.cold // 2 >= RESERVE)

    def full_pressure_since(self, before, elapsed):
        # At least 10% of this interval was fully stalled. Compare each
        # microsecond counter to itself. Host and slice stalls can overlap.
        if elapsed <= 0:
            return True
        for old, new in zip(before.full_us, self.full_us):
            if old is None or new is None or new < old or new - old >= elapsed * 100_000:
                return True
        return False

    def cache_credit(self, reserve):
        # Credit only clean inactive files against memory.high. The full
        # reservation still has to fit in both host and cgroup hard headroom.
        if (reserve == 1024 + RESERVE and self.ample() and self.psi < 1
                and self.free < RESERVE):
            # Even at memory.high a light job can fit below memory.max.
            return min(self.cold // 2, reserve)
        if self.free < RESERVE or self.psi >= 1:
            return 0
        # Only the standard 2 GiB budget was measured with additional credit.
        # The host and cgroup hard bounds still have to fit the whole reservation.
        idle = (self.measured and reserve == STANDARD[1] + RESERVE and self.psi < 0.5
                and self.swap_free is not None and self.swap_free >= RESERVE)
        credit = self.cold // 2
        # A repo with many worktrees also retains inode and dentry caches.
        # Only consider the kernel's reclaimable subset on an idle machine,
        # with all counters present. Never relax max, reserve or stop rules.
        if idle and self.psi < 0.1 and None not in self.full_us and self.reclaimable_slab:
            # Keep at least a third of this mixed cache as a cushion. Without
            # a substantial file cache, metadata alone cannot buy admission.
            mixed = (self.cold + self.reclaimable_slab) * 2 // 3
            credit = min(mixed, credit + self.reclaimable_slab, self.cold * 5 // 4)
        return min(credit, 2048 if idle else 1024)

    def deferral(self, reserve):
        if self.hard_free < reserve:
            return "host or cgroup hard headroom"
        if self.psi >= 10:
            return "memory pressure"
        if self.swap_free is not None and self.swap_free < 128 and self.psi >= 3:
            return "swap and memory pressure"
        if self.free + self.cache_credit(reserve) < reserve:
            return "soft headroom after cache allowance"
        return None

    def busy(self, reserve):
        return self.deferral(reserve) is not None

    def stalled(self):
        # A filesystem cache can reach memory.high with no material stalls.
        # During a run distinguish that soft threshold from a hard limit.
        return self.hard_free < 256 or self.busy(256) and self.psi >= 3


def budget(group, proc=Path("/proc")):
    limits = [value(group / f"memory.{k}") for k in ("high", "max")]
    current = value(group / "memory.current")
    if current is None or not any(n is not None for n in limits):
        return None
    hard = limits[1] - current if limits[1] is not None else sys.maxsize
    host_known = False
    try:
        for line in (proc / "meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                hard = min(hard, int(line.split()[1]) * 1024)
                host_known = True
    except (OSError, ValueError, IndexError):
        pass
    swap = value(group / "memory.swap.max")
    used = value(group / "memory.swap.current")
    group_psi, group_full = pressure(group / "memory.pressure")
    host_psi, host_full = pressure(proc / "pressure/memory")
    readings = (group_psi, host_psi)
    psi = max((n for n in readings if n is not None), default=0.0)
    remaining = min(hard, limits[0] - current) if limits[0] is not None else hard
    try:
        stats = dict(
            line.split() for line in (group / "memory.stat").read_text().splitlines()
        )
        slab = int(stats.get("slab_reclaimable", 0))
        cold = int(stats["inactive_file"]) - sum(
            int(stats[k]) for k in ("file_dirty", "file_writeback", "shmem")
        )
    except (OSError, ValueError, KeyError):
        cold = slab = 0
    return Budget(
        remaining // MIB,
        psi,
        (swap - used) // MIB if swap and used is not None else None,
        hard // MIB,
        max(cold, 0) // MIB,
        measured=host_known and None not in readings,
        full_us=(group_full, host_full),
        reclaimable_slab=max(slab, 0) // MIB,
    )


def log(reason, sample, reserve=None):
    print(
        f"Galpi QA {reason}: headroom={sample.free}MiB, cold cache={sample.cold}MiB, "
        f"hard headroom={sample.hard_free}MiB, "
        f"memory PSI10={sample.psi:.2f}%, swap headroom={sample.swap_free}MiB",
        "" if sample.measured else ", incomplete pressure or host readings",
        f", cache credit={sample.cache_credit(reserve)}MiB" if reserve else "",
        sep="", file=sys.stderr, flush=True,
    )


def stop(child):
    # Signal only our fresh process group. Give the PostgreSQL shell time to
    # stop its private socket server before falling back to SIGKILL.
    if child.poll() is not None:
        return
    try:
        os.killpg(child.pid, signal.SIGTERM)
        child.wait(timeout=12)
    except ProcessLookupError:
        child.wait()
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()


def watch(command, group, initial):
    worst = initial
    low = initial.free
    streak = 0
    full_streak = 0
    previous = initial
    last = time.monotonic()
    longest_full_streak = 0
    child = subprocess.Popen(command, start_new_session=True)
    try:
        while True:
            try:
                return child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                sample = budget(group)
                if sample is None:
                    full_streak = streak = 0
                    continue
                low = min(low, sample.free)
                worst = max(worst, sample, key=lambda info: info.psi)
                now = time.monotonic()
                elapsed = now - last
                # A single spike stays in avg10 for multiple polls. With ample
                # capacity only repeated *new* full stalls warrant termination.
                safe = sample.ample() and None not in sample.full_us
                streak = streak + 1 if not safe and sample.stalled() else 0
                if safe and sample.full_pressure_since(previous, elapsed):
                    full_streak += 1
                    longest_full_streak = max(longest_full_streak, full_streak)
                else:
                    full_streak = 0
                previous, last = sample, now
                if streak >= 3 or full_streak >= 10:
                    reason = "sustained full stalls" if safe else "limited headroom or readings"
                    log(f"stopping this test ({reason})", sample)
                    return TEMPFAIL
    finally:
        stop(child)
        if os.getenv("GALPI_QA_SCOPE"):
            current = current_group()
            if current:
                peak = value(current / "memory.peak")
                if peak is not None:
                    print(f"Galpi QA scope peak={peak / MIB:.1f}MiB", file=sys.stderr)
        print(
            f"Galpi QA minimum headroom={low}MiB, peak memory PSI10={worst.psi:.2f}%, "
            f"consecutive full-pressure samples={longest_full_streak}",
            file=sys.stderr,
            flush=True,
        )


def interrupted(number, _frame):
    raise SystemExit(128 + number)


def scope_limits(command):
    if any(arg == "--group" or arg.startswith("--group=") for arg in command):
        return 3840, 5120
    # Collection labs keep the owner's dashboard, guest editor and document
    # checks alive together. Reserve their peak before launching Chromium.
    names = {Path(arg).name.removesuffix(".py").removeprefix("scripts.") for arg in command}
    # The roster-only path returns before launching any recipient editor
    # or generating reports. Bound this one-owner check like the other
    # single-browser checks. Mixed flags retain the larger reservation.
    if "galpi_teams_browser" in names and {arg for arg in command if arg.startswith("--")} == {
        "--open", "--collection-agent", "--agent-roster"
    }:
        return STANDARD
    if "galpi_teams_browser" in names and {
        "--collection", "--collection-mail", "--collection-works", "--collection-weekly",
        "--collection-review", "--collection-report", "--collection-agent", "--weekly-manager", "--weekly-manager-correction",
    }.intersection(command):
        return 2560, 2816
    # A preloaded editor alone can push a nominally light check past 1 GiB.
    # Recognize both the Python module and file forms under isolated_postgres.
    if names.intersection({"galpi_teams_browser", "galpi_browser_smoke",
                           "galpi_documents_browser", "galpi_editor_drop", "galpi_entry_browser"}):
        return STANDARD
    if os.getenv("GALPI_QA_LIGHT") == "1":
        # A mixed suite retains Python and PostgreSQL when Chromium starts.
        if "pytest" in names and (os.getenv("CHROME_BIN") or os.getenv("OFFICE_CHROME")):
            return STANDARD
        return 768, 1024
    # A three-profile Chrome restart briefly exceeded 1536 MiB. Reclaiming
    # during that burst itself stalled the parent slice. Keep the hard cap.
    return STANDARD


def main(command):
    if not command:
        raise SystemExit("Usage: python3 scripts/qa_memory.py COMMAND [ARG ...]")
    os.environ["GALPI_QA_SUPERVISED"] = "1"
    group = user_slice()
    state = budget(group) if group else None
    if state is None:
        os.execvp(command[0], command)

    import fcntl

    high, maximum = scope_limits(command)
    reserve = maximum + RESERVE
    if reason := state.deferral(reserve):
        log(f"deferred (need {reserve}MiB including reserve, {reason})", state, reserve)
        return TEMPFAIL
    # A transient scope puts PostgreSQL, Python, Node and the browser under
    # one cap. Do not send inherited environment values on the command line.
    runtime = Path(os.getenv("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    runner = shutil.which("systemd-run")
    if (
        runner
        and (runtime / "bus").is_socket()
        and not os.environ.get("GALPI_QA_SCOPE")
    ):
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
        os.environ["GALPI_QA_SCOPE"] = "1"
        args = [
            runner,
            "--user",
            "--scope",
            "--quiet",
            "--collect",
            "-p",
            f"MemoryHigh={high}M",
            "-p",
            f"MemoryMax={maximum}M",
            "-p",
            "MemorySwapMax=256M",
            "-p",
            "CPUWeight=30",
            sys.executable,
            __file__,
            *command,
        ]
        os.execv(runner, args)
    with Path(__file__).open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Galpi QA deferred: another local suite is running", file=sys.stderr)
            return TEMPFAIL
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, interrupted)
        # Headless Chrome can ask the desktop bus for its own sibling scope,
        # escaping the test budget. Isolate only the child after systemd-run.
        if os.getenv("GALPI_QA_SCOPE") and "--native-print" not in command:
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/dev/null"
        log(f"starting (high={high}MiB, max={maximum}MiB)", state, reserve)
        return watch(command, group, state)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
