"""Rolling 24-hour archive of read-only hwmon samples."""
import csv
import io
import math
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


DAY = 24 * 3600
BUCKET = 5 * 60
METRICS = ("liquid", "cpu", "pump", "internal", "fan1", "fan2", "fan3", "fan4")
COLUMNS = ("time", *METRICS)
SELECT_COLUMNS = ", ".join(COLUMNS)
RANGES = ", ".join(f"MIN({name}), MAX({name})" for name in METRICS)


def default_path():
    state = Path(os.environ.get("XDG_STATE_HOME") or "")
    if not state.is_absolute():
        state = Path.home() / ".local" / "state"
    return state / "ryujin-panel" / "telemetry.sqlite3"


def finite_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def cpu_peaks(rows):
    hourly = {}
    candidates = []
    last_time = level = start = None
    rising = False
    for stamp, value in rows:
        if value is not None:
            hour = int(stamp // 3600)
            if hour not in hourly or value > hourly[hour]["cpu"]:
                hourly[hour] = {"time": stamp, "cpu": value}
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
    return list(reversed(hourly.values())), spikes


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
                columns = ", ".join(f"{key} REAL" for key in METRICS)
                db.execute(f"CREATE TABLE IF NOT EXISTS samples "
                           f"(time REAL PRIMARY KEY, {columns}) WITHOUT ROWID")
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
                    yield (stamp, *(v if finite_number(v) else None
                                    for v in (sample.get(key) for key in METRICS)))

        with self.lock:
            db = self._connection()
            with db:
                db.executemany(f"INSERT INTO samples ({SELECT_COLUMNS}) "
                               "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(time) DO NOTHING", records())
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
                f"COUNT(*), MIN(time), MAX(time), {RANGES} FROM samples "
                "WHERE time BETWEEN ? AND ? GROUP BY bucket ORDER BY bucket", window).fetchall()
            cpu_rows = db.execute("SELECT time, cpu FROM samples WHERE time BETWEEN ? AND ? "
                                  "ORDER BY time", window).fetchall()
        peaks, spikes = cpu_peaks(cpu_rows)
        return {
            "start": window[0], "end": now, "bucket_seconds": BUCKET,
            "buckets": [{"time": row[0], "count": row[1], "first": row[2], "last": row[3],
                         "min": dict(zip(METRICS, row[4::2])), "max": dict(zip(METRICS, row[5::2]))}
                        for row in groups],
            "peaks": peaks, "spikes": spikes,
        }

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
