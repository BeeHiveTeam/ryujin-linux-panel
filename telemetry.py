"""Read-only Linux hwmon telemetry. No writes to sysfs."""
import time
from pathlib import Path

def read_number(path, divisor=1):
    try:
        return int(path.read_text()) / divisor
    except (OSError, ValueError):
        return None


def sensors():
    result = {"time": time.time()}
    for device in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            name = (device / "name").read_text().strip()
        except OSError:
            continue
        if name == "rog_ryujin":
            result["liquid"] = read_number(device / "temp1_input", 1000)
            for index, label in enumerate(("pump", "internal", "fan1", "fan2", "fan3", "fan4"), 1):
                result[label] = read_number(device / f"fan{index}_input")
        if name == "k10temp":
            result["cpu"] = read_number(device / "temp1_input", 1000)
    return result
