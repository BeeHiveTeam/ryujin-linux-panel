"""Single-channel Ryujin II PWM. Stock service has no enabled channels."""
import os
from pathlib import Path
import threading
import time

from telemetry import devices, read_pwm_percent, sensors


ROOT = Path("/sys/class/hwmon")
CHANNELS = {"pump": "pwm1", "internal": "pwm2", "radiator": "pwm3"}
IDENTITY = "HID_ID=0003:00000B05:00001988"
LOCK = threading.Lock()


def parse_limits(options):
    """Only explicitly configured channels are available, with operator-selected minima."""
    limits = {}
    for option in options:
        key, _, minimum = option.partition("=")
        if key not in CHANNELS or key in limits or not minimum.isdecimal() or not 1 <= int(minimum) <= 100:
            raise ValueError("Invalid or duplicate PWM limit")
        limits[key] = int(minimum)
    return limits


def controller():
    matches = [p for p, name in devices(ROOT) if name == "rog_ryujin"]
    if len(matches) != 1:
        raise ValueError("ambiguous device")
    path = matches[0].resolve(strict=True)
    hid = (path / "device").resolve(strict=True)
    if hid not in path.parents or IDENTITY not in (hid / "uevent").read_text().splitlines():
        raise ValueError("unexpected device")
    return path


def ready(reading):
    return (0 < (reading.get("cpu") or 0) < 85 and 0 < (reading.get("liquid") or 0) < 45
            and all((reading.get(key) or 0) > 0 for key in ("pump", "internal"))
            and any((reading.get(f"fan{i}") or 0) > 0 for i in range(1, 5)))


def apply(request, limits, latest):
    channel = request.get("channel")
    if not limits:
        return 403, {"result": "locked"}
    if (set(request) != {"channel", "target", "expected", "sample", "confirm"}
            or type(channel) is not str or channel not in CHANNELS
            or request["confirm"] is not True
            or type(request["sample"]) not in (int, float)
            or any(type(request[k]) is not int or not 1 <= request[k] <= 100 for k in ("expected", "target"))):
        return 400, {"result": "invalid"}
    target, expected = request["target"], request["expected"]
    if channel not in limits or target < limits[channel]:
        return 403, {"result": "locked"}
    if not LOCK.acquire(blocking=False):
        return 409, {"result": "busy"}
    attempted = False
    try:
        row = latest()
        if (not row or request["sample"] != row["time"] or not 0 <= time.time() - row["time"] < 15
                or expected != row.get(channel + "_pwm_pct") or not ready(row)):
            return 409, {"result": "stale"}
        path = controller()
        current = sensors()
        duties = current.get("pwm_percent") or {}
        if (not ready(current) or duties.get(channel) != expected or controller() != path
                or not 0 <= time.time() - row["time"] < 15):
            return 409, {"result": "stale"}
        if target == expected:
            return 200, {"result": "unchanged"}
        attribute = path / CHANNELS[channel]
        payload = f"{round(target * 255 / 100)}\n".encode("ascii")
        # Pin the resolved hwmon path and never retry a partial write or failed verification.
        with os.fdopen(os.open(attribute, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC), "wb", buffering=0) as stream:
            attempted = True
            if stream.write(payload) != len(payload):
                raise OSError("short write")
        if read_pwm_percent(attribute) != target:
            raise OSError("duty not confirmed")
        return 200, {"result": "confirmed"}
    except (OSError, ValueError):
        return 503, {"result": "unconfirmed" if attempted else "unavailable"}
    finally:
        LOCK.release()
