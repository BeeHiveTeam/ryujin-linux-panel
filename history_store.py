"""Rolling 24-hour archive of read-only hwmon samples."""
import csv
import io
import json
import math
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


DAY = 24 * 3600
BUCKET = 5 * 60
PEAK_RADIUS = 5 * 60
SENSOR_METRICS = ("liquid", "cpu", "pump", "internal", "fan1", "fan2", "fan3", "fan4")
PWM_FIELDS = {"pump": "pump_pwm_pct", "internal": "internal_pwm_pct", "radiator": "radiator_pwm_pct"}
METRICS = (*SENSOR_METRICS, *PWM_FIELDS.values())
COLUMNS = ("time", *METRICS)
SELECT_COLUMNS = ", ".join(COLUMNS)
PLACEHOLDERS = ", ".join("?" for _ in COLUMNS)
RANGES = ", ".join(f"MIN({name}), MAX({name})" for name in METRICS)
PWM_TIMES = ", ".join(f"MIN(CASE WHEN {k} IS NOT NULL THEN time END), "
                      f"MAX(CASE WHEN {k} IS NOT NULL THEN time END)" for k in PWM_FIELDS.values())
HAS_PWM = " OR ".join(f"{key} IS NOT NULL" for key in PWM_FIELDS.values())


def default_path():
    state = Path(os.environ.get("XDG_STATE_HOME") or "")
    if not state.is_absolute():
        state = Path.home() / ".local" / "state"
    return state / "ryujin-panel" / "telemetry.sqlite3"


def finite_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def pwm_value(value):
    if finite_number(value) and 0 <= value <= 100 and int(value) == value:
        return int(value)
    return None


