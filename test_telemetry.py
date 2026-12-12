import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telemetry import sensors


class PwmTelemetryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cooler = self.root / "hwmon7"
        self.cooler.mkdir()
        (self.cooler / "name").write_text("rog_ryujin\n")

    def test_driver_mapping_shared_radiator_and_read_only_access(self):
        other = self.root / "hwmon1"
        other.mkdir()
        (other / "name").write_text("board\n")
        (other / "pwm1").write_text("1")
        for i, raw in enumerate((255, 77, 160), 1):
            (self.cooler / f"pwm{i}").write_text(str(raw))
        for i, rpm in enumerate((2760, 1920, 1140, 1200, 1170, 0), 1):
            (self.cooler / f"fan{i}_input").write_text(str(rpm))
        accesses = []
        original_open = Path.open

        def read_only(path, mode="r", *args, **kwargs):
            self.assertEqual(mode, "r")
            accesses.append(path)
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", read_only):
            sample = sensors(self.root)
        self.assertEqual(sample["pwm_percent"], {"pump": 100, "internal": 30, "radiator": 63})
        self.assertEqual([sample[k] for k in ("pump", "internal", "fan1", "fan2", "fan3", "fan4")],
                         [2760, 1920, 1140, 1200, 1170, 0])
        self.assertEqual([p for p in accesses if p.name.startswith("pwm")],
                         [self.cooler / f"pwm{i}" for i in (1, 2, 3)])

    def test_zero_missing_invalid_and_denied_channels(self):
        (self.cooler / "pwm1").write_text("0")
        for invalid in ("-1", "256", "NaN", ""):
            with self.subTest(invalid=invalid):
                (self.cooler / "pwm3").write_text(invalid)
                self.assertEqual(sensors(self.root)["pwm_percent"],
                                 {"pump": 0, "internal": None, "radiator": None})
        (self.cooler / "pwm3").write_text("128")
        original_read = Path.read_text

        def deny_one(path, *args, **kwargs):
            if path.name == "pwm1":
                raise PermissionError
            return original_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", deny_one):
            self.assertEqual(sensors(self.root)["pwm_percent"],
                             {"pump": None, "internal": None, "radiator": 50})

    def test_unrelated_controller_has_no_ryujin_duty(self):
        (self.cooler / "name").write_text("k10temp")
        (self.cooler / "temp1_input").write_text("42000")
        (self.cooler / "pwm1").write_text("255")
        sample = sensors(self.root)
        self.assertEqual(sample["cpu"], 42)
        self.assertNotIn("pwm_percent", sample)

    def test_bad_rpm_and_multiple_controllers(self):
        for invalid in ("-1", "9" * 400):
            (self.cooler / "fan1_input").write_text(invalid)
            self.assertIsNone(sensors(self.root)["pump"])
        other = self.root / "hwmon2"
        other.mkdir()
        (other / "name").write_text("rog_ryujin")
        self.assertNotIn("pwm_percent", sensors(self.root))


if __name__ == "__main__":
    unittest.main()
