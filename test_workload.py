import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workload import LIMIT, WorkloadSampler


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.root = Path(state.name)
        self.sampler = WorkloadSampler(self.root, clock_ticks=100)

    def host(self, second, counters):
        (self.root / "stat").write_text("cpu " + " ".join(map(str, counters)) + "\n")
        (self.root / "uptime").write_text(f"{second:.2f} 0\n")

    def process(self, pid, name, ticks, started=200, guest=0, args=b"", parent=1, group="0::/"):
        directory = self.root / str(pid)
        directory.mkdir(exist_ok=True)
        fields = ["0"] * 49
        fields[0], fields[1], fields[11], fields[12] = "R", str(parent), str(ticks), "0"
        fields[19], fields[40] = str(started), str(guest)
        (directory / "stat").write_text(f"{pid} ({name}) " + " ".join(fields))
        (directory / "status").write_bytes(b"Uid:\t0\t1234\t1234\t1234\n")
        (directory / "cmdline").write_bytes(args)
        (directory / "cgroup").write_text(group)

    def test_host_shares_separate_vms_from_processes_and_do_not_count_guest_twice(self):
        name = b"qemu-system-x86_64\0-name\0guest=router,,east,debug-threads=on\0-other\0private-value\0"
        self.host(100, [1100, 0, 1100, 6800, 0, 0, 0, 0, 200, 0])
        self.process(10, "a) worker", 30)
        self.process(11, "qemu-system-x86", 90, guest=80, args=name)
        self.assertIsNone(self.sampler.read(500))
        self.host(105, [1200, 0, 1200, 7400, 0, 0, 0, 0, 260, 0])
        self.process(10, "a) worker", 70)
        self.process(11, "qemu-system-x86", 186, guest=140, args=name)
        with patch("workload.username", return_value="lab") as user:
            result = self.sampler.read(505)
        self.assertEqual(user.call_args.args, (1234,))
        self.assertEqual((result["start"], result["busy_pct"], result["guest_pct"]), (500, 25, 7.5))
        self.assertEqual(result["processes"], [{"pid": 10, "name": "a) worker", "user": "lab", "cpu_pct": 5}])
        self.assertEqual(result["vms"], [{"pid": 11, "name": "router,east", "user": "lab",
                                          "cpu_pct": 12, "engine": "QEMU/KVM"}])
        self.assertNotIn("private-value", json.dumps(result))

    def test_birth_pid_reuse_exit_and_missing_baseline(self):
        self.host(100, [100] * 8)
        self.process(10, "first", 900)
        self.process(11, "gone", 120)
        self.sampler.read(500)
        (self.root / "11" / "stat").unlink()
        self.host(105, [200] * 8)
        self.process(10, "new", 16, started=10010)
        self.process(12, "previously-hidden", 500, started=500)
        self.process(13, "guest-runner", 20, started=10025, guest=8)
        data = self.sampler.read(505)
        self.assertEqual([(p["pid"], p["cpu_pct"]) for p in data["processes"]], [(10, 2)])
        self.assertEqual((data["vms"][0]["engine"], data["vms"][0]["cpu_pct"]), ("KVM", 2.5))
        self.assertIsNone(data["guest_pct"])

    def test_generic_workers_identify_parent_and_container_without_full_paths(self):
        container = "0123456789abcdef" * 4
        self.host(100, [100] * 8)
        self.process(10, "mina", 30, started=100)
        self.process(11, "exe", 15, parent=10)
        self.sampler.read(500)
        self.host(105, [200] * 8)
        self.process(11, "exe", 95, parent=10, group="0::/system.slice/docker-" + container + ".scope")
        self.process(12, "python3", 5, started=10010, group="0::/user.slice/user@1000.service/app.slice/ryujin-panel.service")
        workers = self.sampler.read(505)["processes"]
        self.assertEqual((workers[0]["name"], workers[0]["parent"], workers[0]["group"]),
                         ("exe", "mina", "Docker 0123456789ab"))
        self.assertEqual(workers[1]["group"], "ryujin-panel.service")
        self.assertNotIn(container, json.dumps(workers))

    def test_top_lists_are_bounded_and_include_idle_vms(self):
        self.host(100, [1000] * 10)
        for i in range(12):
            self.process(10+i, "worker", 1)
            self.process(30+i, "qemu-kvm", 5)
        self.sampler.read(500)
        self.host(105, [1100] * 8 + [1000, 1000])
        for i in range(12):
            self.process(10+i, "worker", 2+i)
        data = self.sampler.read(505)
        self.assertEqual(data["vm_count"], 12)
        self.assertEqual(len(data["vms"]), LIMIT)
        self.assertTrue(all(v["cpu_pct"] == 0 for v in data["vms"]))
        self.assertEqual([p["pid"] for p in data["processes"]], list(range(21, 21-LIMIT, -1)))

    def test_long_gap_missing_proc_clock_jump_and_counter_reset(self):
        for wall, up, count, valid in [(100, 10, 100, False), (130, 40, 200, False),
                                        (135, 45, 50, False), (140, 50, 60, True),
                                        (151, 55, 80, False), (156, 60, 90, True)]:
            self.host(up, [count] * 8)
            self.assertEqual(self.sampler.read(wall) is not None, valid)
        (self.root / "stat").unlink()
        self.assertIsNone(self.sampler.read(161))
        self.host(70, [110] * 8)
        self.assertIsNone(self.sampler.read(166))

    def test_access_denied_is_not_reported_as_idle(self):
        self.host(100, [100] * 8)
        self.process(99, "protected", 40)
        self.sampler.read(500)
        self.host(105, [200] * 8)
        with patch("workload.read_process", side_effect=PermissionError()):
            data = self.sampler.read(505)
        self.assertEqual(data["denied"], 1)
        self.assertEqual(data["processes"], [])
