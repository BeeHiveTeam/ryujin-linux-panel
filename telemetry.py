"""Read-only Linux hwmon telemetry. No writes to sysfs."""
import time
from pathlib import Path

def read_number(path, divisor=1):
    try:
        return int(path.read_text()) / divisor
    except (OSError, ValueError):
        return None


def read_pwm_percent(path):
    raw = read_number(path)
    if raw is None or not 0 <= raw <= 255:
        return None
    return round(raw * 100 / 255)


def sensors(hwmon_root=Path("/sys/class/hwmon")):
    result = {"time": time.time()}
    for device in hwmon_root.glob("hwmon*"):
        try:
            name = (device / "name").read_text().strip()
        except OSError:
            continue
        if name == "rog_ryujin":
            result["liquid"] = read_number(device / "temp1_input", 1000)
            for index, label in enumerate(("pump", "internal", "fan1", "fan2", "fan3", "fan4"), 1):
                result[label] = read_number(device / f"fan{index}_input")
            result["pwm_percent"] = {
                "pump": read_pwm_percent(device / "pwm1"),
                "internal": read_pwm_percent(device / "pwm2"),
                "radiator": read_pwm_percent(device / "pwm3"),
            }
        if name == "k10temp":
            result["cpu"] = read_number(device / "temp1_input", 1000)
    return result