def cpu_peaks(rows):
    hourly = {}
    hourly_with_pwm = {}
    hourly_with_workload = {}
    candidates = []
    last_time = level = start = None
    rising = False
    for stamp, value, has_pwm, has_workload in rows:
        if value is not None:
            hour = int(stamp // 3600)
            groups = [hourly]
            if has_pwm:
                groups.append(hourly_with_pwm)
            if has_workload:
                groups.append(hourly_with_workload)
            for group in groups:
                if hour not in group or value > group[hour]["cpu"]:
                    group[hour] = {"time": stamp, "cpu": value}
        if value is None or level is None or stamp - last_time >= 15:
            rising = False
            start, level = stamp, value
        elif value != level:
            # A flat summit is one peak, confirmed by its subsequent descent.
            if rising and value < level:
                candidates.append({"time": start, "cpu": level})
            rising = value > level
            start, level = stamp, value
        last_time = stamp
    spikes = []
    for peak in sorted(candidates, key=lambda p: (-p["cpu"], p["time"])):
        if all(abs(peak["time"] - other["time"]) >= BUCKET for other in spikes):
            spikes.append(peak)
            if len(spikes) == 10:
                break
    return (list(reversed(hourly.values())), spikes, list(reversed(hourly_with_pwm.values())),
            list(reversed(hourly_with_workload.values())))


class HistoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.db = None

    def _connection(self):
        # All uses of this connection, including opening and closing, hold the lock.
        if self.db is None:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
            db = sqlite3.connect(self.path, timeout=2, check_same_thread=False)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("PRAGMA foreign_keys=ON")
                with db:
                    # Check and extend the schema under the same writer lock on every startup.
                    db.execute("BEGIN IMMEDIATE")
                    columns = ", ".join(f"{key} REAL" for key in SENSOR_METRICS)
                    db.execute(f"CREATE TABLE IF NOT EXISTS samples "
                               f"(time REAL PRIMARY KEY, {columns}) WITHOUT ROWID")
                    existing = {row[1] for row in db.execute("PRAGMA table_info(samples)")}
                    for column in PWM_FIELDS.values():
                        if column not in existing:
                            db.execute(f"ALTER TABLE samples ADD COLUMN {column} INTEGER "
                                       f"CHECK ({column} BETWEEN 0 AND 100)")
                    db.execute("CREATE TABLE IF NOT EXISTS sample_workloads ("
                               "time REAL PRIMARY KEY REFERENCES samples(time) ON DELETE CASCADE, "
                               "payload TEXT NOT NULL) WITHOUT ROWID")
            except BaseException:
                db.close()
                raise
            self.db = db
        return self.db

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    def save(self, samples, now):
        since = now - DAY

        def records():
            for sample in samples:
                stamp = sample.get("time")
                if finite_number(stamp) and since <= stamp <= now:
                    values = (sample.get(key) for key in SENSOR_METRICS)
                    row = (stamp, *(v if finite_number(v) else None for v in values),
                           *(pwm_value(sample.get(key)) for key in PWM_FIELDS.values()))
                    yield row, sample.get("workload_json")

        with self.lock:
            db = self._connection()
            with db:
                for row, payload in records():
                    inserted = db.execute(f"INSERT INTO samples ({SELECT_COLUMNS}) "
                                          f"VALUES ({PLACEHOLDERS}) ON CONFLICT(time) DO NOTHING", row)
                    if inserted.rowcount and payload is not None:
                        db.execute("INSERT INTO sample_workloads(time, payload) VALUES (?, ?)",
                                   (row[0], payload))
                db.execute("DELETE FROM samples WHERE time < ?", (since,))

    def recent(self, now):
        with self.lock:
            rows = self._connection().execute(
                f"SELECT {SELECT_COLUMNS} FROM samples WHERE time BETWEEN ? AND ? "
                "ORDER BY time DESC LIMIT 360", (now - 1800, now)).fetchall()
        return [dict(zip(COLUMNS, row)) for row in reversed(rows)]

    def day(self, now):
        window = (now - DAY, now)
        with self.lock:
            db = self._connection()
            groups = db.execute(
                f"SELECT CAST(time / {BUCKET} AS INTEGER) * {BUCKET} AS bucket, "
                f"COUNT(*), MIN(time), MAX(time), {RANGES}, {PWM_TIMES} FROM samples "
                "WHERE time BETWEEN ? AND ? GROUP BY bucket ORDER BY bucket", window).fetchall()
            cpu_rows = db.execute(f"SELECT time, cpu, ({HAS_PWM}), w.time IS NOT NULL FROM samples "
                                  "LEFT JOIN sample_workloads w USING (time) WHERE time BETWEEN ? AND ? "
                                  "ORDER BY time", window).fetchall()
        peaks, spikes, pwm_peaks, workload_peaks = cpu_peaks(cpu_rows)
        buckets = []
        for row in groups:
            split = 4 + 2 * len(METRICS)
            ranges, spans = row[4:split], row[split:]
            buckets.append({
                "time": row[0], "count": row[1], "first": row[2], "last": row[3],
                "min": dict(zip(METRICS, ranges[::2])), "max": dict(zip(METRICS, ranges[1::2])),
                "pwm_span": {k: (first, last) for k, first, last in
                             zip(PWM_FIELDS.values(), spans[::2], spans[1::2]) if first is not None},
            })
        return {
            "start": window[0], "end": now, "bucket_seconds": BUCKET,
            "buckets": buckets, "peaks": peaks, "spikes": spikes, "pwm_peaks": pwm_peaks,
            "workload_peaks": workload_peaks,
        }

    def peak_window(self, stamp, now):
        if not finite_number(stamp) or not now - DAY <= stamp <= now:
            return None
        start, end = max(now - DAY, stamp - PEAK_RADIUS), min(now, stamp + PEAK_RADIUS)
        with self.lock:
            rows = self._connection().execute(
                f"SELECT {SELECT_COLUMNS}, payload FROM samples LEFT JOIN sample_workloads USING (time) "
                "WHERE time BETWEEN ? AND ? ORDER BY time",
                (start, end)).fetchall()
        samples = []
        for row in rows:
            sample = dict(zip(COLUMNS, row))
            try:
                sample["workload"] = json.loads(row[-1]) if row[-1] is not None else None
                if sample["workload"] is not None:
                    json.dumps(sample["workload"], allow_nan=False)
            except (ValueError, RecursionError, TypeError):
                sample["workload"] = None
            samples.append(sample)
        if not any(row["time"] == stamp and row["cpu"] is not None for row in samples):
            return None
        return {"time": stamp, "start": start, "end": end, "samples": samples,
                "complete_after_peak": end == stamp + PEAK_RADIUS}

    def day_csv(self, now):
        with self.lock:
            rows = self._connection().execute(
                f"SELECT {SELECT_COLUMNS} FROM samples WHERE time BETWEEN ? AND ? ORDER BY time",
                (now - DAY, now)).fetchall()
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("time_utc", *METRICS))
        for stamp, *values in rows:
            writer.writerow((datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds"), *values))
        return buffer.getvalue().encode("utf-8")
