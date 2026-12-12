import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from history_store import BUCKET, DAY, METRICS, PEAK_RADIUS, PWM_FIELDS, SENSOR_METRICS, HistoryStore


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "telemetry.sqlite3"
        self.store = HistoryStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.now = 20000 * DAY + 3600 + 20

    def test_exact_readings_survive_reopen_and_reimport(self):
        sample = dict(zip(METRICS, [28.125, 70.875, 2700, 1900, 1200, 0, None, 1170, 100, 30, 63]))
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

    def test_existing_database_migrates_in_place_and_old_pwm_stays_unknown(self):
        self.path.parent.mkdir()
        stamp = self.now - 15
        columns = ", ".join(f"{key} REAL" for key in SENSOR_METRICS)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f"CREATE TABLE samples (time REAL PRIMARY KEY, {columns}) WITHOUT ROWID")
            db.execute("INSERT INTO samples(time,cpu,pump) VALUES (?,?,?)", (stamp, 80, 2760))
        pwm = {"pump_pwm_pct": 100, "internal_pwm_pct": 0, "radiator_pwm_pct": 63}
        self.store.save([{"time": stamp + 5, "cpu": 45, **pwm}], self.now)
        for _ in range(2):
            self.store.close()
            old, new = self.store.recent(self.now)
            self.assertEqual((old["time"], old["cpu"], old["pump"]), (stamp, 80, 2760))
            self.assertTrue(all(old[k] is None for k in PWM_FIELDS.values()))
            self.assertEqual({k: new[k] for k in pwm}, pwm)
        day = self.store.day(self.now)
        self.assertEqual(day["peaks"], [{"time": stamp, "cpu": 80}])
        self.assertEqual(day["pwm_peaks"], [{"time": stamp + 5, "cpu": 45}])
        bucket = day["buckets"][0]
        self.assertEqual(bucket["first"], stamp)
        for key in pwm:
            self.assertEqual(bucket["pwm_span"][key], (stamp + 5, stamp + 5))
            self.assertEqual((bucket["min"][key], bucket["max"][key]), (pwm[key], pwm[key]))
        exported = list(csv.DictReader(io.StringIO(self.store.day_csv(self.now).decode())))
        self.assertEqual([r["internal_pwm_pct"] for r in exported], ["", "0"])

    def test_peak_window_keeps_synchronous_readings_and_bounded_raw_samples(self):
        peak = self.now - 500
        self.store.save([
            {"time": peak - PEAK_RADIUS - 1}, {"time": peak - PEAK_RADIUS},
            {"time": peak - 5, "cpu": 42, "pump": 900, "pump_pwm_pct": 20},
            {"time": peak, "cpu": 81.5, "pump": 1300, "pump_pwm_pct": 40, "radiator_pwm_pct": 0},
            {"time": peak + 5, "cpu": 45, "pump": 2200, "pump_pwm_pct": 100},
            {"time": peak + PEAK_RADIUS}, {"time": peak + PEAK_RADIUS + 1},
        ], self.now)
        day = self.store.day(self.now)
        self.assertEqual(day["spikes"][0]["time"], peak)
        window = self.store.peak_window(day["spikes"][0]["time"], self.now)
        self.assertEqual([r["time"] for r in window["samples"]],
                         [peak - PEAK_RADIUS, peak - 5, peak, peak + 5, peak + PEAK_RADIUS])
        at_peak = window["samples"][2]
        self.assertEqual((at_peak["cpu"], at_peak["pump"], at_peak["pump_pwm_pct"],
                          at_peak["internal_pwm_pct"], at_peak["radiator_pwm_pct"]), (81.5, 1300, 40, None, 0))
        self.assertIsNone(self.store.peak_window(peak + 0.1, self.now))
        self.assertIsNone(self.store.peak_window(peak - PEAK_RADIUS, self.now))

    def test_partial_readings_and_rolling_day_edges(self):
        left, right = self.now - DAY, self.now
        self.store.save([{"time": left, "cpu": 42, "pump_pwm_pct": -1},
                         {"time": right, "cpu": 66, "pump_pwm_pct": 10.5, "internal_pwm_pct": 101,
                          "radiator_pwm_pct": 0}], right)
        self.assertEqual(self.store.peak_window(left, right)["start"], left)
        self.assertEqual(self.store.peak_window(right, right)["end"], right)
        self.assertIsNone(self.store.peak_window(left, right + 1))
        self.assertIsNone(self.store.peak_window(right, right - 1))
        bucket = self.store.day(right)["buckets"][-1]
        self.assertEqual(bucket["pwm_span"], {"radiator_pwm_pct": (right, right)})
        self.assertIsNone(bucket["min"]["pump_pwm_pct"])
        self.assertIsNone(bucket["max"]["internal_pwm_pct"])

    def test_workload_matches_exact_sample_and_survives_reopen_and_retry(self):
        earliest = self.now - 10
        data = {"start": earliest, "busy_pct": 24, "guest_pct": 5, "processes": [], "vms": []}
        old = {"time": earliest, "cpu": 85}
        new = {"time": earliest + 5, "cpu": 62, "workload_json": json.dumps(data)}
        self.store.save([old, new], self.now)
        self.store.close()
        self.store.save([{**old, "workload_json": "{}"}, {**new, "workload_json": "{}"}], self.now)
        rows = self.store.peak_window(earliest, self.now)["samples"]
        self.assertIsNone(rows[0]["workload"])
        self.assertEqual(rows[1]["workload"], data)
        self.assertEqual(self.store.day(self.now)["workload_peaks"], [{"time": earliest + 5, "cpu": 62}])
        self.assertNotIn("workload", self.store.recent(self.now)[1])
        self.assertNotIn("workload", self.store.day_csv(self.now).decode())
        self.store.save([], self.now + DAY)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sample_workloads").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_workload_insert_failure_rolls_back_temperatures_and_retries(self):
        with self.assertRaises(sqlite3.Error):
            self.store.save([{"time": self.now, "cpu": 60, "workload_json": object()}], self.now)
        self.assertEqual(self.store.recent(self.now), [])
        self.store.save([{"time": self.now, "cpu": 60, "workload_json": '{"start":42}'}], self.now)
        self.assertEqual(self.store.peak_window(self.now, self.now)["samples"][0]["workload"], {"start": 42})

    def test_nonfinite_workload_does_not_break_peak_json(self):
        self.store.save([{"time": self.now, "cpu": 53, "workload_json": '{"start":1e999}'}], self.now)
        self.assertIsNone(self.store.peak_window(self.now, self.now)["samples"][0]["workload"])


if __name__ == "__main__":
    unittest.main()
