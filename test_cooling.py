"""Use a private fake sysfs tree, including for all successful writes."""
import os
from contextlib import ExitStack
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import cooling


class CoolingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "hwmon1"
        self.path.mkdir()
        self.row = dict(time=time.time(), pump=2700, internal=1900, fan1=1200, fan4=0,
                        cpu=48, liquid=27, pump_pwm_pct=100, internal_pwm_pct=30, radiator_pwm_pct=63)
        self.live = dict(self.row, pwm_percent=dict(pump=100, internal=30, radiator=63))
        for key, value in (("pwm1", "255\n"), ("pwm2", "77\n"), ("pwm3", "161\n")):
            (self.path / key).write_text(value, newline="")
        self.request = dict(channel="internal", expected=30, target=50, sample=self.row["time"], confirm=True)
        self.limits = cooling.parse_limits(["internal=30", "radiator=60", "pump=95"])
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(cooling, "ROOT", self.root))
        self.read = stack.enter_context(patch.object(cooling, "sensors", return_value=self.live))
        self.find = stack.enter_context(patch.object(cooling, "controller", return_value=self.path))

    def run_request(self, **edits):
        return cooling.apply({**self.request, **edits}, self.limits, lambda: self.row)

    def test_locked_before_sensor_reads_or_access(self):
        self.assertEqual(cooling.parse_limits([]), {})
        self.assertEqual(cooling.apply(self.request, {}, None)[0], 403)
        self.find.assert_not_called()
        self.read.assert_not_called()

    def test_reject_invalid_limits_and_commands(self):
        for opts in (["pump=0"], ["internal=101"], ["a=1"], ["pump=10", "pump=20"]):
            with self.assertRaises(ValueError):
                cooling.parse_limits(opts)
        for edit in (dict(target=0), dict(target=101), dict(target=True), dict(target=30.5),
                     dict(channel=[]), dict(channel="pwm3"), dict(confirm=1), dict(extra=1)):
            self.assertEqual(self.run_request(**edit)[0], 400)
        self.assertEqual(self.run_request(target=29)[0], 403)
        self.find.assert_not_called()

    def test_reject_stale_mismatched_and_unsafe_samples(self):
        with patch.object(cooling.os, "open") as opened:
            for age in (16, -100):
                with patch.object(cooling.time, "time", return_value=self.row["time"] + age):
                    self.assertEqual(self.run_request()[0], 409)
            for edit in (dict(expected=40), dict(sample=0)):
                self.assertEqual(self.run_request(**edit)[0], 409)
            for edit in (dict(cpu=85), dict(liquid=None), dict(pump=0), dict(internal=0),
                         dict(fan1=0), dict(pwm_percent={})):
                self.read.return_value = {**self.live, **edit}
                self.assertEqual(self.run_request()[0], 409)
            opened.assert_not_called()

    def test_duplicate_and_changed_device(self):
        with cooling.LOCK:
            self.assertEqual(self.run_request()[0], 409)
        self.find.side_effect = [self.path, self.root / "replacement"]
        self.assertEqual(self.run_request()[0], 409)
        self.assertEqual((self.path / "pwm2").read_text(), "77\n")

    @unittest.skipUnless(os.name == "posix", "Linux sysfs flags")
    def test_only_selected_attribute_changes_and_readback_is_required(self):
        for key, old, target in (("internal", 30, 50), ("radiator", 63, 75), ("pump", 100, 98)):
            before = {p.name: p.read_bytes() for p in self.path.iterdir()}
            self.assertEqual(self.run_request(channel=key, expected=old, target=target),
                             (200, {"result": "confirmed"}))
            before[cooling.CHANNELS[key]] = f"{round(target * 255 / 100)}\n".encode()
            self.assertEqual({p.name: p.read_bytes() for p in self.path.iterdir()}, before)
        with patch.object(cooling, "read_pwm_percent", return_value=None), patch.object(
                cooling.os, "open", wraps=os.open) as opened:
            self.assertEqual(self.run_request()[1], {"result": "unconfirmed"})
            opened.assert_called_once()


class IdentityTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Linux symlinks")
    def test_hid_id_and_uniqueness(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cooling, "ROOT", Path(temp)):
            root = Path(temp)
            hid = root / "hid"
            node = hid / "hwmon" / "hwmon3"
            node.mkdir(parents=True)
            (node / "name").write_text("rog_ryujin")
            (node / "device").symlink_to(hid)
            (root / "hwmon3").symlink_to(node)
            (hid / "uevent").write_text("HID_ID=other")
            with self.assertRaises(ValueError):
                cooling.controller()
            (hid / "uevent").write_text(cooling.IDENTITY)
            self.assertEqual(cooling.controller(), node.resolve())
            (root / "hwmon4").symlink_to(node)
            with self.assertRaises(ValueError):
                cooling.controller()
