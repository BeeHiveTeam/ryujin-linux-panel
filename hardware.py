"""USB transport. Writes deliberately disabled pending hardware protocol validation.
No environment variable or HTTP request can enable writes in this build.
"""
import os
import select
import stat
import time
from pathlib import Path

AURA_ID = "HID_ID=0003:00000B05:000018F3"
LCD_ID = "HID_ID=0003:00000B05:00001988"
WRITE_BLOCK_REASON = "Запись USB отключена: протокол ещё не проверен на устройстве"

class HardwareWritesDisabled(PermissionError):
    pass

def require_hardware_writes():
    raise HardwareWritesDisabled(WRITE_BLOCK_REASON)

def hid_device(device_id):
    for device in Path("/sys/class/hidraw").glob("hidraw*"):
        try:
            ids = (device / "device/uevent").read_text().splitlines()
        except OSError:
            continue
        if device_id in ids:
            node = Path("/dev") / device.name
            try:
                if stat.S_ISCHR(node.stat().st_mode):
                    return node
            except OSError:
                continue
    return None


def device_status(device_id):
    node = hid_device(device_id)
    return {"detected": node is not None,
            "writable": False, "write_block_reason": WRITE_BLOCK_REASON,
            "permissions_ok": node is not None and os.access(node, os.R_OK | os.W_OK)}


def open_hid(device_id):
    require_hardware_writes()
    node = hid_device(device_id)
    if node is None:
        raise OSError("USB-контроллер не найден")
    fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        device = os.fstat(fd).st_rdev
        uevent = Path(f"/sys/dev/char/{os.major(device)}:{os.minor(device)}/device/uevent")
        if device_id not in uevent.read_text().splitlines():
            raise OSError("USB-устройство изменилось")
    except OSError:
        os.close(fd)
        raise
    return fd


def send_report(fd, payload):
    if not 2 <= len(payload) <= 65:
        raise ValueError("Некорректная длина HID-отчёта")
    require_hardware_writes()
    if os.write(fd, bytes(payload).ljust(65, b"\0")) != 65:
        raise OSError("Неполный USB-отчёт")


def hid_command(fd, payload, min_response=2):
    send_report(fd, payload)
    expected = bytes((0xEC, payload[1] & 0x7F))
    deadline = time.monotonic() + 1.5
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([fd], [], [], remaining)[0]:
            break
        answer = os.read(fd, 65)
        if len(answer) >= min_response and answer.startswith(expected):
            return answer
    raise OSError("USB-контроллер не подтвердил команду")
