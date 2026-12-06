"""Interval CPU accounting from the host's read-only Linux procfs."""
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


LIMIT = 8  # per list per sample
MAX_INTERVAL = 15


def label(raw):
    text = raw.decode("utf-8", "replace")
    return "".join(ch if ch.isprintable() else " " for ch in text).strip()[:64]


@dataclass(slots=True)
class Process:
    pid: int
    parent: int
    started: int
    name: str
    ticks: int
    guest: int | None


def read_process(directory):
    data = (directory / "stat").read_bytes()
    # comm can contain spaces, newlines and parentheses. The last ') ' precedes state.
    prefix, end, tail = data.rpartition(b") ")
    pid, opening, comm = prefix.partition(b" (")
    fields = tail.split()
    if not end or not opening or int(pid) != int(directory.name):
        raise ValueError("invalid proc stat")
    # fields[0] is field 3 (state). utime already includes guest_time.
    return Process(int(pid), int(fields[1]), int(fields[19]), label(comm), int(fields[11]) + int(fields[12]),
                   int(fields[40]) if len(fields) > 40 else None)


@dataclass(slots=True)
class Snapshot:
    time: float
    uptime: float
    cpu: tuple
    processes: dict
    denied: int


def snapshot(root, stamp):
    with (root / "stat").open("rb") as stream:
        fields = stream.readline().split()
    if len(fields) < 9 or fields[0] != b"cpu":
        raise ValueError("missing host CPU counters")
    cpu = tuple(map(int, fields[1:11]))
    uptime = float((root / "uptime").read_bytes().split()[0])
    processes, denied = {}, 0
    for directory in root.iterdir():
        if not directory.name.isdecimal():
            continue
        try:
            p = read_process(directory)
            processes[p.pid] = p
        except PermissionError:
            denied += 1
        except (OSError, ValueError, IndexError):
            continue  # process exited or its record is incomplete
    return Snapshot(stamp, uptime, cpu, processes, denied)


def vm_engine(p):
    if p.name.startswith("qemu-system-") or p.name in ("qemu-kvm", "kvm"):
        return "QEMU/KVM"
    if p.name == "firecracker":
        return "Firecracker"
    if p.name in ("cloud-hypervisor", "cloud-hyperviso"):
        return "Cloud Hypervisor"
    if p.guest:
        return "KVM"
    return None


def qemu_name(directory):
    # Retain only the explicit guest name, never disk paths or the command line.
    with (directory / "cmdline").open("rb") as stream:
        args = stream.read(8192).split(b"\0")[:-1]
    for option, value in zip(args, args[1:]):
        if option != b"-name":
            continue
        parts = value.replace(b",,", b"\0").split(b",")
        for part in parts:
            if part.startswith(b"guest="):
                return label(part[6:].replace(b"\0", b","))
        if b"=" not in parts[0]:
            return label(parts[0].replace(b"\0", b","))
    return None


@lru_cache(maxsize=256)
def username(uid):
    try:
        import pwd
        return pwd.getpwuid(uid).pw_name[:64]
    except (ImportError, KeyError, OSError):
        return str(uid)


def process_group(directory):
    unit = None
    with (directory / "cgroup").open("rb") as stream:
        for line in stream.read(8192).splitlines():
            fields = line.split(b":", 2)
            if len(fields) != 3:
                continue
            parts = fields[2].split(b"/")
            for i in range(len(parts) - 1, 0, -1):
                part = parts[i]
                docker = re.fullmatch(rb"docker-([a-f0-9]{64})\.scope", part)
                if docker:
                    return "Docker " + docker[1][:12].decode("ascii")
                if parts[i - 1] == b"docker" and re.fullmatch(rb"[a-f0-9]{64}", part):
                    return "Docker " + part[:12].decode("ascii")
                if not unit and fields[1] in (b"", b"name=systemd") and part.endswith((b".service", b".scope")):
                    unit = label(part)
    return unit


def identity(directory, p, engine):
    user = guest_name = group = None
    try:
        with (directory / "status").open("rb") as stream:
            for line in stream:
                if line.startswith(b"Uid:"):
                    user = username(int(line.split()[2]))  # effective UID
                    break
    except (OSError, IndexError, ValueError):
        pass
    try:
        group = process_group(directory)
    except OSError:
        pass
    if engine in ("QEMU/KVM", "KVM"):
        try:
            guest_name = qemu_name(directory)
        except OSError:
            pass
    # PID may have been reused between the counter and identity reads.
    try:
        current = read_process(directory)
        if (current.started, current.name) == (p.started, p.name):
            return user, guest_name or p.name, group
    except (OSError, ValueError, IndexError):
        pass
    return None, p.name, None


class WorkloadSampler:
    def __init__(self, proc=Path("/proc"), clock_ticks=None):
        self.proc = proc
        self.clock_ticks = os.sysconf("SC_CLK_TCK") if clock_ticks is None else clock_ticks
        self.previous = None

    def read(self, stamp):
        try:
            current = snapshot(self.proc, stamp)
        except (OSError, ValueError, IndexError):
            self.previous = None
            return None
        previous, self.previous = self.previous, current
        if previous is None:
            return None
        elapsed = current.uptime - previous.uptime
        wall = current.time - previous.time
        if not (0 < elapsed < MAX_INTERVAL and 0 < wall < MAX_INTERVAL) or abs(elapsed - wall) > 1:
            return None
        delta = [b - a for a, b in zip(previous.cpu, current.cpu)]
        total = sum(delta[:8])  # guest and guest_nice are already included in user and nice
        if total <= 0 or min(delta) < 0:
            return None

        def percent(ticks):
            return round(100 * ticks / total, 4)

        processes, vms = [], []
        for p in current.processes.values():
            old = previous.processes.get(p.pid)
            if old is not None and old.started == p.started:
                ticks = p.ticks - old.ticks
            elif p.started > previous.uptime * self.clock_ticks:
                ticks = p.ticks  # born within the measured interval
            else:
                ticks = None
            if ticks is not None and not 0 <= ticks <= total:
                ticks = None
            engine = vm_engine(p)
            if engine or ticks:
                (vms if engine else processes).append((ticks, p, engine))

        def leaders(entries):
            entries.sort(key=lambda e: (-(e[0] if e[0] is not None else -1), e[1].pid))
            result = []
            for ticks, p, engine in entries[:LIMIT]:
                user, name, group = identity(self.proc / str(p.pid), p, engine)
                item = {"pid": p.pid, "name": name, "user": user,
                        "cpu_pct": percent(ticks) if ticks is not None else None}
                if group:
                    item["group"] = group
                parent = current.processes.get(p.parent)
                if parent and p.parent != 1 and parent.started <= p.started and parent.name != p.name:
                    item["parent"] = parent.name
                if engine:
                    item["engine"] = engine
                result.append(item)
            return result

        return {"start": previous.time, "busy_pct": percent(sum(delta[:3]) + sum(delta[5:7])),
                "guest_pct": percent(sum(delta[8:10])) if len(delta) == 10 else None,
                "processes": leaders(processes), "vms": leaders(vms), "vm_count": len(vms),
                "denied": max(previous.denied, current.denied)}
