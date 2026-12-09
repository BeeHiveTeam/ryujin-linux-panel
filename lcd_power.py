"""Ryujin II LCD power profiles captured on AURJ1-S750-0104. Only OFF has a setter."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import socket
import stat
import sys
import time

from telemetry import sensors


SOCKET_PATH = "/run/ryujin-panel-lcd.sock"
HID_ID = "HID_ID=0003:00000B05:00001988"
FIRMWARE = "AURJ1-S750-0104"
FW_QUERY = bytes.fromhex("ec82")
SETTINGS_QUERY = bytes.fromhex("ecdc")

# GET snapshots and the single, byte-for-byte SET tested on this firmware.
# In particular, keep the captured standby settings at offsets 12 and 13.
DEFAULT = bytes.fromhex("ec5c000064000064140000001e140000").ljust(65, b"\0")
OFF = bytes.fromhex("ec5c000064000164000000001e140000").ljust(65, b"\0")
AFTER_OFF = bytes.fromhex("ec5c000064000064000000001e140000").ljust(65, b"\0")
SET_OFF = bytes.fromhex("ec5c010064000164000000001e140000").ljust(65, b"\0")
PROFILES = {DEFAULT: "default", OFF: "off", AFTER_OFF: "observed_off"}
REQUESTS = {"read": b"read\n", "off": b"off\n"}


def matches(interface):
    device = interface.resolve(strict=True)
    if HID_ID not in (device / "uevent").read_text().splitlines():
        return False
    for parent in device.parents:
        number = parent / "bInterfaceNumber"
        if number.is_file():
            return number.read_text().strip() == "01"
    return False


@contextmanager
def lcd_handle():
    import fcntl
    nodes = [p for p in Path("/sys/class/hidraw").glob("hidraw*") if matches(p / "device")]
    if len(nodes) != 1:
        raise ValueError("Ожидается один Ryujin II 0b05:1988 с интерфейсом 01.")
    fd = os.open(Path("/dev") / nodes[0].name, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        actual = Path("/sys/dev/char") / f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" / "device"
        if not stat.S_ISCHR(info.st_mode) or not matches(actual):
            raise ValueError("После открытия изменился USB-интерфейс.")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def wait_reply(fd, prefix, timeout):
    deadline = time.monotonic() + timeout
    while (left := deadline - time.monotonic()) > 0:
        if not select.select([fd], [], [], left)[0]:
            break
        try:
            data = os.read(fd, 65)
        except BlockingIOError:
            continue
        if not data:
            raise OSError("USB-устройство отключено.")
        if data.startswith(prefix):
            return data
    raise TimeoutError("Контроллер LCD не ответил вовремя.")


def query(fd, request):
    prefix = {FW_QUERY: b"\xec\x02", SETTINGS_QUERY: b"\xec\x5c"}[request]
    if os.write(fd, request.ljust(65, b"\0")) != 65:
        raise OSError("Неполная передача запроса LCD.")
    return wait_reply(fd, prefix, 2)


def snapshot(fd):
    # Also separates an outstanding SET acknowledgement from fresh GET replies.
    fw = query(fd, FW_QUERY)
    if fw[2:3] != b"\0" or fw[3:].split(b"\0", 1)[0] != FIRMWARE.encode("ascii"):
        raise ValueError("Эта прошивка Ryujin не поддерживается.")
    first = query(fd, SETTINGS_QUERY)
    second = query(fd, SETTINGS_QUERY)
    if len(first) != 65 or first != second:
        raise ValueError("Два чтения настроек LCD не дали стабильного полного ответа.")
    profile = PROFILES.get(first, "unknown")
    return {"profile": profile, "can_off": profile != "unknown", "firmware": FIRMWARE,
            "checked_at": time.time(), "byte6": first[6], "byte8": first[8]}


def cooling_ok():
    values = sensors()
    return all(isinstance(values.get(k), (int, float)) for k in ("pump", "liquid", "cpu")) and (
        values["pump"] > 0 and 0 < values["liquid"] < 45 and 0 < values["cpu"] < 85)


def operate(action):
    result = {"set_attempts": 0, "can_off": False, "profile": "unknown", "physical_power": None}
    try:
        if action not in REQUESTS:
            raise ValueError("Неизвестная операция LCD.")
        with lcd_handle() as fd:
            result.update(snapshot(fd))
            if action == "read":
                return 200, dict(result, outcome="read")
            if result["profile"] in ("off", "observed_off"):
                return 200, dict(result, outcome="already_off_profile")
            if result["profile"] != "default":
                return 409, dict(result, error="Настройки отличаются от проверенного профиля.")
            if not cooling_ok():
                return 409, dict(result, can_off=False, error="Показания охлаждения вне диапазона исходного испытания.")
            result.update(set_attempts=1, ack=False)
            # A short write, missing ACK or disconnect never triggers a second SET.
            try:
                if os.write(fd, SET_OFF) == len(SET_OFF):
                    result["ack"] = bool(wait_reply(fd, b"\xec\x5c", 1.5))
            except OSError:
                pass
            time.sleep(0.6)
            result.update(snapshot(fd))
            if not cooling_ok():
                return 503, dict(result, can_off=False, error="Проверьте телеметрию охлаждения после команды.")
            if result["profile"] not in ("off", "observed_off"):
                return 409, dict(result, can_off=False, error="Контроллер не подтвердил профиль выключения.")
            return 200, dict(result, outcome="off_profile_read")
    except BlockingIOError:
        message = "Интерфейс LCD занят. Обновите показания."
    except (OSError, ValueError) as error:
        message = str(error)
    # Never present a pre-SET snapshot as the current state after a failed read.
    return 503, {"profile": "unknown", "can_off": False, "physical_power": None,
                 "set_attempts": result["set_attempts"], "error": message}


def serve(stream_in, stream_out):
    word = stream_in.read(8)
    action = next((name for name, request in REQUESTS.items() if word == request), None)
    status, data = operate(action) if action else (400, {"error": "Неизвестная операция LCD."})
    stream_out.write(json.dumps({"status": status, "data": data}).encode() + b"\n")
    stream_out.flush()


def call_service(action):
    request = REQUESTS[action]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(19)
            client.connect(SOCKET_PATH)
            client.sendall(request)
            client.shutdown(socket.SHUT_WR)
            with client.makefile("rb") as reader:
                line = reader.readline(4097)
        if not line.endswith(b"\n") or len(line) > 4096:
            raise ValueError("Некорректный ответ службы LCD.")
        answer = json.loads(line)
        if not isinstance(answer, dict) or answer.get("status") not in (200, 409, 503) or not isinstance(answer.get("data"), dict):
            raise ValueError("Некорректный формат ответа службы LCD.")
        return answer["status"], answer["data"]
    except (OSError, ValueError):
        return 503, {"can_off": False, "profile": "unknown", "physical_power": None,
                     "error": "Нет ответа от локальной службы LCD. Обновите состояние."}


if __name__ == "__main__":
    serve(sys.stdin.buffer, sys.stdout.buffer)
