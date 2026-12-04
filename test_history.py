import csv
import io
import tempfile
import unittest
from pathlib import Path

from history_store import BUCKET, DAY, METRICS, HistoryStore


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "telemetry.sqlite3"
        self.store = HistoryStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.now = 20000 * DAY + 3600 + 20

    def test_exact_readings_survive_reopen_and_reimport(self):
        sample = dict(zip(METRICS, [28.125, 70.875, 2700, 1900, 1200, 0, None, 1170]))
        sample["time"] = self.now - 4.875
        self.store.save([sample], self.now)
        self.store.close()
        self.store = HistoryStore(self.path)
        self.store.save([sample], self.now)
        self.assertEqual(self.store.recent(self.now), [sample])
        export = list(csv.DictReader(io.StringIO(self.store.day_csv(self.now).decode())))
        self.assertEqual(len(export), 1)
        self.assertEqual((export[0]["fan2"], export[0]["fan3"]), ("0.0", ""))
        self.assertEqual(float(export[0]["cpu"]), 70.875)

    def test_rolling_window_excludes_future_and_prunes_expired_samples(self):
        start = self.now - DAY
        self.store.save([{"time": start - 1}, {"time": start, "cpu": 45}], start)
        self.store.save([{"time": self.now, "cpu": 52}, {"time": self.now + 1, "cpu": 99}],
                        self.now)
        day = self.store.day(self.now)
        self.assertEqual([b["count"] for b in day["buckets"]], [1, 1])
        self.assertEqual(day["start"], start)
        self.assertEqual([v["cpu"] for v in day["peaks"]], [52, 45])
        self.assertEqual(self.store.day(start - 1)["buckets"], [])
        self.assertEqual(len(self.store.day(self.now + 2)["buckets"]), 1)
        self.assertEqual(self.store.recent(self.now)[0]["time"], self.now)

    def test_hourly_peak_has_original_time_and_five_minute_extrema_keep_spike(self):
        hour = self.now - 20
        rows = [(hour - 3602, 39, 1200), (hour - 150, 43, 1100),
                (hour - 145.25, 82.75, 0), (hour - 140, 82.75, None),
                (hour, None, 1150), (hour + 10, 52.125, 1200)]
        self.store.save([{"time": t, "cpu": cpu, "fan1": fan} for t, cpu, fan in rows], self.now)
        report = self.store.day(self.now)
        self.assertEqual(report["peaks"], [{"time": hour + 10, "cpu": 52.125},
                                           {"time": hour - 145.25, "cpu": 82.75},
                                           {"time": hour - 3602, "cpu": 39.0}])
        self.assertEqual(len(report["buckets"]), 3)
        bucket = report["buckets"][1]
        self.assertEqual((bucket["time"], bucket["count"], bucket["first"], bucket["last"]),
                         (hour - BUCKET, 3, hour - 150, hour - 140))
        self.assertEqual((bucket["min"]["cpu"], bucket["max"]["cpu"]), (43, 82.75))
        self.assertEqual((bucket["min"]["fan1"], bucket["max"]["fan1"]), (0, 1100))
        self.assertIsNone(bucket["min"]["liquid"])

    def test_missing_sensors_and_empty_archive(self):
        self.assertEqual(self.store.day(self.now)["peaks"], [])
        self.assertEqual(len(self.store.day_csv(self.now).splitlines()), 1)
        self.store.save([{"time": None}, {"time": self.now, "cpu": float("nan"),
                                          "fan1": 0, "fan2": float("inf")}], self.now)
        report = self.store.day(self.now)
        self.assertFalse(report["peaks"])
        self.assertEqual(report["buckets"][0]["max"]["fan1"], 0)
        self.assertIsNone(report["buckets"][0]["max"]["fan2"])

    def test_several_spikes_in_one_hour_and_plateau_time(self):
        start = self.now - 1600
        pattern = [(0, 40), (5, 76), (10, 76), (15, 42), (20, 72), (25, 45),
                   (400, 40), (405, 81), (410, 40),
                   (900, 45), (905, 88), (910, None), (915, 40),
                   (1200, 40), (1205, 90), (1250, 45)]
        self.store.save([{"time": start + t, "cpu": cpu} for t, cpu in pattern], self.now)
        report = self.store.day(self.now)
        self.assertEqual(report["spikes"], [{"time": start + 405, "cpu": 81},
                                            {"time": start + 5, "cpu": 76}])
        self.assertEqual(report["peaks"], [{"time": start + 1205, "cpu": 90}])

    def test_spike_list_is_limited_and_constant_load_has_no_false_spike(self):
        start = self.now - 7000
        rows = [{"time": start + i * 360 + dt, "cpu": value}
                for i in range(13) for dt, value in [(0, 42), (5, 60 + i), (10, 43)]]
        self.store.save(rows, self.now)
        self.assertEqual([p["cpu"] for p in self.store.day(self.now)["spikes"]],
                         list(range(72, 62, -1)))
        self.store.save([{"time": self.now + DAY + i, "cpu": 70} for i in (0, 5, 10)],
                        self.now + DAY + 10)
        self.assertEqual(self.store.day(self.now + DAY + 10)["spikes"], [])

    def test_short_window_restores_at_most_the_last_360_in_order(self):
        self.store.save([{"time": self.now - i, "cpu": i} for i in range(365)], self.now)
        self.assertEqual([row["time"] for row in self.store.recent(self.now)],
                         list(range(self.now - 359, self.now + 1)))


if __name__ == "__main__":
    unittest.main()
